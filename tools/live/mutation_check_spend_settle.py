#!/usr/bin/env python3
"""R20-SPEND-SETTLE: Mutation check for submitter session spend cap settlement.

Validates that each bug / regression (SS01~SS08) is detected and killed by tests in tools/live/test_spend_settle.py:
- SS01: 回调用 worst 而非 actual (settles using worst instead of actual)
- SS02: 回执未知也回调 (settles even when receipt is unknown / timed out)
- SS03: 回调两次 (settles twice / double discount)
- SS04: 回调未持久化 (settlement state is not persisted to disk)
- SS05: off 也回调 (settles even when spend_cap_settle_actual is off)
- SS06: actual 用 gasLimit 而非 gasUsed (actual cost uses gasLimit instead of gasUsed)
- SS07: spent_upper 可为负 (removes non-negative assertion on spent_upper)
- SS08: revert 不回调 (does not settle reverted transactions)

Usage:
    python3 -m tools.live.mutation_check_spend_settle [--only SS01,SS02] [--jobs 3]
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
SUB = "tools/live/live_submitter.py"
RUN = "tools/live/live_runner.py"
TESTS = ["tools/live/test_spend_settle.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    (
        "SS01",
        SUB,
        "                    diff = worst - actual_fee",
        "                    diff = worst - worst",
        "回调用 worst 而非 actual (settles using worst instead of actual)",
    ),
    (
        "SS02",
        SUB,
        "            if self.clock.monotonic() >= deadline:\n                return None",
        "            if self.clock.monotonic() >= deadline:\n                if self.cfg.spend_cap_settle_actual == \"on\" and self.in_flight is not None:\n                    self.spent_upper -= int(self.in_flight.get(\"worst_wei\", 0))\n                return None",
        "回执未知也回调 (settles even when receipt is unknown / timed out)",
    ),
    (
        "SS03",
        SUB,
        "                    self.spent_upper -= diff",
        "                    self.spent_upper -= diff * 2",
        "回调两次 (settles twice / double discount)",
    ),
    (
        "SS04",
        SUB,
        "                self.in_flight = None\n                self._write_state()\n                return parsed",
        "                self.in_flight = None\n                # self._write_state()\n                return parsed",
        "回调未持久化 (settlement state is not persisted to disk)",
    ),
    (
        "SS05",
        SUB,
        "                if self.cfg.spend_cap_settle_actual == \"on\":",
        "                if True:",
        "off 也回调 (settles even when spend_cap_settle_actual is off)",
    ),
    (
        "SS06",
        SUB,
        "                        \"gas_used\": _hex_int(rc.get(\"gasUsed\")),",
        "                        \"gas_used\": 700000,",
        "actual 用 gasLimit 而非 gasUsed (actual cost uses gasLimit instead of gasUsed)",
    ),
    (
        "SS07",
        SUB,
        "                    assert self.spent_upper >= 0, f\"spent_upper must not be negative: {self.spent_upper}\"",
        "                    pass  # assert self.spent_upper >= 0 removed",
        "spent_upper 可为负 (removes non-negative assertion on spent_upper)",
    ),
    (
        "SS08",
        SUB,
        "                if self.cfg.spend_cap_settle_actual == \"on\":",
        "                if self.cfg.spend_cap_settle_actual == \"on\" and parsed[\"status\"] == 1:",
        "revert 不回调 (does not settle reverted transactions)",
    ),
]


def _copy_tree(work: Path) -> None:
    shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for extra in ("config", "contracts"):
        if (ROOT / extra).exists():
            shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))


def _pytest(work: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *TESTS],
        cwd=work,
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=900,
    )


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="mutspendsettle_"))
    try:
        _copy_tree(work)
        src = (ROOT / rel).read_text(encoding="utf-8")
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
        (work / rel).write_text(src.replace(old, new), encoding="utf-8")
        p = _pytest(work)
        fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED") or ln.startswith("ERROR")][:1]
        status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
        return mid, status, desc + (" [" + fails[0][:110] + "]" if fails else (" [rc=%d]" % p.returncode if status == "INVALID" else ""))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="mutspendsettle_ctl_"))
    try:
        _copy_tree(work)
        p = _pytest(work)
        if p.returncode != 0:
            print(p.stdout[-3000:])
        return p.returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=3)
    args = ap.parse_args()
    only = {x for x in args.only.split(",") if x}
    c = control()
    print(f"control (unmutated): {'PASS' if c == 0 else 'FAIL'}", flush=True)
    if c != 0:
        return 2
    ms = [m for m in MUTANTS if not only or m[0] in only]
    bad = []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as ex:
        for mid, status, desc in ex.map(run_one, ms):
            print(f"{mid} {status}: {desc}", flush=True)
            if status != "KILLED":
                bad.append(mid)
    print(f"{len(ms)} mutants, {len(ms) - len(bad)} killed; survivors/invalid: {bad or 'none'}", flush=True)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
