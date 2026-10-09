#!/usr/bin/env python3
"""One-shot local watcher for a parent-signed T010 live-binding marker.

The default mode validates and reports only. `--send` enables one exact SSH
transfer; it never creates, signs, refreshes, or extends a marker.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional, Tuple


POLL_INTERVAL_S = 0.10
MAX_POLL_TIMEOUT_S = 600.0
MAX_MARKER_AGE_S = 120.0
MAX_CAPTURE_BLOCKS = 1200
MAX_CAPTURE_SECONDS = 120.0
FEED_REGIME = "DELAYED_FEED_ONLY"
FEED_REGIME_EVENT_UTC = "2026-10-09T00:16:00Z"
FEED_LAG_MS_USER_REPORTED = 500
FEED_REGIME_EVIDENCE = "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"
MAX_FUTURE_SKEW_S = 2.0
STABLE_INTERVAL_S = 0.10
SSH_BIN = "/usr/bin/ssh"
SSH_IDENTITY = "/Users/bendu/.ssh/aws-rh.pem"
SSH_USER = "ubuntu"
SSH_HOST = "18.191.158.48"


class MarkerError(ValueError):
    pass


def _utc_epoch(value: Any, field: str) -> float:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise MarkerError(f"{field}_must_be_utc_z")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise MarkerError(f"{field}_invalid") from exc
    if parsed.tzinfo is None:
        raise MarkerError(f"{field}_missing_timezone")
    return parsed.timestamp()


def _utc_string(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _capture_budget(marker: Dict[str, Any]) -> Tuple[int, float]:
    blocks, seconds = marker.get("max_blocks"), marker.get("max_seconds")
    if isinstance(blocks, bool) or not isinstance(blocks, int) or not 1 <= blocks <= MAX_CAPTURE_BLOCKS:
        raise MarkerError("capture_blocks_out_of_range")
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        raise MarkerError("capture_seconds_not_numeric")
    seconds = float(seconds)
    if not (seconds > 0.0 and seconds <= MAX_CAPTURE_SECONDS):
        raise MarkerError("capture_seconds_out_of_range")
    return blocks, seconds


def validate_marker(marker: Dict[str, Any], source: Dict[str, Any], expected_run: str,
                    now_epoch: float) -> None:
    if marker.get("accepted") is not True:
        raise MarkerError("not_parent_accepted")
    if source.get("accepted") is not True or source.get("accepted_source_only") is not True:
        raise MarkerError("source_acceptance_not_source_only")
    if source.get("runtime_started") is not False or source.get("live_binding_accepted") is not False:
        raise MarkerError("source_acceptance_already_consumed")
    if marker.get("run") != expected_run or source.get("run") != expected_run:
        raise MarkerError("run_mismatch")
    if source.get("bridgeSHA") != _sha256_file(Path(__file__)):
        raise MarkerError("source_bridge_sha_mismatch")
    fields = ("sourceSHA", "helperSHA", "launcherSHA", "bridgeSHA", "manifestSHA", "source_commit",
              "componentSHAs", "run_dir", "max_blocks", "max_seconds", "arm_wait_seconds", "hard_deadline_utc",
              "head_source", "log_source", "feed_regime", "feed_regime_event_utc",
              "feed_lag_ms_user_reported", "feed_regime_evidence")
    for field in fields:
        if marker.get(field) != source.get(field):
            raise MarkerError(f"source_binding_mismatch:{field}")
    max_blocks, max_seconds = _capture_budget(marker)
    if _capture_budget(source) != (max_blocks, max_seconds):
        raise MarkerError("source_binding_mismatch:capture_budget")
    arm_wait = marker.get("arm_wait_seconds")
    source_arm_wait = source.get("arm_wait_seconds")
    if (isinstance(arm_wait, bool) or not isinstance(arm_wait, (int, float))
            or isinstance(source_arm_wait, bool) or not isinstance(source_arm_wait, (int, float))
            or not 1.0 <= float(arm_wait) <= 300.0 or float(arm_wait) != float(source_arm_wait)):
        raise MarkerError("source_binding_mismatch:arm_wait_seconds")
    arm_wait = float(arm_wait)
    if marker.get("head_source") != "nitro-ws":
        raise MarkerError("head_source_mismatch")
    if (marker.get("feed_regime") != FEED_REGIME
            or marker.get("feed_regime_event_utc") != FEED_REGIME_EVENT_UTC
            or marker.get("feed_lag_ms_user_reported") != FEED_LAG_MS_USER_REPORTED
            or marker.get("feed_regime_evidence") != FEED_REGIME_EVIDENCE):
        raise MarkerError("feed_regime_mismatch")
    if not isinstance(marker.get("owner"), dict):
        raise MarkerError("owner_identity_missing")
    identities = {role: marker.get(role) for role in ("owner", "gate", "health", "log", "launcher")}
    for role, identity in identities.items():
        if not isinstance(identity, dict):
            raise MarkerError(f"{role}_identity_missing")
        if (not isinstance(identity.get("pid"), int) or identity["pid"] <= 1
                or not isinstance(identity.get("start_ticks"), int) or identity["start_ticks"] <= 0
                or not isinstance(identity.get("boot_id"), str) or not identity["boot_id"]
                or not isinstance(identity.get("exe"), str) or not identity["exe"].startswith("/")
                or not isinstance(identity.get("cwd"), str) or not identity["cwd"].startswith("/")
                or not isinstance(identity.get("argv"), list) or not identity["argv"]):
            raise MarkerError(f"{role}_identity_malformed")
    source_time = _utc_epoch(source.get("accepted_at_utc"), "source_accepted_at")
    live_time = _utc_epoch(marker.get("accepted_at_utc"), "live_accepted_at")
    deadline = _utc_epoch(marker.get("hard_deadline_utc"), "hard_deadline")
    if live_time < source_time:
        raise MarkerError("live_marker_predates_source_acceptance")
    if live_time > now_epoch + MAX_FUTURE_SKEW_S:
        raise MarkerError("live_marker_clock_in_future")
    if now_epoch - live_time > min(MAX_MARKER_AGE_S, max_seconds):
        raise MarkerError("live_marker_expired")
    if deadline <= now_epoch:
        raise MarkerError("hard_deadline_expired")
    if deadline <= live_time:
        raise MarkerError("hard_deadline_not_after_acceptance")
    source_deadline = _utc_epoch(source.get("hard_deadline_utc"), "source_hard_deadline")
    if deadline != source_deadline:
        raise MarkerError("hard_deadline_changed")
    if marker.get("run_dir") != source.get("run_dir"):
        raise MarkerError("run_dir_mismatch")
    owner = marker["owner"]
    if owner.get("name") != "T010_READONLY_OBSERVER" or owner.get("run_dir") != marker["run_dir"]:
        raise MarkerError("owner_role_or_path_mismatch")
    owner_argv = owner["argv"]
    def arg_value(flag: str) -> Optional[str]:
        try:
            return owner_argv[owner_argv.index(flag) + 1]
        except (ValueError, IndexError):
            return None
    required_owner = {
        "--mode": "owner-run", "--head-source": "nitro-ws", "--newheads-url": "ws://127.0.0.1:8548",
        "--rpc-url": "http://127.0.0.1:18600", "--max-blocks": str(max_blocks),
        "--max-seconds": str(max_seconds), "--arm-wait-seconds": str(arm_wait),
        "--deadline-utc": marker["hard_deadline_utc"], "--expected-run": expected_run,
        "--run-dir": marker["run_dir"], "--expected-source-sha": marker["sourceSHA"],
        "--expected-helper-sha": marker["helperSHA"],
    }
    for flag, expected in required_owner.items():
        if arg_value(flag) != expected:
            raise MarkerError(f"owner_argv_mismatch:{flag}")
    if source.get("targetsSHA") or marker.get("targetsSHA"):
        if marker.get("targetsSHA") != source.get("targetsSHA"):
            raise MarkerError("source_binding_mismatch:targetsSHA")
        if marker.get("targets_file") != source.get("targets_file"):
            raise MarkerError("source_binding_mismatch:targets_file")
        if arg_value("--targets-file") != marker.get("targets_file"):
            raise MarkerError("owner_argv_mismatch:--targets-file")
        if arg_value("--expected-targets-sha") != marker.get("targetsSHA"):
            raise MarkerError("owner_argv_mismatch:--expected-targets-sha")
    else:
        if arg_value("--targets-file") is not None:
            raise MarkerError("owner_argv_unexpected:--targets-file")
    gate_argv = marker["gate"]["argv"]
    if "127.0.0.1:18600" not in gate_argv or "--max-rps" not in gate_argv:
        raise MarkerError("gate_argv_missing_local_bounded_gate")
    try:
        if gate_argv[gate_argv.index("--max-rps") + 1] != "0":
            raise MarkerError("gate_rate_not_zero")
    except (ValueError, IndexError) as exc:
        raise MarkerError("gate_rate_missing") from exc
    if not isinstance(marker.get("log_source"), dict):
        raise MarkerError("log_source_malformed")
    if marker["log_source"].get("type") == "docker-container":
        log_argv = marker["log"]["argv"]
        if "--docker-container" not in log_argv:
            raise MarkerError("log_source_not_bound_to_argv")
        try:
            if log_argv[log_argv.index("--docker-container") + 1] != marker["log_source"].get("value"):
                raise MarkerError("log_source_argv_mismatch")
        except (ValueError, IndexError) as exc:
            raise MarkerError("log_source_argv_missing") from exc
    else:
        raise MarkerError("unsupported_log_source")
    try:
        dest = arg_value("--gate-marker-file")
    except Exception:
        dest = None
    if dest != str(Path(marker["run_dir"]) / "gate_marker.json"):
        raise MarkerError("gate_marker_destination_mismatch")


def read_stable_file(path: Path, stable_interval_s: float = STABLE_INTERVAL_S,
                     sleeper: Callable[[float], None] = time.sleep) -> Tuple[bytes, str]:
    try:
        before = path.lstat()
    except FileNotFoundError as exc:
        raise MarkerError("marker_disappeared") from exc
    if not stat.S_ISREG(before.st_mode):
        raise MarkerError("marker_not_regular_file")
    if hasattr(os, "O_NOFOLLOW"):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    else:
        fd = os.open(path, os.O_RDONLY)
    try:
        opened = os.fstat(fd)
        if (before.st_dev, before.st_ino) != (opened.st_dev, opened.st_ino):
            raise MarkerError("marker_changed_before_open")
        chunks = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        payload = b"".join(chunks)
        after_open = os.fstat(fd)
    finally:
        os.close(fd)
    sleeper(stable_interval_s)
    try:
        after_path = path.lstat()
    except FileNotFoundError as exc:
        raise MarkerError("marker_disappeared_after_read") from exc
    signature_before = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
    signature_open = (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns)
    signature_after_fd = (after_open.st_dev, after_open.st_ino, after_open.st_size, after_open.st_mtime_ns)
    signature_after_path = (after_path.st_dev, after_path.st_ino, after_path.st_size, after_path.st_mtime_ns)
    if not (signature_before == signature_open == signature_after_fd == signature_after_path):
        raise MarkerError("marker_changed_during_stability_check")
    if len(payload) != after_path.st_size:
        raise MarkerError("marker_size_changed_during_read")
    return payload, hashlib.sha256(payload).hexdigest()


REMOTE_VALIDATE_AND_CREATE = r'''import json, os, sys, time, shutil
payload = sys.stdin.buffer.read()
marker = json.loads(payload)
run_dir = marker["run_dir"]
state_path = os.path.join(run_dir, "runtime_state.json")
state = json.load(open(state_path, encoding="utf-8"))
def fail(tag):
    print(json.dumps({"ok":False,"reason":tag},separators=(",",":")))
    raise SystemExit(3)
def epoch(v):
    from datetime import datetime
    return datetime.fromisoformat(v[:-1] + "+00:00").timestamp()
now = time.time()
if marker.get("run_dir") != run_dir or marker.get("run") != state.get("run_id"): fail("run_binding")
if state.get("phase") != "ARMED_WAITING_PARENT_BINDING": fail("not_armed_standby")
max_blocks = marker.get("max_blocks"); max_seconds = marker.get("max_seconds")
if isinstance(max_blocks, bool) or not isinstance(max_blocks, int) or not (1 <= max_blocks <= 1200): fail("max_blocks")
if isinstance(max_seconds, bool) or not isinstance(max_seconds, (int,float)) or not (0 < max_seconds <= 120): fail("max_seconds")
arm_wait = marker.get("arm_wait_seconds")
if isinstance(arm_wait, bool) or not isinstance(arm_wait, (int,float)) or not (0 < arm_wait <= 300): fail("arm_wait")
if (state.get("max_blocks") != max_blocks or state.get("max_seconds") != max_seconds
        or state.get("arm_wait_seconds") != arm_wait): fail("capture_budget_state")
if now - epoch(marker["accepted_at_utc"]) < -2 or now - epoch(marker["accepted_at_utc"]) > min(120, max_seconds): fail("marker_age")
if epoch(marker["hard_deadline_utc"]) <= now: fail("deadline")
if state.get("sourceSHA") != marker.get("sourceSHA") or state.get("helperSHA") != marker.get("helperSHA"): fail("source_sha")
if (marker.get("feed_regime") != "DELAYED_FEED_ONLY"
        or marker.get("feed_regime_event_utc") != "2026-10-09T00:16:00Z"
        or marker.get("feed_lag_ms_user_reported") != 500
        or marker.get("feed_regime_evidence") != "USER_REPORTED_NOT_INDEPENDENTLY_MEASURED"
        or state.get("feed_regime") != marker.get("feed_regime")
        or state.get("feed_regime_event_utc") != marker.get("feed_regime_event_utc")
        or state.get("feed_lag_ms_user_reported") != marker.get("feed_lag_ms_user_reported")
        or state.get("feed_regime_evidence") != marker.get("feed_regime_evidence")): fail("feed_regime")
proc = state.get("processes", {})
expected = {"owner":marker["owner"],"gate":marker["gate"],"health":marker["health"],"log":marker["log"]}
expected["launcher"] = marker["launcher"]
for role, ident in expected.items():
    recorded = state.get("launcher_identity") if role == "launcher" else proc.get(role)
    if recorded is None: fail("missing_state:" + role)
    for key in ("pid","start_ticks","boot_id","exe","cwd","argv"):
        if recorded.get(key) != ident.get(key): fail("state_identity:" + role + ":" + key)
    pid = int(ident["pid"]); p = "/proc/" + str(pid)
    try:
        tail = open(p + "/stat").read(); tail = tail[tail.rfind(")")+2:].split()
        ticks = int(tail[19]); boot = open("/proc/sys/kernel/random/boot_id").read().strip()
        exe = os.readlink(p + "/exe"); cwd = os.readlink(p + "/cwd")
        argv = [x.decode("utf-8","replace") for x in open(p + "/cmdline","rb").read().split(b"\0") if x]
    except Exception: fail("proc_unavailable:" + role)
    if (ticks != int(ident["start_ticks"]) or boot != ident["boot_id"] or exe != ident["exe"] or cwd != ident["cwd"] or argv != ident["argv"]): fail("proc_identity:" + role)
if os.path.exists("/data/census_work/P4_WINDOW"): fail("p4_present")
for disk in ("/", "/data"):
    u = shutil.disk_usage(disk)
    if u.used / u.total > 0.85: fail("disk_limit:" + disk)
health = json.load(open(os.path.join(run_dir,"health.json"),encoding="utf-8"))
if health.get("healthy") is not True or health.get("fail_closed") is not False: fail("health_state")
health_age = now - float(health.get("timestamp_wall",0))
if health_age < -0.2 or health_age > 1.0: fail("health_stale")
argv = marker["owner"]["argv"]
def arg_value(flag):
    try: return argv[argv.index(flag) + 1]
    except Exception: return None
if (arg_value("--max-blocks") != str(max_blocks) or float(arg_value("--max-seconds") or "nan") != float(max_seconds)
        or float(arg_value("--arm-wait-seconds") or "nan") != float(arm_wait)
        or arg_value("--feed-regime") != "DELAYED_FEED_ONLY"): fail("capture_budget_argv")
if marker.get("targetsSHA") or state.get("targetsSHA"):
    if marker.get("targetsSHA") != state.get("targetsSHA"): fail("targets_sha")
    if marker.get("targets_file") != state.get("targets_file"): fail("targets_file")
    if arg_value("--targets-file") != marker.get("targets_file"): fail("owner_targets_file_argv")
    if arg_value("--expected-targets-sha") != marker.get("targetsSHA"): fail("owner_targets_sha_argv")
else:
    if arg_value("--targets-file") is not None: fail("owner_unexpected_targets_file")
try: dest = argv[argv.index("--gate-marker-file") + 1]
except Exception: fail("marker_dest_missing")
if os.path.abspath(os.path.dirname(dest)) != os.path.abspath(run_dir): fail("marker_dest_outside_run")
fd = None
try:
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd,"wb") as f: fd = None; f.write(payload); f.flush(); os.fsync(f.fileno())
except FileExistsError: fail("marker_destination_exists")
finally:
    if fd is not None: os.close(fd)
print(json.dumps({"ok":True,"run":marker["run"],"marker_sha256":__import__("hashlib").sha256(payload).hexdigest(),"sent_wall":time.time()},separators=(",",":")))
'''


def ssh_send(payload: bytes, expected_sha: str, timeout_s: float = 8.0) -> Dict[str, Any]:
    remote_command = "python3 -c " + shlex.quote(REMOTE_VALIDATE_AND_CREATE)
    command = [SSH_BIN, "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-i", SSH_IDENTITY,
               f"{SSH_USER}@{SSH_HOST}", remote_command]
    try:
        proc = subprocess.run(command, input=payload, capture_output=True, timeout=timeout_s, check=False)
    except subprocess.TimeoutExpired as exc:
        raise MarkerError("ssh_timeout_delivery_unknown_no_retry") from exc
    stdout = proc.stdout.decode("utf-8", "replace").strip()
    stderr = proc.stderr.decode("utf-8", "replace")
    receipt: Dict[str, Any] = {}
    try:
        parsed = json.loads(stdout)
        if isinstance(parsed, dict):
            receipt = parsed
    except json.JSONDecodeError:
        pass
    return {"remote": receipt, "ssh_exit": proc.returncode,
            "stdout": stdout[:1000], "stderr_tail": stderr[-400:],
            "expected_sha256": expected_sha}


def wait_for_marker(marker_path: Path, source_path: Path, expected_run: str, timeout_s: float,
                    now_fn: Callable[[], float] = time.time,
                    sleeper: Callable[[float], None] = time.sleep,
                    transmitter: Optional[Callable[[bytes, str], Dict[str, Any]]] = None) -> Dict[str, Any]:
    if not (0 <= timeout_s <= MAX_POLL_TIMEOUT_S):
        raise MarkerError("poll_timeout_out_of_range")
    source_payload, source_digest = read_stable_file(source_path, sleeper=sleeper)
    try:
        source = json.loads(source_payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MarkerError("source_acceptance_invalid_json") from exc
    if source.get("accepted") is not True or source.get("run") != expected_run:
        raise MarkerError("source_acceptance_not_for_expected_run")
    deadline = now_fn() + timeout_s
    while now_fn() < deadline:
        try:
            marker_path.lstat()
        except FileNotFoundError:
            sleeper(min(POLL_INTERVAL_S, max(0.0, deadline - now_fn())))
            continue
        payload, digest = read_stable_file(marker_path, sleeper=sleeper)
        try:
            marker = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise MarkerError("live_marker_invalid_json") from exc
        validate_marker(marker, source, expected_run, now_fn())
        receipt: Dict[str, Any] = {"status": "VALIDATED_NOT_SENT", "run": expected_run,
                                   "marker_sha256": digest, "accepted_at_utc": marker["accepted_at_utc"],
                                   "source_acceptance_sha256": source_digest,
                                   "validated_wall": now_fn()}
        if transmitter is not None:
            send_started = now_fn()
            try:
                sent = transmitter(payload, digest)
            except MarkerError as exc:
                completed = now_fn()
                receipt.update({"status": "DELIVERY_UNKNOWN_NO_RETRY",
                                "send_started_wall": send_started, "send_started_utc": _utc_string(send_started),
                                "send_completed_wall": completed, "send_completed_utc": _utc_string(completed),
                                "send_error": str(exc), "ssh_exit": None})
                return receipt
            remote = sent.get("remote", {}) if isinstance(sent, dict) else {}
            ssh_exit = sent.get("ssh_exit") if isinstance(sent, dict) else None
            if ssh_exit == 0 and remote.get("ok") is True and remote.get("marker_sha256") == digest:
                send_status = "SENT_ONCE"
            elif ssh_exit is not None and remote.get("ok") is False:
                send_status = "SEND_REJECTED_NO_MARKER"
            else:
                send_status = "DELIVERY_UNKNOWN_NO_RETRY"
            completed = now_fn()
            receipt.update({"status": send_status, "send_started_wall": send_started,
                            "send_started_utc": _utc_string(send_started),
                            "send_completed_wall": completed, "send_completed_utc": _utc_string(completed),
                            "send_result": sent})
        return receipt
    return {"status": "POLL_TIMEOUT_NO_SEND", "run": expected_run, "poll_timeout_s": timeout_s}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--marker-dir", type=Path, required=True)
    parser.add_argument("--source-acceptance", type=Path, required=True)
    parser.add_argument("--expected-run", required=True)
    parser.add_argument("--poll-timeout-s", type=float, default=300.0)
    parser.add_argument("--send", action="store_true", help="perform one exact SSH no-clobber transfer")
    args = parser.parse_args(argv)
    path = args.marker_dir / f"LIVE_BINDING_ACCEPTANCE_{args.expected_run}.json"
    transmitter = ssh_send if args.send else None
    try:
        receipt = wait_for_marker(path, args.source_acceptance, args.expected_run,
                                  args.poll_timeout_s, transmitter=transmitter)
    except (MarkerError, OSError, json.JSONDecodeError) as exc:
        text = str(exc)
        status = "DELIVERY_UNKNOWN_NO_RETRY" if "delivery_unknown_no_retry" in text else "REJECTED_NO_SEND"
        print(json.dumps({"status": status, "run": args.expected_run,
                          "reason": text}, sort_keys=True, separators=(",", ":")))
        return 2
    print(json.dumps(receipt, sort_keys=True, separators=(",", ":")))
    return 0 if receipt["status"] in {"VALIDATED_NOT_SENT", "SENT_ONCE", "POLL_TIMEOUT_NO_SEND"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
