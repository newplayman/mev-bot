#!/usr/bin/env python3
"""Mutation testing for Aerodrome Slipstream dynamic fee modeling (R20).
Mutants M1..M9 against tools/shadow/test_slipstream_fee.py.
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
TESTS = ["tools/shadow/test_slipstream_fee.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # M1: local_quote still uses registry fee when dynamic onchain_fee_pips is present
    (
        "M1",
        "tools/shadow/local_quote.py",
        '        onchain_fee = getattr(window, "onchain_fee_pips", None)\n        if onchain_fee is not None:\n            fee_pips = int(onchain_fee)',
        '        onchain_fee = getattr(window, "onchain_fee_pips", None)\n        if False and onchain_fee is not None:\n            fee_pips = int(onchain_fee)',
        "M1: local_quote still uses registry fee when onchain_fee_pips is present",
    ),

    # M2: twap window wrong (600 -> 300)
    (
        "M2",
        "tools/shadow/slipstream_fee.py",
        "WINDOW_SECONDS = 600",
        "WINDOW_SECONDS = 300",
        "M2: twap window wrong (WINDOW_SECONDS = 300)",
    ),

    # M3: abs lost in delta (|tick - twap_tick| -> tick - twap_tick)
    (
        "M3",
        "tools/shadow/slipstream_fee.py",
        "    delta = abs(tick - twap_tick)",
        "    delta = tick - twap_tick",
        "M3: abs lost in delta (|tick - twap_tick| missing abs)",
    ),

    # M4: cap not enforced (min(cap, fee) -> fee)
    (
        "M4",
        "tools/shadow/slipstream_fee.py",
        "    return min(cap, fee)",
        "    return fee",
        "M4: cap not enforced (min(cap, fee) removed)",
    ),

    # M5: scale precision error (SCALING_PRECISION -> 100_000)
    (
        "M5",
        "tools/shadow/slipstream_fee.py",
        "    fee = base + (delta * scale) // SCALING_PRECISION",
        "    fee = base + (delta * scale) // 100_000",
        "M5: scale precision wrong (divides by 100_000 instead of SCALING_PRECISION)",
    ),

    # M6: window not full still quotes (fail-closed guard removed)
    (
        "M6",
        "tools/shadow/slipstream_fee.py",
        "        if self.pts[0][0] > now - window_seconds:\n            return None",
        "        if False and self.pts[0][0] > now - window_seconds:\n            return None",
        "M6: window not full still quotes (fail-closed guard removed)",
    ),

    # M7: detection layer still uses static fee (hurdle dynamic fee override bypassed)
    (
        "M7",
        "tools/shadow/pipeline.py",
        "                    if is_a:\n                        fee_a_bps = fee / 100.0\n                    else:\n                        fee_b_bps = fee / 100.0",
        "                    if is_a:\n                        pass\n                    else:\n                        pass",
        "M7: detection layer hurdle still uses static fee",
    ),

    # M8: effective even when disabled / unlisted
    (
        "M8",
        "tools/shadow/pipeline.py",
        '        if not self._slipstream_factories or pool_meta is None or not pool_meta.get("is_v3"):\n            return False',
        '        if pool_meta is not None and pool_meta.get("is_v3"):\n            return True\n        if not self._slipstream_factories or pool_meta is None or not pool_meta.get("is_v3"):\n            return False',
        "M8: slipstream dynfee effective even when disabled",
    ),

    # M9: fee_source_* not labeled as slipstream_dyn
    (
        "M9",
        "tools/shadow/pipeline.py",
        '        if self._is_slipstream_pool(meta_cheap) and win_c_lookup is not None and win_c_lookup.onchain_fee_pips is not None:\n            rec_extra["fee_source_cheap"] = "slipstream_dyn"',
        '        if False and self._is_slipstream_pool(meta_cheap) and win_c_lookup is not None and win_c_lookup.onchain_fee_pips is not None:\n            rec_extra["fee_source_cheap"] = "slipstream_dyn"',
        "M9: fee_source_* not marked as slipstream_dyn",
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
    work = Path(tempfile.mkdtemp(prefix="mut_slipfee_"))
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
    import ast
    mid, rel, old, new, desc = m
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert src.count(old) == 1, f"Mutant {mid}: pattern occurs {src.count(old)}x, expected 1"
    mutated_src = src.replace(old, new)
    try:
        ast.parse(mutated_src)
    except SyntaxError as e:
        raise AssertionError(f"Mutant {mid} produces SyntaxError: {e}") from e

    work = Path(tempfile.mkdtemp(prefix=f"chk_import_slipfee_{mid}_"))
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
    work = Path(tempfile.mkdtemp(prefix="mut_slipfee_ctl_"))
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
