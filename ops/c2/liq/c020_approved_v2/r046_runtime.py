#!/usr/bin/env python3
"""R046 single-reader readonly runtime. It never loads a key or sends a transaction."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import queue
import re
import resource
import socket
import subprocess
import sys
import threading
import time
import shutil
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.liq_wsnet import feed_conn_guard
from scripts.liq_wsnet.feed_spill_queue import SpillQueue
from scripts.liq_wsnet.r046_recorder import R046Recorder, RecorderStop

MAX_LINE = 40 * 1024 * 1024
MAX_DURATION_NS = 24 * 60 * 60 * 1_000_000_000


def recover_sender(raw_hex: str, expected_hash: str) -> str:
    """Recover from in-memory signed bytes; callers must discard raw_hex immediately."""
    if not isinstance(raw_hex, str) or not raw_hex.startswith("0x") or len(raw_hex) < 4:
        raise ValueError("UNKNOWN: raw signed transaction missing")
    raw = bytes.fromhex(raw_hex[2:])
    from eth_utils import keccak
    if "0x" + keccak(raw).hex() != expected_hash.lower():
        raise ValueError("UNKNOWN: R040 transaction hash mismatch")
    from eth_account import Account
    address = Account.recover_transaction(raw).lower()
    if len(address) != 42 or not address.startswith("0x"):
        raise ValueError("UNKNOWN: signature sender recovery failed")
    return address


def read_sidecar(sock: socket.socket, events: queue.Queue, failure: list, stopped: threading.Event, *,
                 check_clock_freshness=True, stats: dict | None = None):
    """Read sidecar records into ``events``.  A slow writer must NEVER end this reader (a reader exit tears the
    sidecar down and triggers a feed reconnect).  Production passes a SpillQueue (spools to disk, never full);
    for a plain bounded queue.Queue an overflow drops the newest item and bumps stats['dropped_messages']."""
    buffer = bytearray()
    last_clock_pair = None
    try:
        try: from scripts.liq_wsnet.r028_feed_provider import signed_tx_fields
        except Exception as exc: raise ValueError("UNKNOWN: signed_tx_fields import failed") from exc
        stats = stats if stats is not None else {"calldata_parse_failures": 0, "event_count": 0}
        while not stopped.is_set():
            data = sock.recv(65536)
            if not data:
                raise EOFError("UNKNOWN: Rust sidecar EOF")
            buffer.extend(data)
            if len(buffer) > MAX_LINE and b"\n" not in buffer:
                raise ValueError("UNKNOWN: sidecar frame exceeds 40MiB")
            while b"\n" in buffer:
                rawline, _, rest = buffer.partition(b"\n")
                buffer = bytearray(rest)
                if len(rawline) > MAX_LINE:
                    raise ValueError("UNKNOWN: sidecar record exceeds 40MiB")
                record_ready_ns = time.monotonic_ns()
                row = json.loads(rawline)
                parse_done_ns = time.monotonic_ns()
                if row.get("protocol_version") != 1:
                    raise ValueError("UNKNOWN: sidecar protocol version")
                if row.get("kind") == "heartbeat":
                    seq = row.get("seq")
                    if type(seq) is not int or seq < 0:
                        raise ValueError("UNKNOWN: invalid heartbeat sequence")
                    pair = (row.get("recv_wall_ns"), row.get("recv_monotonic_ns"))
                    if any(type(x) is not int or x < 0 for x in pair):
                        raise ValueError("UNKNOWN: invalid paired receive clocks")
                    if check_clock_freshness:
                        wall_age = time.time_ns() - pair[0]
                        mono_age = time.monotonic_ns() - pair[1]
                        if not (-1_000_000_000 <= wall_age <= 5_000_000_000 and
                                -1_000_000_000 <= mono_age <= 5_000_000_000):
                            raise ValueError("UNKNOWN: stale/future receive clock stamp outside -1s..5s")
                        if abs(wall_age - mono_age) > 1_000_000_000:
                            raise ValueError("UNKNOWN: wall/monotonic clock offset changed by >1s")
                    if last_clock_pair is not None:
                        dw, dm = pair[0] - last_clock_pair[0], pair[1] - last_clock_pair[1]
                        if dw < 0 or dm < 0 or abs(dw - dm) > 1_000_000_000:
                            raise ValueError("UNKNOWN: wall/monotonic clock discontinuity >1s")
                    last_clock_pair = pair
                    item = ("heartbeat", seq, row)
                elif row.get("kind") == "event":
                    stats["event_count"] = stats.get("event_count", 0) + 1
                    raw_tx = row.pop("raw_tx", None)
                    if not isinstance(raw_tx, str):
                        raise ValueError("UNKNOWN: required raw_tx missing from event")
                    try:
                        row["from"] = recover_sender(raw_tx, row.get("tx_hash"))
                    except Exception as exc:
                        try:
                            raw_len = len(bytes.fromhex(raw_tx[2:])) if isinstance(raw_tx, str) and raw_tx.startswith("0x") else 0
                        except ValueError:
                            raw_len = 0
                        row["kind"] = "unknown"
                        row["tx_length"] = raw_len
                        try:
                            row["raw_type_byte"] = int(raw_tx[2:4], 16) if isinstance(raw_tx, str) and len(raw_tx) >= 4 else None
                        except ValueError:
                            row["raw_type_byte"] = None
                        row.pop("from", None); row.pop("to", None); row.pop("selector", None); row.pop("calldata_length", None)
                        row["error_class"] = f"sender_recovery_{type(exc).__name__}"
                        item = ("unknown", row.get("seq"), row)
                    else:
                        try:
                            row["to"], row["calldata"], _ = signed_tx_fields(bytes.fromhex(raw_tx[2:]))
                            row["selector"] = row["calldata"][:10].lower() if len(row["calldata"]) >= 10 else "0x"
                            row["calldata_length"] = (len(row["calldata"]) - 2) // 2
                        except Exception:
                            if stats is not None: stats["calldata_parse_failures"] = stats.get("calldata_parse_failures", 0) + 1
                            row.pop("calldata", None); row["selector"] = "0x"
                            if row.get("to") is None: row["tx_type_evidence"] = "contract_creation_signed_tx"
                        if stats["event_count"] >= 50 and stats["calldata_parse_failures"] / stats["event_count"] > 0.05: raise ValueError(f"UNKNOWN: calldata parse failure rate {stats['calldata_parse_failures']}/{stats['event_count']}")
                        row["receiver_record_ready_monotonic_ns"] = record_ready_ns
                        row["python_json_parse_done_monotonic_ns"] = parse_done_ns
                        item = ("event", row.get("seq"), row)
                elif row.get("kind") == "unknown":
                    row["raw_type_byte"] = row.get("raw_type_byte")
                    item = ("unknown", row.get("seq"), row)
                else:
                    raise ValueError("UNKNOWN: invalid record kind")
                try:
                    events.put_nowait(item)
                except queue.Full:
                    # Former behaviour: raise BufferError -> reader dies -> segment closed -> feed reconnect.
                    # Now: keep the connection open, drop the newest item and count it.
                    if stats is not None:
                        stats["dropped_messages"] = stats.get("dropped_messages", 0) + 1
    except BaseException as exc:
        if not stopped.is_set():
            failure.append(exc)
            stopped.set()


def _setup_unknown(out: Path, reason: str) -> int:
    summary = {"status": "UNKNOWN", "reason": reason, "feed_transactions_recorded": 0,
               "feed_messages_observed": 0, "last_feed_seq": None, "sender_status": "UNARMED",
               "probe_count": 0, "attribution_unknown_denominator": 0,
               "unknown_attribution_reason": reason}
    (out / "r046-probe-journal.jsonl").touch(mode=0o600, exist_ok=True)
    with (out / "r046-run-summary.json").open("w") as f:
        json.dump(summary, f, sort_keys=True); f.write("\n")
    print(json.dumps(summary, sort_keys=True))
    return 2


def _terminate_child(child: subprocess.Popen):
    """Close a failed sidecar fully before the next attempt; never leave a reader behind."""
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=2.0)
    if child.poll() is None:
        raise RuntimeError("UNKNOWN: sidecar child could not be reaped")


def _spawn_segment(args, out: Path, segment_no: int, lock_fd: int, deadline_ns: int):
    socket_path = out / f"r046-segment-{segment_no:04d}.sock"
    config_path = out / f"r046-segment-{segment_no:04d}.json"
    log_path = out / "r046-sidecar.log"
    cfg = {"command": "feed", "feed_url_env": args.feed_url_env,
           "registry": str(Path(args.registry).resolve()), "socket_path": str(socket_path),
           "lock_path": args.lock_path, "lock_fd": lock_fd, "record_only": True,
           "output": str(out / "r046-sidecar-summary.json")}
    if getattr(args, "offline_mock", False):
        cfg["offline_mock"] = True
    if getattr(args, "user_agent", None):
        cfg["user_agent"] = args.user_agent
    config_path.write_text(json.dumps(cfg, separators=(",", ":")) + "\n")
    os.chmod(config_path, 0o600)
    # The sidecar opens the real feed connection: take the host-level slot FIRST (FeedGuardRefused => no spawn).
    lease = feed_conn_guard.acquire(feed_conn_guard.ROBINHOOD_FEED_TAG)
    log = log_path.open("ab")
    try:
        child = subprocess.Popen([str(Path(args.binary).resolve()), "--config", str(config_path)],
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                 close_fds=True, pass_fds=(lock_fd,))
    except BaseException:
        lease.release()
        raise
    finally:
        log.close()
    pid_path = out / "r046-runtime.pid"
    pid_path.write_text(f"{os.getpid()}\n"); os.chmod(pid_path, 0o600)
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    connect_deadline = min(time.monotonic() + 10.0, time.monotonic() + max(0, (deadline_ns-time.monotonic_ns())/1e9))
    try:
        while True:
            try:
                conn.connect(str(socket_path)); break
            except OSError as exc:
                if child.poll() is not None or time.monotonic() >= connect_deadline:
                    raise RuntimeError(f"sidecar connect failed: {exc}; exit={child.poll()}") from exc
                time.sleep(.02)
        conn.settimeout(1)
        records = SpillQueue(args.queue_size, out / f"r046-reader-spool-{segment_no:04d}.bin",
                             encode=lambda item: json.dumps(item, separators=(",", ":")).encode(),
                             decode=json.loads)
        failure: list = []
        stopped = threading.Event()
        reader_stats = {"dropped_messages": 0, "calldata_parse_failures": 0}
        reader = threading.Thread(target=read_sidecar, args=(conn, records, failure, stopped),
                                  kwargs={"stats": reader_stats}, daemon=True)
        reader.start()
        return {"child": child, "conn": conn, "records": records, "failure": failure,
                "stopped": stopped, "reader": reader, "log_path": log_path, "lease": lease,
                "reader_stats": reader_stats}
    except Exception:
        conn.close()
        exit_code = child.poll()
        try:
            _terminate_child(child)
        finally:
            lease.release()
        if exit_code is None:
            exit_code = child.returncode
        raw_error = _tail_error(log_path)
        error = RuntimeError(f"sidecar startup failed: {exit_code}; {raw_error[-1024:]}")
        error.exit_code = exit_code
        error.raw_error = raw_error
        raise error from None


def _segment_queue_totals(segment) -> dict:
    records = segment.get("records")
    m = records.metrics() if hasattr(records, "metrics") else {}
    return {"dropped_messages": m.get("dropped_messages", 0) + segment.get("reader_stats", {}).get("dropped_messages", 0),
            "spilled_messages": m.get("spilled_messages", 0),
            "calldata_parse_failures": segment.get("reader_stats", {}).get("calldata_parse_failures", 0)}


def _close_segment(segment, totals: dict | None = None):
    segment["stopped"].set()
    try:
        segment["conn"].shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    segment["conn"].close()
    try:
        _terminate_child(segment["child"])
        segment["reader"].join(timeout=2.0)
        if segment["reader"].is_alive():
            raise RuntimeError("UNKNOWN: sidecar reader thread failed to stop")
    finally:
        if totals is not None:
            for k, v in _segment_queue_totals(segment).items():
                totals[k] = totals.get(k, 0) + v
        if hasattr(segment.get("records"), "close"):
            segment["records"].close()
        lease = segment.get("lease")
        if lease is not None:
            lease.release()  # sidecar is gone: free the host-level connection slot


def _tail_error(path: Path) -> str:
    try:
        with path.open("rb") as f:
            f.seek(max(0, path.stat().st_size - 4096))
            return f.read().decode("utf-8", "replace")[-2048:]
    except OSError as exc:
        return f"sidecar_log_unavailable:{type(exc).__name__}"


def _permanent_feed_error(error: str) -> bool:
    return re.search(r"(?:\b429\b|\b(?:HTTP|status)[ =:]?4\d\d\b)", error, re.IGNORECASE) is not None


def _deadline_result(recorder: R046Recorder) -> tuple[str, str]:
    messages, gaps, unknown = (recorder.feed_message_count, recorder.gap_count, recorder.unknown_count)
    if messages == 0:
        return "UNKNOWN", f"outer deadline reached with {messages} feed messages, {gaps} gaps, {unknown} unknown transactions"
    if gaps:
        return "UNKNOWN", f"outer deadline reached with {messages} feed messages, {gaps} recorded feed gaps, {unknown} unknown transactions"
    return "COMPLETE", f"outer deadline reached with {messages} feed messages, 0 recorded feed gaps, {unknown} unknown transactions"


def run(args) -> int:
    out = Path(args.out).resolve(); out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        print(json.dumps({"status":"UNKNOWN","reason":"output directory is not empty; existing files preserved"},sort_keys=True)); return 2
    if shutil.disk_usage(Path("/")).free < 3_000_000_000:
        return _setup_unknown(out, "UNKNOWN: root filesystem free below 3GB preflight threshold")
    started = time.monotonic_ns(); usage_start = resource.getrusage(resource.RUSAGE_SELF)
    child_usage_start = resource.getrusage(resource.RUSAGE_CHILDREN)
    deadline = started + min(args.duration_seconds * 1_000_000_000, MAX_DURATION_NS)
    try:
        lock_fd = os.open(args.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if "lock_fd" in locals():
            os.close(lock_fd)
        return _setup_unknown(out, f"UNKNOWN: feed lock unavailable ({type(exc).__name__})")
    recorder = R046Recorder(out, queue_size=args.queue_size)
    drain_stop = threading.Event()
    def drain_events():
        while not drain_stop.is_set() or not recorder.events.empty():
            try: recorder.events.get(timeout=.05); recorder.events.task_done()
            except queue.Empty: pass
    drain = threading.Thread(target=drain_events, daemon=True); drain.start()
    status, reason, segment_no, consecutive_failures = "UNKNOWN", "UNKNOWN: five consecutive sidecar failures", 0, 0
    segment = None; pending_outage = None; last_data_pair = None; failures = []
    queue_totals = {"dropped_messages": 0, "spilled_messages": 0}; stopped_locally = False
    try:
        (out / "r046-runtime.pid").write_text(f"{os.getpid()}\n"); os.chmod(out / "r046-runtime.pid", 0o600)
        while time.monotonic_ns() < deadline:
            attempt_wall, attempt_mono = time.time_ns(), time.monotonic_ns(); segment_no += 1
            try:
                segment = _spawn_segment(args, out, segment_no, lock_fd, deadline)
            except feed_conn_guard.FeedGuardRefused as exc:
                # Host-level guard said no (banned / already connected / hourly cap / backoff). Nothing was spawned.
                segment_no -= 1
                recorder.record_gap("feed_guard_refused", gap_start_wall_ns=attempt_wall, gap_start_monotonic_ns=attempt_mono,
                                    gap_end_wall_ns=time.time_ns(), gap_end_monotonic_ns=time.monotonic_ns(),
                                    raw_error=f"{exc.code}: {exc}"[-2048:])
                failures.append({"attempt":segment_no + 1,"reason":str(exc),"guard_code":exc.code,"exit_code":None,"raw_error":""})
                if exc.code == "backoff" and exc.retry_after is not None:
                    time.sleep(min(exc.retry_after + 0.5, max(0, (deadline-time.monotonic_ns())/1e9))); continue
                reason = f"UNKNOWN: feed guard refused ({exc.code}): {exc}"; stopped_locally = True
                break
            except Exception as exc:
                end_wall, end_mono = time.time_ns(), time.monotonic_ns(); consecutive_failures += 1
                raw_error = str(getattr(exc, "raw_error", exc))[-2048:]
                recorder.record_gap("sidecar_start_failure", gap_start_wall_ns=attempt_wall, gap_start_monotonic_ns=attempt_mono,
                                    gap_end_wall_ns=end_wall, gap_end_monotonic_ns=end_mono, raw_error=raw_error)
                failures.append({"attempt":segment_no,"reason":str(exc),"exit_code":getattr(exc,"exit_code",None),"raw_error":raw_error})
                if _permanent_feed_error(raw_error) or feed_conn_guard.detect_ban_signal(raw_error):
                    feed_conn_guard.record_ban(f"sidecar start: non-retryable feed response: {raw_error[-300:]}")
                    reason = f"UNKNOWN: non-retryable feed response; {raw_error[-512:]}"
                    break
                if consecutive_failures >= 5: break
                time.sleep(min(1.0,max(0,(deadline-time.monotonic_ns())/1e9))); continue
            segment_data = False; segment_error = None; recorder_stop = None
            try:
                while time.monotonic_ns() < deadline:
                    if segment["failure"]: segment_error = str(segment["failure"][0]); break
                    code = segment["child"].poll()
                    if code is not None: segment_error = f"sidecar exited {code}"; break
                    try: kind, seq, row = segment["records"].get(timeout=.2)
                    except queue.Empty: recorder.check_limits(); continue
                    if kind == "heartbeat":
                        recorder.heartbeat(seq); segment_data = True; consecutive_failures = 0
                        last_data_pair = (row["recv_wall_ns"],row["recv_monotonic_ns"])
                        if pending_outage:
                            recorder.record_gap("reconnect_recovered",gap_start_wall_ns=pending_outage[0],gap_start_monotonic_ns=pending_outage[1],
                                                gap_end_wall_ns=last_data_pair[0],gap_end_monotonic_ns=last_data_pair[1],raw_error=pending_outage[2])
                            pending_outage = None
                        continue
                    if seq != recorder.last_frame_seq:
                        recorder.record_gap("event_without_matching_heartbeat",observed_seq=seq); continue
                    if kind == "unknown": recorder.record_unknown(row); continue
                    row.pop("kind",None); recorder.accept(row)
            except RecorderStop as exc:
                recorder_stop = exc; segment_error = str(exc)
            except BaseException as exc:
                segment_error = str(exc)
            finally:
                child_code = segment["child"].poll()
                try: _close_segment(segment, queue_totals)
                except Exception as exc: segment_error = f"{segment_error or 'segment end'}; cleanup:{exc}"
                segment = None
            if recorder_stop is not None:
                # A local recorder budget/validation stop is NOT a feed failure: never reconnect because of it.
                reason = f"UNKNOWN: recorder stopped locally (no feed reconnect): {recorder_stop}"; stopped_locally = True
                break
            if time.monotonic_ns() >= deadline:
                status, reason = _deadline_result(recorder)
                break
            segment_error = segment_error or "sidecar disconnected"
            end_wall, end_mono = time.time_ns(),time.monotonic_ns(); raw_error = _tail_error(out/"r046-sidecar.log")
            if pending_outage is None:
                pending_outage = (last_data_pair[0],last_data_pair[1],raw_error) if last_data_pair else (attempt_wall,attempt_mono,raw_error)
            recorder.record_gap("sidecar_failure",gap_start_wall_ns=attempt_wall,gap_start_monotonic_ns=attempt_mono,
                                gap_end_wall_ns=end_wall,gap_end_monotonic_ns=end_mono,sidecar_exit_code=child_code,
                                raw_error=f"{segment_error}; {raw_error}"[-2048:])
            failures.append({"attempt":segment_no,"reason":segment_error,"exit_code":child_code,"raw_error":raw_error,"data_seen":segment_data})
            if _permanent_feed_error(f"{segment_error} {raw_error}") or feed_conn_guard.detect_ban_signal(f"{segment_error} {raw_error}"):
                feed_conn_guard.record_ban(f"sidecar run: non-retryable feed response: {segment_error[-300:]} {raw_error[-200:]}")
                reason = f"UNKNOWN: non-retryable feed response; {segment_error[-512:]}"
                break
            consecutive_failures += 1
            if consecutive_failures >= 5: break
            time.sleep(min(1.0,max(0,(deadline-time.monotonic_ns())/1e9)))
        if time.monotonic_ns() >= deadline and consecutive_failures < 5 and not stopped_locally and not reason.startswith("UNKNOWN: non-retryable"):
            status, reason = _deadline_result(recorder)
    except BaseException as exc:
        status, reason = "UNKNOWN", f"UNKNOWN: {exc}"
    finally:
        if segment is not None:
            try: _close_segment(segment, queue_totals)
            except Exception as exc: reason += f"; cleanup:{exc}"
        if pending_outage:
            recorder.record_gap("outage_unrecovered_at_stop",gap_start_wall_ns=pending_outage[0],gap_start_monotonic_ns=pending_outage[1],
                                gap_end_wall_ns=time.time_ns(),gap_end_monotonic_ns=time.monotonic_ns(),raw_error=pending_outage[2])
        if status != "COMPLETE" and consecutive_failures >= 5: reason = f"UNKNOWN: {consecutive_failures} consecutive sidecar failures; notify required"
        drain_stop.set(); drain.join(timeout=2); recorder.close()
        summary = {"status":status,"reason":reason,"feed_transactions_recorded":recorder.transaction_count,
                   "feed_transactions_seen":recorder.transaction_seen_count,"unknown_transaction_count":recorder.unknown_count,
                   "feed_messages_observed":recorder.feed_message_count,"last_feed_seq":recorder.last_frame_seq,
                   "gap_count":recorder.gap_count,
                   "dropped_messages":queue_totals["dropped_messages"]+recorder.dropped_messages,
                   "spilled_messages":queue_totals["spilled_messages"],"reconnect_attempts":max(0,segment_no-1),"failure_attempts":failures,
                   "last_data_wall_ns":last_data_pair[0] if last_data_pair else None,
                   "last_data_monotonic_ns":last_data_pair[1] if last_data_pair else None,
                   "elapsed_ns":time.monotonic_ns()-started,"sender_status":"UNARMED","probe_count":0,
                   "attribution_unknown_denominator":recorder.transaction_seen_count,
                   "unknown_attribution_reason":reason if status=="UNKNOWN" else None}
        (out/"r046-probe-journal.jsonl").touch(mode=0o600,exist_ok=True)
        usage_end=resource.getrusage(resource.RUSAGE_SELF); child_usage_end=resource.getrusage(resource.RUSAGE_CHILDREN)
        rss_scale=1 if sys.platform=="darwin" else 1024
        summary["resource_usage"]={"user_cpu_seconds":usage_end.ru_utime-usage_start.ru_utime,
            "system_cpu_seconds":usage_end.ru_stime-usage_start.ru_stime,
            "max_rss_bytes_platform_scaled":int(usage_end.ru_maxrss if sys.platform=="darwin" else usage_end.ru_maxrss*1024),
            "sidecar_child_user_cpu_seconds":child_usage_end.ru_utime-child_usage_start.ru_utime,
            "sidecar_child_system_cpu_seconds":child_usage_end.ru_stime-child_usage_start.ru_stime,
            "sidecar_child_max_rss_bytes_platform_scaled":child_usage_end.ru_maxrss*rss_scale}
        with (out/"r046-run-summary.json").open("w") as f: json.dump(summary,f,sort_keys=True); f.write("\n")
        os.close(lock_fd)
    print(json.dumps(summary,sort_keys=True)); return 0 if status=="COMPLETE" else 2


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--binary", required=True, help="reviewed R040 Rust sidecar binary")
    p.add_argument("--registry", required=True, help="existing trusted selector registry path")
    p.add_argument("--out", required=True)
    p.add_argument("--lock-path", default="/home/ubuntu/ohio_research/liq-feed.lock")
    p.add_argument("--feed-url-env", default="RUST_FEED_URL")
    p.add_argument("--duration-seconds", type=int, default=86400)
    p.add_argument("--queue-size", type=int, default=512)
    args = p.parse_args()
    if args.duration_seconds < 1 or args.queue_size < 1 or args.queue_size > 4096:
        p.error("duration and bounded queue size out of range")
    if args.lock_path != "/home/ubuntu/ohio_research/liq-feed.lock":
        p.error("production runtime requires the unique approved liq-feed.lock")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
