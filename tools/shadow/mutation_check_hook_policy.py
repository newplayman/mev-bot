#!/usr/bin/env python3
"""Mutation testing for shadow hook policy and filtering (R20).
Mutants M1, M2, M3, M4, M11, M12, M13 against tools/shadow/test_hook_policy.py.
Every mutant must be KILLED.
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
TESTS = ["tools/shadow/test_hook_policy.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # M1: trusts() ignores fee == 0x800000 dynamic fee check
    ("M1", "tools/shadow/hook_policy.py",
     '        if fee_int == DYNAMIC_FEE_FLAG:\n            return False',
     '        if False and fee_int == DYNAMIC_FEE_FLAG:\n            return False',
     "M1: trusts() ignores fee == 0x800000 dynamic fee check"),

    # M2: load_hook_policy does not check ASRD bit
    ("M2", "tools/shadow/hook_policy.py",
     '        has_bsrd = bool((flags >> BIT_BEFORE_SWAP_RETURNS_DELTA) & 1)\n        has_asrd = bool((flags >> BIT_AFTER_SWAP_RETURNS_DELTA) & 1)\n        if has_bsrd or has_asrd:',
     '        has_bsrd = bool((flags >> BIT_BEFORE_SWAP_RETURNS_DELTA) & 1)\n        has_asrd = bool((flags >> BIT_AFTER_SWAP_RETURNS_DELTA) & 1)\n        if has_bsrd:',
     "M2: load_hook_policy does not check ASRD bit"),

    # M3: trusts() hook address comparison is case-sensitive
    ("M3", "tools/shadow/hook_policy.py",
     '        hooks_lower = hooks.strip().lower()',
     '        hooks_lower = hooks.strip()',
     "M3: trusts() hook address comparison is case-sensitive"),

    # M4: trusts() ignores deny_pools
    ("M4", "tools/shadow/hook_policy.py",
     '        if pool_id and str(pool_id).strip().lower() in self.deny_pools:\n            return False',
     '        if False and pool_id and str(pool_id).strip().lower() in self.deny_pools:\n            return False',
     "M4: trusts() ignores deny_pools"),

    # M11: pipeline ETH price source excludes hooks using policy-aware hook risk instead of nonzero
    ("M11", "tools/shadow/pipeline.py",
     '            _non_hooked_refs = [\n                key for key in self._weth_stable_pools\n                if not (watchlist[key].get("is_v4") and _hooks_field_nonzero(watchlist[key]))\n            ]',
     '            _non_hooked_refs = [\n                key for key in self._weth_stable_pools\n                if not (watchlist[key].get("is_v4") and _hooks_field_is_hook_risk(watchlist[key]))\n            ]',
     "M11: ETH price source excludes hooks using policy-aware hook risk instead of nonzero"),

    # M12: secondary prune_watchlist_to_arb_pairs skipped when allowlist is active
    ("M12", "tools/shadow/pool_watchlist.py",
     '        if watchlist_mode == WATCHLIST_MODE_ARB_PAIRS:\n            watchlist, reprune_report = prune_watchlist_to_arb_pairs(watchlist)\n            report["hooked_v4_reprune"] = reprune_report',
     '        if False and watchlist_mode == WATCHLIST_MODE_ARB_PAIRS:\n            watchlist, reprune_report = prune_watchlist_to_arb_pairs(watchlist)\n            report["hooked_v4_reprune"] = reprune_report',
     "M12: secondary prune_watchlist_to_arb_pairs skipped when allowlist is active"),

    # M13: run_summary includes hook_allowlist even when --v4-hook-allowlist is None
    ("M13", "tools/shadow/runner.py",
     '            if args.v4_hook_allowlist is not None:\n                ha_dict: Dict[str, Any] = {',
     '            if True:\n                ha_dict: Dict[str, Any] = {',
     "M13: run_summary includes hook_allowlist even when --v4-hook-allowlist is None"),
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
    work = Path(tempfile.mkdtemp(prefix="mutsh_"))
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

    work = Path(tempfile.mkdtemp(prefix=f"chk_import_sh_{mid}_"))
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
    work = Path(tempfile.mkdtemp(prefix="mutsh_ctl_"))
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
