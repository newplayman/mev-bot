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

    # Review mutants X1..X23
    (
        "X1",
        "tools/shadow/slipstream_fee.py",
        "return trunc_div(integ, window_seconds)",
        "return integ // window_seconds",
        "X1: twap floor-div instead of trunc (negative ticks)",
    ),
    (
        "X2",
        "tools/shadow/slipstream_fee.py",
        "if self.pts[0][0] > now - window_seconds:\n            return None\n        integ",
        "if self.pts[0][0] >= now - window_seconds:\n            return None\n        integ",
        "X2: window-full check off by one (> -> >=)",
    ),
    (
        "X3",
        "tools/shadow/slipstream_fee.py",
        "self.pts[-1] = (ts, tick_after)",
        "pass",
        "X3: same-second: first swap wins",
    ),
    (
        "X4",
        "tools/shadow/slipstream_fee.py",
        "scale = scale if scale != 0 else default_scale",
        "pass",
        "X4: default_scale fallback removed",
    ),
    (
        "X5",
        "tools/shadow/slipstream_fee.py",
        "base = base if base != 0 else tick_spacing_fee",
        "pass",
        "X5: tickSpacingToFee base fallback removed",
    ),
    (
        "X6",
        "tools/shadow/slipstream_fee.py",
        "cap = cap if cap != 0 else default_cap",
        "pass",
        "X6: default_cap fallback removed",
    ),
    (
        "X7",
        "tools/shadow/slipstream_fee.py",
        "if self.gap_detected or not self.pts:\n            return None\n        now = int(now)",
        "if not self.pts:\n            return None\n        now = int(now)",
        "X7: gap flag ignored in twap_tick",
    ),
    (
        "X8",
        "tools/shadow/slipstream_fee.py",
        'if self.timeline.gap_detected:\n            return None, "SLIPSTREAM_SEQUENCE_GAP"',
        "pass",
        "X8: gap flag ignored in get_effective_fee",
    ),
    (
        "X9",
        "tools/shadow/slipstream_fee.py",
        "while len(self.pts) > 1 and self.pts[1][0] <= cutoff:",
        "while len(self.pts) > 0 and self.pts[0][0] <= cutoff:",
        "X9: prune never keeps anchor (<= -> <)... drops anchor too early",
    ),
    (
        "X10",
        "tools/shadow/slipstream_fee.py",
        "lo, hi = max(t, a), min(nxt, b)",
        "lo, hi = max(t, a), nxt",
        "X10: integral segment end uses last point only (no b clamp)",
    ),
    (
        "X11",
        "tools/shadow/slipstream_fee.py",
        "        if block_ts is None:\n            self.timeline.gap_detected = True\n            return",
        "        if block_ts is None:\n            return",
        "X11: swap with None ts ignored (no gap flag)",
    ),
    (
        "X12",
        "tools/shadow/slipstream_fee.py",
        "            self.gap_detected = True\n\n    def integral",
        "            pass\n\n    def integral",
        "X12: backwards ts silently accepted",
    ),
    (
        "X13",
        "tools/shadow/pipeline.py",
        'fac = str(pool_meta.get("factory", "")).strip().lower()',
        'fac = str(pool_meta.get("factory", "")).strip()',
        "X13: factory match case-sensitive",
    ),
    (
        "X14",
        "tools/shadow/pipeline.py",
        "fee_a_bps = fee / 100.0",
        "fee_a_bps = fee / 10000.0",
        "X14: fee pips->bps wrong (/10000) in hurdle",
    ),
    (
        "X15",
        "tools/shadow/pipeline.py",
        "fee_b_bps = fee / 100.0",
        "fee_b_bps = fee / 10000.0",
        "X15: fee pips->bps wrong (/10000) leg B",
    ),
    (
        "X16",
        "tools/shadow/pipeline.py",
        "tracker.on_swap(b_ts, updated.tick)",
        "pass",
        "X16: tracker not fed from swaps",
    ),
    (
        "X17",
        "tools/shadow/pipeline.py",
        "if self.config.cu_budget is not None and self.stats.cu_used >= self.config.cu_budget:\n            return None\n        data = SEL_GET_FEE",
        "data = SEL_GET_FEE",
        "X17: fallback getFee ignores cu budget",
    ),
    (
        "X18",
        "tools/shadow/local_state.py",
        "slip_tsfee = int(ts_raw[:66], 16)",
        "slip_tsfee = 0",
        "X18: tickSpacingToFee read dropped (tsfee stays 0)",
    ),
    (
        "X19",
        "tools/shadow/local_state.py",
        """                        int(h[64:128], 16),
                        int(h[128:192], 16),
                    )
        k = 0""",
        """                        int(h[128:192], 16),
                        int(h[64:128], 16),
                    )
        k = 0""",
        "X19: cfg word order swapped (cap<->scale)",
    ),
    (
        "X20",
        "tools/shadow/pipeline.py",
        """                        self._request_window_async(meta, b)
                        return None

                    if win is not None:
                        win.onchain_fee_pips = fee""",
        """                        self._request_window_async(meta, b)

                    if win is not None and fee is not None:
                        win.onchain_fee_pips = fee""",
        "X20: untrusted fee does not drop signal (detection)",
    ),
    (
        "X21",
        "tools/shadow/pipeline.py",
        'if win is None or not win.initialized or win.onchain_fee_pips is None:\n                    reason = "SLIPSTREAM_UNTRUSTED"',
        'if win is None or not win.initialized:\n                    reason = "SLIPSTREAM_UNTRUSTED"',
        "X21: local2 prescreen does not require dyn fee (win.onchain_fee_pips None allowed)",
    ),
    (
        "X22",
        "tools/shadow/pipeline.py",
        "self._fee_computed_vs_registry_mismatch += 1",
        "pass",
        "X22: mismatch counter off",
    ),
    (
        "X23",
        "tools/shadow/pipeline.py",
        'summary["fee_untrusted_reasons"] = dict(self._slipstream_untrusted_reasons)',
        "pass",
        "X23: summary key untrusted_reasons missing",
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
