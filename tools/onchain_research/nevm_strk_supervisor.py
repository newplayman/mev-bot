#!/usr/bin/env python3
"""
Starknet N-002 Collector Persistent Supervisor
Monitors collector process, enforces deadline, rate limits, and disk budget.
"""

import os
import sys
import time
import signal
import subprocess

DATA_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk"
RUN_SUBDIR = "run_20261009_corrected"
TARGET_DIR = os.path.join(DATA_DIR, RUN_SUBDIR)
MAX_DISK_MB = 1900
DEADLINE_TS = 1791579362.0  # 2026-10-09T20:56:02Z

def get_dir_size_mb(path):
    total = 0
    if not os.path.exists(path):
        return 0
    for root, _, files in os.walk(path):
        for f in files:
            fp = os.path.join(root, f)
            if not os.path.islink(fp):
                total += os.path.getsize(fp)
    return total / (1024 * 1024)

def run_supervisor():
    os.makedirs(TARGET_DIR, exist_ok=True)
    log_file = os.path.join(TARGET_DIR, "supervisor.log")
    collector_log = os.path.join(TARGET_DIR, "collector.log")

    cmd = [
        sys.executable,
        "tools/onchain_research/nevm_strk_collector.py",
        "--data-dir", DATA_DIR,
        "--run-subdir", RUN_SUBDIR,
        "--delay", "2.15",
        "--sample-blocks", "600",
        "--seed", "20261010",
        "--start-block", "16087071",
        "--end-block", "16134081",
        "--max-disk-mb", str(MAX_DISK_MB),
        "--deadline-ts", str(DEADLINE_TS)
    ]

    with open(collector_log, "a") as clf, open(log_file, "a") as slf:
        slf.write(f"[{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}] Supervisor launching collector: {' '.join(cmd)}\n")
        slf.flush()

        proc = subprocess.Popen(cmd, stdout=clf, stderr=subprocess.STDOUT)
        slf.write(f"[{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}] Collector started with PID {proc.pid}\n")
        slf.flush()

        # Write collector PID to run directory
        with open(os.path.join(TARGET_DIR, "collector.pid"), "w") as pf:
            pf.write(str(proc.pid))

        try:
            while proc.poll() is None:
                now = time.time()
                # Check deadline
                if now >= DEADLINE_TS:
                    slf.write(f"[{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}] Deadline {DEADLINE_TS} exceeded. Terminating collector...\n")
                    proc.terminate()
                    break

                # Check disk size
                mb = get_dir_size_mb(DATA_DIR)
                if mb >= MAX_DISK_MB:
                    slf.write(f"[{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}] Disk limit reached ({mb:.2f}MB >= {MAX_DISK_MB}MB). Terminating collector...\n")
                    proc.terminate()
                    break

                slf.write(f"[{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}] Heartbeat: collector PID {proc.pid} active. Disk: {mb:.2f}MB\n")
                slf.flush()
                time.sleep(15)

            proc.wait(timeout=10)
        except Exception as e:
            slf.write(f"Supervisor exception: {e}\n")
            if proc.poll() is None:
                proc.terminate()

        slf.write(f"[{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}] Supervisor finished. Exit code: {proc.returncode}\n")
        slf.flush()

if __name__ == "__main__":
    run_supervisor()
