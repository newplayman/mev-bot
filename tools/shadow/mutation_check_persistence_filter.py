#!/usr/bin/env python3
"""
Mutation testing for Pair Persistence Filter (R20-PERSIST).
Mutants M01..M10 tested against:
  - tools/test_persistence_table.py
  - tools/shadow/test_persistence_filter.py

All mutants must be KILLED.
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
TESTS = [
    "tools/test_persistence_table.py",
    "tools/shadow/test_persistence_filter.py",
]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # M01: 键有序导致查不到
    (
        "M01",
        "tools/shadow/pipeline.py",
        'pair_key = make_pair_key(c_p, e_p)',
        'pair_key = f"{c_p}:{e_p}"',
        "M01: Pair key lookup not unordered/sorted -> lookup fails on inverted order",
    ),

    # M02: 截尾计入
    (
        "M02",
        "tools/persistence_table.py",
        'uncensored_durs: List[float] = [float(e["duration_blocks"]) for e in uncensored_eps if "duration_blocks" in e]',
        'uncensored_durs: List[float] = [float(e["duration_blocks"]) for e in eps if "duration_blocks" in e]',
        "M02: Censored episodes included in duration calculation",
    ),

    # M03: 阈值方向反 (min_p50)
    (
        "M03",
        "tools/shadow/pipeline.py",
        'if p50 is not None and p50 < self.config.min_pair_persist_p50_blocks:',
        'if p50 is not None and p50 > self.config.min_pair_persist_p50_blocks:',
        "M03: min_p50 threshold direction inverted",
    ),

    # M04: 阈值方向反 (max_le1)
    (
        "M04",
        "tools/shadow/pipeline.py",
        'if le1_frac is not None and le1_frac > self.config.max_pair_close_le1_frac:',
        'if le1_frac is not None and le1_frac < self.config.max_pair_close_le1_frac:',
        "M04: max_pair_close_le1_frac threshold direction inverted",
    ),

    # M05: unknown 策略反
    (
        "M05",
        "tools/shadow/pipeline.py",
        'if self.config.pair_persist_unknown == "drop":',
        'if self.config.pair_persist_unknown == "allow":',
        "M05: pair_persist_unknown strategy inverted",
    ),

    # M06: off 也过滤
    (
        "M06",
        "tools/shadow/pipeline.py",
        'if self.pair_persistence_enabled:',
        'if True:',
        "M06: Pair persistence filter active even when off/disabled",
    ),

    # M07: 计数不记
    (
        "M07",
        "tools/shadow/pipeline.py",
        'self.stats.signals_dropped_pair_persistence += 1',
        'pass',
        "M07: Dropped signal not incremented in counters",
    ),

    # M08: p50 用均值
    (
        "M08",
        "tools/persistence_table.py",
        'dur_p50 = float(statistics.median(sorted_durs))',
        'dur_p50 = float(statistics.mean(sorted_durs))',
        "M08: p50 calculated using mean instead of median",
    ),

    # M09: le1 比例分母错
    (
        "M09",
        "tools/persistence_table.py",
        'close_le1_frac = round(le1_count / uncensored_n, 6)',
        'close_le1_frac = round(le1_count / n, 6)',
        "M09: close_le1_frac denominator wrong (uses total n instead of uncensored_n)",
    ),

    # M10: 左截尾未排除
    (
        "M10",
        "tools/persistence_table.py",
        'if bool(ep.get("left_censored")):',
        'if False and bool(ep.get("left_censored")):',
        "M10: Left-censored episodes not excluded",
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
        timeout=300,
    )


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    work = Path(tempfile.mkdtemp(prefix="mutpersist_"))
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


def verify_mutant_importability(m: Tuple[str, str, str, str, str]) -> None:
    """Pre-flight check: mutant must parse as valid AST."""
    import ast
    mid, rel, old, new, desc = m
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert src.count(old) == 1, f"Mutant {mid}: pattern occurs {src.count(old)}x, expected 1"
    mutated_src = src.replace(old, new)
    try:
        ast.parse(mutated_src)
    except SyntaxError as e:
        raise AssertionError(f"Mutant {mid} produces invalid Python syntax: {e}") from e


def main() -> int:
    parser = argparse.ArgumentParser(description="Mutation test runner for pair persistence filter")
    parser.add_argument("--jobs", "-j", type=int, default=3, help="Parallel worker threads (default 3)")
    args = parser.parse_args()

    print(f"=== Running mutation testing for Pair Persistence Filter ({len(MUTANTS)} mutants, jobs={args.jobs}) ===")
    for m in MUTANTS:
        verify_mutant_importability(m)

    killed = 0
    survived = 0
    invalid = 0

    with ThreadPoolExecutor(max_workers=args.jobs) as ex:
        for mid, status, desc in ex.map(run_one, MUTANTS):
            if status == "KILLED":
                killed += 1
                tag = "\033[32m[KILLED]\033[0m" if sys.stdout.isatty() else "[KILLED]"
            elif status == "SURVIVED":
                survived += 1
                tag = "\033[31m[SURVIVED]\033[0m" if sys.stdout.isatty() else "[SURVIVED]"
            else:
                invalid += 1
                tag = "\033[33m[INVALID]\033[0m" if sys.stdout.isatty() else "[INVALID]"
            print(f"  {tag} {mid}: {desc}")

    print("\n=======================================================")
    print(f"Total mutants: {len(MUTANTS)}")
    print(f"  Killed:   {killed}")
    print(f"  Survived: {survived}")
    print(f"  Invalid:  {invalid}")

    if killed == len(MUTANTS):
        print("ALL MUTANTS KILLED -- 100% mutation coverage verified.")
        return 0
    else:
        print("SOME MUTANTS SURVIVED OR INVALID -- FAILURE.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
