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
        'if is_censored:',
        'if False and is_censored:',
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

    # M08: p50 偶数取下中位
    (
        "M08",
        "tools/persistence_table.py",
        'return (v1 + v2) / 2.0',
        'return float(v1)',
        "M08: p50 uses lower median instead of average of two middle values",
    ),

    # M09: le1 比例分母错
    (
        "M09",
        "tools/persistence_table.py",
        'close_le1_frac = round(le1_count / stats.uncensored_n, 6)',
        'close_le1_frac = round(le1_count / stats.n, 6)',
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

    # M11 (P08): p50 阈值边界 < 变 <=
    (
        "M11",
        "tools/shadow/pipeline.py",
        'if p50 is not None and p50 < self.config.min_pair_persist_p50_blocks:',
        'if p50 is not None and p50 <= self.config.min_pair_persist_p50_blocks:',
        "M11 (P08): min_p50 threshold strictly less mutated to less-or-equal (< -> <=)",
    ),

    # M12 (P09): le1 阈值边界 > 变 >=
    (
        "M12",
        "tools/shadow/pipeline.py",
        'if le1_frac is not None and le1_frac > self.config.max_pair_close_le1_frac:',
        'if le1_frac is not None and le1_frac >= self.config.max_pair_close_le1_frac:',
        "M12 (P09): max_le1 threshold strictly greater mutated to greater-or-equal (> -> >=)",
    ),

    # M13 (P11): 仅 unknown=drop 时不启用
    (
        "M13",
        "tools/shadow/pipeline.py",
        '            or self.config.pair_persist_unknown == "drop"\n',
        '',
        "M13 (P11): pair_persistence_enabled ignores pair_persist_unknown == drop",
    ),

    # M14 (P13): by_reason 未自增
    (
        "M14",
        "tools/shadow/pipeline.py",
        "        self.stats.signals_dropped_pair_persistence_by_reason[reason] = (\n            self.stats.signals_dropped_pair_persistence_by_reason.get(reason, 0) + 1\n        )\n",
        "",
        "M14 (P13): signals_dropped_pair_persistence_by_reason counter not incremented",
    ),

    # M15 (P15): sha256 截断末尾字节
    (
        "M15",
        "tools/persistence_table.py",
        'sha256_hex = hashlib.sha256(raw_bytes).hexdigest()',
        'sha256_hex = hashlib.sha256(raw_bytes[:-1]).hexdigest()',
        "M15 (P15): sha256 computed over truncated raw bytes",
    ),

    # M16 (P16): 关闭时也写 pair_persistence
    (
        "M16",
        "tools/shadow/runner.py",
        'if getattr(pipeline, "pair_persistence_enabled", False):',
        'if True:',
        "M16 (P16): run_summary pair_persistence block written even when filter is disabled",
    ),

    # M17 (P22): arbitrage_close_frac 分母错
    (
        "M17",
        "tools/persistence_table.py",
        'arb_close_frac = round(stats.arb_close_count / stats.uncensored_n, 6)',
        'arb_close_frac = round(stats.arb_close_count / stats.n, 6)',
        "M17 (P22): arbitrage_close_frac denominator uncensored_n -> n",
    ),

    # M18 (N08): unknown_dropped 计数未自增
    (
        "M18",
        "tools/shadow/pipeline.py",
        "self.stats.pair_persistence_unknown_dropped += 1\n",
        "pass\n",
        "M18 (N08): unknown_dropped counter not incremented",
    ),

    # M19 (N16): 周期 RSS 守卫失效
    (
        "M19",
        "tools/persistence_table.py",
        "if rss_mb > max_rss_mb:",
        "if False:",
        "M19 (N16): periodic RSS guard disabled",
    ),

    # M20 (N18): run_summary lookups 字段错
    (
        "M20",
        "tools/shadow/runner.py",
        '"lookups": pipeline.stats.pair_persistence_lookups,',
        '"lookups": 0,',
        "M20 (N18): run_summary lookups field wrong",
    ),

    # M21 (N19): run_summary hits 字段错
    (
        "M21",
        "tools/shadow/runner.py",
        '"hits": pipeline.stats.pair_persistence_hits,',
        '"hits": 0,',
        "M21 (N19): run_summary hits field wrong",
    ),

    # M22 (N20): run_summary key_mismatch flag 丢失
    (
        "M22",
        "tools/shadow/runner.py",
        '"persistence_key_mismatch_suspected": pipeline.stats.persistence_key_mismatch_suspected,',
        '"persistence_key_mismatch_suspected": False,',
        "M22 (N20): run_summary key_mismatch flag dropped",
    ),

    # M23 (N21): stats pop of lookups 键丢失
    (
        "M23",
        "tools/shadow/pipeline.py",
        '            stats_dict.pop("pair_persistence_lookups", None)\n',
        "            pass\n",
        "M23 (N21): stats pop of pair_persistence_lookups removed (off-shape leak)",
    ),

    # M24 (N22): censored_long > 变 >=
    (
        "M24",
        "tools/persistence_table.py",
        "dur >= censored_long_threshold",
        "dur > censored_long_threshold",
        "M24 (N22): censored_long uses > instead of >=",
    ),

    # M25 (N23): censored_long 忽略 alive flag
    (
        "M25",
        "tools/persistence_table.py",
        'censored_long_threshold <= 3 and bool(ep.get("alive_end_of_plus3"))',
        "False",
        "M25 (N23): censored_long ignores alive flag",
    ),

    # M26 (N25): engine.main 去掉 validate_persistence_args
    (
        "M26",
        "tools/live/engine.py",
        "    validate_persistence_args(p, args)\n",
        "    pass\n",
        "M26 (N25): engine main skips validate_persistence_args",
    ),

    # M27 (N30): loader 对非 dict 顶层静默接受
    (
        "M27",
        "tools/persistence_table.py",
        '    if not isinstance(data, dict):\n        raise ValueError(f"Invalid persistence table format in {path}: expected dict")',
        "    if not isinstance(data, dict):\n        data = {}",
        "M27 (N30): loader accepts non-dict root silently",
    ),

    # M28 (MINOR-B): 有文件无阈值守卫失效
    (
        "M28",
        "tools/shadow/runner.py",
        "    if f is not None and not is_non_default:",
        "    if False:",
        "M28 (MINOR-B): CLI guard (file w/o active threshold) disabled",
    ),

    # M29 (MINOR-D entry dict): loader entry 非 dict 校验失效
    (
        "M29",
        "tools/persistence_table.py",
        "    if not isinstance(entry, dict):",
        "    if False:",
        "M29 (MINOR-D): loader accepts non-dict entry silently",
    ),

    # M30 (MINOR-D non-finite): loader 数值非有限校验失效
    (
        "M30",
        "tools/persistence_table.py",
        "            if not math.isfinite(v):",
        "            if False:",
        "M30 (MINOR-D): loader accepts non-finite values silently",
    ),

    # M31 (MINOR-D type check): loader 数值类型校验失效
    (
        "M31",
        "tools/persistence_table.py",
        "            if type(v) is bool or not isinstance(v, (int, float)):",
        "            if False:",
        "M31 (MINOR-D): loader accepts non-numeric types silently",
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
