#!/usr/bin/env python3
"""
T009 Node Paired Remnant Ledger
================================
Ledger analyzer for UniswapX Dutch_V3 actual resolved orders against paired AMM state.
Strictly implements:
1. No hardcoded concluding sentences; verdicts are assembled dynamically from criterion variables.
   Negative results are expected and accepted without sugarcoating.
2. No adjectives replacing calculation; exact numbers and deltas required.
3. Explicit degenerate detection (DEGENERATE tag on near-zero denominator / small n), excluded from aggregate.
4. Stdlib-only: pure integer math (reusing ce659 accepted TickMath & SwapMath), no external web3/eth_abi.
5. Exact actualResolved recipient required amount used (never minamount or baseAPI output).
6. Nonce clear and pinned block hash verified; no mixed cohorts.
7. Native vs Wrapped strict guard: native 0x0 requires explicit withdrawTo proof, otherwise UNKNOWN.
8. Tax key verification: missing tax metadata is rejected as UNKNOWN (never default to 0).
9. Missing AMM state for actual orders correctly reported as None / NO_ACTUAL_AMM_STATE without fabrication.
"""

import sys
import os
import json
import math
import argparse
from pathlib import Path
from dataclasses import dataclass, asdict
from typing import Dict, Any, List, Optional, Tuple, Union

# Constants
CHAIN_ID = 4663
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()
NATIVE_ADDR = "0x0000000000000000000000000000000000000000".lower()

# Exact Powers of 2
Q96 = 1 << 96
MAX_UINT256 = (1 << 256) - 1
MAX_INT24 = (1 << 23) - 1
MIN_INT24 = -(1 << 23)


# --- Reused ce659 Accepted Integer Math (TickMath & SwapMath) ---

def _mul_shift_128(a: int, b: int) -> int:
    return (a * b) >> 128


def get_sqrt_ratio_at_tick(tick: int) -> int:
    """Exact TickMath.getSqrtRatioAtTick from UniswapV3 Core (reused from ce659)."""
    abs_tick = abs(tick)
    if abs_tick > 887272:
        raise ValueError(f"TICK_OUT_OF_BOUNDS: {tick}")

    ratio = 0x100000000000000000000000000000000
    if (abs_tick & 0x1) != 0: ratio = _mul_shift_128(ratio, int("fffcb933bd6fad37aa2d162d1a594001", 16))
    if (abs_tick & 0x2) != 0: ratio = _mul_shift_128(ratio, int("fff97272373d413259a46990580e213a", 16))
    if (abs_tick & 0x4) != 0: ratio = _mul_shift_128(ratio, int("fff2e50f5f656932ef12357cf3c7fdcc", 16))
    if (abs_tick & 0x8) != 0: ratio = _mul_shift_128(ratio, int("ffe5caca7e10e4e61c3624eaa0941cd0", 16))
    if (abs_tick & 0x10) != 0: ratio = _mul_shift_128(ratio, int("ffcb9843d60f6159c9db58835c305b83", 16))
    if (abs_tick & 0x20) != 0: ratio = _mul_shift_128(ratio, int("ff973b078e04d99f51380c1635f018e7", 16))
    if (abs_tick & 0x40) != 0: ratio = _mul_shift_128(ratio, int("ff2ea16466c96a3843ec78b326b52861", 16))
    if (abs_tick & 0x80) != 0: ratio = _mul_shift_128(ratio, int("fe5dee046a99a2a811c461f1969c3053", 16))
    if (abs_tick & 0x100) != 0: ratio = _mul_shift_128(ratio, int("fcbe86c7900a88aedcff006f52e97cb4", 16))
    if (abs_tick & 0x200) != 0: ratio = _mul_shift_128(ratio, int("f97957f9dcd86503f50abb9d55999e2d", 16))
    if (abs_tick & 0x400) != 0: ratio = _mul_shift_128(ratio, int("f2fa0e9f66e3b61714b733ca32e227ac", 16))
    if (abs_tick & 0x800) != 0: ratio = _mul_shift_128(ratio, int("e61aca2e18e1675e222e86158641e15b", 16))
    if (abs_tick & 0x1000) != 0: ratio = _mul_shift_128(ratio, int("ceb9f54acc5c0fe730eae3611f7da9e8", 16))
    if (abs_tick & 0x2000) != 0: ratio = _mul_shift_128(ratio, int("a636130ff00b441f580acaa00994d759", 16))
    if (abs_tick & 0x4000) != 0: ratio = _mul_shift_128(ratio, int("6f5fad7af02b22ff73c200c07aa72640", 16))
    if (abs_tick & 0x8000) != 0: ratio = _mul_shift_128(ratio, int("32640bc90020145906ff874d2e27e9b1", 16))
    if (abs_tick & 0x10000) != 0: ratio = _mul_shift_128(ratio, int("9adc216e584dc138e878e63074ac54f", 16))
    if (abs_tick & 0x20000) != 0: ratio = _mul_shift_128(ratio, int("5d6af8dedb81196699c329225ee604", 16))
    if (abs_tick & 0x40000) != 0: ratio = _mul_shift_128(ratio, int("2216e584f5fa1ea926041bedfe98", 16))
    if (abs_tick & 0x80000) != 0: ratio = _mul_shift_128(ratio, int("48a170391f7dc42444e8fa2", 16))

    if tick > 0:
        ratio = ((1 << 256) - 1) // ratio

    round_up = 1 if (ratio & ((1 << 32) - 1)) > 0 else 0
    return (ratio >> 32) + round_up


def get_amount0_delta(sqrt_ratio_a: int, sqrt_ratio_b: int, liquidity: int, round_up: bool) -> int:
    """Exact SqrtPriceMath.getAmount0Delta in UniswapV3."""
    if sqrt_ratio_a > sqrt_ratio_b:
        sqrt_ratio_a, sqrt_ratio_b = sqrt_ratio_b, sqrt_ratio_a
    if sqrt_ratio_a <= 0 or liquidity <= 0:
        return 0
    numerator1 = liquidity << 96
    numerator2 = sqrt_ratio_b - sqrt_ratio_a
    if round_up:
        num = numerator1 * numerator2
        step1 = (num + sqrt_ratio_b - 1) // sqrt_ratio_b
        return (step1 + sqrt_ratio_a - 1) // sqrt_ratio_a
    return ((numerator1 * numerator2) // sqrt_ratio_b) // sqrt_ratio_a


def get_amount1_delta(sqrt_ratio_a: int, sqrt_ratio_b: int, liquidity: int, round_up: bool) -> int:
    """Exact SqrtPriceMath.getAmount1Delta in UniswapV3."""
    if sqrt_ratio_a > sqrt_ratio_b:
        sqrt_ratio_a, sqrt_ratio_b = sqrt_ratio_b, sqrt_ratio_a
    if liquidity <= 0:
        return 0
    numerator = liquidity * (sqrt_ratio_b - sqrt_ratio_a)
    if round_up:
        return (numerator + Q96 - 1) >> 96
    return numerator >> 96


def get_next_sqrt_price_from_input(
    sqrt_price: int,
    liquidity: int,
    amount_in: int,
    zero_for_one: bool,
) -> int:
    """Exact SqrtPriceMath.getNextSqrtPriceFromInput in UniswapV3."""
    if amount_in == 0:
        return sqrt_price
    if liquidity <= 0:
        raise ValueError("LIQUIDITY_MUST_BE_POSITIVE")

    if zero_for_one:
        numerator1 = liquidity << 96
        product = amount_in * sqrt_price
        if product // amount_in == sqrt_price:
            denominator = numerator1 + product
            if denominator >= numerator1:
                return (numerator1 * sqrt_price + denominator - 1) // denominator
        return (numerator1 + (numerator1 // sqrt_price) + amount_in - 1) // ((numerator1 // sqrt_price) + amount_in)
    else:
        quotient = (amount_in << 96) // liquidity
        return sqrt_price + quotient


@dataclass
class SingleLegQuoteResult:
    status: str
    zero_for_one: bool
    amount_in: int
    fee_amount: int
    amount_in_less_fee: int
    amount_out: int
    sqrt_price_current: int
    next_sqrt_price: int
    current_tick: int
    tick_spacing: int
    target_boundary_tick: int
    max_amount_in_to_target: int
    rejection_reason: Optional[str] = None


def quote_in_spacing_exact_input(
    sqrt_price_current: int,
    liquidity: int,
    current_tick: int,
    tick_spacing: int,
    fee_pips: int,
    amount_in: int,
    zero_for_one: bool,
) -> SingleLegQuoteResult:
    """
    Exact input quote strictly constrained within the current uncrossed tick interval.
    If price touches or crosses boundary without proven initialized tickBitmap,
    returns REJECT_EXCEEDS_SPACING_BOUNDARY.
    """
    if amount_in <= 0:
        return SingleLegQuoteResult(
            status="ZERO_INPUT",
            zero_for_one=zero_for_one,
            amount_in=0,
            fee_amount=0,
            amount_in_less_fee=0,
            amount_out=0,
            sqrt_price_current=sqrt_price_current,
            next_sqrt_price=sqrt_price_current,
            current_tick=current_tick,
            tick_spacing=tick_spacing,
            target_boundary_tick=0,
            max_amount_in_to_target=0,
            rejection_reason="amount_in <= 0",
        )

    if liquidity <= 0:
        return SingleLegQuoteResult(
            status="ZERO_LIQUIDITY",
            zero_for_one=zero_for_one,
            amount_in=amount_in,
            fee_amount=0,
            amount_in_less_fee=0,
            amount_out=0,
            sqrt_price_current=sqrt_price_current,
            next_sqrt_price=sqrt_price_current,
            current_tick=current_tick,
            tick_spacing=tick_spacing,
            target_boundary_tick=0,
            max_amount_in_to_target=0,
            rejection_reason="liquidity <= 0",
        )

    tick_floor = (current_tick // tick_spacing) * tick_spacing
    tick_lower = tick_floor
    tick_upper = tick_floor + tick_spacing

    # Exact UniswapV3 fee deduction
    amount_in_less_fee = (amount_in * (1_000_000 - fee_pips)) // 1_000_000
    fee_amount = amount_in - amount_in_less_fee

    if zero_for_one:
        target_boundary_tick = tick_lower
        sqrt_price_target = get_sqrt_ratio_at_tick(tick_lower)
        max_amount_in_to_target = get_amount0_delta(sqrt_price_target, sqrt_price_current, liquidity, round_up=True)

        # Boundary contact or exceedance rejected if without cross-tick bitmap
        if amount_in_less_fee >= max_amount_in_to_target:
            return SingleLegQuoteResult(
                status="REJECT_EXCEEDS_SPACING_BOUNDARY",
                zero_for_one=True,
                amount_in=amount_in,
                fee_amount=fee_amount,
                amount_in_less_fee=amount_in_less_fee,
                amount_out=0,
                sqrt_price_current=sqrt_price_current,
                next_sqrt_price=sqrt_price_target,
                current_tick=current_tick,
                tick_spacing=tick_spacing,
                target_boundary_tick=target_boundary_tick,
                max_amount_in_to_target=max_amount_in_to_target,
                rejection_reason=(
                    f"amount_in_less_fee ({amount_in_less_fee}) >= max_capacity_to_tick_lower "
                    f"({max_amount_in_to_target}); without tickBitmap next initialized tick unproven."
                ),
            )

        next_sqrt_price = get_next_sqrt_price_from_input(sqrt_price_current, liquidity, amount_in_less_fee, zero_for_one=True)
        amount_out = get_amount1_delta(next_sqrt_price, sqrt_price_current, liquidity, round_up=False)
    else:
        target_boundary_tick = tick_upper
        sqrt_price_target = get_sqrt_ratio_at_tick(tick_upper)
        max_amount_in_to_target = get_amount1_delta(sqrt_price_current, sqrt_price_target, liquidity, round_up=True)

        if amount_in_less_fee >= max_amount_in_to_target:
            return SingleLegQuoteResult(
                status="REJECT_EXCEEDS_SPACING_BOUNDARY",
                zero_for_one=False,
                amount_in=amount_in,
                fee_amount=fee_amount,
                amount_in_less_fee=amount_in_less_fee,
                amount_out=0,
                sqrt_price_current=sqrt_price_current,
                next_sqrt_price=sqrt_price_target,
                current_tick=current_tick,
                tick_spacing=tick_spacing,
                target_boundary_tick=target_boundary_tick,
                max_amount_in_to_target=max_amount_in_to_target,
                rejection_reason=(
                    f"amount_in_less_fee ({amount_in_less_fee}) >= max_capacity_to_tick_upper "
                    f"({max_amount_in_to_target}); without tickBitmap next initialized tick unproven."
                ),
            )

        next_sqrt_price = get_next_sqrt_price_from_input(sqrt_price_current, liquidity, amount_in_less_fee, zero_for_one=False)
        amount_out = get_amount0_delta(sqrt_price_current, next_sqrt_price, liquidity, round_up=False)

    return SingleLegQuoteResult(
        status="SUCCESS",
        zero_for_one=zero_for_one,
        amount_in=amount_in,
        fee_amount=fee_amount,
        amount_in_less_fee=amount_in_less_fee,
        amount_out=amount_out,
        sqrt_price_current=sqrt_price_current,
        next_sqrt_price=next_sqrt_price,
        current_tick=current_tick,
        tick_spacing=tick_spacing,
        target_boundary_tick=target_boundary_tick,
        max_amount_in_to_target=max_amount_in_to_target,
    )


# --- Verdict Assembly and Remnant Ledger Logic ---

def assemble_verdict_sentence(vars_dict: Dict[str, Any]) -> str:
    """
    Strictly assemble verdict text from criterion variables.
    No hardcoded conclusions; output flips dynamically with values.
    """
    parts = []
    order_h = str(vars_dict.get("order_hash", ""))
    short_h = f"{order_h[:10]}..." if len(order_h) >= 10 else order_h
    head_num = vars_dict.get("head_number")
    parts.append(f"订单[{short_h}]@高度{head_num}")

    has_state = vars_dict.get("has_amm_state", False)
    if not has_state:
        parts.append("判据[has_amm_state=False, status=NO_ACTUAL_AMM_STATE]: 缺失同机配对实际AMM状态，依据不捏造原则rawremaining记为None")
        return " | ".join(parts)

    hash_match = vars_dict.get("hash_matched", False)
    if not hash_match:
        parts.append(f"判据[hash_matched=False, delta_head={vars_dict.get('head_delta', 'N/A')}]: 订单区块与AMM状态区块哈希不一致，拒绝混用cohort")
        return " | ".join(parts)

    nonce_ok = vars_dict.get("nonce_cleared", False)
    if not nonce_ok:
        parts.append("判据[nonce_cleared=False]: Nonce于采样高度已被占用或未验证，状态记为UNKNOWN")
        return " | ".join(parts)

    native_ok = vars_dict.get("native_wrapped_proven", False)
    if not native_ok:
        parts.append("判据[native_wrapped_proven=False]: 原生ETH(0x0)与WETH未具备显式withdrawTo路径证明，状态记为UNKNOWN")
        return " | ".join(parts)

    tax_ok = vars_dict.get("tax_known", False)
    if not tax_ok:
        parts.append("判据[tax_known=False]: 缺少代币税率元数据，拒绝默认tax=0，状态记为UNKNOWN")
        return " | ".join(parts)

    within_spacing = vars_dict.get("within_spacing", False)
    if not within_spacing:
        rem_cap = vars_dict.get("spacing_capacity_delta", 0)
        parts.append(f"判据[within_spacing=False, exceed_amount={rem_cap}]: 交易触及或跨越tickSpacing边界且无完整bitmap，状态记为REJECT_EXCEEDS_SPACING_BOUNDARY")
        return " | ".join(parts)

    # All criteria passed, quote is numeric
    q_out = vars_dict.get("amm_quoted_raw", 0)
    req_out = vars_dict.get("required_raw", 0)
    diff = vars_dict.get("rawremaining_raw", 0)
    unit = vars_dict.get("token_unit", "")
    is_pos = vars_dict.get("is_positive", False)

    parts.append(
        f"判据[is_positive={is_pos}, amm_output={q_out}, required={req_out}, diff={diff} {unit}]: "
        f"AMM满足要求后差额为{diff}"
    )
    return " | ".join(parts)


def compute_order_remnant(
    order_row: Dict[str, Any],
    pool_state: Optional[Dict[str, Any]] = None,
    tax_registry: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Computes rawremaining for a single actual order.
    """
    order_hash = order_row.get("order_hash", "")
    head_number = order_row.get("head_number", 0)
    head_hash = order_row.get("head_hash", "")
    fill = order_row.get("fill", {})
    fill_block = fill.get("block_number")
    delta_blocks = (fill_block - head_number) if fill_block is not None else fill.get("delta_blocks")
    api_epoch = order_row.get("api_response_finished_epoch")
    deadline = order_row.get("deadline")
    eligible_time_sec = (deadline - api_epoch) if (deadline and api_epoch) else None

    # Parse input & outputs
    inp_obj = order_row.get("input", {})
    inp_token = inp_obj.get("token", "").lower()
    inp_amount = int(inp_obj.get("amount", "0"))

    # Multi-recipient output requirements
    outputs_raw = order_row.get("outputs", [])
    recipient_requirements = []
    for out_item in outputs_raw:
        r_recip = out_item.get("recipient", "").lower()
        r_tok = out_item.get("token", "").lower()
        r_amt = int(out_item.get("amount", "0"))
        recipient_requirements.append({
            "recipient": r_recip,
            "token": r_tok,
            "amount": r_amt,
        })

    # Criterion variables
    verdict_vars: Dict[str, Any] = {
        "order_hash": order_hash,
        "head_number": head_number,
        "head_hash": head_hash,
        "has_amm_state": pool_state is not None,
        "hash_matched": False,
        "nonce_cleared": bool(order_row.get("nonce_clear_at_pinned_head", False)),
        "native_wrapped_proven": True,
        "tax_known": False,
        "within_spacing": False,
        "is_positive": False,
        "amm_quoted_raw": None,
        "required_raw": None,
        "rawremaining_raw": None,
        "token_unit": "",
    }

    # Case 1: No actual AMM state provided (Current 4 actual orders)
    if pool_state is None:
        verdict_text = assemble_verdict_sentence(verdict_vars)
        return {
            "order_hash": order_hash,
            "head_number": head_number,
            "head_hash": head_hash,
            "fill_relative_blocks": delta_blocks,
            "eligible_time_sec": eligible_time_sec,
            "status": "NO_ACTUAL_AMM_STATE",
            "source_conditional": "NO_ACTUAL_AMM_STATE; actual paired capture runtime pending; non-fabricated null",
            "input": {"token": inp_token, "amount": str(inp_amount)},
            "recipient_requirements": [
                {"recipient": r["recipient"], "token": r["token"], "amount": str(r["amount"])}
                for r in recipient_requirements
            ],
            "amm_quote": {
                "status": "NO_ACTUAL_AMM_STATE",
                "quoted_raw": None,
            },
            "rawremaining": {
                "value": None,
                "unit": recipient_requirements[0]["token"] if recipient_requirements else "",
            },
            "verdict_variables": verdict_vars,
            "verdict_text": verdict_text,
            "is_degenerate": False,
            "degenerate_reason": None,
        }

    # Case 2: Pool state provided, evaluate criteria strictly
    # 2.1 Hash & Pinned Height Match
    p_head_hash = pool_state.get("head_hash", "")
    p_head_num = pool_state.get("head_number", 0)
    hash_matched = (p_head_hash.lower() == head_hash.lower()) and (p_head_num == head_number)
    verdict_vars["hash_matched"] = hash_matched
    verdict_vars["head_delta"] = p_head_num - head_number

    if not hash_matched:
        verdict_text = assemble_verdict_sentence(verdict_vars)
        return {
            "order_hash": order_hash,
            "head_number": head_number,
            "head_hash": head_hash,
            "fill_relative_blocks": delta_blocks,
            "eligible_time_sec": eligible_time_sec,
            "status": "HASH_MISMATCH_REJECT",
            "source_conditional": "HASH_MISMATCH_REJECT; pool state head differs from order pinned head",
            "input": {"token": inp_token, "amount": str(inp_amount)},
            "recipient_requirements": recipient_requirements,
            "amm_quote": {"status": "HASH_MISMATCH_REJECT", "quoted_raw": None},
            "rawremaining": {"value": None, "unit": recipient_requirements[0]["token"] if recipient_requirements else ""},
            "verdict_variables": verdict_vars,
            "verdict_text": verdict_text,
            "is_degenerate": False,
            "degenerate_reason": None,
        }

    # 2.2 Nonce state
    if not verdict_vars["nonce_cleared"]:
        verdict_text = assemble_verdict_sentence(verdict_vars)
        return {
            "order_hash": order_hash,
            "head_number": head_number,
            "head_hash": head_hash,
            "fill_relative_blocks": delta_blocks,
            "eligible_time_sec": eligible_time_sec,
            "status": "NONCE_NOT_CLEAR",
            "source_conditional": "NONCE_NOT_CLEAR; order nonce reported used or uncleared",
            "input": {"token": inp_token, "amount": str(inp_amount)},
            "recipient_requirements": recipient_requirements,
            "amm_quote": {"status": "NONCE_NOT_CLEAR", "quoted_raw": None},
            "rawremaining": {"value": None, "unit": recipient_requirements[0]["token"] if recipient_requirements else ""},
            "verdict_variables": verdict_vars,
            "verdict_text": verdict_text,
            "is_degenerate": False,
            "degenerate_reason": None,
        }

    # 2.3 Token pairs & Native vs Wrapped
    p_token0 = pool_state.get("token0", "").lower()
    p_token1 = pool_state.get("token1", "").lower()

    if inp_token == p_token0:
        zero_for_one = True
        amm_out_token = p_token1
    elif inp_token == p_token1:
        zero_for_one = False
        amm_out_token = p_token0
    else:
        verdict_text = f"订单[{order_hash[:10]}...]: input token {inp_token} 不在 pool ({p_token0}, {p_token1}) 中"
        return {
            "order_hash": order_hash,
            "head_number": head_number,
            "head_hash": head_hash,
            "status": "TOKEN_PAIR_MISMATCH",
            "source_conditional": "TOKEN_PAIR_MISMATCH",
            "input": {"token": inp_token, "amount": str(inp_amount)},
            "recipient_requirements": recipient_requirements,
            "amm_quote": {"status": "TOKEN_PAIR_MISMATCH", "quoted_raw": None},
            "rawremaining": {"value": None, "unit": ""},
            "verdict_variables": verdict_vars,
            "verdict_text": verdict_text,
            "is_degenerate": False,
            "degenerate_reason": None,
        }

    # Check recipient output tokens
    # Aggregate required amount for matching recipient tokens
    matched_req_amount = 0
    primary_req_token = recipient_requirements[0]["token"] if recipient_requirements else ""

    # Native vs Wrapped verification
    if primary_req_token == NATIVE_ADDR:
        # Requires explicit withdrawTo proof to equate with WETH
        has_withdraw_proof = bool(
            pool_state.get("withdraw_proof", False) or order_row.get("explicit_withdraw_to", False)
        )
        if not has_withdraw_proof:
            verdict_vars["native_wrapped_proven"] = False
            verdict_text = assemble_verdict_sentence(verdict_vars)
            return {
                "order_hash": order_hash,
                "head_number": head_number,
                "head_hash": head_hash,
                "status": "NATIVE_WRAPPED_UNPROVEN_UNKNOWN",
                "source_conditional": "NATIVE_WRAPPED_UNPROVEN_UNKNOWN; native 0x0 without withdrawTo proof",
                "input": {"token": inp_token, "amount": str(inp_amount)},
                "recipient_requirements": recipient_requirements,
                "amm_quote": {"status": "NATIVE_WRAPPED_UNPROVEN_UNKNOWN", "quoted_raw": None},
                "rawremaining": {"value": None, "unit": NATIVE_ADDR},
                "verdict_variables": verdict_vars,
                "verdict_text": verdict_text,
                "is_degenerate": False,
                "degenerate_reason": None,
            }
        else:
            verdict_vars["native_wrapped_proven"] = True
    else:
        if primary_req_token != amm_out_token:
            verdict_text = f"订单[{order_hash[:10]}...]: 目标token {primary_req_token} 与 AMM 输出token {amm_out_token} 不匹配"
            return {
                "order_hash": order_hash,
                "head_number": head_number,
                "head_hash": head_hash,
                "status": "OUTPUT_TOKEN_MISMATCH",
                "source_conditional": "OUTPUT_TOKEN_MISMATCH",
                "input": {"token": inp_token, "amount": str(inp_amount)},
                "recipient_requirements": recipient_requirements,
                "amm_quote": {"status": "OUTPUT_TOKEN_MISMATCH", "quoted_raw": None},
                "rawremaining": {"value": None, "unit": primary_req_token},
                "verdict_variables": verdict_vars,
                "verdict_text": verdict_text,
                "is_degenerate": False,
                "degenerate_reason": None,
            }

    for req in recipient_requirements:
        # Sum requirements of matching token only (never mix different tokens or gas wei)
        if (req["token"] == primary_req_token) or (primary_req_token == NATIVE_ADDR and req["token"] == NATIVE_ADDR):
            matched_req_amount += req["amount"]

    verdict_vars["required_raw"] = matched_req_amount
    verdict_vars["token_unit"] = primary_req_token

    # 2.4 Tax verification (Strict: missing tax key rejected as UNKNOWN, never default 0)
    tax_info = tax_registry.get(inp_token) if tax_registry else pool_state.get("tax_info")
    if tax_info is None or not tax_info.get("tax_verified", False):
        verdict_vars["tax_known"] = False
        verdict_text = assemble_verdict_sentence(verdict_vars)
        return {
            "order_hash": order_hash,
            "head_number": head_number,
            "head_hash": head_hash,
            "status": "UNKNOWN_TAX_KEY",
            "source_conditional": "UNKNOWN_TAX_KEY; token tax metadata absent or unverified, refusing default 0",
            "input": {"token": inp_token, "amount": str(inp_amount)},
            "recipient_requirements": recipient_requirements,
            "amm_quote": {"status": "UNKNOWN_TAX_KEY", "quoted_raw": None},
            "rawremaining": {"value": None, "unit": primary_req_token},
            "verdict_variables": verdict_vars,
            "verdict_text": verdict_text,
            "is_degenerate": False,
            "degenerate_reason": None,
        }
    verdict_vars["tax_known"] = True

    # 2.5 Degenerate detection: check pool liquidity and parameters
    cur_tick = int(pool_state.get("tick", 0))
    sqrt_price = int(pool_state.get("sqrt_price_x96", 0))
    liquidity = int(pool_state.get("liquidity", 0))
    fee_pips = int(pool_state.get("fee", 0))
    spacing = int(pool_state.get("tick_spacing", 0))

    if liquidity <= 0 or spacing <= 0 or sqrt_price <= 0:
        verdict_text = f"订单[{order_hash[:10]}...]: 判据退化 DEGENERATE (liquidity={liquidity}, spacing={spacing}, sqrt_price={sqrt_price})"
        return {
            "order_hash": order_hash,
            "head_number": head_number,
            "head_hash": head_hash,
            "status": "DEGENERATE_AMM_STATE",
            "source_conditional": "DEGENERATE_AMM_STATE; zero or negative liquidity / spacing / price",
            "input": {"token": inp_token, "amount": str(inp_amount)},
            "recipient_requirements": recipient_requirements,
            "amm_quote": {"status": "DEGENERATE_AMM_STATE", "quoted_raw": None},
            "rawremaining": {"value": None, "unit": primary_req_token},
            "verdict_variables": verdict_vars,
            "verdict_text": verdict_text,
            "is_degenerate": True,
            "degenerate_reason": f"liquidity={liquidity} <= 0 or spacing={spacing} <= 0",
        }

    # 2.6 Spacing & Quote Computation
    quote_res = quote_in_spacing_exact_input(
        sqrt_price_current=sqrt_price,
        liquidity=liquidity,
        current_tick=cur_tick,
        tick_spacing=spacing,
        fee_pips=fee_pips,
        amount_in=inp_amount,
        zero_for_one=zero_for_one,
    )

    if quote_res.status != "SUCCESS":
        verdict_vars["within_spacing"] = False
        verdict_vars["spacing_capacity_delta"] = quote_res.amount_in_less_fee - quote_res.max_amount_in_to_target
        verdict_text = assemble_verdict_sentence(verdict_vars)
        return {
            "order_hash": order_hash,
            "head_number": head_number,
            "head_hash": head_hash,
            "status": quote_res.status,
            "source_conditional": f"{quote_res.status}; {quote_res.rejection_reason}",
            "input": {"token": inp_token, "amount": str(inp_amount)},
            "recipient_requirements": recipient_requirements,
            "amm_quote": {"status": quote_res.status, "quoted_raw": None},
            "rawremaining": {"value": None, "unit": primary_req_token},
            "verdict_variables": verdict_vars,
            "verdict_text": verdict_text,
            "is_degenerate": False,
            "degenerate_reason": None,
        }

    verdict_vars["within_spacing"] = True
    amm_output = quote_res.amount_out
    verdict_vars["amm_quoted_raw"] = amm_output

    # 2.7 Remnant Calculation: rawremaining = AMM output - actualResolved required
    raw_remaining = amm_output - matched_req_amount
    verdict_vars["rawremaining_raw"] = raw_remaining
    verdict_vars["is_positive"] = (raw_remaining > 0)

    verdict_text = assemble_verdict_sentence(verdict_vars)

    return {
        "order_hash": order_hash,
        "head_number": head_number,
        "head_hash": head_hash,
        "fill_relative_blocks": delta_blocks,
        "eligible_time_sec": eligible_time_sec,
        "status": "SUCCESS",
        "source_conditional": "constant liquidity within verified spacing; exact ce659 SwapMath; verified tax key",
        "input": {"token": inp_token, "amount": str(inp_amount)},
        "recipient_requirements": recipient_requirements,
        "amm_quote": {
            "status": "SUCCESS",
            "quoted_raw": str(amm_output),
            "fee_deducted_raw": str(quote_res.fee_amount),
            "amount_in_less_fee": str(quote_res.amount_in_less_fee),
            "next_sqrt_price": str(quote_res.next_sqrt_price),
        },
        "rawremaining": {
            "value": str(raw_remaining),
            "unit": primary_req_token,
            "is_positive": raw_remaining > 0,
            "delta_raw": raw_remaining,
        },
        "verdict_variables": verdict_vars,
        "verdict_text": verdict_text,
        "is_degenerate": False,
        "degenerate_reason": None,
    }


def process_remnant_cohort(
    actual_orders_data: Dict[str, Any],
    pool_state_mirror: Optional[Dict[str, Any]] = None,
    tax_registry: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Processes an entire order cohort and produces the ledger rows and summary statistics.
    """
    rows = actual_orders_data.get("rows", [])
    ledger_entries = []

    total_orders = len(rows)
    count_success = 0
    count_no_amm = 0
    count_rejected = 0
    count_degenerate = 0
    count_positive_flip = 0
    count_negative_flip = 0

    valid_deltas: List[int] = []

    for order_row in rows:
        o_hash = order_row.get("order_hash", "")
        # Lookup pool state for this specific order
        p_state = pool_state_mirror.get(o_hash) if pool_state_mirror else None

        res = compute_order_remnant(order_row, p_state, tax_registry)
        ledger_entries.append(res)

        if res.get("is_degenerate"):
            count_degenerate += 1
            continue

        st = res.get("status")
        if st == "SUCCESS":
            count_success += 1
            delta_val = res["rawremaining"].get("delta_raw")
            if delta_val is not None:
                valid_deltas.append(delta_val)
                if delta_val > 0:
                    count_positive_flip += 1
                elif delta_val < 0:
                    count_negative_flip += 1
        elif st == "NO_ACTUAL_AMM_STATE":
            count_no_amm += 1
        else:
            count_rejected += 1

    # Degenerate detection on sample size or denominator
    is_cohort_degenerate = (total_orders == 0) or (count_success == 0 and total_orders > 0 and count_no_amm == 0)
    summary_verdict_vars = {
        "total_orders": total_orders,
        "count_success": count_success,
        "count_no_amm": count_no_amm,
        "count_rejected": count_rejected,
        "count_degenerate": count_degenerate,
        "count_positive_flip": count_positive_flip,
        "count_negative_flip": count_negative_flip,
        "is_cohort_degenerate": is_cohort_degenerate,
    }

    # Assemble summary text dynamically from variables
    if count_no_amm == total_orders:
        summary_text = (
            f"汇总[total={total_orders}, no_actual_amm={count_no_amm}]: "
            f"所有{total_orders}笔真实订单均处于NO_ACTUAL_AMM_STATE状态，严格不进行捏造虚假报价，rawremaining全部如实输出为None"
        )
    elif count_success > 0:
        summary_text = (
            f"汇总[total={total_orders}, success={count_success}, positive={count_positive_flip}, "
            f"negative={count_negative_flip}, rejected={count_rejected}, degenerate={count_degenerate}]: "
            f"在可验证区间内完成报价，正向盈余{count_positive_flip}笔，负向差额{count_negative_flip}笔"
        )
    else:
        summary_text = (
            f"汇总[total={total_orders}, success=0, rejected={count_rejected}, degenerate={count_degenerate}]: "
            f"无成功报价订单，全部因边界或判据拒绝"
        )

    summary = {
        "summary_variables": summary_verdict_vars,
        "summary_text": summary_text,
        "author": "primary_census_paired_remnant",
        "total_orders": total_orders,
        "count_success": count_success,
        "count_no_amm": count_no_amm,
        "count_rejected": count_rejected,
        "count_degenerate": count_degenerate,
        "count_positive_flip": count_positive_flip,
        "count_negative_flip": count_negative_flip,
    }

    return ledger_entries, summary


def main():
    parser = argparse.ArgumentParser(description="T009 Node Paired Remnant Ledger")
    parser.add_argument("--actual-orders", required=True, help="Path to actual orders JSON")
    parser.add_argument("--pool-state", default=None, help="Path to paired AMM pool states JSON (if available)")
    parser.add_argument("--tax-registry", default=None, help="Path to token tax registry JSON (if available)")
    parser.add_argument("--out-dir", required=True, help="Output directory for remnant ledger artifacts")
    args = parser.parse_args()

    actual_path = Path(args.actual_orders)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if not actual_path.exists():
        print(f"ERROR: actual orders file {actual_path} does not exist", file=sys.stderr)
        sys.exit(1)

    with open(actual_path, "r", encoding="utf-8") as f:
        actual_data = json.load(f)

    pool_states = None
    if args.pool_state and Path(args.pool_state).exists():
        with open(args.pool_state, "r", encoding="utf-8") as f:
            pool_states = json.load(f)

    taxes = None
    if args.tax_registry and Path(args.tax_registry).exists():
        with open(args.tax_registry, "r", encoding="utf-8") as f:
            taxes = json.load(f)

    ledger_entries, summary = process_remnant_cohort(actual_data, pool_states, taxes)

    ledger_out_path = out_dir / "t009_node_paired_remnant_ledger.json"
    summary_out_path = out_dir / "t009_node_paired_remnant_summary.json"

    with open(ledger_out_path, "w", encoding="utf-8") as f:
        json.dump({"entries": ledger_entries, "count": len(ledger_entries)}, f, indent=2)

    with open(summary_out_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    print(f"SUCCESS: wrote {len(ledger_entries)} ledger entries to {ledger_out_path}")
    print(f"SUMMARY: {summary['summary_text']}")


if __name__ == "__main__":
    main()
