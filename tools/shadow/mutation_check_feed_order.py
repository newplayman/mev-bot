#!/usr/bin/env python3
"""
tools/shadow/mutation_check_feed_order.py -- Mutation testing for R20-FEEDORDER:
Eliminating ghost arbitrage caused by cross-subscription log reordering (V2/V3 vs V4).

Mutants:
1. F01: unified still builds sharded v4 filters
2. F02: unified drops PoolManager address
3. F03: comparison uses > instead of <
4. F04: only compares block without logIndex
5. F05: no check before signing
6. F06: no check before send_raw
7. F07: invalidation active when off
8. F08: invalidated order still counted as sent
9. F09: logIndex boundary <= mutated to strict <

Usage:
    python3 -m tools.shadow.mutation_check_feed_order [--jobs 4] [--only F01,F05]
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
RUNNER = "tools/shadow/runner.py"
LATE_LOG = "tools/shadow/late_log.py"
LIVE_RUN = "tools/live/live_runner.py"
TESTS = ["tools/shadow/test_feed_order.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # F01: unified still builds sharded v4 filters
    (
        "F01",
        RUNNER,
        "    if ws_v4_subscription == \"unified\":\n        topics_unified = list(dict.fromkeys(list(topics_v2v3) + list(topics_v4)))\n        return V4_POOL_MANAGER_ADDRESS, topics_unified, [], 0",
        "    if ws_v4_subscription == \"unified\":\n        topics_unified = list(dict.fromkeys(list(topics_v2v3) + list(topics_v4)))\n        return V4_POOL_MANAGER_ADDRESS, topics_unified, build_v4_poolid_filters(v4_pool_ids, V4_POOL_MANAGER_ADDRESS, topics_v4, max_topics_per_filter=max_topics_per_filter), 0",
        "unified still builds sharded v4 filters",
    ),
    # F02: unified drops PoolManager address
    (
        "F02",
        RUNNER,
        "    if ws_v4_subscription == \"unified\":\n        topics_unified = list(dict.fromkeys(list(topics_v2v3) + list(topics_v4)))\n        return V4_POOL_MANAGER_ADDRESS, topics_unified, [], 0",
        "    if ws_v4_subscription == \"unified\":\n        topics_unified = list(dict.fromkeys(list(topics_v2v3) + list(topics_v4)))\n        return None, topics_unified, [], 0",
        "unified drops PoolManager address",
    ),
    # F03: comparison uses > instead of <
    (
        "F03",
        LATE_LOG,
        "is_earlier_or_equal = (block < entry[\"quote_block\"]) or (block == entry[\"quote_block\"] and log_index <= trig_idx)",
        "is_earlier_or_equal = (block > entry[\"quote_block\"]) or (block == entry[\"quote_block\"] and log_index <= trig_idx)",
        "comparison uses > instead of <",
    ),
    # F04: only compares block without logIndex
    (
        "F04",
        LATE_LOG,
        "is_earlier_or_equal = (block < entry[\"quote_block\"]) or (block == entry[\"quote_block\"] and log_index <= trig_idx)",
        "is_earlier_or_equal = (block < entry[\"quote_block\"]) or (block == entry[\"quote_block\"])",
        "only compares block without logIndex",
    ),
    # F05: no check before signing
    (
        "F05",
        LIVE_RUN,
        "        live = cfg.mode == \"live\"\n        if self.late_log_tracker and self.late_log_tracker.enabled:\n            inval = self.late_log_tracker.check_invalidation(oid)",
        "        live = cfg.mode == \"live\"\n        if False and self.late_log_tracker and self.late_log_tracker.enabled:\n            inval = self.late_log_tracker.check_invalidation(oid)",
        "no check before signing",
    ),
    # F06: no check before send_raw
    (
        "F06",
        LIVE_RUN,
        "            def wrapped_send(signed: Any, options: Optional[Dict[str, Any]] = None) -> Any:\n                if self.late_log_tracker and self.late_log_tracker.enabled:\n                    cur_oid = self._cur_submitting_oid",
        "            def wrapped_send(signed: Any, options: Optional[Dict[str, Any]] = None) -> Any:\n                if False and self.late_log_tracker and self.late_log_tracker.enabled:\n                    cur_oid = self._cur_submitting_oid",
        "no check before send_raw",
    ),
    # F07: invalidation active when off
    (
        "F07",
        LATE_LOG,
        "    def __init__(self, enabled: bool = False) -> None:\n        self.enabled = enabled",
        "    def __init__(self, enabled: bool = False) -> None:\n        self.enabled = True",
        "invalidation active when off",
    ),
    # F08: invalidated order still counted as sent
    (
        "F08",
        LIVE_RUN,
        "        except LateLogInvalidation as exc:\n            m.dropped_late_log += 1\n            kw = {k: v for k, v in exc.info.items() if k != \"order_id\"}\n            self._journal(oid, \"dropped_late_log\", **kw)\n            self._release_pre(oid)\n            self.late_log_tracker.mark_completed(oid, invalidated=True)\n            return",
        "        except LateLogInvalidation as exc:\n            m.dropped_late_log += 1\n            kw = {k: v for k, v in exc.info.items() if k != \"order_id\"}\n            self._journal(oid, \"dropped_late_log\", **kw)\n            self._release_pre(oid)\n            self.late_log_tracker.mark_completed(oid, invalidated=True)\n            m.sent += 1\n            return",
        "invalidated order still counted as sent",
    ),
    # F09: logIndex boundary <= mutated to strict <
    (
        "F09",
        LATE_LOG,
        "is_earlier_or_equal = (block < entry[\"quote_block\"]) or (block == entry[\"quote_block\"] and log_index <= trig_idx)",
        "is_earlier_or_equal = (block < entry[\"quote_block\"]) or (block == entry[\"quote_block\"] and log_index < trig_idx)",
        "logIndex boundary <= mutated to strict <",
    ),
]


def copy_tree(dst: Path) -> None:
    for sub in ("tools", "contracts", "config"):
        src = ROOT / sub
        if src.exists():
            shutil.copytree(src, dst / sub, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def run_tests(cwd: Path) -> Tuple[int, str]:
    env = dict(os.environ, PYTHONPATH=str(cwd))
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"] + TESTS
    proc = subprocess.run(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return proc.returncode, proc.stdout


def run_one_mutant(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel_file, old, new, desc = m
    with tempfile.TemporaryDirectory(prefix=f"mut_{mid}_") as tmp:
        p = Path(tmp)
        copy_tree(p)
        target = p / rel_file
        text = target.read_text()
        count = text.count(old)
        if count != 1:
            return mid, "INVALID", f"pattern count {count} != 1 for {rel_file}"
        target.write_text(text.replace(old, new, 1))
        code, out = run_tests(p)
        if code != 0:
            first_fail = next((line for line in out.splitlines() if "FAILED" in line), out.splitlines()[0] if out else "")
            return mid, "KILLED", f"{desc} [{first_fail[:100]}]"
        return mid, "SURVIVED", f"{desc} (test suite still passed)"


def main() -> int:
    parser = argparse.ArgumentParser(description="Feed order mutation check")
    parser.add_argument("--jobs", type=int, default=4, help="concurrency")
    parser.add_argument("--only", type=str, default=None, help="comma-separated list of mutant ids")
    args = parser.parse_args()

    # Import precheck
    proc = subprocess.run([sys.executable, "-c", "import tools.shadow.test_feed_order"], capture_output=True, text=True)
    if proc.returncode != 0:
        print(f"import precheck failed:\n{proc.stderr}")
        return 2

    # Unmutated control
    code, out = run_tests(ROOT)
    if code != 0:
        print("control (unmutated): FAIL")
        print(out)
        return 2
    print("control (unmutated): PASS")

    pool = MUTANTS
    if args.only:
        wanted = set(args.only.split(","))
        pool = [m for m in pool if m[0] in wanted]

    killed = 0
    survived: List[str] = []
    invalid: List[str] = []

    with ThreadPoolExecutor(max_workers=args.jobs) as executor:
        for mid, status, msg in executor.map(run_one_mutant, pool):
            if status == "KILLED":
                killed += 1
                print(f"{mid} KILLED: {msg}")
            elif status == "SURVIVED":
                survived.append(mid)
                print(f"{mid} SURVIVED: {msg}")
            else:
                invalid.append(mid)
                print(f"{mid} INVALID: {msg}")

    total = len(pool)
    print(f"\n{total} mutants, {killed} killed; survivors/invalid: {len(survived) + len(invalid)}")
    if killed == total and total >= 8:
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
