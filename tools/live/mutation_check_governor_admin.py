#!/usr/bin/env python3
"""
tools/live/mutation_check_governor_admin.py -- Mutation experiments for governor_admin.py.

Verifies that the test suite kills mutations across critical security checks:
1. Lock check bypassed (fcntl.flock)
2. in_flight check bypassed
3. pending_orders check bypassed
4. Reset inadvertently clears daily loss
5. Audit log writing skipped
6. fsync skipped
7. Confirmation flag check bypassed
8. Reason check bypassed

All conclusion messages are generated dynamically from computed counters (adhering to anti-fabrication rules).
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
ADMIN = "tools/live/governor_admin.py"
TESTS = ["tools/live/test_governor_admin.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    (
        "MUT01",
        ADMIN,
        "fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)",
        "pass  # fcntl.flock bypassed",
        "lock check bypassed: flock is not acquired",
    ),
    (
        "MUT02",
        ADMIN,
        "if in_flight:",
        "if False:  # in_flight check bypassed",
        "in_flight check bypassed: active orders not checked",
    ),
    (
        "MUT03",
        ADMIN,
        "if gov_state.pending_orders:",
        "if False:  # pending_orders check bypassed",
        "pending_orders check bypassed: governor pending orders ignored",
    ),
    (
        "MUT04",
        ADMIN,
        "gov_state.consecutive_failures = 0",
        "gov_state.consecutive_failures = 0\n        gov_state.daily_loss_usd = 0.0",
        "daily loss cleared: breaker reset resets daily_loss_usd",
    ),
    (
        "MUT05",
        ADMIN,
        "_append_audit_record(gov_audit_file, audit_record)",
        "pass  # _append_audit_record skipped",
        "audit skipped: reset does not record audit log entry",
    ),
    (
        "MUT06",
        ADMIN,
        "os.fsync(f.fileno())",
        "pass  # os.fsync bypassed",
        "fsync skipped: audit append does not flush to disk",
    ),
    (
        "MUT07",
        ADMIN,
        "if not approved:",
        "if False:  # approved flag check bypassed",
        "flag check bypassed: missing confirmation flag ignored",
    ),
    (
        "MUT08",
        ADMIN,
        "if not reason or len(reason.strip()) < 8:",
        "if False:  # reason check bypassed",
        "reason check bypassed: empty or short reason accepted",
    ),
]


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="mutgov_"))
    try:
        shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for extra in ("config", "contracts"):
            if (ROOT / extra).exists():
                shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))
        src = (ROOT / rel).read_text(encoding="utf-8")
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x (expected 1x): {desc}"
        (work / rel).write_text(src.replace(old, new, 1), encoding="utf-8")
        p = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *TESTS],
            cwd=work,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=300,
        )
        fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED")][:1]
        status = "KILLED" if p.returncode != 0 else "SURVIVED"
        detail = desc + (" [" + fails[0][:120] + "]" if fails else "")
        return mid, status, detail
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="mutgov_ctl_"))
    try:
        shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for extra in ("config", "contracts"):
            if (ROOT / extra).exists():
                shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))
        return subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *TESTS],
            cwd=work,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        ).returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="Run mutation checks on governor_admin.")
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()

    only = {x.strip() for x in args.only.split(",") if x.strip()}
    ctl_rc = control()
    ctl_status = "PASS" if ctl_rc == 0 else f"FAIL (exit_code={ctl_rc})"
    print(f"control (unmutated): {ctl_status}", flush=True)
    if ctl_rc != 0:
        return 2

    ms = [m for m in MUTANTS if not only or m[0] in only]
    total_count = len(ms)
    if total_count == 0:
        print("verdict: DEGENERATE (no mutants selected)", flush=True)
        return 1

    killed_count = 0
    survived_count = 0
    invalid_count = 0
    survivors: List[str] = []

    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as ex:
        for mid, status, detail in ex.map(run_one, ms):
            print(f"{mid} {status}: {detail}", flush=True)
            if status == "KILLED":
                killed_count += 1
            elif status == "SURVIVED":
                survived_count += 1
                survivors.append(mid)
            else:
                invalid_count += 1

    print(
        f"Summary: total={total_count}, killed={killed_count}, survived={survived_count}, invalid={invalid_count}",
        flush=True,
    )
    if survivors:
        print(f"Survivors: {survivors}", flush=True)

    verdict_success = (killed_count == total_count and total_count >= 8 and invalid_count == 0)
    verdict = "ALL_MUTANTS_KILLED" if verdict_success else "MUTANTS_SURVIVED_OR_INVALID"
    print(f"Verdict: {verdict} (killed={killed_count}/{total_count})", flush=True)
    return 0 if verdict_success else 1


if __name__ == "__main__":
    sys.exit(main())
