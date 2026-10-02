#!/usr/bin/env python3
"""Mutation testing for Engine v0 (tools/live/engine.py).

Verifies the 12 core safety invariants:
  M01: Nonce reconciliation check on receipt
  M02: Halt check blocking execution
  M03: Balance cache staleness check
  M04: Kill file presence check in hot path
  M05: In-flight single-order concurrency guard
  M06: Max order age stale discard
  M07: Conditional options attached to live submit
  M08: Governor evaluate rejection gate
  M09: Final gate eth_call simulation check
  M10: Refuse mode blocks submitter.submit
  M11: 1-slot mailbox overwrites old order (superseded)
  M12: Non-blocking callback on asyncio event loop thread

Runs unmutated control (must pass), applies each mutant to an isolated copy,
runs test suite (must FAIL / KILL), and reports summary.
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
TARGET_FILE = "tools/live/engine.py"
TEST_FILES = ["tools/live/test_engine.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    (
        "M01",
        TARGET_FILE,
        "if chain_latest != self._nonce:",
        "if False:",
        "delete nonce check on receipt",
    ),
    (
        "M02",
        TARGET_FILE,
        "            if self.halted:\n                raise SubmitterHalted",
        "            if False:\n                raise SubmitterHalted",
        "delete halt check before order processing",
    ),
    (
        "M03",
        TARGET_FILE,
        "if self.balance_cache.is_stale():",
        "if False:",
        "delete balance cache staleness check",
    ),
    (
        "M04",
        TARGET_FILE,
        "        if kill_file_present(self.kill_file):\n            self.skipped_kill_file += 1",
        "        if False:\n            self.skipped_kill_file += 1",
        "delete kill file check in hot-path order processing",
    ),
    (
        "M05",
        TARGET_FILE,
        "if self.in_flight_active.is_set() or (self.submitter is not None and self.submitter.in_flight is not None):",
        "if False:",
        "delete in_flight check allowing parallel orders",
    ),
    (
        "M06",
        TARGET_FILE,
        "if age_ms > self.max_order_age_ms:",
        "if False:",
        "delete stale order age drop",
    ),
    (
        "M07",
        TARGET_FILE,
        'options = {"timestampMax": int(self.clock.utc_epoch()) + int(self.conditional_ttl_s)}',
        "options = None",
        "send transaction without conditional options",
    ),
    (
        "M08",
        TARGET_FILE,
        'gov_ok = decision.allowed if self.mode == "live" else decision.would_allow_if_live\n        if not gov_ok:',
        'gov_ok = decision.allowed if self.mode == "live" else decision.would_allow_if_live\n        if False:',
        "delete Governor evaluate rejection",
    ),
    (
        "M09",
        TARGET_FILE,
        "if sim_res.cls != OK_PROFIT:",
        "if False:",
        "delete final gate eth_call check",
    ),
    (
        "M10",
        TARGET_FILE,
        'if self.mode == "refuse":\n            self.would_send += 1',
        'if False:\n            self.would_send += 1',
        "refuse mode falls through to submit",
    ),
    (
        "M11",
        TARGET_FILE,
        "        with self._lock:\n            if self._slot is not None:\n                self.superseded_count += 1\n            self._slot = (order, timing)",
        "        with self._lock:\n            if self._slot is None:\n                self._slot = (order, timing)",
        "mailbox drops new order instead of superseding old order",
    ),
    (
        "M12",
        TARGET_FILE,
        "self.orders_seen += 1\n        self.mailbox.put(order, timing)",
        "self.orders_seen += 1\n        time.sleep(0.01)\n        self.mailbox.put(order, timing)",
        "blocking sleep inside event loop on_order callback",
    ),
]


def _copy_tree(dst: Path) -> None:
    for sub in ("tools", "config", "contracts"):
        src = ROOT / sub
        if src.exists():
            shutil.copytree(src, dst / sub, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"))


def _run_tests(work_dir: Path) -> int:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(work_dir)
    cmd = [sys.executable, "-m", "pytest", "-q"] + TEST_FILES
    res = subprocess.run(cmd, cwd=str(work_dir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    return res.returncode


def _test_one_mutant(m: Tuple[str, str, str, str, str]) -> Tuple[str, bool, str]:
    mid, rel_file, old_text, new_text, desc = m
    with tempfile.TemporaryDirectory(prefix=f"mut_{mid}_") as tmp:
        w = Path(tmp)
        _copy_tree(w)
        target = w / rel_file
        content = target.read_text(encoding="utf-8")
        if content.count(old_text) != 1:
            return mid, False, f"pattern count {content.count(old_text)} != 1 (INVALID)"
        mutated = content.replace(old_text, new_text, 1)
        target.write_text(mutated, encoding="utf-8")

        code = _run_tests(w)
        if code != 0:
            return mid, True, f"KILLED (code {code}): {desc}"
        else:
            return mid, False, f"SURVIVED: {desc}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Mutation test runner for Engine v0")
    parser.add_argument("--only", help="Comma-separated mutant IDs to test")
    parser.add_argument("--jobs", type=int, default=4, help="Parallel jobs")
    args = parser.parse_args()

    mutants = MUTANTS
    if args.only:
        targets = set(args.only.split(","))
        mutants = [m for m in mutants if m[0] in targets]

    print(f"=== Engine v0 Mutation Check: {len(mutants)} mutants ===")

    # 1. Control run
    print("Running unmutated control...")
    with tempfile.TemporaryDirectory(prefix="mut_ctrl_") as tmp:
        w = Path(tmp)
        _copy_tree(w)
        ctrl_code = _run_tests(w)
        if ctrl_code != 0:
            print(f"CONTROL FAILED (code {ctrl_code})! Aborting mutation checks.")
            return 1
    print("Control PASSED. Starting mutant tests...")

    # 2. Parallel mutant evaluation
    killed = 0
    with ThreadPoolExecutor(max_workers=args.jobs) as ex:
        for mid, ok, msg in ex.map(_test_one_mutant, mutants):
            if ok:
                killed += 1
                print(f"  [{mid}] PASS: {msg}")
            else:
                print(f"  [{mid}] FAIL: {msg}")

    print(f"\nResult: {killed}/{len(mutants)} mutants killed.")
    if killed == len(mutants):
        print("ALL MUTANTS KILLED.")
        return 0
    else:
        print("SOME MUTANTS SURVIVED OR INVALID.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
