#!/usr/bin/env python3
"""R20-RANGEGUARD: Mutation experiments for V2/V3/V4 profit band guards.

Tests mutants RG01-RG12 against tools/live/test_range_guard.py in isolated temporary directories.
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
GUARD = "tools/live/range_guard.py"
RUN = "tools/live/live_runner.py"
SIG = "tools/live/executor_signer.py"
PLAN = "tools/live/live_plan.py"
ARB = "tools/live/arbplan.py"
TESTS = ["tools/live/test_range_guard.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # RG01: 方向反了
    (
        "RG01", GUARD,
        '        t0 = min(_norm_token(plan.token_quote), _norm_token(plan.token_base), key=lambda x: int(x, 16))\n        zero_for_one = (_norm_token(token_in) == t0)\n        return "v2", zero_for_one, fee_bps',
        '        t0 = min(_norm_token(plan.token_quote), _norm_token(plan.token_base), key=lambda x: int(x, 16))\n        zero_for_one = (_norm_token(token_in) != t0)\n        return "v2", zero_for_one, fee_bps',
        "RG01: V2 leg direction inverted (zero_for_one reversed)",
    ),
    # RG02: a 与 b 对调
    (
        "RG02", GUARD,
        '        d_a = (d_f * d_excess) / d_10k\n        # Defensive absolute cap: a <= 0.10 (guarantees lo > 0 and no division by zero)\n        d_a = min(d_a, Decimal("0.10"))\n        d_b = d_fav / d_10k',
        '        d_b = (d_f * d_excess) / d_10k\n        # Defensive absolute cap: a <= 0.10 (guarantees lo > 0 and no division by zero)\n        d_b = min(d_b, Decimal("0.10"))\n        d_a = d_fav / d_10k',
        "RG02: adverse a and favorable b swapped in compute_v3_v4_bounds",
    ),
    # RG03: f 不封顶
    (
        "RG03", RUN,
        '    if not (isinstance(cfg.v2_guard_adverse_frac, (int, float)) and not isinstance(cfg.v2_guard_adverse_frac, bool) and 0 < cfg.v2_guard_adverse_frac <= 0.5):',
        '    if not (isinstance(cfg.v2_guard_adverse_frac, (int, float)) and not isinstance(cfg.v2_guard_adverse_frac, bool) and 0 < cfg.v2_guard_adverse_frac):',
        "RG03: adverse_frac > 0.5 allowed without rejection",
    ),
    # RG04: favorable_bps 不封顶
    (
        "RG04", RUN,
        '    if not (isinstance(cfg.v2_guard_favorable_bps, (int, float)) and not isinstance(cfg.v2_guard_favorable_bps, bool) and 0 < cfg.v2_guard_favorable_bps <= 2000.0):',
        '    if not (isinstance(cfg.v2_guard_favorable_bps, (int, float)) and not isinstance(cfg.v2_guard_favorable_bps, bool) and 0 < cfg.v2_guard_favorable_bps):',
        "RG04: favorable_bps > 2000 allowed without rejection",
    ),
    # RG05: excess <= 0 不回退
    (
        "RG05", GUARD,
        '    try:\n        val = float(excess_bps)\n        return math.isfinite(val) and val > 0.0',
        '    try:\n        val = float(excess_bps)\n        return math.isfinite(val)',
        "RG05: excess_bps <= 0 accepted as valid (does not fallback to exact)",
    ),
    # RG06: 校验器不查宽度
    (
        "RG06", RUN,
        '                    if lo < exp_g.lo - 1 or hi > exp_g.hi + 1:\n                        return False, f"guard {idx} band too wide: [{lo}, {hi}] exceeds [{exp_g.lo}, {exp_g.hi}]"',
        '                    if False:\n                        return False, f"guard {idx} band too wide: [{lo}, {hi}] exceeds [{exp_g.lo}, {exp_g.hi}]"',
        "RG06: validator does not check guard band width",
    ),
    # RG07: 校验器在 exact 模式也放行区间
    (
        "RG07", RUN,
        '        v2_guard_band = getattr(getattr(self, "cfg", None), "v2_guard_band", "exact")\n        if v2_guard_band == "exact":\n            for idx, g in enumerate(guards):\n                if g.get("lo") != g.get("hi"):',
        '        v2_guard_band = getattr(getattr(self, "cfg", None), "v2_guard_band", "exact")\n        if False and v2_guard_band == "exact":\n            for idx, g in enumerate(guards):\n                if g.get("lo") != g.get("hi"):',
        "RG07: validator allows lo != hi in exact mode",
    ),
    # RG08: V2 reserves box computes r_a without sqrt
    (
        "RG08", GUARD,
        '        r_a = term_a.sqrt()\n        r_b = (Decimal(1) + d_b).sqrt()',
        '        r_a = term_a\n        r_b = (Decimal(1) + d_b).sqrt()',
        "RG08: V2 reserves box computes r_a = term_a without sqrt",
    ),
    # RG09: 开方用 float
    (
        "RG09", GUARD,
        '        d_s0 = Decimal(s0)',
        '        d_s0 = Decimal(int(float(s0)))',
        "RG09: compute_v3_v4_bounds casts s0 to float losing precision",
    ),
    # RG10: band 模式下 fallback 计数不加
    (
        "RG10", RUN,
        '        if getattr(pr, "v2_guard_band_fallback_exact", False):\n            if oid not in self._fallback_exact_order_ids:\n                self._fallback_exact_order_ids.add(oid)\n                self.m.v2_guard_band_fallback_exact += 1',
        '        if False and getattr(pr, "v2_guard_band_fallback_exact", False):\n            if oid not in self._fallback_exact_order_ids:\n                self._fallback_exact_order_ids.add(oid)\n                self.m.v2_guard_band_fallback_exact += 1',
        "RG10: fallback to exact does not increment v2_guard_band_fallback_exact counter",
    ),
    # RG11: 签名器放宽到 exact 模式（变异为强制要求 lo == hi）
    (
        "RG11", SIG,
        '                    if g["lo"] > g["hi"]:\n                        raise SignRefused("guard lo > hi")',
        '                    if g["lo"] != g["hi"]:\n                        raise SignRefused("guard lo != hi")',
        "RG11: signer refuses profit band guards by demanding lo == hi",
    ),
    # RG12: refuse 模式下不记录对比计数
    (
        "RG12", RUN,
        '                    if exact_all_pass:\n                        m.exact_guard_pass_count += 1\n                    if guard_all_pass:\n                        m.band_guard_pass_count += 1',
        '                    if exact_all_pass:\n                        pass\n                    if guard_all_pass:\n                        pass',
        "RG12: refuse mode does not track exact_guard_pass and band_guard_pass counts",
    ),
    # RG13 (Review R01): direction: V3 zeroForOne inverted
    (
        "RG13", GUARD,
        '        zero_for_one = (_norm_token(token_in) == t0)\n        return "v3", zero_for_one, None',
        '        zero_for_one = (_norm_token(token_in) != t0)\n        return "v3", zero_for_one, None',
        "RG13: direction: V3 zeroForOne inverted (V2 untouched)",
    ),
    # RG14 (Review R02): direction: V4 zeroForOne inverted
    (
        "RG14", GUARD,
        'zero_for_one = (_norm_token(token_in) == _norm_token(currency0))',
        'zero_for_one = (_norm_token(token_in) != _norm_token(currency0))',
        "RG14: direction: V4 zeroForOne inverted",
    ),
    # RG15 (Review R03): direction: plan.direction 1/2 execution order swapped
    (
        "RG15", GUARD,
        '    if plan.direction == 1:\n        # legA is firstLeg',
        '    if plan.direction != 1:\n        # legA is firstLeg',
        "RG15: direction: plan.direction 1/2 execution order swapped (all venues)",
    ),
    # RG16 (Review R04): direction: native ETH (address(0)) no longer mapped to WETH
    (
        "RG16", GUARD,
        'return WETH_ADDR.lower() if s == ZERO_ADDR else s',
        'return s',
        "RG16: direction: native ETH (address(0)) no longer mapped to WETH (V4 native key)",
    ),
    # RG17 (Review R05): V2 box: direction passed inverted from build_guards_for_plan
    (
        "RG17", ARB,
        'compute_v2_reserves_box(\n                    int(r0), int(r1), zero_for_one,',
        'compute_v2_reserves_box(\n                    int(r0), int(r1), not zero_for_one,',
        "RG17: V2 box: direction passed inverted from build_guards_for_plan",
    ),
    # RG18 (Review R06): V4 integration: zero_for_one inverted in build_guards_for_plan V4 branch only
    (
        "RG18", ARB,
        '            if use_band:\n                lo, hi = compute_v3_v4_bounds(\n                    int(val), zero_for_one, float(excess_bps), adverse_frac, favorable_bps\n                )\n            else:\n                lo, hi = int(val), int(val)\n            guards.append(\n                PoolGuard(kind=3,',
        '            if use_band:\n                lo, hi = compute_v3_v4_bounds(\n                    int(val), not zero_for_one, float(excess_bps), adverse_frac, favorable_bps\n                )\n            else:\n                lo, hi = int(val), int(val)\n            guards.append(\n                PoolGuard(kind=3,',
        "RG18: V4 integration: zero_for_one inverted in build_guards_for_plan V4 branch only",
    ),
    # RG19 (Review R07): V3 integration: zero_for_one inverted in build_guards_for_plan V3 branch only
    (
        "RG19", ARB,
        '            if use_band:\n                lo, hi = compute_v3_v4_bounds(\n                    int(val), zero_for_one, float(excess_bps), adverse_frac, favorable_bps\n                )\n            else:\n                lo, hi = int(val), int(val)\n            guards.append(\n                PoolGuard(kind=2,',
        '            if use_band:\n                lo, hi = compute_v3_v4_bounds(\n                    int(val), not zero_for_one, float(excess_bps), adverse_frac, favorable_bps\n                )\n            else:\n                lo, hi = int(val), int(val)\n            guards.append(\n                PoolGuard(kind=2,',
        "RG19: V3 integration: zero_for_one inverted in build_guards_for_plan V3 branch only",
    ),
    # RG20 (Review R22): V3/V4 bounds: oneForZero branch uses zeroForOne formulas
    (
        "RG20", GUARD,
        '            lo = int((d_s0 * term_lo_b.sqrt()).to_integral_value(rounding=ROUND_FLOOR))\n            hi = int((d_s0 * term_hi_a.sqrt()).to_integral_value(rounding=ROUND_CEILING))',
        '            lo = int((d_s0 * term_lo_a.sqrt()).to_integral_value(rounding=ROUND_FLOOR))\n            hi = int((d_s0 * term_hi_b.sqrt()).to_integral_value(rounding=ROUND_CEILING))',
        "RG20: V3/V4 bounds: oneForZero branch uses the zeroForOne formulas",
    ),
    # RG21 (Review R23): direction: V4 reads currency1 as currency0
    (
        "RG21", GUARD,
        '        if len(leg_bytes) < 160:\n            return "unknown", False, None\n        currency0 = _addr_word(leg_bytes[0:32])',
        '        if len(leg_bytes) < 160:\n            return "unknown", False, None\n        currency0 = _addr_word(leg_bytes[32:64])',
        "RG21: direction: V4 reads currency1 as currency0",
    ),
    # RG22 (MAJOR-2): max_excess_bps cap ignored in arbplan
    (
        "RG22", ARB,
        '            if ex_val <= max_excess_bps and (adverse_frac * ex_val / 10000.0) <= 0.10:',
        '            if (adverse_frac * ex_val / 10000.0) <= 0.10:',
        "RG22: max_excess_bps cap ignored in arbplan.py (large excess not falling back to exact)",
    ),
    # RG23 (MINOR-1): validator does not match which in key pairing
    (
        "RG23", RUN,
        '                    w_int = int(which_val) if which_val is not None else 0\n                    return (k_int, t_str, p_str, w_int)',
        '                    w_int = 0\n                    return (k_int, t_str, p_str, w_int)',
        "RG23: validator does not match which in key pairing (ignores which)",
    ),
]


def _copy_tree(work: Path) -> None:
    shutil.copytree(ROOT / "tools", work / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for extra in ("config", "contracts"):
        if (ROOT / extra).exists():
            shutil.copytree(ROOT / extra, work / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))


def _pytest(work: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"] + TESTS,
        cwd=work,
        capture_output=True,
        text=True,
        timeout=180,
    )


def test_mutant(mutant: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, fpath, old, new, desc = mutant
    with tempfile.TemporaryDirectory(prefix=f"mut_{mid}_") as tmp:
        work = Path(tmp)
        _copy_tree(work)
        target = work / fpath
        content = target.read_text(encoding="utf-8")
        if old not in content:
            return (mid, "INVALID", f"mutation pattern not found in {fpath}")
        if content.count(old) > 1:
            return (mid, "INVALID", f"mutation pattern ambiguous ({content.count(old)} matches) in {fpath}")
        target.write_text(content.replace(old, new, 1), encoding="utf-8")
        try:
            res = _pytest(work)
        except subprocess.TimeoutExpired:
            return (mid, "TIMEOUT", desc)
        if res.returncode == 0:
            return (mid, "SURVIVED", desc)
        # returncode != 0: extract failure info
        fail_lines = [l for l in res.stdout.splitlines() if "FAILED" in l]
        fail_summary = fail_lines[0] if fail_lines else f"rc {res.returncode}"
        return (mid, "KILLED", f"{desc} [{fail_summary}]")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", "-j", type=int, default=os.cpu_count() or 4)
    parser.add_argument("--only", type=str, help="Comma-separated mutant IDs to test")
    args = parser.parse_args()

    mutants = MUTANTS
    if args.only:
        allowed = set(args.only.split(","))
        mutants = [m for m in mutants if m[0] in allowed]

    # 1. Unmutated control
    with tempfile.TemporaryDirectory(prefix="mut_ctrl_") as tmp:
        work = Path(tmp)
        _copy_tree(work)
        res = _pytest(work)
        if res.returncode != 0:
            print("control (unmutated): FAIL")
            print(res.stdout)
            print(res.stderr)
            return 2
        print("control (unmutated): PASS")

    # 2. Mutants in parallel
    survivors = 0
    invalids = 0
    with ThreadPoolExecutor(max_workers=args.jobs) as ex:
        for mid, status, msg in ex.map(test_mutant, mutants):
            if status == "KILLED":
                print(f"{mid} KILLED: {msg}")
            else:
                print(f"{mid} {status}: {msg}")
                if status == "SURVIVED":
                    survivors += 1
                else:
                    invalids += 1

    total = len(mutants)
    killed = total - survivors - invalids
    print(f"\n{total} mutants, {killed} killed; survivors/invalid: {survivors + invalids}")
    return 0 if (survivors == 0 and invalids == 0) else 1


if __name__ == "__main__":
    sys.exit(main())
