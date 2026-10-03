#!/usr/bin/env python3
"""Mutation testing for local2 on-chain fee reading & dynamic fee policy (R20).
Mutants M1..M7 against tools/shadow/test_onchain_fee.py.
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
TESTS = ["tools/shadow/test_onchain_fee.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # M1: local_quote still uses registry fee when onchain_fee_pips is present
    (
        "M1",
        "tools/shadow/local_quote.py",
        '        onchain_fee = getattr(window, "onchain_fee_pips", None)\n        if onchain_fee is not None:\n            fee_pips = int(onchain_fee)',
        '        onchain_fee = getattr(window, "onchain_fee_pips", None)\n        if False and onchain_fee is not None:\n            fee_pips = int(onchain_fee)',
        "M1: local_quote still uses registry fee when onchain_fee_pips is present",
    ),

    # M2: fee read failure still quotes in _quote_one_leg (fail-closed disabled)
    (
        "M2",
        "tools/shadow/local_quote.py",
        '        if getattr(window, "onchain_fee_required", False) and getattr(window, "onchain_fee_pips", None) is None:\n            return LocalLegResult(ok=False, reason="ONCHAIN_FEE_READ_FAILED")',
        '        if False and getattr(window, "onchain_fee_required", False) and getattr(window, "onchain_fee_pips", None) is None:\n            return LocalLegResult(ok=False, reason="ONCHAIN_FEE_READ_FAILED")',
        "M2: fee read failure still quotes in _quote_one_leg (fail-closed disabled)",
    ),

    # M2B: fee read failure not untrusted in pipeline local2
    (
        "M2B",
        "tools/shadow/pipeline.py",
        '                if win is None or not win.initialized or win.onchain_fee_pips is None:\n                    self.stats.local2_untrusted_by_reason["V3_ONCHAIN_FEE_READ_FAILED"] = (\n                        self.stats.local2_untrusted_by_reason.get("V3_ONCHAIN_FEE_READ_FAILED", 0) + 1\n                    )\n                    self._request_window_async(meta_cheap, signal.block_number)\n                    self._request_window_async(meta_expensive, signal.block_number)\n                    return None',
        '                if False and (win is None or not win.initialized or win.onchain_fee_pips is None):\n                    self.stats.local2_untrusted_by_reason["V3_ONCHAIN_FEE_READ_FAILED"] = (\n                        self.stats.local2_untrusted_by_reason.get("V3_ONCHAIN_FEE_READ_FAILED", 0) + 1\n                    )\n                    self._request_window_async(meta_cheap, signal.block_number)\n                    self._request_window_async(meta_expensive, signal.block_number)\n                    return None',
        "M2B: fee read failure not marked untrusted in pipeline local2",
    ),

    # M3: refresh interval not applied to on-chain fee pool in _request_window_async
    (
        "M3",
        "tools/shadow/pipeline.py",
        '        refresh_s = self.config.v3_onchain_fee_refresh_s if self._is_v3_onchain_fee_pool(pool_meta) else None\n        if not store.needs_refresh(key, current_block, refresh_interval_seconds=refresh_s):\n            return "fresh"',
        '        refresh_s = None\n        if not store.needs_refresh(key, current_block, refresh_interval_seconds=refresh_s):\n            return "fresh"',
        "M3: refresh interval not applied to on-chain fee pool in _request_window_async",
    ),

    # M4: reads fee even when closed (default off) in local2 bootstrap
    (
        "M4",
        "tools/shadow/pipeline.py",
        '                        if self._local2_mode:\n                            read_fee = is_onchain_venue',
        '                        if self._local2_mode:\n                            read_fee = True',
        "M4: reads fee even when closed (default off) in local2 bootstrap",
    ),

    # M5: mismatch between on-chain fee and registry is not counted
    (
        "M5",
        "tools/shadow/pipeline.py",
        '                if self._is_v3_onchain_fee_pool(self.watchlist.get(key)):\n                    if win.onchain_fee_pips is not None:\n                        reg_fee = int(self.watchlist.get(key, {}).get("fee", win.fee_pips))\n                        if win.onchain_fee_pips != reg_fee:\n                            self._v3_fee_mismatch_pools.add(key)',
        '                if self._is_v3_onchain_fee_pool(self.watchlist.get(key)):\n                    if False and win.onchain_fee_pips is not None:\n                        reg_fee = int(self.watchlist.get(key, {}).get("fee", win.fee_pips))\n                        if win.onchain_fee_pips != reg_fee:\n                            self._v3_fee_mismatch_pools.add(key)',
        "M5: mismatch between on-chain fee and registry is not counted",
    ),

    # M6: on-chain fee check applies to unlisted venues
    (
        "M6",
        "tools/shadow/pipeline.py",
        '        venue = str(pool_meta.get("venue", "")).strip().lower()\n        return bool(venue and venue in self.config.v3_onchain_fee_venues)',
        '        return True',
        "M6: on-chain fee check applies to unlisted venues",
    ),

    # M7: fee_source_* not marked as onchain_fee()
    (
        "M7",
        "tools/shadow/pipeline.py",
        '        if self._is_v3_onchain_fee_pool(meta_cheap) and win_c_lookup is not None and win_c_lookup.onchain_fee_pips is not None:\n            rec_extra["fee_source_cheap"] = "onchain_fee()"',
        '        if False and self._is_v3_onchain_fee_pool(meta_cheap) and win_c_lookup is not None and win_c_lookup.onchain_fee_pips is not None:\n            rec_extra["fee_source_cheap"] = "onchain_fee()"',
        "M7: fee_source_* not marked as onchain_fee()",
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
    work = Path(tempfile.mkdtemp(prefix="mutonchain_"))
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

    work = Path(tempfile.mkdtemp(prefix=f"chk_import_onchain_{mid}_"))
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
    work = Path(tempfile.mkdtemp(prefix="mutonchain_ctl_"))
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
