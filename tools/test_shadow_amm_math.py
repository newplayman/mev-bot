#!/usr/bin/env python3
"""
tools/test_shadow_amm_math.py -- R16-LOCALQUOTE zero-network unit tests for
tools/shadow/amm_math/*: TickMath boundary constants + round-trip, SwapMath
computeSwapStep (single-step and cross-tick), V2 exact math and fee
resolution. No RPC, no filesystem I/O beyond config/v2_fee_table.toml (a
tracked, in-repo config file -- reading it is not network I/O).
"""
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.amm_math.tickmath import (
    MAX_SQRT_RATIO, MAX_TICK, MIN_SQRT_RATIO, MIN_TICK, Q96,
    get_sqrt_ratio_at_tick, get_tick_at_sqrt_ratio,
)
from tools.shadow.amm_math.swapmath import (
    compute_swap_step, get_amount0_delta, get_amount1_delta, get_next_sqrt_price_from_input,
)
from tools.shadow.amm_math.v2_math import resolve_v2_fee, get_v2_amount_out
from tools.v2_quote_adapter import compute_v2_amount_out


# ---------------------------------------------------------------------------
# TickMath: official/documented boundary constants (TickMath.sol's own
# source comments -- not derived by this task)
# ---------------------------------------------------------------------------

def test_tick_zero_is_q96():
    assert get_sqrt_ratio_at_tick(0) == Q96


def test_min_max_sqrt_ratio_constants():
    assert get_sqrt_ratio_at_tick(MIN_TICK) == MIN_SQRT_RATIO
    assert get_sqrt_ratio_at_tick(MAX_TICK) == MAX_SQRT_RATIO


def test_get_sqrt_ratio_at_tick_out_of_bounds():
    for bad_tick in (MIN_TICK - 1, MAX_TICK + 1):
        try:
            get_sqrt_ratio_at_tick(bad_tick)
            assert False, f"expected ValueError for tick={bad_tick}"
        except ValueError:
            pass


def test_get_sqrt_ratio_at_tick_monotonic_increasing():
    prev = get_sqrt_ratio_at_tick(MIN_TICK)
    for t in range(MIN_TICK + 1, MIN_TICK + 5001):
        cur = get_sqrt_ratio_at_tick(t)
        assert cur > prev, f"non-monotonic at tick={t}"
        prev = cur


def test_get_tick_at_sqrt_ratio_boundaries():
    assert get_tick_at_sqrt_ratio(MIN_SQRT_RATIO) == MIN_TICK
    assert get_tick_at_sqrt_ratio(MAX_SQRT_RATIO - 1) == MAX_TICK - 1


def test_get_tick_at_sqrt_ratio_out_of_bounds():
    for bad in (MIN_SQRT_RATIO - 1, MAX_SQRT_RATIO):
        try:
            get_tick_at_sqrt_ratio(bad)
            assert False, f"expected ValueError for sqrt_price={bad}"
        except ValueError:
            pass


def test_tick_sqrt_ratio_round_trip_dense_sweep():
    random.seed(7)
    mismatches = []
    sample_ticks = list(range(-50000, 50001, 137)) + [
        random.randint(MIN_TICK, MAX_TICK - 1) for _ in range(500)
    ]
    for t in sample_ticks:
        if not (MIN_TICK <= t <= MAX_TICK - 1):
            continue
        p = get_sqrt_ratio_at_tick(t)
        back = get_tick_at_sqrt_ratio(p)
        if back != t:
            mismatches.append((t, back))
    assert not mismatches, f"{len(mismatches)} round-trip mismatches, e.g. {mismatches[:5]}"


# ---------------------------------------------------------------------------
# SwapMath: single-step (target reached) and partial-step (liquidity-bound)
# ---------------------------------------------------------------------------

def test_compute_swap_step_full_amount_reaches_target():
    liquidity = 10 ** 18
    price_lo = get_sqrt_ratio_at_tick(-100)
    price_hi = get_sqrt_ratio_at_tick(100)
    # zero_for_one: moving DOWN from price_hi toward price_lo
    amount_in_to_target = get_amount0_delta(price_lo, price_hi, liquidity, True)
    fee_pips = 3000
    amount_remaining = int(amount_in_to_target / (1 - fee_pips / 1_000_000)) + 10
    sqrt_next, amt_in, amt_out, fee_amt = compute_swap_step(
        price_hi, price_lo, liquidity, amount_remaining, fee_pips, True
    )
    assert sqrt_next == price_lo
    assert amt_in <= amount_remaining
    assert amt_out > 0
    assert fee_amt >= 0


def test_compute_swap_step_partial_amount_does_not_reach_target():
    liquidity = 10 ** 18
    price_hi = get_sqrt_ratio_at_tick(100)
    price_lo = get_sqrt_ratio_at_tick(-100)
    fee_pips = 500
    small_amount = 1000  # far too small to reach the target tick
    sqrt_next, amt_in, amt_out, fee_amt = compute_swap_step(
        price_hi, price_lo, liquidity, small_amount, fee_pips, True
    )
    assert sqrt_next != price_lo
    assert amt_in == small_amount  # entire remaining amount consumed
    assert amt_out >= 0


def test_get_next_sqrt_price_from_input_direction():
    liquidity = 10 ** 18
    price = get_sqrt_ratio_at_tick(0)
    down = get_next_sqrt_price_from_input(price, liquidity, 10 ** 15, True)
    up = get_next_sqrt_price_from_input(price, liquidity, 10 ** 15, False)
    assert down < price
    assert up > price


# ---------------------------------------------------------------------------
# V3/V4 cross-tick engine: cross-validated against
# tools.wp3_precision_quotes.PrecisionUniswapV3Pool (a prior-verified,
# independently-written tick-crossing implementation) in a live spot-check
# during development; here we re-assert the same scenario is stable.
# ---------------------------------------------------------------------------

def test_local_quote_cross_tick_matches_reference_engine():
    from tools.shadow.local_state import LocalTickWindow
    from tools.shadow.local_quote import quote_leg_v3_v4
    from tools.wp3_precision_quotes import PrecisionUniswapV3Pool

    tick = -197156
    liq = 1_000_000_000_000_000_000
    fee = 500
    tick_spacing = 10
    ticks_data = {
        -197170: -400_000_000_000_000_000,
        -197160: -500_000_000_000_000_000,
        -197150: 800_000_000_000_000_000,
        -197140: -300_000_000_000_000_000,
    }
    sqrt_price = get_sqrt_ratio_at_tick(tick)
    window = LocalTickWindow(
        ticks=dict(ticks_data), min_observed_tick=-197250, max_observed_tick=-197050,
        tick_spacing=tick_spacing, fee_pips=fee, initialized=True, init_reason="OK",
    )
    ref_pool = PrecisionUniswapV3Pool(
        address="0xabc", token0="0x01", token1="0x02", fee=fee, tick_spacing=tick_spacing,
        sqrt_price_x96=sqrt_price, tick=tick, liquidity=liq,
        min_observed_tick=-197250, max_observed_tick=-197050, ticks_data=ticks_data,
    )

    for amt_usdg in (25, 300, 5000, 25000):
        for zero_for_one in (True, False):
            amt = amt_usdg * 1_000_000
            ref = ref_pool.quote_exact_input("0x01" if zero_for_one else "0x02", amt)
            mine = quote_leg_v3_v4(sqrt_price, tick, liq, fee, tick_spacing, window, zero_for_one, amt)
            assert mine.ok
            assert mine.amount_out == ref["amount_out"], (amt_usdg, zero_for_one, mine, ref)
            assert mine.ticks_crossed == ref["ticks_crossed"]


def test_local_quote_cross_tick_state_range_incomplete():
    from tools.shadow.local_state import LocalTickWindow
    from tools.shadow.local_quote import quote_leg_v3_v4

    tick = -197156
    sqrt_price = get_sqrt_ratio_at_tick(tick)
    window = LocalTickWindow(
        ticks={}, min_observed_tick=-197250, max_observed_tick=-197050,
        tick_spacing=10, fee_pips=500, initialized=True, init_reason="OK",
    )
    # Mirrors tools.wp3_precision_quotes.py's own "range_exceeded_rejection"
    # edge case exactly: token1 (quote asset, e.g. USDG) in, zero_for_one=False,
    # an amount far too large for a liquidity=1e18 pool to absorb within a
    # ~200-tick window without crossing beyond it.
    huge_amount = 500_000_000 * 10 ** 6
    result = quote_leg_v3_v4(sqrt_price, tick, 10 ** 18, 500, 10, window, False, huge_amount)
    assert not result.ok
    assert "STATE_RANGE_INCOMPLETE" in result.reason


def test_local_quote_uninitialized_window_rejected():
    from tools.shadow.local_state import LocalTickWindow
    from tools.shadow.local_quote import quote_leg_v3_v4

    window = LocalTickWindow(initialized=False, init_reason="SLOT0_CALL_FAILED")
    result = quote_leg_v3_v4(get_sqrt_ratio_at_tick(0), 0, 10 ** 18, 500, 10, window, True, 1000)
    assert not result.ok
    assert "LOCAL_STATE_NOT_INITIALIZED" in result.reason


# ---------------------------------------------------------------------------
# V2: fee variants (not all pools are 30bps)
# ---------------------------------------------------------------------------

def test_v2_amount_out_matches_adapter_for_nonstandard_fee():
    meta = {"factory": "0x000000000000000000000000000000deadbeef", "fee": 25}  # 0.25%, not 30bps
    fee = resolve_v2_fee(meta, fee_table={})
    assert fee.ok
    assert fee.fee_numerator == 25 and fee.fee_denominator == 10_000
    got = get_v2_amount_out(1_000_000, 500_000_000, 500_000_000, fee)
    want = compute_v2_amount_out(1_000_000, 500_000_000, 500_000_000, 25, 10_000)
    assert got == want


def test_v2_fee_table_takes_priority_over_registry_fallback():
    fee_table = {
        "0xfeefee0000000000000000000000000000feee": {
            "fee_numerator": 20, "fee_denominator": 10_000, "source": "test", "verified": True,
        }
    }
    meta = {"factory": "0xFeeFee0000000000000000000000000000FEEE", "fee": 30}
    fee = resolve_v2_fee(meta, fee_table=fee_table)
    assert fee.ok
    assert fee.fee_numerator == 20  # from the (higher-priority) fee table, not the registry's 30


def test_v2_fee_unresolvable_without_fabricating_a_default():
    meta = {"factory": "0xunknown0000000000000000000000000000dead", "fee": None}
    fee = resolve_v2_fee(meta, fee_table={})
    assert not fee.ok
    assert "UNSUPPORTED_V2_FEE_UNKNOWN" in fee.reason
