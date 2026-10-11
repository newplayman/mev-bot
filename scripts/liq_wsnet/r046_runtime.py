#!/usr/bin/env python3
"""R046 single-reader readonly runtime. It never loads a key or sends a transaction."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import resource
import socket
import subprocess
import sys
import threading
import time
import shutil
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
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


def read_sidecar(sock: socket.socket, events: queue.Queue, failure: list, stopped: threading.Event, *, check_clock_freshness=True):
    buffer = bytearray()
    last_heartbeat = None
    last_clock_pair = None
    try:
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
                    if type(seq) is not int or seq < 0 or (last_heartbeat is not None and seq != last_heartbeat + 1):
                        raise ValueError("UNKNOWN: heartbeat sequence gap/regression")
                    last_heartbeat = seq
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
                    raw_tx = row.pop("raw_tx", None)
                    row["from"] = recover_sender(raw_tx, row.get("tx_hash"))
                    row["receiver_record_ready_monotonic_ns"] = record_ready_ns
                    row["python_json_parse_done_monotonic_ns"] = parse_done_ns
                    item = ("event", row.get("seq"), row)
                else:
                    raise ValueError("UNKNOWN: invalid record kind")
                try:
                    events.put_nowait(item)
                except queue.Full:
                    raise BufferError("UNKNOWN: bounded reader-to-writer queue overflow")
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


def run(args) -> int:
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        result = {"status": "UNKNOWN", "reason": "output directory is not empty; existing files preserved"}
        print(json.dumps(result, sort_keys=True))
        return 2
    if shutil.disk_usage(Path("/")).free < 3_000_000_000:
        return _setup_unknown(out, "UNKNOWN: root filesystem free below 3GB preflight threshold")
    started = time.monotonic_ns()
    usage_start = resource.getrusage(resource.RUSAGE_SELF)
    child_usage_start = resource.getrusage(resource.RUSAGE_CHILDREN)
    deadline = started + min(args.duration_seconds * 1_000_000_000, MAX_DURATION_NS)
    socket_path = out / "r046-feed.sock"
    runtime_config = out / "r046-runtime-config.json"
    runtime_log = out / "r046-runtime.log"
    pid_path = out / "r046-runtime.pid"
    cfg = {"command": "feed", "feed_url_env": args.feed_url_env, "registry": str(Path(args.registry).resolve()),
           "socket_path": str(socket_path), "lock_path": args.lock_path, "record_only": True,
           "output": str(out / "r046-sidecar-summary.json")}
    runtime_config.write_text(json.dumps(cfg, separators=(",", ":")) + "\n")
    os.chmod(runtime_config, 0o600)
    try:
        child = subprocess.Popen([str(Path(args.binary).resolve()), "--config", str(runtime_config)],
                                 stdin=subprocess.DEVNULL, stdout=runtime_log.open("ab"), stderr=subprocess.STDOUT,
                                 close_fds=True)
    except Exception as exc:
        return _setup_unknown(out, f"UNKNOWN: sidecar launch failed: {exc}")
    pid_path.write_text(f"{os.getpid()}\n"); os.chmod(pid_path, 0o600)
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    connect_deadline = time.monotonic() + 10
    try:
        while True:
            try:
                conn.connect(str(socket_path)); break
            except OSError:
                if child.poll() is not None or time.monotonic() >= connect_deadline:
                    raise RuntimeError("UNKNOWN: Unix socket connection timed out or sidecar exited")
                time.sleep(.02)
    except Exception as exc:
        if child.poll() is None:
            child.terminate(); child.wait(timeout=3)
        conn.close()
        return _setup_unknown(out, str(exc))
    conn.settimeout(1)
    records: queue.Queue = queue.Queue(maxsize=args.queue_size)
    failure: list = []
    stopped = threading.Event()
    reader = threading.Thread(target=read_sidecar, args=(conn, records, failure, stopped), daemon=True)
    reader.start()
    recorder = R046Recorder(out, queue_size=args.queue_size)
    # Record-only consumer drains the same bounded in-process queue reserved for a future probe module.
    probe_drain_stop = threading.Event()
    def drain_probe_queue():
        while not probe_drain_stop.is_set() or not recorder.events.empty():
            try: recorder.events.get(timeout=.05)
            except queue.Empty: continue
            recorder.events.task_done()
    drain = threading.Thread(target=drain_probe_queue, daemon=True); drain.start()
    status = "UNKNOWN"
    reason = "UNKNOWN: deadline reached without normal sidecar end"
    try:
        while time.monotonic_ns() < deadline:
            if failure:
                raise RuntimeError(str(failure[0]))
            if child.poll() is not None:
                raise RuntimeError(f"UNKNOWN: sidecar exited {child.returncode}")
            try: kind, seq, row = records.get(timeout=.2)
            except queue.Empty: continue
            if kind == "heartbeat":
                recorder.heartbeat(seq)
                continue
            if seq != recorder.last_frame_seq:
                raise RecorderStop("UNKNOWN: event sequence lacks preceding heartbeat")
            row.pop("kind", None)
            recorder.accept(row)
        status, reason = "COMPLETE", "24h recorder deadline reached"
    except BaseException as exc:
        status, reason = "UNKNOWN", str(exc)
    finally:
        stopped.set(); probe_drain_stop.set()
        try: conn.shutdown(socket.SHUT_RDWR)
        except OSError: pass
        conn.close()
        if child.poll() is None:
            child.terminate()
            try: child.wait(timeout=2)
            except subprocess.TimeoutExpired: child.kill(); child.wait(timeout=2)
        reader.join(timeout=1); drain.join(timeout=1); recorder.close()
        summary = {"status": status, "reason": reason, "feed_transactions_recorded": recorder.transaction_count,
                   "feed_messages_observed": recorder.feed_message_count, "last_feed_seq": recorder.last_frame_seq,
                   "elapsed_ns": time.monotonic_ns() - started,
                   "sender_status": "UNARMED", "probe_count": 0,
                   "attribution_unknown_denominator": recorder.feed_message_count,
                   "unknown_attribution_reason": reason if status == "UNKNOWN" else None}
        (out / "r046-probe-journal.jsonl").touch(mode=0o600, exist_ok=True)
        usage_end = resource.getrusage(resource.RUSAGE_SELF)
        child_usage_end = resource.getrusage(resource.RUSAGE_CHILDREN)
        rss_scale = 1 if sys.platform == "darwin" else 1024
        maxrss_bytes = int(usage_end.ru_maxrss if sys.platform == "darwin" else usage_end.ru_maxrss * 1024)
        summary["resource_usage"] = {"user_cpu_seconds": usage_end.ru_utime - usage_start.ru_utime,
                                     "system_cpu_seconds": usage_end.ru_stime - usage_start.ru_stime,
                                     "max_rss_bytes_platform_scaled": maxrss_bytes,
                                     "sidecar_child_user_cpu_seconds": child_usage_end.ru_utime - child_usage_start.ru_utime,
                                     "sidecar_child_system_cpu_seconds": child_usage_end.ru_stime - child_usage_start.ru_stime,
                                     "sidecar_child_max_rss_bytes_platform_scaled": child_usage_end.ru_maxrss * rss_scale}
        with (out / "r046-run-summary.json").open("w") as f:
            json.dump(summary, f, sort_keys=True); f.write("\n")
    print(json.dumps(summary, sort_keys=True))
    return 0 if status == "COMPLETE" else 2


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
