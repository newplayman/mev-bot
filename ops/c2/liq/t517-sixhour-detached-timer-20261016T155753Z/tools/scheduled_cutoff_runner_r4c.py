#!/usr/bin/env python3
"""Single-use local T513 timer and immutable input capture; no notifications."""

import argparse
import datetime as dt
import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path


def _deny_socket(*_args, **_kwargs):
    raise PermissionError("T513 offline timer blocks all sockets")


socket.socket = _deny_socket
socket.create_connection = _deny_socket
socket.socketpair = _deny_socket
socket.fromfd = _deny_socket

ROOT = Path(__file__).resolve().parents[1]
TARGET_TEXT = "2026-10-16T15:59:45+00:00"
TARGET = dt.datetime.fromisoformat(TARGET_TEXT).timestamp()
MAX_COPY_BYTES = 4 * 1024 * 1024 * 1024


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_x(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def write_json_x(path, data):
    write_x(path, json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def append_log(path, message):
    line = f"[{dt.datetime.now(dt.timezone.utc).isoformat()}] {message}\n"
    with open(path, "a", encoding="utf-8") as f:
        f.write(line)
    print(line, end="", flush=True)


def capture(src, dest, limit=MAX_COPY_BYTES):
    src, dest = Path(src), Path(dest)
    entry = {"source_path": str(src), "snapshot_path": str(dest), "status": "MISSING"}
    try:
        before = src.stat()
        entry.update({"source_size_before": before.st_size, "source_mtime_ns_before": before.st_mtime_ns})
        if before.st_size > limit:
            entry["status"] = "REFUSED_SIZE_LIMIT"
            return entry
        dest.parent.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha256()
        copied = 0
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
        with open(src, "rb") as sf, os.fdopen(fd, "wb") as df:
            while True:
                chunk = sf.read(1024 * 1024)
                if not chunk:
                    break
                copied += len(chunk)
                if copied > limit:
                    entry["status"] = "REFUSED_SIZE_LIMIT_DURING_COPY"
                    return entry
                h.update(chunk)
                df.write(chunk)
        after = src.stat()
        entry.update({
            "status": "CAPTURED", "bytes": copied, "sha256": h.hexdigest(),
            "source_size_after": after.st_size, "source_mtime_ns_after": after.st_mtime_ns,
            "source_changed_during_capture": (before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns),
        })
    except FileNotFoundError:
        entry["status"] = "MISSING"
    return entry


def capture_inputs(monitor, allowlist, dest_dir):
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=False)
    manifest = {
        "captured_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "mode": "read_only_local_input_snapshot",
        "files": {
            "snapshots": capture(Path(monitor) / "snapshots.jsonl", dest_dir / "snapshots.jsonl"),
            "would": capture(Path(monitor) / "WOULD-SEND-RESEARCH-ONLY.jsonl", dest_dir / "WOULD-SEND-RESEARCH-ONLY.jsonl", 256 * 1024 * 1024),
            "errors": capture(Path(monitor) / "errors.jsonl", dest_dir / "errors.jsonl", 256 * 1024 * 1024),
            "allowlist": capture(allowlist, dest_dir / "observation_allowlist.json", 64 * 1024 * 1024),
        },
    }
    write_json_x(dest_dir / "INPUT-MANIFEST.json", manifest)
    return manifest


def run_aggregator(mode, monitor_snapshot, allowlist_snapshot, out_dir, posthoc=None):
    agg = ROOT / "tools" / "sixhour_semantic_r4b.py"
    cmd = [sys.executable, str(agg), "--mode", mode, "--monitor-dir", str(monitor_snapshot), "--allowlist", str(allowlist_snapshot), "--out-dir", str(out_dir)]
    if posthoc:
        cmd.extend(["--posthoc", posthoc])
    started = dt.datetime.now(dt.timezone.utc).isoformat()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900, check=False)
    prefix = Path(out_dir)
    write_x(prefix / "AGGREGATOR.stdout", proc.stdout)
    write_x(prefix / "AGGREGATOR.stderr", proc.stderr)
    write_x(prefix / "AGGREGATOR.rc", f"{proc.returncode}\n")
    return {"command_scope": "local_python_aggregator_only", "started_utc": started, "completed_utc": dt.datetime.now(dt.timezone.utc).isoformat(), "returncode": proc.returncode,
            "stdout_sha256": sha256_file(prefix / "AGGREGATOR.stdout"), "stderr_sha256": sha256_file(prefix / "AGGREGATOR.stderr"),
            "rc_sha256": sha256_file(prefix / "AGGREGATOR.rc")}


def immutable_index(directory, output):
    directory, output = Path(directory), Path(output)
    entries = []
    for path in sorted(directory.rglob("*")):
        if path.is_file() and path != output and not path.name.endswith((".log", ".pid")):
            entries.append(f"{sha256_file(path)}  {path.relative_to(directory)}\n")
    write_x(output, "".join(entries))


def refuse_duplicate_timer(timer_dir):
    timer_dir = Path(timer_dir)
    if (timer_dir / "timer.pid").exists() or (timer_dir / "timer_meta.json").exists():
        raise FileExistsError("timer pid/meta already exists; duplicate execution refused")


def run_partial(args):
    source_dir = ROOT / "sources" / "partial"
    manifest = capture_inputs(args.monitor_dir, args.allowlist, source_dir)
    if manifest["files"]["allowlist"].get("sha256", "").startswith("c6e5d317") is False:
        raise RuntimeError("allowlist SHA256 prefix mismatch; partial aggregation refused")
    source_monitor = source_dir
    agg_info = run_aggregator("partial", source_monitor, source_dir / "observation_allowlist.json", ROOT / "partial", args.posthoc)
    write_json_x(ROOT / "partial" / "RUN-MANIFEST.json", {"input_manifest": manifest, "aggregator": agg_info})
    immutable_index(ROOT / "partial", ROOT / "partial" / "IMMUTABLE-INDEX.txt")
    return agg_info


def run_timer(args):
    timer_dir = ROOT / "timer"
    pid_file, meta_file = timer_dir / "timer.pid", timer_dir / "timer_meta.json"
    refuse_duplicate_timer(timer_dir)
    timer_dir.mkdir(parents=True, exist_ok=True)
    agg = ROOT / "tools" / "sixhour_semantic_r4b.py"
    agg_sha = sha256_file(agg)
    runner_sha = sha256_file(__file__)
    allow_sha = sha256_file(args.allowlist)
    if not allow_sha.startswith("c6e5d317"):
        raise RuntimeError("allowlist SHA256 prefix mismatch; timer refused")
    # O_EXCL PID is the single-use timer claim; never overwrite or remove it.
    write_x(pid_file, f"{os.getpid()}\n")
    meta = {
        "task": "T513", "pid": os.getpid(), "started_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "action": "single_local_timer",
        "target_utc": TARGET_TEXT, "target_epoch": TARGET,
        "monitor_dir": args.monitor_dir, "allowlist_path": args.allowlist, "allowlist_sha256": allow_sha,
        "aggregator_path": str(agg), "aggregator_sha256": agg_sha,
        "runner_path": str(Path(__file__).resolve()), "runner_sha256": runner_sha,
        "final_source_dir": str(ROOT / "sources" / "cutoff"), "final_report_dir": str(ROOT / "cutoff"),
        "socket_policy": "socket.socket/create_connection/socketpair/fromfd raise PermissionError",
        "notification_policy": "none",
    }
    write_json_x(meta_file, meta)
    log_path = timer_dir / "timer.log"
    write_x(log_path, "")
    append_log(log_path, f"timer started pid={os.getpid()} target={TARGET_TEXT} aggregator_sha256={agg_sha}")
    while True:
        remaining = TARGET - time.time()
        if remaining <= 0:
            break
        time.sleep(min(remaining, 30.0))
    append_log(log_path, "target reached; taking immutable local input snapshot")
    if sha256_file(agg) != agg_sha or sha256_file(__file__) != runner_sha or sha256_file(args.allowlist) != allow_sha:
        append_log(log_path, "static source or allowlist SHA changed; aggregation refused")
        write_x(ROOT / "cutoff" / "AGGREGATOR.rc", "78\n")
        write_x(ROOT / "timer" / "timer.exit", "78\n")
        return 78
    source_dir = ROOT / "sources" / "cutoff"
    manifest = capture_inputs(args.monitor_dir, args.allowlist, source_dir)
    write_json_x(ROOT / "cutoff" / "INPUT-MANIFEST.json", manifest)
    if manifest["files"]["allowlist"].get("sha256", "").startswith("c6e5d317") is False:
        append_log(log_path, "allowlist hash mismatch; aggregation refused")
        write_x(ROOT / "cutoff" / "AGGREGATOR.rc", "78\n")
        return 78
    info = run_aggregator("cutoff", source_dir, source_dir / "observation_allowlist.json", ROOT / "cutoff", args.posthoc)
    append_log(log_path, f"aggregator completed rc={info['returncode']}")
    write_json_x(ROOT / "cutoff" / "RUN-MANIFEST.json", {"input_manifest": manifest, "aggregator": info, "timer_meta_sha256": sha256_file(meta_file)})
    immutable_index(ROOT / "cutoff", ROOT / "cutoff" / "IMMUTABLE-INDEX.txt")
    write_x(ROOT / "timer" / "timer.exit", f"{info['returncode']}\n")
    append_log(log_path, "timer completed")
    return info["returncode"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--action", choices=("partial", "timer"), required=True)
    parser.add_argument("--monitor-dir", required=True)
    parser.add_argument("--allowlist", required=True)
    parser.add_argument("--posthoc")
    args = parser.parse_args()
    result = run_partial(args) if args.action == "partial" else run_timer(args)
    if isinstance(result, dict):
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return result.get("returncode", 0)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
