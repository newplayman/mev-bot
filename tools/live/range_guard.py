"""R20-RANGEGUARD: Profit-band pool state guards for ArbExecutorV2.

Transforms exact pool guards (lo=hi=observed) into profit-preserving range bands:
- Adverse direction: bounded by adverse_frac * excess_bps / 10000 (default f=0.5, hard-capped at 0.5)
- Favorable direction: bounded by favorable_bps / 10000 (default 500 bps, hard-capped at 2000 bps)

For V3/V4:
- zeroForOne (sell token0 for token1): price drop is adverse
  lo = floor(s0 * sqrt(1 - a)), hi = ceil(s0 * sqrt(1 + b))
- oneForZero (sell token1 for token0): price rise is adverse
  lo = floor(s0 * sqrt(1 - b)), hi = ceil(s0 * sqrt(1 + a))

For V2:
- Two guards on (reserve0, reserve1) forming a 2D bounding box
- At the WORST corner in the box, amountOut >= (1 - a) * out0 under V2 constant product formula
- Favorable direction relaxed according to b
"""
from __future__ import annotations

import decimal
import math
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING
from typing import Any, Container, Dict, List, Optional, Tuple

import eth_abi
from tools.live.arbplan import (
    ArbPlan,
    PoolGuard,
    POOL_MANAGER,
    _extract_leg_target_info,
    load_algebra_pools,
)
from tools.live.governor import WETH_ADDR

ZERO_ADDR = "0x" + "0" * 40
MAX_UINT112 = (1 << 112) - 1
MAX_UINT160 = (1 << 160) - 1


def _norm_token(addr: str) -> str:
    """Canonical lowercase token address, mapping native ETH address(0) to WETH."""
    s = str(addr).lower()
    return WETH_ADDR.lower() if s == ZERO_ADDR else s


def _addr_word(word: bytes) -> str:
    return "0x" + word[12:].hex().lower()


def resolve_plan_leg_direction(plan: ArbPlan, leg_index: int) -> Tuple[str, bool, Optional[int]]:
    """Resolves (venue_kind, zero_for_one, fee_bps_if_v2) for leg_a (leg_index=0) or leg_b (leg_index=1).

    Never guesses from order strings: purely derived from ArbPlan fields (direction, tokens)
    and leg encoding bytes matching ArbExecutorV2._executeArbCore / onMorphoFlashLoan.
    """
    assert leg_index in (0, 1), f"invalid leg_index {leg_index}"

    # In ArbExecutorV2.onMorphoFlashLoan:
    # bytes memory firstLeg = (plan.direction == 1) ? plan.legA : plan.legB;
    # bytes memory secondLeg = (plan.direction == 1) ? plan.legB : plan.legA;
    # Leg 1: swap tokenQuote -> tokenBase
    # Leg 2: swap tokenBase -> tokenQuote
    if plan.direction == 1:
        # legA is firstLeg (quote -> base), legB is secondLeg (base -> quote)
        token_in = plan.token_quote if leg_index == 0 else plan.token_base
        token_out = plan.token_base if leg_index == 0 else plan.token_quote
    else:
        # legB is firstLeg (quote -> base), legA is secondLeg (base -> quote)
        token_in = plan.token_base if leg_index == 0 else plan.token_quote
        token_out = plan.token_quote if leg_index == 0 else plan.token_base

    leg_bytes = plan.leg_a if leg_index == 0 else plan.leg_b
    venue_kind, target, _ = _extract_leg_target_info(leg_bytes)

    if venue_kind == "v4":
        if len(leg_bytes) < 160:
            return "unknown", False, None
        currency0 = _addr_word(leg_bytes[0:32])
        zero_for_one = (_norm_token(token_in) == _norm_token(currency0))
        return "v4", zero_for_one, None

    if venue_kind == "v2":
        fee_bps = int.from_bytes(leg_bytes[64:96], "big")
        # In Uniswap V2 pairs, token0 address < token1 address numerically
        t0 = min(_norm_token(plan.token_quote), _norm_token(plan.token_base), key=lambda x: int(x, 16))
        zero_for_one = (_norm_token(token_in) == t0)
        return "v2", zero_for_one, fee_bps

    if venue_kind == "v3":
        # In Uniswap V3 pools, token0 address < token1 address numerically
        t0 = min(_norm_token(plan.token_quote), _norm_token(plan.token_base), key=lambda x: int(x, 16))
        zero_for_one = (_norm_token(token_in) == t0)
        return "v3", zero_for_one, None

    return "unknown", False, None


def compute_v3_v4_bounds(
    s0: int,
    zero_for_one: bool,
    excess_bps: float,
    adverse_frac: float = 0.5,
    favorable_bps: float = 500.0,
) -> Tuple[int, int]:
    """Computes [lo, hi] for V3/V4 sqrtPriceX96 using high-precision Decimal arithmetic (no float precision loss).

    a = adverse_frac * excess_bps / 1e4
    b = favorable_bps / 1e4
    - zeroForOne: lo = floor(s0 * sqrt(1 - a)), hi = ceil(s0 * sqrt(1 + b))
    - oneForZero: lo = floor(s0 * sqrt(1 - b)), hi = ceil(s0 * sqrt(1 + a))
    """
    with decimal.localcontext(decimal.Context(prec=80)):
        d_f = Decimal(str(adverse_frac))
        d_excess = Decimal(str(excess_bps))
        d_fav = Decimal(str(favorable_bps))
        d_10k = Decimal(10000)

        d_a = (d_f * d_excess) / d_10k
        d_b = d_fav / d_10k
        d_s0 = Decimal(s0)

        term_lo_a = max(Decimal(0), Decimal(1) - d_a)
        term_hi_b = Decimal(1) + d_b

        term_lo_b = max(Decimal(0), Decimal(1) - d_b)
        term_hi_a = Decimal(1) + d_a

        if zero_for_one:
            lo = int((d_s0 * term_lo_a.sqrt()).to_integral_value(rounding=ROUND_FLOOR))
            hi = int((d_s0 * term_hi_b.sqrt()).to_integral_value(rounding=ROUND_CEILING))
        else:
            lo = int((d_s0 * term_lo_b.sqrt()).to_integral_value(rounding=ROUND_FLOOR))
            hi = int((d_s0 * term_hi_a.sqrt()).to_integral_value(rounding=ROUND_CEILING))

        lo = max(0, lo)
        hi = min(MAX_UINT160, hi)
        return lo, hi


def compute_v2_reserves_box(
    r0: int,
    r1: int,
    zero_for_one: bool,
    amount_in: int,
    fee_bps: int,
    excess_bps: float,
    adverse_frac: float = 0.5,
    favorable_bps: float = 500.0,
) -> Tuple[Tuple[int, int], Tuple[int, int]]:
    """Computes ((r0_lo, r0_hi), (r1_lo, r1_hi)) 2D box for V2 reserves.

    Guarantees that at the worst corner of the box:
        amountOut >= (1 - a) * out0
    where a = adverse_frac * excess_bps / 1e4.
    Favorable direction relaxed according to b = favorable_bps / 1e4.
    """
    with decimal.localcontext(decimal.Context(prec=80)):
        d_f = Decimal(str(adverse_frac))
        d_excess = Decimal(str(excess_bps))
        d_fav = Decimal(str(favorable_bps))
        d_10k = Decimal(10000)

        d_a = (d_f * d_excess) / d_10k
        d_b = d_fav / d_10k

        term_a = max(Decimal(0), Decimal(1) - d_a)
        r_a = term_a.sqrt()
        r_b = (Decimal(1) + d_b).sqrt()

        if zero_for_one:
            # tokenIn is token0, tokenOut is token1
            # rin = r0, rout = r1
            r0_lo = int((Decimal(r0) / r_b).to_integral_value(rounding=ROUND_FLOOR))
            r0_hi = int((Decimal(r0) / r_a).to_integral_value(rounding=ROUND_CEILING))

            r1_lo = int((Decimal(r1) * r_a).to_integral_value(rounding=ROUND_FLOOR))
            r1_hi = int((Decimal(r1) * r_b).to_integral_value(rounding=ROUND_CEILING))
        else:
            # tokenIn is token1, tokenOut is token0
            # rin = r1, rout = r0
            r0_lo = int((Decimal(r0) * r_a).to_integral_value(rounding=ROUND_FLOOR))
            r0_hi = int((Decimal(r0) * r_b).to_integral_value(rounding=ROUND_CEILING))

            r1_lo = int((Decimal(r1) / r_b).to_integral_value(rounding=ROUND_FLOOR))
            r1_hi = int((Decimal(r1) / r_a).to_integral_value(rounding=ROUND_CEILING))

    r0_lo = max(1, min(r0_lo, r0))
    r0_hi = min(MAX_UINT112, max(r0_hi, r0))
    r1_lo = max(1, min(r1_lo, r1))
    r1_hi = min(MAX_UINT112, max(r1_hi, r1))

    # Defensive guarantee for worst-corner amountOut >= floor((1 - a) * out0)
    amt_in_fee = amount_in * (10000 - fee_bps)
    if zero_for_one:
        out0 = (amt_in_fee * r1) // (r0 * 10000 + amt_in_fee)
        with decimal.localcontext(decimal.Context(prec=80)):
            target_min = int((Decimal(out0) * (Decimal(1) - d_a)).to_integral_value(rounding=ROUND_FLOOR))
        worst_out = (amt_in_fee * r1_lo) // (r0_hi * 10000 + amt_in_fee)
        while worst_out < target_min and (r1_lo < r1 or r0_hi > r0):
            if r1_lo < r1:
                r1_lo += 1
            if r0_hi > r0:
                r0_hi -= 1
            worst_out = (amt_in_fee * r1_lo) // (r0_hi * 10000 + amt_in_fee)
    else:
        out0 = (amt_in_fee * r0) // (r1 * 10000 + amt_in_fee)
        with decimal.localcontext(decimal.Context(prec=80)):
            target_min = int((Decimal(out0) * (Decimal(1) - d_a)).to_integral_value(rounding=ROUND_FLOOR))
        worst_out = (amt_in_fee * r0_lo) // (r1_hi * 10000 + amt_in_fee)
        while worst_out < target_min and (r0_lo < r0 or r1_hi > r1):
            if r0_lo < r0:
                r0_lo += 1
            if r1_hi > r1:
                r1_hi -= 1
            worst_out = (amt_in_fee * r0_lo) // (r1_hi * 10000 + amt_in_fee)

    return (r0_lo, r0_hi), (r1_lo, r1_hi)


def is_valid_excess_bps(excess_bps: Any) -> bool:
    """Checks whether excess_bps is present, finite, and strictly positive."""
    if excess_bps is None:
        return False
    try:
        val = float(excess_bps)
        return math.isfinite(val) and val > 0.0
    except (TypeError, ValueError):
        return False
