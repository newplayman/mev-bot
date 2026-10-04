#!/usr/bin/env python3
"""
tools/live/mutation_check_v2_skips.py -- Mutation testing for analyze_v2_skips.py calibrations.

Validates that tests kill regressions for:
- Defect 1: Baseline against s0 rather than guard.lo, and summary percentiles on rel_diff_vs_s0.
- Defect 2: guard_matches_quote_state comparison against s0 (1e-9 relative tolerance).
- Defect 3: Intermediate events range starting at quote_block, filtered by trigger_log_index,
            and attribution based on touching any plan pool.

Usage:
    python3 -m tools.live.mutation_check_v2_skips [--only V01,V02] [--jobs 4]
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
ANALYZER = "tools/live/analyze_v2_skips.py"
TESTS = ["tools/live/test_analyze_v2_skips.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    (
        "V01",
        ANALYZER,
        '        s0_lo = math.isqrt((lo * lo * 10000) // 9500)',
        '        s0_lo = lo  # V01: revert to guard.lo baseline',
        "Defect 1: s0 inference falls back to raw guard.lo instead of favorable edge reverse-calculation",
    ),
    (
        "V02",
        ANALYZER,
        '    # Deviation percentile statistics (using new s0 baseline rel_diff_vs_s0, falling back to abs_rel_diff)\n    valid_diffs = [\n        abs(r["rel_diff_vs_s0"])\n        for r in records\n        if r.get("rel_diff_vs_s0") is not None and r.get("s0_source") != "ambiguous"\n    ]',
        '    # V02: legacy gauge in summary percentiles\n    valid_diffs = [r["abs_rel_diff"] for r in records if r.get("abs_rel_diff") is not None]',
        "Defect 1: summary.md percentiles use legacy abs_rel_diff instead of rel_diff_vs_s0",
    ),
    (
        "V03",
        ANALYZER,
        '                        res["guard_matches_quote_state"] = "true" if rel_err <= 1e-9 else "false"',
        '                        res["guard_matches_quote_state"] = "true" if q_post_state == failed_guard.get("lo") else "false"  # V03: compares with guard_lo',
        "Defect 2: guard_matches_quote_state compares with guard_lo instead of s0",
    ),
    (
        "V04",
        ANALYZER,
        '                        res["guard_matches_quote_state"] = "true" if rel_err <= 1e-9 else "false"',
        '                        res["guard_matches_quote_state"] = "true" if rel_err <= 0.0 else "false"  # V04: zero tolerance',
        "Defect 2: guard_matches_quote_state has zero tolerance (drops 1e-9 tolerance)",
    ),
    (
        "V05",
        ANALYZER,
        '        from_block = quote_block',
        '        from_block = quote_block + 1  # V05: skips quote_block',
        "Defect 3: intervening events query range skips quote_block (from_block = quote_block + 1)",
    ),
    (
        "V06",
        ANALYZER,
        '        if blk == quote_block and trigger_log_index is not None and l_idx <= trigger_log_index:\n            continue',
        '        if False:  # V06: does not filter quote_block logs <= trigger_log_index\n            continue',
        "Defect 3: does not filter out quote_block logs prior to or at trigger_log_index",
    ),
    (
        "V07",
        ANALYZER,
        '    plan_touched_tx_hashes = {\n        tx_h for tx_h, pools in tx_touched_pools.items() if pools & plan_pools\n    }',
        '    # V07: only checks failed_guard_pool\n    plan_touched_tx_hashes = {tx_h for tx_h, pools in tx_touched_pools.items() if failed_guard_pool in pools}',
        "Defect 3: attribution ignores transactions touching non-failed plan legs",
    ),
    (
        "V08",
        ANALYZER,
        '    if kind in (2, 3):\n        return "hi" if zero_for_one else "lo"',
        '    if kind in (2, 3):\n        return "lo" if zero_for_one else "hi"  # V08: swapped favorable side determination',
        "Defect 4: swapped favorable side determination for V3/V4 pool guards",
    ),
    (
        "V09",
        ANALYZER,
        '    if fav_side not in ("lo", "hi"):\n        return 0, "ambiguous"',
        '    if fav_side not in ("lo", "hi"):\n        return math.isqrt((lo * lo * 10000) // 9500), "inferred_center"  # V09: still guess when direction unknown',
        "Defect 4: still guesses favorable side when direction is unknown instead of marking ambiguous",
    ),
    (
        "V10",
        ANALYZER,
        '    if guard_index < len(guard_leg_specs):\n        leg_idx, v_kind, zfo, leg_which = guard_leg_specs[guard_index]',
        '    if guard_index < len(guard_leg_specs):\n        leg_idx, v_kind, zfo, leg_which = guard_leg_specs[0]  # V10: ignore guard_index and always use leg 0',
        "Defect 4: ignores guard_index mapping and always uses leg 0",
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
        timeout=180,
    )


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="mutv2skips_"))
    try:
        _copy_tree(work)
        src = (ROOT / rel).read_text(encoding="utf-8")
        if src.count(old) != 1:
            return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
        (work / rel).write_text(src.replace(old, new), encoding="utf-8")
        p = _pytest(work)
        fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED") or ln.startswith("ERROR")][:1]
        status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
        return mid, status, desc + (" [" + fails[0][:110] + "]" if fails else (f" [rc={p.returncode}]" if status == "INVALID" else ""))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="mutv2skips_ctl_"))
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
    ap.add_argument("--jobs", type=int, default=4)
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
