#!/usr/bin/env python3
"""
T498 v3.1d 六小时首报到点离线生成守护脚本 (Scheduled Cutoff Runner)
纯本地只读分析，0 RPC / 0 SSH，单次后台执行，到点离线生成正式首报与冻结人口。
目标触发时刻: 2026-10-16T15:59:30+00:00 (epoch 1792166370.0)
"""

import os
import sys
import time
import json
import hashlib
import datetime
import subprocess
from pathlib import Path

TARGET_UTC_STR = "2026-10-16T15:59:30+00:00"
TARGET_EPOCH = 1792166370.0
TARGET_DT = datetime.datetime.fromisoformat(TARGET_UTC_STR)

T2_NOTIFY = "/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify"


def log(msg, log_file=None):
    now_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    line = f"[{now_utc}] {msg}"
    print(line, flush=True)
    if log_file:
        try:
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass


def compute_sha256(filepath):
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def update_sha256sums(root_dir):
    root = Path(root_dir)
    sums_file = root / "SHA256SUMS"
    lines = []
    for item in sorted(root.glob("*")):
        if item.is_file() and item.name != "SHA256SUMS" and not item.name.endswith(".tmp"):
            try:
                sha = compute_sha256(item)
                lines.append(f"{sha}  {item.name}\n")
            except Exception as e:
                lines.append(f"# ERROR calculating {item.name}: {e}\n")
    with open(sums_file, "w", encoding="utf-8") as f:
        f.writelines(lines)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="T498 Scheduled Cutoff Runner")
    parser.add_argument("--monitor-dir", required=True)
    parser.add_argument("--allowlist", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--aggregator-script", required=True)
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_file = out_dir / "timer.log"
    pid_file = out_dir / "timer.pid"
    exit_file = out_dir / "timer.exit"

    pid = os.getpid()
    with open(pid_file, "w", encoding="utf-8") as f:
        f.write(f"{pid}\n")

    log(f"Timer started. PID={pid}. Target UTC: {TARGET_UTC_STR} (epoch {TARGET_EPOCH})", log_file)

    # 倒计时等待
    while True:
        now = time.time()
        remaining = TARGET_EPOCH - now
        if remaining <= 0:
            break
        if remaining > 60:
            log(f"Counting down... remaining={remaining:.1f}s (~{remaining/60.0:.1f}m)", log_file)
            time.sleep(min(remaining, 60.0))
        else:
            log(f"Final countdown... remaining={remaining:.1f}s", log_file)
            time.sleep(remaining)

    log("Target cutoff epoch reached (15:59:30Z). Commencing 6h offline aggregation.", log_file)

    # 1. 检查监护输出状态与断更情况
    monitor_dir = Path(args.monitor_dir)
    snapshots_path = monitor_dir / "snapshots.jsonl"
    monitor_healthy = True
    monitor_status_note = "OK"

    if not snapshots_path.exists():
        monitor_healthy = False
        monitor_status_note = "SNAPSHOTS_FILE_MISSING"
        log("ERROR: snapshots.jsonl not found", log_file)
    else:
        # 查看最后修改时间和末行
        mtime = snapshots_path.stat().st_mtime
        time_since_mtime = time.time() - mtime
        log(f"snapshots.jsonl last modified {time_since_mtime:.1f}s ago", log_file)
        if time_since_mtime > 120.0:
            monitor_status_note = f"MONITOR_POSSIBLE_STALE: last mtime {time_since_mtime:.1f}s ago"
            log(f"WARNING: {monitor_status_note}", log_file)

    # 2. 执行聚合器生成 6h 正式报告
    cmd = [
        sys.executable,
        args.aggregator_script,
        "--mode", "cutoff",
        "--monitor-dir", str(args.monitor_dir),
        "--allowlist", str(args.allowlist),
        "--out-dir", str(args.out_dir)
    ]
    log(f"Running aggregator: {' '.join(cmd)}", log_file)
    proc = subprocess.run(cmd, capture_output=True, text=True)
    log(f"Aggregator returncode: {proc.returncode}", log_file)
    if proc.stdout:
        log(f"Aggregator stdout:\n{proc.stdout}", log_file)
    if proc.stderr:
        log(f"Aggregator stderr:\n{proc.stderr}", log_file)

    # 3. 更新 SHA256SUMS
    update_sha256sums(args.out_dir)
    log("Updated SHA256SUMS successfully.", log_file)

    # 4. 读取生成的报告状态并发送 t2-notify
    report_json_path = out_dir / "SIXHOUR-REPORT-V31D.json"
    verdict = "UNKNOWN"
    pop_count = 0
    if report_json_path.exists():
        try:
            with open(report_json_path, "r", encoding="utf-8") as f:
                rep_data = json.load(f)
            verdict = rep_data.get("fable_b_gate_evaluation", {}).get("verdict_summary", "UNKNOWN")
            pop_count = rep_data.get("population_and_financial_recount", {}).get("population_unique_count", 0)
        except Exception as e:
            log(f"Error parsing report json: {e}", log_file)

    notify_msg = f"[DONE] T498 6h首报及人口到点已生成: verdict={verdict}, population={pop_count}, 原件={out_dir}/SIXHOUR-REPORT-V31D.md"
    log(f"Sending notification: {notify_msg}", log_file)

    if Path(T2_NOTIFY).exists():
        try:
            subprocess.run([T2_NOTIFY, notify_msg], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            log("t2-notify dispatched successfully.", log_file)
        except Exception as e:
            log(f"Failed to dispatch t2-notify: {e}", log_file)
    else:
        log(f"t2-notify executable not found at {T2_NOTIFY}", log_file)

    with open(exit_file, "w", encoding="utf-8") as f:
        f.write(f"{proc.returncode}\n")

    log("Timer process finished cleanly. Exiting.", log_file)
    sys.exit(proc.returncode)


if __name__ == "__main__":
    main()
