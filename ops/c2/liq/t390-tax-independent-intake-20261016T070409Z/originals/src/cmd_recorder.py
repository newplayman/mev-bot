#!/usr/bin/env python3
"""Execute a command, record start/completion with stdout/stderr b64 into commands/."""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import subprocess
import sys
import time

COMMANDS_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t384-tax-independent-20261016T064206Z/evidence-20261016T064206Z/commands"


def run_and_record(argv: list[str], log_name: str, cwd: str | None = None) -> int:
    os.makedirs(COMMANDS_DIR, exist_ok=True)
    out_file = os.path.join(COMMANDS_DIR, log_name)
    start_utc = dt.datetime.now(dt.timezone.utc).isoformat()
    start_mono = time.monotonic_ns()

    start_entry = {
        "argv": argv,
        "start_mono_ns": start_mono,
        "start_utc": start_utc,
        "state": "started",
    }
    with open(out_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(start_entry, ensure_ascii=False) + "\n")

    proc = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    end_utc = dt.datetime.now(dt.timezone.utc).isoformat()
    end_mono = time.monotonic_ns()

    completed_entry = {
        "argv": argv,
        "start_mono_ns": start_mono,
        "start_utc": start_utc,
        "end_mono_ns": end_mono,
        "end_utc": end_utc,
        "returncode": proc.returncode,
        "state": "completed",
        "stdout_b64": base64.b64encode(proc.stdout).decode("ascii"),
        "stderr_b64": base64.b64encode(proc.stderr).decode("ascii"),
    }
    with open(out_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(completed_entry, ensure_ascii=False) + "\n")

    sys.stdout.buffer.write(proc.stdout)
    sys.stderr.buffer.write(proc.stderr)
    return proc.returncode


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: cmd_recorder.py <log_name> <cmd...>")
        sys.exit(1)
    log_name = sys.argv[1]
    cmd = sys.argv[2:]
    sys.exit(run_and_record(cmd, log_name))
