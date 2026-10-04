#!/usr/bin/env python3
"""Mutation testing for local2 V3/V4 word-boundary swap step splitting (R20-TICKWORD).
Mutants M1..M7 against tools/shadow/test_tickword.py.
All mutants must be KILLED.
"""
from __future__ import annotations

import argparse
import ast
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
TESTS = ["tools/shadow/test_tickword.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # M1: 不拆步
    (
        "M1",
        "tools/shadow/local_quote.py",
        "        if word_boundary_steps:\n            if zero_for_one:",
        "        if False and word_boundary_steps:\n            if zero_for_one:",
        "M1: 不拆步 (word_boundary_steps disabled, falls back to legacy candidate)",
    ),
    # M2: 边界差一 (下边界 +1)
    (
        "M2",
        "tools/shadow/local_quote.py",
        "                word_boundary_tick = (word_pos * 256) * ts",
        "                word_boundary_tick = (word_pos * 256 + 1) * ts",
        "M2: 边界差一 (lower word boundary off by one tick)",
    ),
    # M3: 方向反 (zero_for_one 走向了上边界)
    (
        "M3",
        "tools/shadow/local_quote.py",
        "                word_boundary_tick = (word_pos * 256) * ts\n                cand = sorted_ticks[idx - 1] if idx > 0 else None",
        "                word_boundary_tick = (word_pos * 256 + 255) * ts\n                cand = sorted_ticks[idx - 1] if idx > 0 else None",
        "M3: 方向反 (zero_for_one takes upper boundary instead of lower)",
    ),
    # M4: 字大小错 (256 改为 128)
    (
        "M4",
        "tools/shadow/local_quote.py",
        "                word_pos = (curr_tick // ts) >> 8",
        "                word_pos = (curr_tick // ts) >> 7",
        "M4: 字大小错 (word shift 7 instead of 8, word size 128 instead of 256)",
    ),
    # M5: 拆步后不更新 liquidity
    (
        "M5",
        "tools/shadow/local_quote.py",
        "        if curr_price == next_price:\n            if ((zero_for_one and next_tick <= window.min_observed_tick)\n                    or (not zero_for_one and next_tick >= window.max_observed_tick)) and rem > 0:\n                return LocalLegResult(ok=False, reason=\"STATE_RANGE_INCOMPLETE\")\n            if step_initialized:\n                liq_net = window.ticks.get(next_tick, 0)\n                if zero_for_one:\n                    curr_liq -= liq_net",
        "        if curr_price == next_price:\n            if ((zero_for_one and next_tick <= window.min_observed_tick)\n                    or (not zero_for_one and next_tick >= window.max_observed_tick)) and rem > 0:\n                return LocalLegResult(ok=False, reason=\"STATE_RANGE_INCOMPLETE\")\n            if False and step_initialized:\n                liq_net = window.ticks.get(next_tick, 0)\n                if zero_for_one:\n                    curr_liq -= liq_net",
        "M5: 拆步后不更新 liquidity (skip liquidity update when crossing initialized tick)",
    ),
    # M6: off 也生效
    (
        "M6",
        "tools/shadow/local_quote.py",
        "        if word_boundary_steps:\n            if zero_for_one:",
        "        if True:\n            if zero_for_one:",
        "M6: off 也生效 (word boundary steps always active even when flag is off)",
    ),
    # M7: 上边界差一
    (
        "M7",
        "tools/shadow/local_quote.py",
        "                word_boundary_tick = (word_pos * 256 + 255) * ts",
        "                word_boundary_tick = (word_pos * 256 + 254) * ts",
        "M7: 上边界差一 (upper word boundary off by one tick)",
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
    work = Path(tempfile.mkdtemp(prefix=f"muttick_{mid}_"))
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
    """Pre-flight check: mutant must parse as valid AST and import cleanly."""
    mid, rel, old, new, desc = m
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert src.count(old) == 1, f"Mutant {mid}: pattern occurs {src.count(old)}x, expected 1"
    mutated_src = src.replace(old, new)
    try:
        ast.parse(mutated_src)
    except SyntaxError as e:
        raise AssertionError(f"Mutant {mid} produces SyntaxError: {e}") from e

    work = Path(tempfile.mkdtemp(prefix=f"chk_import_tick_{mid}_"))
    try:
        _copy_tree(work)
        (work / rel).write_text(mutated_src, encoding="utf-8")
        mod_name = (rel[:-3] if rel.endswith(".py") else rel).replace("/", ".")
        p = subprocess.run(
            [sys.executable, "-c", f"import {mod_name}"],
            cwd=work,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=30,
        )
        if p.returncode != 0:
            raise AssertionError(f"Mutant {mid} failed to import cleanly:\n{p.stdout}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix="muttick_ctl_"))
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
    ap.add_argument("--jobs", type=int, default=6)
    args = ap.parse_args()
    only = {x for x in args.only.split(",") if x}
    c = control()
    print(f"control (unmutated): {'PASS' if c == 0 else 'FAIL'}", flush=True)
    if c != 0:
        return 2
    ms = [m for m in MUTANTS if not only or m[0] in only]

    print(f"Pre-flight import check on {len(ms)} mutants...")
    for m in ms:
        verify_mutant_importability(m)
    print("All mutants are syntactically valid and import cleanly!")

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
