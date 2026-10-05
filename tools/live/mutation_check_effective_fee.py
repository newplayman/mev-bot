#!/usr/bin/env python3
"""
tools/live/mutation_check_effective_fee.py -- Mutation check for effective fee hurdle,
residual margin cap, and V3 onchain fee margin.

Tests mutants EF01-EF13 against tools/live/test_effective_fee.py in isolated temporary directories.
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

PIPELINE = "tools/shadow/pipeline.py"
LOCAL_QUOTE = "tools/shadow/local_quote.py"
LOCAL_STATE = "tools/shadow/local_state.py"
ARBPLAN = "tools/live/arbplan.py"
LIVE_PLAN = "tools/live/live_plan.py"
RANGE_GUARD = "tools/live/range_guard.py"
RUNNER = "tools/live/live_runner.py"

TESTS = ["tools/live/test_effective_fee.py"]

MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # EF01: hurdle 仍用注册费
    (
        "EF01",
        PIPELINE,
        "hurdle_bps_val = effective_hurdle_bps",
        "hurdle_bps_val = signal.hurdle_bps",
        "EF01: hurdle still uses registry fee when effective_fee_hurdle is on",
    ),
    # EF02: 漏 protocolFee
    (
        "EF02",
        LOCAL_QUOTE,
        "fee = v4_calculate_swap_fee(v4_protocol_fee_for_direction(pf, zero_for_one), lp)",
        "fee = lp",
        "EF02: v4_effective_fee_pips omits protocol fee and uses only lp fee",
    ),
    # EF03: 带宽不取小
    (
        "EF03",
        ARBPLAN,
        "eff_a = min(eff_a, float(residual_cap_bps))",
        "eff_a = eff_a",
        "EF03: guard adverse band does not take min with residual_cap_bps",
    ),
    # EF04: 剩余边际 <= 0 仍发
    (
        "EF04",
        LIVE_PLAN,
        "if residual_bps <= 0.0:",
        "if False and residual_bps <= 0.0:",
        "EF04: live_plan sends order even when residual margin <= 0",
    ),
    # EF05: margin_pips 不生效
    (
        "EF05",
        LOCAL_STATE,
        "return self.onchain_fee_pips + self.onchain_fee_margin_pips",
        "return self.onchain_fee_pips",
        "EF05: effective_onchain_fee_pips ignores onchain_fee_margin_pips",
    ),
    # EF06: off 模式也生效 residual_cap
    (
        "EF06",
        LIVE_PLAN,
        'if cfg.v2_guard_residual_cap == "on" and cfg.v2_guard_band == "profit_band":',
        'if cfg.v2_guard_band == "profit_band":',
        "EF06: residual_cap active even when v2_guard_residual_cap is off",
    ),
    # EF07: off 模式也生效 effective_fee_hurdle
    (
        "EF07",
        PIPELINE,
        '        hurdle_bps_val = signal.hurdle_bps\n        excess_bps_val = signal.excess_bps\n        if self.config.effective_fee_hurdle == "on":',
        '        hurdle_bps_val = signal.hurdle_bps\n        excess_bps_val = signal.excess_bps\n        if True:',
        "EF07: effective_fee_hurdle active even when config is off",
    ),
    # EF08: range_guard bounds 忽略 residual_cap_bps
    (
        "EF08",
        RANGE_GUARD,
        '        d_a = (d_f * d_excess) / d_10k\n        if residual_cap_bps is not None:\n            d_res_cap = Decimal(str(residual_cap_bps)) / d_10k\n            d_a = min(d_a, d_res_cap)\n        # Defensive absolute cap: a <= 0.10 (guarantees lo > 0 and no division by zero)',
        '        d_a = (d_f * d_excess) / d_10k\n        # Defensive absolute cap: a <= 0.10 (guarantees lo > 0 and no division by zero)',
        "EF08: compute_v3_v4_bounds ignores residual_cap_bps",
    ),
    # EF09: live_plan 忽略 min_effective_excess_bps
    (
        "EF09",
        LIVE_PLAN,
        "if cfg.min_effective_excess_bps > 0.0:",
        "if False and cfg.min_effective_excess_bps > 0.0:",
        "EF09: live_plan does not reject when excess < min_effective_excess_bps",
    ),
    # EF10: pipeline 中 min_effective_excess_bps 过滤失效
    (
        "EF10",
        PIPELINE,
        "if self.config.min_effective_excess_bps > 0 and excess_bps_val < self.config.min_effective_excess_bps:",
        "if False:",
        "EF10: pipeline does not drop order when excess < min_effective_excess_bps",
    ),
    # EF11: fee_hurdle_mismatch 计数失效
    (
        "EF11",
        PIPELINE,
        "if abs(signal.hurdle_bps - effective_hurdle_bps) > 1e-4:\n                self.stats.fee_hurdle_mismatch += 1",
        "if False:\n                self.stats.fee_hurdle_mismatch += 1",
        "EF11: fee_hurdle_mismatch counter not incremented on mismatch",
    ),
    # EF12: residual_cap_bps 没有除以 2
    (
        "EF12",
        LIVE_PLAN,
        "residual_cap_bps = residual_bps / 2.0",
        "residual_cap_bps = residual_bps",
        "EF12: residual_cap_bps not divided by 2 across two legs",
    ),
    # EF13: residual_cap on requires profit_band 配置校验缺失
    (
        "EF13",
        RUNNER,
        'if cfg.v2_guard_residual_cap == "on" and cfg.v2_guard_band != "profit_band":\n        problems.append("--v2-guard-residual-cap on requires --v2-guard-band profit_band")',
        'if False and cfg.v2_guard_residual_cap == "on" and cfg.v2_guard_band != "profit_band":\n        problems.append("--v2-guard-residual-cap on requires --v2-guard-band profit_band")',
        "EF13: runner does not validate that v2_guard_residual_cap requires profit_band",
    ),
    # R1: residual ignores gas term
    (
        "R1",
        LIVE_PLAN,
        "residual_raw = _dec(est_gross_raw) - _dec(min_profit_raw) - gas_cost_raw",
        "residual_raw = _dec(est_gross_raw) - _dec(min_profit_raw)",
        "R1: residual ignores gas term",
    ),
    # R2: residual bps *1000 (unit)
    (
        "R2",
        LIVE_PLAN,
        "residual_bps = float((residual_raw / _dec(amount_in)) * Decimal(10000))",
        "residual_bps = float((residual_raw / _dec(amount_in)) * Decimal(1000))",
        "R2: residual bps *1000 (unit)",
    ),
    # R3: runner pre-send guard re-derive drops residual cap
    (
        "R3",
        RUNNER,
        "max_excess_bps=max_excess_bps,\n                        residual_cap_bps=residual_cap_bps,",
        "max_excess_bps=max_excess_bps,\n                        residual_cap_bps=None,",
        "R3: runner pre-send guard re-derive drops residual cap",
    ),
    # R4: quote margin sign negative (optimistic)
    (
        "R4",
        LOCAL_QUOTE,
        'fee_pips += int(getattr(window, "onchain_fee_margin_pips", 0))',
        'fee_pips -= int(getattr(window, "onchain_fee_margin_pips", 0))',
        "R4: quote margin sign negative (optimistic)",
    ),
    # R5: _leg_fee_fraction margin sign negative
    (
        "R5",
        LOCAL_QUOTE,
        "(int(onchain_fee) + margin)",
        "(int(onchain_fee) - margin)",
        "R5: _leg_fee_fraction margin sign negative",
    ),
    # R6: detection margin sign negative
    (
        "R6",
        PIPELINE,
        "fee_a_bps += self.config.v3_onchain_fee_margin_pips / 100.0",
        "fee_a_bps -= self.config.v3_onchain_fee_margin_pips / 100.0",
        "R6: detection margin sign negative",
    ),
    # R7: detection-layer effective fee block disabled
    (
        "R7",
        PIPELINE,
        'if self.config.effective_fee_hurdle == "on":\n            from tools.shadow.local_quote import v4_effective_fee_pips',
        'if False:\n            from tools.shadow.local_quote import v4_effective_fee_pips',
        "R7: detection-layer effective fee block disabled",
    ),
    # R8: detection V4 zero_for_one flipped
    (
        "R8",
        PIPELINE,
        "v4_effective_fee_pips(meta, state, win, zero_for_one=True)",
        "v4_effective_fee_pips(meta, state, win, zero_for_one=False)",
        "R8: detection V4 zero_for_one flipped",
    ),
    # R9: V2 reserves box ignores residual cap
    (
        "R9",
        RANGE_GUARD,
        '            d_a = min(d_a, d_res_cap)\n        # Defensive absolute cap: a <= 0.10\n',
        '            pass\n        # Defensive absolute cap: a <= 0.10\n',
        "R9: V2 reserves box ignores residual cap",
    ),
    # R10: min_effective_excess boundary < -> <=
    (
        "R10",
        LIVE_PLAN,
        "float(excess_bps) < float(cfg.min_effective_excess_bps)",
        "float(excess_bps) <= float(cfg.min_effective_excess_bps)",
        "R10: min_effective_excess boundary < -> <=",
    ),
    # R11: gas->raw ignores quote_token_usd
    (
        "R11",
        LIVE_PLAN,
        'gas_cost_raw = (_dec(breakdown["gas_cost_usd_est"]) / _dec(quote_usd) * (Decimal(10) ** decimals))',
        'gas_cost_raw = (_dec(breakdown["gas_cost_usd_est"]) * (Decimal(10) ** decimals))',
        "R11: gas->raw ignores quote_token_usd",
    ),
    # R12: gas->raw hardcodes 6 decimals
    (
        "R12",
        LIVE_PLAN,
        '* (Decimal(10) ** decimals))\n    residual_raw',
        '* (Decimal(10) ** 6))\n    residual_raw',
        "R12: gas->raw hardcodes 6 decimals",
    ),
    # R14: pipeline effective hurdle falls back on single-leg None (and)->(or)
    (
        "R14",
        PIPELINE,
        "if q_f1 is not None and q_f2 is not None:",
        "if q_f1 is not None or q_f2 is not None:",
        "R14: pipeline effective hurdle falls back on single-leg None (and)->(or)",
    ),
    # R15: margin set on window only if >1 (install margin dropped)
    (
        "R15",
        PIPELINE,
        "win.onchain_fee_margin_pips = self.config.v3_onchain_fee_margin_pips",
        "win.onchain_fee_margin_pips = 0",
        "R15: margin set on window only if >1 (install margin dropped)",
    ),
    # R16: live_plan residual cap applies only to V3 (cap none passed into build)
    (
        "R16",
        LIVE_PLAN,
        '                residual_cap_bps=residual_cap_bps,\n            )\n        except Exception as exc:\n            return _reject(PLAN_V2_GUARD_UNAVAILABLE',
        '                residual_cap_bps=None,\n            )\n        except Exception as exc:\n            return _reject(PLAN_V2_GUARD_UNAVAILABLE',
        "R16: live_plan residual cap applies only to V3 (cap none passed into build)",
    ),
    # R17: v4 detection mismatch: V3 detection margin added to non-venue pools removed
    (
        "R17",
        PIPELINE,
        "fee_pips = win.onchain_fee_pips + self.config.v3_onchain_fee_margin_pips",
        "fee_pips = win.onchain_fee_pips",
        "R17: v4 detection mismatch: V3 detection margin added to non-venue pools removed",
    ),
    # R18: once mode still deducts gas
    (
        "R18",
        LIVE_PLAN,
        '    if cfg.v2_guard_residual_gas == "once":\n        residual_raw = _dec(est_gross_raw) - _dec(min_profit_raw)',
        '    if cfg.v2_guard_residual_gas == "once":\n        residual_raw = _dec(est_gross_raw) - _dec(min_profit_raw) - gas_cost_raw',
        "R18: once mode still deducts gas",
    ),
    # R19: default residual gas mode changed to once
    (
        "R19",
        LIVE_PLAN,
        'v2_guard_residual_gas: str = "double"',
        'v2_guard_residual_gas: str = "once"',
        "R19: default residual gas mode changed to once",
    ),
    # R20: runner pass-through of v2_guard_residual_gas dropped
    (
        "R20",
        RUNNER,
        '            v2_guard_residual_cap=cfg.v2_guard_residual_cap,\n            v2_guard_residual_gas=cfg.v2_guard_residual_gas,\n            min_effective_excess_bps=cfg.min_effective_excess_bps,',
        '            v2_guard_residual_cap=cfg.v2_guard_residual_cap,\n            min_effective_excess_bps=cfg.min_effective_excess_bps,',
        "R20: runner pass-through of v2_guard_residual_gas dropped",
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
