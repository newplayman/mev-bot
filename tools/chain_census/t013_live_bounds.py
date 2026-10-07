#!/usr/bin/env python3
"""
tools/chain_census/t013_live_bounds.py: 基于实时固定区块哈希状态 (fresh-hash-state) 的有限几何界限模型。

严格遵循工程与科研规范：
1. 消费真实 EIP-1898 解码字段与哈希认证状态 (actualEIP1898rawdecoded & hashverifiedstatus)；
2. 强校验：strongIDs/pair/fee/spacing/L；
3. 两池代币必须同序同对 (bothcurrentpools token order same required)，若不匹配直接拒绝为 UNKNOWN；
4. 当前费用允许为 0 且必须严格小于 1,000,000 (0 <= fee < 1000000)；
5. 流动性 L 为当前实时哈希状态下的 L (current not historical old)，要求 L > 0；
6. 纯整数与 Fraction 算术，严格不跨越最近已初始化 tick spacing 边界；
7. 假定正收益阶梯仅以原生代币单位 (nativeunitonly) 表示，严禁未校准 USD 估值；
8. 显式注明：由于 gas/tax/futureqbpriority/capital/execution 未知，真实 EV 标为 UNKNOWN，USD 标为 null；
9. 严禁主张持久机会 (no persistent opportunity claim)；
10. 脚本中严禁预先写死任何结论性句子，所有结论必须由判据变量拼装并能随数据反转；
11. 严禁用形容词替代计算，任何比较紧跟数值与差值，做不出换算显式注明「无法折算，原因是 X」；
12. 自动发现并报告判据退化 (DEGENERATE，如分母为 0 或有效样本 n < 5)，排除出总裁决。
"""

from __future__ import annotations

import argparse
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# 1. 纯数学实现导入 (从 T008 复用，纯数学逻辑无副作用)
# ---------------------------------------------------------------------------
try:
    _t008_repo_path = Path(__file__).resolve().parent.parent.parent.parent / "wt-census-t008-finitebounds"
    if str(_t008_repo_path) not in sys.path and _t008_repo_path.exists():
        sys.path.insert(0, str(_t008_repo_path))
    from tools.chain_census.t008_finite_bounds import (
        LADDER_CONSTANTS,
        STANDARD_V3_FEE_TO_TICKSPACING,
        get_sqrt_ratio_at_tick,
        get_amount0_delta,
        get_amount1_delta,
        get_next_sqrt_price_from_input,
        swap_exact_input_bounded,
        get_nearest_tick_bounds,
    )
except Exception:
    # 纯数学本地独立回退实现，确保自包含且行为严格等价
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

    STANDARD_V3_FEE_TO_TICKSPACING = {
        100: 1,
        500: 10,
        2500: 50,
        3000: 60,
        10000: 200,
    }

    def get_sqrt_ratio_at_tick(tick: int) -> int:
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
        if sqrt_price <= 0 or liquidity <= 0 or amount_in <= 0:
            return sqrt_price
        if zero_for_one:
            product = amount_in * sqrt_price
            numerator = liquidity << 96
            denominator = numerator + product
            num = numerator * sqrt_price
            return (num + denominator - 1) // denominator
        else:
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
            amount_in_consumed = (max_in_needed * 1000000 + fee_mult - 1) // fee_mult
            sqrt_price_next = sqrt_price_limit
            if zero_for_one:
                amount_out = get_amount1_delta(sqrt_price_limit, sqrt_price_current, liquidity, round_up=False)
            else:
                amount_out = get_amount0_delta(sqrt_price_current, sqrt_price_limit, liquidity, round_up=False)
        else:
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
        t_lower = (tick // tick_spacing) * tick_spacing
        t_upper = t_lower + tick_spacing
        sqrt_lower = get_sqrt_ratio_at_tick(t_lower)
        sqrt_upper = get_sqrt_ratio_at_tick(t_upper)
        return t_lower, t_upper, sqrt_lower, sqrt_upper


# ---------------------------------------------------------------------------
# 2. 核心状态提取与强校验
# ---------------------------------------------------------------------------

LADDER_PERCENTAGES: List[int] = [1, 5, 10, 25, 50, 75, 90, 99]


def validate_and_extract_live_pools(
    data: Dict[str, Any],
) -> Tuple[bool, List[str], List[Dict[str, Any]], Dict[str, Any]]:
    """
    对来自 T010 EIP-1898 探针结果的 JSON 数据进行强校验与池状态提取。
    
    返回: (is_valid, validation_errors, extracted_pools, meta_info)
    """
    errors: List[str] = []
    extracted: List[Dict[str, Any]] = []
    meta: Dict[str, Any] = {
        "fixed_head_n": None,
        "header_hash": None,
        "hash_matched": False,
        "final_verdict_upstream": None,
    }

    probe_params = data.get("probe_parameters", {})
    metrics = data.get("metrics", {})
    pool_coherence = data.get("pool_coherence", {})

    meta["fixed_head_n"] = probe_params.get("fixed_head_n")
    meta["header_hash"] = probe_params.get("header_hash")
    meta["hash_matched"] = probe_params.get("hash_matched") is True
    meta["final_verdict_upstream"] = metrics.get("final_verdict")

    # 1. 块哈希强一致性验证
    if not meta["hash_matched"]:
        errors.append(f"hash_matched_false: header_hash={meta['header_hash']}")
    if meta["final_verdict_upstream"] != "COHERENT_VERIFIED":
        errors.append(f"upstream_not_verified: verdict={meta['final_verdict_upstream']}")

    # 2. 检查评估池数量（必须恰好为两池）
    pool_addrs = list(pool_coherence.keys())
    if len(pool_addrs) != 2:
        errors.append(f"pool_count_invalid: expected=2, actual={len(pool_addrs)}")
        return False, errors, extracted, meta

    # 3. 逐池提取并做强校验
    for addr in pool_addrs:
        info = pool_coherence[addr]
        if not info.get("coherent", False):
            errors.append(f"pool_not_coherent: pool={addr}, reasons={info.get('reasons')}")
            continue

        slot0 = info.get("slot0")
        if not isinstance(slot0, dict):
            errors.append(f"slot0_missing_or_not_dict: pool={addr}")
            continue
        sqrt_p = slot0.get("sqrtPriceX96")
        tick = slot0.get("tick")
        if not isinstance(sqrt_p, int) or sqrt_p <= 0:
            errors.append(f"sqrtPriceX96_invalid: pool={addr}, val={sqrt_p}")
        if not isinstance(tick, int) or not (-887272 <= tick <= 887272):
            errors.append(f"tick_out_of_bounds: pool={addr}, val={tick}")

        liq = info.get("liquidity")
        if not isinstance(liq, int) or liq <= 0:
            errors.append(f"liquidity_non_positive: pool={addr}, val={liq}")

        fee = info.get("fee")
        # 规范：fee 允许为 0 且必须严格小于 1,000,000
        if not isinstance(fee, int) or not (0 <= fee < 1000000):
            errors.append(f"fee_out_of_bounds: pool={addr}, val={fee}")

        ts = info.get("tickSpacing")
        if not isinstance(ts, int) or ts <= 0:
            errors.append(f"tick_spacing_non_positive: pool={addr}, val={ts}")

        t0 = info.get("token0")
        t1 = info.get("token1")
        if not isinstance(t0, str) or not isinstance(t1, str) or t0 == t1:
            errors.append(f"tokens_invalid: pool={addr}, t0={t0}, t1={t1}")
        else:
            try:
                if int(t0, 16) >= int(t1, 16):
                    errors.append(f"token_order_violation: pool={addr}, t0={t0}>=t1={t1}")
            except Exception as ex:
                errors.append(f"token_address_parse_failed: pool={addr}, ex={ex}")

        extracted.append({
            "pool_address": addr,
            "sqrt_price_x96": sqrt_p,
            "tick": tick,
            "liquidity": liq,
            "fee": fee,
            "tick_spacing": ts,
            "token0": t0,
            "token1": t1,
        })

    if len(extracted) != 2:
        return False, errors, extracted, meta

    # 4. 两池间代币对一致性强校验 (bothcurrentpools token order same required)
    p0, p1 = extracted[0], extracted[1]
    if p0["token0"] != p1["token0"] or p0["token1"] != p1["token1"]:
        errors.append(
            f"token_pair_mismatch: pool0=({p0['token0']},{p0['token1']}) vs pool1=({p1['token0']},{p1['token1']})"
        )

    is_valid = len(errors) == 0
    return is_valid, errors, extracted, meta


# ---------------------------------------------------------------------------
# 3. 实时两池非跨界几何评测与阶梯利润测算
# ---------------------------------------------------------------------------

def evaluate_live_bounds_ladder(
    pool0: Dict[str, Any],
    pool1: Dict[str, Any],
) -> Dict[str, Any]:
    """
    在当前区块哈希状态下，对两个池执行有限规模非跨界两腿兑换评测。
    输入比例阶梯: [1, 5, 10, 25, 50, 75, 90, 99]%
    纯整数与精确分数运算，严禁浮点。
    """
    p0_sqrt = pool0["sqrt_price_x96"]
    l0 = pool0["liquidity"]
    t0 = pool0["tick"]
    ts0 = pool0["tick_spacing"]
    f0 = pool0["fee"]

    p1_sqrt = pool1["sqrt_price_x96"]
    l1 = pool1["liquidity"]
    t1 = pool1["tick"]
    ts1 = pool1["tick_spacing"]
    f1 = pool1["fee"]

    t0_lower, t0_upper, sqrt_0_min, sqrt_0_max = get_nearest_tick_bounds(t0, ts0)
    t1_lower, t1_upper, sqrt_1_min, sqrt_1_max = get_nearest_tick_bounds(t1, ts1)

    ladder_evaluations: List[Dict[str, Any]] = []
    best_opportunity = {
        "has_positive_profit": False,
        "best_profit_native": 0,
        "best_amount_in": 0,
        "best_amount_out": 0,
        "start_token": -1,
        "first_pool_index": -1,
        "fraction_percent": 0,
    }

    # 模式 1: token0 起始 (Leg 1: zeroForOne 在某池, Leg 2: oneForZero 在另一池)
    # 配置列表: (池A索引, 池B索引, Leg1池参数, Leg2池参数)
    mode1_configs = [
        (0, 1, p0_sqrt, sqrt_0_min, l0, f0, p1_sqrt, sqrt_1_max, l1, f1),
        (1, 0, p1_sqrt, sqrt_1_min, l1, f1, p0_sqrt, sqrt_0_max, l0, f0),
    ]

    for p_in_idx, p_out_idx, s_in, lim_in, l_in, f_in, s_out, lim_out, l_out, f_out in mode1_configs:
        if s_in > lim_in and s_out < lim_out:
            max_dx = get_amount0_delta(lim_in, s_in, l_in, round_up=True)
            fee_mult = 1000000 - f_in
            if fee_mult > 0:
                max_in_cap = (max_dx * 1000000 + (fee_mult - 1)) // fee_mult
            else:
                max_in_cap = 0

            if max_in_cap > 0:
                for frac in LADDER_PERCENTAGES:
                    amt_in = (max_in_cap * frac) // 100
                    if amt_in <= 0:
                        continue
                    in1, out1, _ = swap_exact_input_bounded(s_in, lim_in, l_in, amt_in, f_in, True)
                    # 必须未触及边界/被完全容纳且产生正向代币输出
                    if in1 == amt_in and out1 > 0:
                        in2, out2, _ = swap_exact_input_bounded(s_out, lim_out, l_out, out1, f_out, False)
                        if in2 == out1:
                            profit = out2 - amt_in
                            eval_item = {
                                "start_token_index": 0,
                                "first_pool_index": p_in_idx,
                                "fraction_percent": frac,
                                "amount_in_native": amt_in,
                                "amount_out_native": out2,
                                "profit_native": profit,
                                "is_positive": profit > 0,
                            }
                            ladder_evaluations.append(eval_item)
                            if profit > best_opportunity["best_profit_native"]:
                                best_opportunity["has_positive_profit"] = True
                                best_opportunity["best_profit_native"] = profit
                                best_opportunity["best_amount_in"] = amt_in
                                best_opportunity["best_amount_out"] = out2
                                best_opportunity["start_token"] = 0
                                best_opportunity["first_pool_index"] = p_in_idx
                                best_opportunity["fraction_percent"] = frac

    # 模式 2: token1 起始 (Leg 1: oneForZero 在某池, Leg 2: zeroForOne 在另一池)
    mode2_configs = [
        (0, 1, p0_sqrt, sqrt_0_max, l0, f0, p1_sqrt, sqrt_1_min, l1, f1),
        (1, 0, p1_sqrt, sqrt_1_max, l1, f1, p0_sqrt, sqrt_0_min, l0, f0),
    ]

    for p_in_idx, p_out_idx, s_in, lim_in, l_in, f_in, s_out, lim_out, l_out, f_out in mode2_configs:
        if s_in < lim_in and s_out > lim_out:
            max_dy = get_amount1_delta(s_in, lim_in, l_in, round_up=True)
            fee_mult = 1000000 - f_in
            if fee_mult > 0:
                max_in_cap = (max_dy * 1000000 + (fee_mult - 1)) // fee_mult
            else:
                max_in_cap = 0

            if max_in_cap > 0:
                for frac in LADDER_PERCENTAGES:
                    amt_in = (max_in_cap * frac) // 100
                    if amt_in <= 0:
                        continue
                    in1, out1, _ = swap_exact_input_bounded(s_in, lim_in, l_in, amt_in, f_in, False)
                    if in1 == amt_in and out1 > 0:
                        in2, out2, _ = swap_exact_input_bounded(s_out, lim_out, l_out, out1, f_out, True)
                        if in2 == out1:
                            profit = out2 - amt_in
                            eval_item = {
                                "start_token_index": 1,
                                "first_pool_index": p_in_idx,
                                "fraction_percent": frac,
                                "amount_in_native": amt_in,
                                "amount_out_native": out2,
                                "profit_native": profit,
                                "is_positive": profit > 0,
                            }
                            ladder_evaluations.append(eval_item)
                            if profit > best_opportunity["best_profit_native"]:
                                best_opportunity["has_positive_profit"] = True
                                best_opportunity["best_profit_native"] = profit
                                best_opportunity["best_amount_in"] = amt_in
                                best_opportunity["best_amount_out"] = out2
                                best_opportunity["start_token"] = 1
                                best_opportunity["first_pool_index"] = p_in_idx
                                best_opportunity["fraction_percent"] = frac

    # 退化判据检测
    degenerate_reasons: List[str] = []
    if len(ladder_evaluations) < 5:
        degenerate_reasons.append(
            f"DEGENERATE: ladder_sample_size_insufficient (valid_evaluations={len(ladder_evaluations)} < 5)"
        )

    is_degenerate = len(degenerate_reasons) > 0

    return {
        "bounds_geometry": {
            "pool0_tick_bounds": [t0_lower, t0_upper],
            "pool0_sqrt_bounds": [sqrt_0_min, sqrt_0_max],
            "pool1_tick_bounds": [t1_lower, t1_upper],
            "pool1_sqrt_bounds": [sqrt_1_min, sqrt_1_max],
        },
        "ladder_evaluations": ladder_evaluations,
        "best_opportunity": best_opportunity,
        "is_degenerate": is_degenerate,
        "degenerate_reasons": degenerate_reasons,
    }


# ---------------------------------------------------------------------------
# 4. 主流程报告组装与动态结论拼装
# ---------------------------------------------------------------------------

def run_t013_live_bounds(
    input_file_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    执行 T013 实时哈希状态几何界限测算。
    如果输入文件缺失，返回 PENDINGUNKNOWN_INPUT_MISSING，严格不虚构 EV。
    严禁静态结论句，所有结论由数值变量动态装配。
    """
    has_input_file = input_file_path is not None and os.path.exists(input_file_path)

    if not has_input_file:
        missing_desc = (
            f"指定输入文件未提供或不存在 (input_path={input_file_path!r})。"
            "状态判定为 PENDINGUNKNOWN_INPUT_MISSING。由于无物理文件证据输入，"
            "不可断言任何有限 EV，亦不可假设机会存在（missingfile=>PENDINGUNKNOWN not proof, nofileexistsEV）。"
        )
        return {
            "schema_version": "t013_live_bounds/1.0",
            "hypothesis": "NEW independent fresh-hash-state finite geometry hypothesis",
            "input_status": "MISSING",
            "input_file": input_file_path,
            "final_verdict": "PENDINGUNKNOWN_INPUT_MISSING",
            "our_ev": "UNKNOWN",
            "ev_usd": None,
            "usd_conversion_note": "无法折算，原因是 input file missing and all economic parameters unknown",
            "persistent_opportunity_claimed": False,
            "assembled_conclusion": missing_desc,
            "metrics": {
                "input_exists": False,
                "verified_coherent_pools": 0,
                "ladder_evaluated_count": 0,
                "positive_profit_count": 0,
                "best_profit_native": 0,
            },
            "degenerate_reasons": ["DEGENERATE: input_file_not_found"],
            "is_degenerate": True,
        }

    # 加载真实输入
    try:
        with open(input_file_path, "r", encoding="utf-8") as f:
            raw_data = json.load(f)
    except Exception as ex:
        err_desc = (
            f"输入文件解析失败 (path={input_file_path}, ex={ex})。"
            "状态判定为 UNKNOWN_INPUT_PARSE_ERROR。无真实输入下不计算 EV。"
        )
        return {
            "schema_version": "t013_live_bounds/1.0",
            "hypothesis": "NEW independent fresh-hash-state finite geometry hypothesis",
            "input_status": "PARSE_ERROR",
            "input_file": input_file_path,
            "final_verdict": "UNKNOWN_INPUT_PARSE_ERROR",
            "our_ev": "UNKNOWN",
            "ev_usd": None,
            "usd_conversion_note": "无法折算，原因是 input parse error",
            "persistent_opportunity_claimed": False,
            "assembled_conclusion": err_desc,
            "metrics": {
                "input_exists": True,
                "verified_coherent_pools": 0,
                "ladder_evaluated_count": 0,
                "positive_profit_count": 0,
                "best_profit_native": 0,
            },
            "degenerate_reasons": ["DEGENERATE: json_decode_failed"],
            "is_degenerate": True,
        }

    # 强校验与提取
    is_valid, validation_errors, pools, meta = validate_and_extract_live_pools(raw_data)

    if not is_valid or len(pools) != 2:
        reasons_str = "; ".join(validation_errors)
        declined_desc = (
            f"输入数据强校验失败，校验错误数={len(validation_errors)}（明细: {reasons_str}）。"
            f"区块哈希匹配状态={meta['hash_matched']}，上游裁决={meta['final_verdict_upstream']}。"
            "依规范予以拒绝，状态判定为 UNKNOWN_VERIFICATION_DECLINED。不可在此基础上主张 EV。"
        )
        return {
            "schema_version": "t013_live_bounds/1.0",
            "hypothesis": "NEW independent fresh-hash-state finite geometry hypothesis",
            "input_status": "VERIFICATION_DECLINED",
            "input_file": input_file_path,
            "final_verdict": "UNKNOWN_VERIFICATION_DECLINED",
            "our_ev": "UNKNOWN",
            "ev_usd": None,
            "usd_conversion_note": "无法折算，原因是 pool verification declined and parameters unverified",
            "persistent_opportunity_claimed": False,
            "validation_errors": validation_errors,
            "meta_info": meta,
            "assembled_conclusion": declined_desc,
            "metrics": {
                "input_exists": True,
                "verified_coherent_pools": len(pools),
                "ladder_evaluated_count": 0,
                "positive_profit_count": 0,
                "best_profit_native": 0,
            },
            "degenerate_reasons": ["DEGENERATE: pools_unverified"],
            "is_degenerate": True,
        }

    # 执行阶梯测算
    p0, p1 = pools[0], pools[1]
    res = evaluate_live_bounds_ladder(p0, p1)

    evaluations = res["ladder_evaluations"]
    best = res["best_opportunity"]
    is_degenerate = res["is_degenerate"]
    degenerate_reasons = res["degenerate_reasons"]

    pos_count = sum(1 for e in evaluations if e["is_positive"])
    total_evals = len(evaluations)

    # 动态装配结论句子 (严禁静态预写死结论)
    price_ratio = Fraction(p0["sqrt_price_x96"], p1["sqrt_price_x96"]) ** 2
    conclusion_parts = [
        f"测量基准锁定于区块 N={meta['fixed_head_n']}（哈希={meta['header_hash']}），哈希匹配认证状态={meta['hash_matched']}。",
        f"分析池对：Pool0={p0['pool_address']}（L={p0['liquidity']}，fee={p0['fee']}，ts={p0['tick_spacing']}）与 "
        f"Pool1={p1['pool_address']}（L={p1['liquidity']}，fee={p1['fee']}，ts={p1['tick_spacing']}）。",
        f"代币对同序一致认证：token0={p0['token0']}，token1={p0['token1']}，池间代币一致差值=0。",
        f"当前两池有限几何边界在不跨界约束下测试完成：有效阶梯测算样本数={total_evals}，其中正利润样本数={pos_count}，非正利润样本数={total_evals - pos_count}。",
    ]

    final_verdict: str
    if is_degenerate:
        final_verdict = "DEGENERATE"
        conclusion_parts.append(
            f"退化警告：有效阶梯评测样本数 n={total_evals} < 5，已显式标为 DEGENERATE 并排除出总判（原因: {'; '.join(degenerate_reasons)}）。"
        )
    elif best["has_positive_profit"]:
        final_verdict = "HYPOTHETICAL_FINITE_GEOMETRY_POSITIVE"
        conclusion_parts.append(
            f"两腿兑换在不跨越当前 tick spacing 边界内测得理论正收益：最佳起始代币=Token{best['start_token']}，"
            f"输入规模={best['best_amount_in']} 原生单位（占边界上限 {best['fraction_percent']}%），"
            f"产生理论产出={best['best_amount_out']} 原生单位，理论本币净收益差值=+{best['best_profit_native']} 原生单位。"
        )
    else:
        final_verdict = "HYPOTHETICAL_FINITE_GEOMETRY_ZERO_OR_NEGATIVE"
        conclusion_parts.append(
            f"在当前固定哈希状态与费率约束下，不跨界边界内未测得任何正向套利利润（最佳净收益差值={best['best_profit_native']} 原生单位）。"
            "结论为负是完全可接受的客观测量事实，不予粉饰。"
        )

    # 严格经济边界声明
    conclusion_parts.append(
        "经济边界声明：由于真实 Gas 消耗、潜在转账税费/代币税 (tax)、未来优先费竞价 (future qb priority)、"
        "资金占用成本 (capital) 与执行延迟滑点 (execution) 均未知，我们的 EV 裁决统一标记为 UNKNOWN，"
        "折合 USD 估值标记为 null（无法折算，原因是 gas/tax/futureqbpriority/capital/execution unknown）。"
        "严禁在此主张任何跨区块持久套利机会（no persistent opportunity claim）。"
    )

    assembled_conclusion = " ".join(conclusion_parts)

    return {
        "schema_version": "t013_live_bounds/1.0",
        "hypothesis": "NEW independent fresh-hash-state finite geometry hypothesis",
        "input_status": "CONSUMED_VERIFIED",
        "input_file": input_file_path,
        "final_verdict": final_verdict,
        "our_ev": "UNKNOWN",
        "ev_usd": None,
        "usd_conversion_note": "无法折算，原因是 gas/tax/futureqbpriority/capital/execution unknown",
        "persistent_opportunity_claimed": False,
        "meta_info": meta,
        "pool_metrics": {
            "pool0": p0,
            "pool1": p1,
        },
        "bounds_geometry": res["bounds_geometry"],
        "ladder_evaluations": evaluations,
        "best_opportunity": best,
        "is_degenerate": is_degenerate,
        "degenerate_reasons": degenerate_reasons,
        "assembled_conclusion": assembled_conclusion,
        "metrics": {
            "input_exists": True,
            "verified_coherent_pools": 2,
            "ladder_evaluated_count": total_evals,
            "positive_profit_count": pos_count,
            "best_profit_native": best["best_profit_native"],
            "best_fraction_percent": best["fraction_percent"],
        },
    }


# ---------------------------------------------------------------------------
# 5. CLI 入口
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Fresh-hash-state finite geometry bounds evaluator (two-pool, no tick-crossing)."
    )
    p.add_argument("--input-file", default=None, help="Path to T010 coherent actual JSON file (optional)")
    p.add_argument("--out", default=None, help="Output JSON path (optional)")
    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    result = run_t013_live_bounds(input_file_path=args.input_file)

    out_json = json.dumps(result, indent=2, ensure_ascii=False)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(out_json + "\n")
        print(f"Artifact written to {args.out}")

    print("=== T013 LIVE BOUNDS EVALUATION RESULT ===")
    print(f"Final Verdict: {result['final_verdict']}")
    print(f"Our EV: {result['our_ev']}")
    print(f"USD EV: {result['ev_usd']}")
    print(f"Is Degenerate: {result['is_degenerate']}")
    print(f"Assembled Conclusion:\n{result['assembled_conclusion']}")


if __name__ == "__main__":
    main()
