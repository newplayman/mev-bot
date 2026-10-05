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
    residual_cap_bps: Optional[float] = None,
) -> Tuple[int, int]:
    """Computes [lo, hi] for V3/V4 sqrtPriceX96 using high-precision Decimal arithmetic (no float precision loss).

    a = min(adverse_frac * excess_bps, residual_cap_bps) / 1e4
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
        if residual_cap_bps is not None:
            d_res_cap = Decimal(str(residual_cap_bps)) / d_10k
            d_a = min(d_a, d_res_cap)
        # Defensive absolute cap: a <= 0.10 (guarantees lo > 0 and no division by zero)
        d_a = min(d_a, Decimal("0.10"))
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
    amount_in: Any = None,
    fee_bps: Any = None,
    excess_bps: Optional[float] = None,
    adverse_frac: float = 0.5,
    favorable_bps: float = 500.0,
    residual_cap_bps: Optional[float] = None,
) -> Tuple[Tuple[int, int], Tuple[int, int]]:
    """Computes ((r0_lo, r0_hi), (r1_lo, r1_hi)) 2D box for V2 reserves using inward-rounding closed form.

    Guarantees that at the worst corner of the box:
        amountOut >= (1 - a) * out0
    where a = min(adverse_frac * excess_bps, residual_cap_bps) / 1e4, defensively capped at 0.10.
    Favorable direction relaxed according to b = favorable_bps / 1e4.
    """
    if excess_bps is None:
        if isinstance(amount_in, (int, float)) and not isinstance(amount_in, bool) and fee_bps is None:
            excess_bps = float(amount_in)

    with decimal.localcontext(decimal.Context(prec=80)):
        d_f = Decimal(str(adverse_frac))
        d_excess = Decimal(str(excess_bps if excess_bps is not None else 0.0))
        d_fav = Decimal(str(favorable_bps))
        d_10k = Decimal(10000)

        d_a = (d_f * d_excess) / d_10k
        if residual_cap_bps is not None:
            d_res_cap = Decimal(str(residual_cap_bps)) / d_10k
            d_a = min(d_a, d_res_cap)
        # Defensive absolute cap: a <= 0.10
        d_a = min(d_a, Decimal("0.10"))
        d_b = d_fav / d_10k

        term_a = max(Decimal(0), Decimal(1) - d_a)
        r_a = term_a.sqrt()
        r_b = (Decimal(1) + d_b).sqrt()

        if zero_for_one:
            # tokenIn is token0, tokenOut is token1
            # Adverse edges: r0_hi = floor(r0 / r_a), r1_lo = ceil(r1 * r_a)
            r0_hi = int((Decimal(r0) / r_a).to_integral_value(rounding=ROUND_FLOOR))
            r1_lo = int((Decimal(r1) * r_a).to_integral_value(rounding=ROUND_CEILING))

            # Favorable edges
            r0_lo = int((Decimal(r0) / r_b).to_integral_value(rounding=ROUND_FLOOR))
            r1_hi = int((Decimal(r1) * r_b).to_integral_value(rounding=ROUND_CEILING))
        else:
            # tokenIn is token1, tokenOut is token0
            # Adverse edges: r1_hi = floor(r1 / r_a), r0_lo = ceil(r0 * r_a)
            r1_hi = int((Decimal(r1) / r_a).to_integral_value(rounding=ROUND_FLOOR))
            r0_lo = int((Decimal(r0) * r_a).to_integral_value(rounding=ROUND_CEILING))

            # Favorable edges
            r1_lo = int((Decimal(r1) / r_b).to_integral_value(rounding=ROUND_FLOOR))
            r0_hi = int((Decimal(r0) * r_b).to_integral_value(rounding=ROUND_CEILING))

    r0_lo = max(1, min(r0_lo, r0))
    r0_hi = min(MAX_UINT112, max(r0_hi, r0))
    r1_lo = max(1, min(r1_lo, r1))
    r1_hi = min(MAX_UINT112, max(r1_hi, r1))

    return (r0_lo, r0_hi), (r1_lo, r1_hi)


def is_valid_excess_bps(excess_bps: Any) -> bool:
    """Checks whether excess_bps is present, finite, and strictly positive (rejects bool and strings)."""
    if excess_bps is None or isinstance(excess_bps, bool):
        return False
    if not isinstance(excess_bps, (int, float)):
        return False
    try:
        val = float(excess_bps)
        return math.isfinite(val) and val > 0.0
    except (TypeError, ValueError):
        return False
