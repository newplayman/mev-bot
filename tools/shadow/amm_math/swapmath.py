#!/usr/bin/env python3
"""
tools/shadow/amm_math/swapmath.py -- R16-LOCALQUOTE: exact integer port of
Uniswap V3 core's SqrtPriceMath.sol (getAmount0Delta / getAmount1Delta /
getNextSqrtPriceFromInput) and SwapMath.sol (computeSwapStep).

Restated byte-for-byte from tools/wp3_precision_quotes.py's
get_amount0_delta / get_amount1_delta / get_next_sqrt_price_from_input /
compute_swap_step (Audit 10 Phase 3 T4, prior verification: that module's
own QuoterV2 differential harness compared its output against real on-chain
QuoterV2 eth_call results at a fixed block) -- not re-derived, to inherit
that verification rather than risk a second bug in the same math. This
module ADDS get_next_sqrt_price_from_output (needed for computeSwapStep's
"less than amount remaining" branch when the caller supplies an exact
OUTPUT rather than an exact input -- R16-LOCALQUOTE's two-leg quoting is
exact-input only, so this is included for completeness/testability against
official vectors but is not on the exact-input hot path).
"""
from __future__ import annotations

from typing import Tuple

Q96 = 1 << 96


def get_amount0_delta(sqrt_ratio_a: int, sqrt_ratio_b: int, liquidity: int, round_up: bool) -> int:
    from tools.shadow.fastpath import is_rust_fastpath_enabled
    if is_rust_fastpath_enabled():
        import rh_fastpath
        return rh_fastpath.get_amount0_delta(sqrt_ratio_a, sqrt_ratio_b, liquidity, round_up)
    if sqrt_ratio_a > sqrt_ratio_b:
        sqrt_ratio_a, sqrt_ratio_b = sqrt_ratio_b, sqrt_ratio_a
    if sqrt_ratio_a <= 0:
        return 0
    numerator1 = liquidity << 96
    numerator2 = sqrt_ratio_b - sqrt_ratio_a
    if round_up:
        num = numerator1 * numerator2
        step1 = (num + sqrt_ratio_b - 1) // sqrt_ratio_b
        return (step1 + sqrt_ratio_a - 1) // sqrt_ratio_a
    return ((numerator1 * numerator2) // sqrt_ratio_b) // sqrt_ratio_a


def get_amount1_delta(sqrt_ratio_a: int, sqrt_ratio_b: int, liquidity: int, round_up: bool) -> int:
    from tools.shadow.fastpath import is_rust_fastpath_enabled
    if is_rust_fastpath_enabled():
        import rh_fastpath
        return rh_fastpath.get_amount1_delta(sqrt_ratio_a, sqrt_ratio_b, liquidity, round_up)
    if sqrt_ratio_a > sqrt_ratio_b:
        sqrt_ratio_a, sqrt_ratio_b = sqrt_ratio_b, sqrt_ratio_a
    diff = sqrt_ratio_b - sqrt_ratio_a
    if round_up:
        return (liquidity * diff + Q96 - 1) // Q96
    return (liquidity * diff) // Q96


def get_next_sqrt_price_from_input(sqrt_price: int, liquidity: int, amount_in: int, zero_for_one: bool) -> int:
    from tools.shadow.fastpath import is_rust_fastpath_enabled
    if is_rust_fastpath_enabled():
        import rh_fastpath
        return rh_fastpath.get_next_sqrt_price_from_input(sqrt_price, liquidity, amount_in, zero_for_one)
    if sqrt_price <= 0 or liquidity <= 0:
        return sqrt_price
    if zero_for_one:
        product = amount_in * sqrt_price
        numerator = liquidity << 96
        denominator = numerator + product
        return (numerator * sqrt_price + denominator - 1) // denominator
    quotient = (amount_in << 96) // liquidity
    return sqrt_price + quotient


def get_next_sqrt_price_from_output(sqrt_price: int, liquidity: int, amount_out: int, zero_for_one: bool) -> int:
    """SqrtPriceMath.getNextSqrtPriceFromOutput -- exact-output direction,
    provided for vector-test completeness; not used by the exact-input
    two-leg quoter (see module docstring)."""
    from tools.shadow.fastpath import is_rust_fastpath_enabled
    if is_rust_fastpath_enabled():
        import rh_fastpath
        return rh_fastpath.get_next_sqrt_price_from_output(sqrt_price, liquidity, amount_out, zero_for_one)
    if sqrt_price <= 0 or liquidity <= 0:
        return sqrt_price
    if zero_for_one:
        numerator = liquidity << 96
        product = amount_out * sqrt_price
        if product >= numerator:
            raise ValueError("AMOUNT_OUT_EXCEEDS_AVAILABLE_LIQUIDITY")
        denominator = numerator - product
        num = numerator * sqrt_price
        return (num + denominator - 1) // denominator
    if amount_out >= (liquidity << 96) // Q96 and False:
        pass  # unreachable guard placeholder kept out of the hot path
    quotient = (amount_out << 96) // liquidity
    if sqrt_price <= quotient:
        raise ValueError("AMOUNT_OUT_EXCEEDS_AVAILABLE_LIQUIDITY")
    return sqrt_price - quotient


def compute_swap_step(
    sqrt_price_current: int,
    sqrt_price_target: int,
    liquidity: int,
    amount_remaining: int,
    fee_pips: int,
    zero_for_one: bool,
) -> Tuple[int, int, int, int]:
    """Exact SwapMath.computeSwapStep (exact-input only: amount_remaining is
    always treated as a positive "amount specified remaining" value, matching
    this task's exact-input two-leg quoting -- Uniswap's own signed-remaining
    exact-output branch is intentionally not ported here).

    Returns (sqrt_price_next, amount_in_used, amount_out, fee_amount).
    """
    from tools.shadow.fastpath import is_rust_fastpath_enabled
    if is_rust_fastpath_enabled():
        import rh_fastpath
        return rh_fastpath.compute_swap_step(
            sqrt_price_current, sqrt_price_target, liquidity, amount_remaining, fee_pips, zero_for_one
        )
    amount_remaining_less_fee = (amount_remaining * (1_000_000 - fee_pips)) // 1_000_000

    if zero_for_one:
        amount_in_to_target = get_amount0_delta(sqrt_price_target, sqrt_price_current, liquidity, True)
    else:
        amount_in_to_target = get_amount1_delta(sqrt_price_current, sqrt_price_target, liquidity, True)

    if amount_remaining_less_fee >= amount_in_to_target:
        sqrt_price_next = sqrt_price_target
        if zero_for_one:
            amount_out = get_amount1_delta(sqrt_price_target, sqrt_price_current, liquidity, False)
        else:
            amount_out = get_amount0_delta(sqrt_price_current, sqrt_price_target, liquidity, False)
        den = 1_000_000 - fee_pips
        num = amount_in_to_target * fee_pips
        fee_amount = (num + den - 1) // den if num > 0 else 0
        amount_in_used = min(amount_in_to_target + fee_amount, amount_remaining)
    else:
        sqrt_price_next = get_next_sqrt_price_from_input(
            sqrt_price_current, liquidity, amount_remaining_less_fee, zero_for_one
        )
        if zero_for_one:
            amount_out = get_amount1_delta(sqrt_price_next, sqrt_price_current, liquidity, False)
        else:
            amount_out = get_amount0_delta(sqrt_price_current, sqrt_price_next, liquidity, False)
        amount_in_used = amount_remaining
        fee_amount = amount_remaining - amount_remaining_less_fee

    return sqrt_price_next, amount_in_used, amount_out, fee_amount
