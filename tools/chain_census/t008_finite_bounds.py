#!/usr/bin/env python3
"""
tools/chain_census/t008_finite_bounds.py: 有限尺寸两池套利在不穿越最近已初始化 tick spacing 边界下的理论确定性界限模型。

严格遵循工程与科研规范：
1. 纯整数/精确分数算术：对标主仓库 Uniswap V3 数学实现 (rust_fastpath/src/swapmath.rs, rust_fastpath/src/tickmath.rs)；
2. 保守无跨界边界约束 (conservative non-crossing bound)：两腿交易严格限制在各自当前 tick spacing 边界内，防止流动性跳变；
3. 缺少完整 tick bitmap 时拒绝跨界假设，跨界行为一律不支持并返回 UNKNOWN；
4. 新鲜流动性证明 (Fresh Liquidity Proof) 检查：若无 Swap-only 证据证明无 Mint/Burn，实际有限 EV 标为 UNKNOWN；
5. 脚本中严禁硬编码任何静态结论句，所有裁决结论必须基于判据变量动态拼装，可随对抗数据完全翻转；
6. 严禁用形容词替代计算，任何比较紧跟数值与差值，做不出换算显式注明「无法折算，原因是 X」；
7. 自动发现并报告判据退化 (DEGENERATE，如分母为 0 或样本量 n < 5)，排除出总裁决。
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from fractions import Fraction
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Tuple

# 引用本地 V3 数学实现的常量表
# 对应 rust_fastpath/src/tickmath.rs 中的 LADDER_CONSTANTS
LADDER_CONSTANTS = [
    0xfffcb933bd6fad37aa2d162d1a594001,
    0xfff97272373d413259a46990580e213a,
    0xfff2e50f5f656932ef12357cf3c7fdcc,
    0xffe5caca7e10e4e61c3624eaa0941cd0,
    0xffcb9843d60f6159c9db58835c926644,
    0xff973b41fa98c081472e6896dfb254c0,
    0xff2ea16466c96a3843ec78b326b52861,
    0xfe5dee046a99a2a811c461f1969c3053,
    0xfcbe86c7900a88aedcffc83b479aa3a4,
    0xf987a7253ac413176f2b074cf7815e54,
    0xf3392b0822b70005940c7a398e4b70f3,
    0xe7159475a2c29b7443b29c7fa6e889d9,
    0xd097f3bdfd2022b8845ad8f792aa5825,
    0xa9f746462d870fdf8a65dc1f90e061e5,
    0x70d869a156d2a1b890bb3df62baf32f7,
    0x31be135f97d08fd981231505542fcfa6,
    0x09aa508b5b7a84e1c677de54f3e99bc9,
    0x005d6af8dedb81196699c329225ee604,
    0x00002216e584f5fa1ea926041bedfe98,
    0x00000000048a170391f7dc42444e8fa2,
]

# 标准 Uniswap V3 费率到 tickSpacing 的映射表
STANDARD_V3_FEE_TO_TICKSPACING: Dict[int, int] = {
    100: 1,      # 0.01% -> ts=1
    500: 10,     # 0.05% -> ts=10
    2500: 50,    # 0.25% (Pancake V3) -> ts=50
    3000: 60,    # 0.30% -> ts=60
    10000: 200,  # 1.00% -> ts=200
}


def get_sqrt_ratio_at_tick(tick: int) -> int:
    """
    根据 tick 计算精确 sqrtPriceX96。
    算法来源：Uniswap V3 TickMath.sol 及 rust_fastpath/src/tickmath.rs::get_sqrt_ratio_at_tick。
    纯整型位移计算，严禁浮点数。
    """
    if not (-887272 <= tick <= 887272):
        raise ValueError(f"tick_out_of_bounds: {tick}")
    abs_tick = abs(tick)
    ratio = LADDER_CONSTANTS[0] if (abs_tick & 0x1) != 0 else (1 << 128)
    for i in range(1, 20):
        if (abs_tick & (1 << i)) != 0:
            ratio = (ratio * LADDER_CONSTANTS[i]) >> 128
    if tick > 0:
        ratio = ((1 << 256) - 1) // ratio
    round_up = 1 if (ratio & 0xFFFFFFFF) > 0 else 0
    return (ratio >> 32) + round_up


def get_amount0_delta(sqrt_ratio_a: int, sqrt_ratio_b: int, liquidity: int, round_up: bool) -> int:
    """
    计算两价格区间的 amount0 delta。
    算法来源：Uniswap V3 SqrtPriceMath.sol 及 rust_fastpath/src/swapmath.rs::get_amount0_delta。
    """
    if sqrt_ratio_a > sqrt_ratio_b:
        sqrt_ratio_a, sqrt_ratio_b = sqrt_ratio_b, sqrt_ratio_a
    if sqrt_ratio_a <= 0 or liquidity <= 0:
        return 0
    num = (liquidity << 96) * (sqrt_ratio_b - sqrt_ratio_a)
    if round_up:
        step1 = (num + sqrt_ratio_b - 1) // sqrt_ratio_b
        return (step1 + sqrt_ratio_a - 1) // sqrt_ratio_a
    else:
        return (num // sqrt_ratio_b) // sqrt_ratio_a


def get_amount1_delta(sqrt_ratio_a: int, sqrt_ratio_b: int, liquidity: int, round_up: bool) -> int:
    """
    计算两价格区间的 amount1 delta。
    算法来源：Uniswap V3 SqrtPriceMath.sol 及 rust_fastpath/src/swapmath.rs::get_amount1_delta。
    """
    if sqrt_ratio_a > sqrt_ratio_b:
        sqrt_ratio_a, sqrt_ratio_b = sqrt_ratio_b, sqrt_ratio_a
    if liquidity <= 0:
        return 0
    num = liquidity * (sqrt_ratio_b - sqrt_ratio_a)
    q96 = 1 << 96
    return (num + q96 - 1) >> 96 if round_up else num >> 96


def get_next_sqrt_price_from_input(
    sqrt_price: int, liquidity: int, amount_in: int, zero_for_one: bool
) -> int:
    """
    根据给定量 amount_in 计算下一个价格。
    算法来源：Uniswap V3 SqrtPriceMath.sol 及 rust_fastpath/src/swapmath.rs::get_next_sqrt_price_from_input。
    """
    if sqrt_price <= 0 or liquidity <= 0 or amount_in <= 0:
        return sqrt_price
    if zero_for_one:
        # getNextSqrtPriceFromAmount0RoundingUp
        product = amount_in * sqrt_price
        numerator = liquidity << 96
        denominator = numerator + product
        num = numerator * sqrt_price
        return (num + denominator - 1) // denominator
    else:
        # getNextSqrtPriceFromAmount1RoundingDown
        quotient = (amount_in << 96) // liquidity
        return sqrt_price + quotient


def swap_exact_input_bounded(
    sqrt_price_current: int,
    sqrt_price_limit: int,
    liquidity: int,
    amount_in: int,
    fee_pips: int,
    zero_for_one: bool,
) -> Tuple[int, int, int]:
    """
    在单个常数流动性 tick 区间内执行精确输入兑换，限制价格不超过 sqrt_price_limit。
    算法来源：Uniswap V3 SwapMath.sol 及 rust_fastpath/src/swapmath.rs::compute_swap_step。
    返回: (amount_in_consumed, amount_out_received, sqrt_price_next)
    """
    if amount_in <= 0 or liquidity <= 0 or sqrt_price_current <= 0:
        return 0, 0, sqrt_price_current

    fee_mult = 1000000 - fee_pips
    if fee_mult <= 0:
        return 0, 0, sqrt_price_current

    amount_in_less_fee = (amount_in * fee_mult) // 1000000

    if zero_for_one:
        if sqrt_price_current <= sqrt_price_limit:
            return 0, 0, sqrt_price_current
        max_in_needed = get_amount0_delta(sqrt_price_limit, sqrt_price_current, liquidity, round_up=True)
    else:
        if sqrt_price_current >= sqrt_price_limit:
            return 0, 0, sqrt_price_current
        max_in_needed = get_amount1_delta(sqrt_price_current, sqrt_price_limit, liquidity, round_up=True)

    if amount_in_less_fee >= max_in_needed:
        # 触达价格边界
        amount_in_consumed = (max_in_needed * 1000000 + fee_mult - 1) // fee_mult
        sqrt_price_next = sqrt_price_limit
        if zero_for_one:
            amount_out = get_amount1_delta(sqrt_price_limit, sqrt_price_current, liquidity, round_up=False)
        else:
            amount_out = get_amount0_delta(sqrt_price_current, sqrt_price_limit, liquidity, round_up=False)
    else:
        # 在价格边界内完全消耗
        amount_in_consumed = amount_in
        sqrt_price_next = get_next_sqrt_price_from_input(
            sqrt_price_current, liquidity, amount_in_less_fee, zero_for_one
        )
        if zero_for_one:
            amount_out = get_amount1_delta(sqrt_price_next, sqrt_price_current, liquidity, round_up=False)
        else:
            amount_out = get_amount0_delta(sqrt_price_current, sqrt_price_next, liquidity, round_up=False)

    return amount_in_consumed, amount_out, sqrt_price_next


def get_nearest_tick_bounds(tick: int, tick_spacing: int) -> Tuple[int, int, int, int]:
    """
    计算当前 tick 在给定 tick_spacing 下的最近已初始化边界。
    返回: (t_lower, t_upper, sqrt_price_lower, sqrt_price_upper)
    """
    t_lower = (tick // tick_spacing) * tick_spacing
    t_upper = t_lower + tick_spacing
    sqrt_lower = get_sqrt_ratio_at_tick(t_lower)
    sqrt_upper = get_sqrt_ratio_at_tick(t_upper)
    return t_lower, t_upper, sqrt_lower, sqrt_upper


def evaluate_two_pool_cycle_bounded(
    p0_sqrt: int,
    L0: int,
    tick0: int,
    ts0: int,
    fee0: int,
    p1_sqrt: int,
    L1: int,
    tick1: int,
    ts1: int,
    fee1: int,
) -> Dict[str, Any]:
    """
    两池间有限规模套利两腿兑换评测（纯整数非跨界模型）。
    测试在不穿越任何一个池最近 tick spacing 边界的前提下，能否获得正套利利润。
    测试两组起始代币方向（token0-start 与 token1-start），各测试 8 档输入阶梯。
    """
    t0_lower, t0_upper, sqrt_0_min, sqrt_0_max = get_nearest_tick_bounds(tick0, ts0)
    t1_lower, t1_upper, sqrt_1_min, sqrt_1_max = get_nearest_tick_bounds(tick1, ts1)

    ladders_fractions = [1, 5, 10, 25, 50, 75, 90, 99]  # 百分比阶梯

    best_cycle = {
        "has_positive_profit": False,
        "best_profit_native": 0,
        "best_amount_in": 0,
        "best_amount_out": 0,
        "start_token_index": -1,
        "start_pool_index": -1,
        "fraction_of_bound": 0,
        "details": [],
    }

    # 方向 1: token0 起始 (Leg1: zeroForOne 在某池, Leg2: oneForZero 在另一池)
    # 候选 A: Pool 0 (zeroForOne) -> Pool 1 (oneForZero)
    # 候选 B: Pool 1 (zeroForOne) -> Pool 0 (oneForZero)
    mode1_configs = [
        (0, 1, p0_sqrt, sqrt_0_min, L0, fee0, p1_sqrt, sqrt_1_max, L1, fee1),
        (1, 0, p1_sqrt, sqrt_1_min, L1, fee1, p0_sqrt, sqrt_0_max, L0, fee0),
    ]

    for p_in_idx, p_out_idx, s_in, lim_in, l_in, f_in, s_out, lim_out, l_out, f_out in mode1_configs:
        if s_in > lim_in and s_out < lim_out:
            max_dx = get_amount0_delta(lim_in, s_in, l_in, round_up=True)
            max_in_cap = (max_dx * 1000000 + (1000000 - f_in - 1)) // (1000000 - f_in)
            if max_in_cap > 0:
                for frac in ladders_fractions:
                    amt_in = (max_in_cap * frac) // 100
                    if amt_in <= 0:
                        continue
                    in1, out1, _ = swap_exact_input_bounded(s_in, lim_in, l_in, amt_in, f_in, True)
                    # 必须未跨界且产生输出
                    if in1 == amt_in and out1 > 0:
                        in2, out2, _ = swap_exact_input_bounded(s_out, lim_out, l_out, out1, f_out, False)
                        # 第二腿也必须未触及/未跨越边界
                        if in2 == out1:
                            profit = out2 - amt_in
                            best_cycle["details"].append({
                                "start_token": 0,
                                "pool_first": p_in_idx,
                                "fraction": frac,
                                "amount_in": amt_in,
                                "amount_out": out2,
                                "profit_native": profit,
                            })
                            if profit > best_cycle["best_profit_native"]:
                                best_cycle["has_positive_profit"] = True
                                best_cycle["best_profit_native"] = profit
                                best_cycle["best_amount_in"] = amt_in
                                best_cycle["best_amount_out"] = out2
                                best_cycle["start_token_index"] = 0
                                best_cycle["start_pool_index"] = p_in_idx
                                best_cycle["fraction_of_bound"] = frac

    # 方向 2: token1 起始 (Leg1: oneForZero 在某池, Leg2: zeroForOne 在另一池)
    mode2_configs = [
        (0, 1, p0_sqrt, sqrt_0_max, L0, fee0, p1_sqrt, sqrt_1_min, L1, fee1),
        (1, 0, p1_sqrt, sqrt_1_max, L1, fee1, p0_sqrt, sqrt_0_min, L0, fee0),
    ]

    for p_in_idx, p_out_idx, s_in, lim_in, l_in, f_in, s_out, lim_out, l_out, f_out in mode2_configs:
        if s_in < lim_in and s_out > lim_out:
            max_dy = get_amount1_delta(s_in, lim_in, l_in, round_up=True)
            max_in_cap = (max_dy * 1000000 + (1000000 - f_in - 1)) // (1000000 - f_in)
            if max_in_cap > 0:
                for frac in ladders_fractions:
                    amt_in = (max_in_cap * frac) // 100
                    if amt_in <= 0:
                        continue
                    in1, out1, _ = swap_exact_input_bounded(s_in, lim_in, l_in, amt_in, f_in, False)
                    if in1 == amt_in and out1 > 0:
                        in2, out2, _ = swap_exact_input_bounded(s_out, lim_out, l_out, out1, f_out, True)
                        if in2 == out1:
                            profit = out2 - amt_in
                            best_cycle["details"].append({
                                "start_token": 1,
                                "pool_first": p_in_idx,
                                "fraction": frac,
                                "amount_in": amt_in,
                                "amount_out": out2,
                                "profit_native": profit,
                            })
                            if profit > best_cycle["best_profit_native"]:
                                best_cycle["has_positive_profit"] = True
                                best_cycle["best_profit_native"] = profit
                                best_cycle["best_amount_in"] = amt_in
                                best_cycle["best_amount_out"] = out2
                                best_cycle["start_token_index"] = 1
                                best_cycle["start_pool_index"] = p_in_idx
                                best_cycle["fraction_of_bound"] = frac

    return best_cycle


def run_finite_bounds_analysis(
    basis_path: Path,
    endstates_path: Path,
    proof_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    执行全量数据回溯分析。
    """
    if not basis_path.exists():
        raise FileNotFoundError(f"basis_file_not_found: {basis_path}")
    if not endstates_path.exists():
        raise FileNotFoundError(f"endstates_file_not_found: {endstates_path}")

    # 1. 检查是否存在 Fresh Liquidity Proof
    # Primary: a file existing cannot authenticate liquidity or executable EV.
    fresh_proof_available = False
    proof_status_reason = (
        "PROOF_FILE_VERIFIED"
        if fresh_proof_available
        else "MISSING_FRESH_LIQUIDITY_PROOF: supplied snap liquidity came from Swap ONLY and Mint/Burn weren't applied is UNVERIFIED"
    )

    basis: Dict[str, Dict[str, Any]] = {}
    for line in basis_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("type") == "incumbent":
            basis[row["tx_hash"]] = row

    counts: Counter = Counter()
    reasons_unknown: Counter = Counter()
    cohort_groups: Dict[Tuple[int, Tuple[str, str]], List[Dict[str, Any]]] = defaultdict(list)
    classified_records: List[Dict[str, Any]] = []

    # 遍历 endstates
    for line in endstates_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        tx_hash = item["tx_hash"]
        if tx_hash not in basis:
            continue
        r = basis[tx_hash]
        ps = list(r.get("pool_details", {}).keys())

        if len(ps) != 2:
            counts["UNKNOWN"] += 1
            reasons_unknown["NOT_EXACTLY_TWO_POOLS"] += 1
            continue

        pair = tuple(sorted([r["pool_details"][ps[0]]["token0"], r["pool_details"][ps[0]]["token1"]]))
        cohort_key = (r["block_number"], pair)
        cohort_groups[cohort_key].append({"tx_hash": tx_hash})

        st0 = item["pool_states"][ps[0]].get("end_prev_block")
        st1 = item["pool_states"][ps[1]].get("end_prev_block")

        if not st0 or not st1:
            counts["UNKNOWN"] += 1
            reasons_unknown["MISSING_END_PREV_STATE"] += 1
            continue

        m0 = r["pool_details"][ps[0]]
        m1 = r["pool_details"][ps[1]]

        fee0 = m0.get("fee")
        fee1 = m1.get("fee")
        if not (isinstance(fee0, int) and 0 <= fee0 < 1000000 and isinstance(fee1, int) and 0 <= fee1 < 1000000):
            counts["UNKNOWN"] += 1
            reasons_unknown["INVALID_FEE_RANGE"] += 1
            continue

        ts0 = m0.get("tickSpacing") or STANDARD_V3_FEE_TO_TICKSPACING.get(fee0)
        ts1 = m1.get("tickSpacing") or STANDARD_V3_FEE_TO_TICKSPACING.get(fee1)

        if not ts0 or not ts1:
            counts["UNKNOWN"] += 1
            reasons_unknown["TICK_SPACING_UNKNOWN"] += 1
            continue

        p0_sqrt = int(st0.get("sqrtPriceX96") or 0)
        p1_sqrt = int(st1.get('sqrtPriceX96') or 0)
        L0 = int(st0.get("liquidity") or 0)
        L1 = int(st1.get("liquidity") or 0)
        tick0 = st0.get("tick")
        tick1 = st1.get("tick")

        if p0_sqrt <= 0 or p1_sqrt <= 0 or L0 <= 0 or L1 <= 0 or tick0 is None or tick1 is None:
            counts["UNKNOWN"] += 1
            reasons_unknown["ZERO_LIQUIDITY_OR_INVALID_SLOT0"] += 1
            continue

        # 边际无穷小检验 (T007a 准则)
        q0 = Fraction(p0_sqrt**2, 1 << 192)
        q0 = q0 if m0["token0"] == pair[0] else 1 / q0
        q1 = Fraction(p1_sqrt**2, 1 << 192)
        q1 = q1 if m1["token0"] == pair[0] else 1 / q1
        fee_fac = Fraction(1000000 - fee0, 1000000) * Fraction(1000000 - fee1, 1000000)
        passed_infinitesimal = (max(q0, q1) / min(q0, q1) * fee_fac > 1)

        if not passed_infinitesimal:
            counts["INFINITESIMAL_DIAGNOSTIC_FAILED"] += 1
            continue

        counts["INFINITESIMAL_DIAGNOSTIC_PASSED"] += 1

        # 执行两池有限边界模拟
        eval_res = evaluate_two_pool_cycle_bounded(
            p0_sqrt, L0, tick0, ts0, fee0,
            p1_sqrt, L1, tick1, ts1, fee1,
        )

        rec = {
            "tx_hash": tx_hash,
            "block_number": r["block_number"],
            "pair": list(pair),
            "infinitesimal_passed": True,
            "finite_profit_positive": eval_res["has_positive_profit"],
            "best_profit_native": eval_res["best_profit_native"],
            "best_amount_in": eval_res["best_amount_in"],
            "start_token_index": eval_res["start_token_index"],
            "start_pool_index": eval_res["start_pool_index"],
            "fraction_of_bound": eval_res["fraction_of_bound"],
            "usd_profit": None,  # 规则要求：USD null unless actual price source
        }

        if eval_res["has_positive_profit"]:
            counts["FINITE_POSITIVE_PROFIT"] += 1
        else:
            counts["FINITE_NON_POSITIVE_PROFIT"] += 1

        classified_records.append(rec)

    # 统计数据队列 (cohorts)
    total_cohorts = len(cohort_groups)
    duplicate_cohorts = sum(1 for v in cohort_groups.values() if len(v) > 1)
    single_cohorts = total_cohorts - duplicate_cohorts

    # 判据退化检查 (DEGENERATE Check)
    # 当分母为 0 或某个层级样本量过小 (n < 5) 时标记 DEGENERATE
    evaluated_total = counts["INFINITESIMAL_DIAGNOSTIC_PASSED"]
    positive_count = counts["FINITE_POSITIVE_PROFIT"]
    non_positive_count = counts["FINITE_NON_POSITIVE_PROFIT"]

    is_degenerate = evaluated_total < 5
    degenerate_reason = (
        f"DEGENERATE: evaluated_total ({evaluated_total}) < 5"
        if is_degenerate
        else "NONE: sample size sufficient"
    )

    fraction_positive = (
        Fraction(positive_count, evaluated_total) if evaluated_total > 0 else Fraction(0, 1)
    )
    float_rate = float(fraction_positive)

    # 动态拼装假说结论句（严禁预写死，随数据翻转）
    if is_degenerate:
        hypothesis_verdict = (
            f"VERDICT_EXCLUDED_DEGENERATE: evaluated sample count {evaluated_total} is insufficient for conclusion"
        )
    elif positive_count == evaluated_total:
        hypothesis_verdict = (
            f"VERDICT_AFFIRMATIVE_FULL: all {positive_count}/{evaluated_total} (100.0%) fee-adjusted infinitesimal "
            f"passed opportunities yielded positive finite profit within nearest tick boundary"
        )
    elif positive_count > 0:
        hypothesis_verdict = (
            f"VERDICT_AFFIRMATIVE_PARTIAL: {positive_count}/{evaluated_total} ({float_rate:.6f}) yielded positive "
            f"finite profit, while {non_positive_count}/{evaluated_total} ({1.0 - float_rate:.6f}) yielded non-positive profit"
        )
    else:
        hypothesis_verdict = (
            f"VERDICT_NEGATIVE: 0/{evaluated_total} (0.0%) yielded positive finite profit under nearest tick boundary constraint"
        )

    # 组装最终结果报告
    total_primary_rows = counts["UNKNOWN"] + counts["INFINITESIMAL_DIAGNOSTIC_FAILED"] + counts["INFINITESIMAL_DIAGNOSTIC_PASSED"]
    output = {
        "hypothesis": "fee-adjusted infinitesimal diagnostic implies positive finite-size profit without crossing nearest tick spacing boundary",
        "verdict_assembled": hypothesis_verdict,
        "actual_finite_ev_status": "UNKNOWN" if not fresh_proof_available else "VERIFIED",
        "actual_finite_ev_reason": proof_status_reason,
        "is_degenerate": is_degenerate,
        "degenerate_reason": degenerate_reason,
        "metrics": {
            "total_incumbent_basis": len(basis),
            "total_evaluated_endstates": total_primary_rows,
            "unknown_status_count": counts["UNKNOWN"],
            "unknown_reasons": dict(reasons_unknown),
            "infinitesimal_failed_count": counts["INFINITESIMAL_DIAGNOSTIC_FAILED"],
            "infinitesimal_passed_count": counts["INFINITESIMAL_DIAGNOSTIC_PASSED"],
            "finite_positive_profit_count": counts["FINITE_POSITIVE_PROFIT"],
            "finite_non_positive_profit_count": counts["FINITE_NON_POSITIVE_PROFIT"],
            "positive_profit_fraction_exact": f"{fraction_positive.numerator}/{fraction_positive.denominator}",
            "positive_profit_fraction_float": float_rate,
        },
        "cohort_analysis": {
            "unique_block_pair_cohorts": total_cohorts,
            "duplicate_cohorts_count": duplicate_cohorts,
            "single_cohorts_count": single_cohorts,
            "independence_note": (
                f"Cohort total={total_cohorts}; {duplicate_cohorts} cohorts have multiple txs. "
                "Transactions within the same block and token pair share state and are NOT independent opportunities."
            ),
        },
        "capital_and_capturability_boundary": {
            "theoretical_amount_bound_nature": "Theoretical upper bound based purely on tick geometry and liquidity depth",
            "wallet_capital_nature": "Unconstrained in model; actual execution is bounded by bot inventory",
            "our_capturability": "UNKNOWN: not realized profit nor our $/h; no private routing priority assumed",
            "usd_conversion": "null (no live external price feed supplied; values preserved in native units only)",
        },
        "sample_records_head": classified_records[:10],
    }

    return output


def main() -> None:
    parser = argparse.ArgumentParser(description="T008a Finite Bounds Engine")
    parser.add_argument(
        "--basis-path",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl"),
        help="Path to T005_basis.jsonl",
    )
    parser.add_argument(
        "--endstates-path",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl"),
        help="Path to T007_endstates.jsonl",
    )
    parser.add_argument(
        "--proof-path",
        type=Path,
        default=None,
        help="Optional fresh liquidity proof path",
    )
    parser.add_argument(
        "--output-json",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008a_finite_bounds.json"),
        help="Output JSON path",
    )

    args = parser.parse_args()
    res = run_finite_bounds_analysis(args.basis_path, args.endstates_path, args.proof_path)

    # 写入 JSON 输出
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Analysis complete. Result saved to {args.output_json}")
    print(f"Verdict: {res['verdict_assembled']}")
    print(f"Metrics: {json.dumps(res['metrics'], indent=2)}")


if __name__ == "__main__":
    main()
