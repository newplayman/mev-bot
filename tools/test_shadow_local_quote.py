#!/usr/bin/env python3
"""
tools/test_shadow_local_quote.py -- R16-LOCALQUOTE zero-network unit tests
for tools/shadow/local_quote.py: two-leg quoting (V2<->V3 mixed), the V4
hooks!=0 fallback gate, and the golden-section integer size search. No RPC.
"""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.amm_math.tickmath import get_sqrt_ratio_at_tick
from tools.shadow.local_state import LocalTickWindow
from tools.shadow.local_quote import local_quote_two_leg, search_optimal_size


def _v3_state(sqrt_price_x96, tick, liquidity):
    return SimpleNamespace(sqrt_price_x96=sqrt_price_x96, tick=tick, liquidity=liquidity,
                            reserve0=None, reserve1=None)


def _v2_state(reserve0, reserve1):
    return SimpleNamespace(sqrt_price_x96=None, tick=None, liquidity=None,
                            reserve0=reserve0, reserve1=reserve1)


TOK_QUOTE = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"  # USDG-shaped
TOK_BASE = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"  # WETH-shaped


def test_two_leg_v2_to_v3_ok():
    pool_v2 = {"pool": "0x" + "11" * 20, "token0": TOK_QUOTE, "token1": TOK_BASE,
               "is_v3": False, "is_v4": False, "factory": "0xnofactory"}
    pool_v3 = {"pool": "0x" + "22" * 20, "token0": TOK_BASE, "token1": TOK_QUOTE,
               "is_v3": True, "is_v4": False, "fee": 3000, "tickSpacing": 60}

    state_v2 = _v2_state(reserve0=10_000_000 * 10**6, reserve1=4000 * 10**18)
    tick = -80000
    state_v3 = _v3_state(get_sqrt_ratio_at_tick(tick), tick, 5 * 10**18)
    window = LocalTickWindow(ticks={}, min_observed_tick=tick - 100_000, max_observed_tick=tick + 100_000,
                              tick_spacing=60, fee_pips=3000, initialized=True, init_reason="OK")

    v2_fee_table = {}  # forces registry-fee fallback
    pool_v2["fee"] = 30  # 0.30% (bps convention in registry)

    result, elapsed_ms = local_quote_two_leg(
        tok_quote=TOK_QUOTE, tok_base=TOK_BASE, amount_in=1000 * 10**6,
        pool_meta_cheap=pool_v2, pool_meta_expensive=pool_v3,
        state_cheap=state_v2, state_expensive=state_v3,
        local_windows={pool_v3["pool"]: window}, v2_fee_table=v2_fee_table,
    )
    assert result.ok, result.reason
    assert result.leg1_out > 0
    assert result.leg2_out > 0
    assert elapsed_ms >= 0.0


def test_v4_hooks_nonzero_forces_fallback():
    pool_cheap = {"pool": "0x" + "33" * 20, "token0": TOK_QUOTE, "token1": TOK_BASE,
                  "is_v3": False, "is_v4": True, "fee": 3000, "tickSpacing": 60,
                  "hooks": "0x0000000000000000000000000000000000000001"}
    pool_expensive = {"pool": "0x" + "44" * 20, "token0": TOK_BASE, "token1": TOK_QUOTE,
                       "is_v3": True, "is_v4": False, "fee": 3000, "tickSpacing": 60}
    tick = -80000
    state_a = _v3_state(get_sqrt_ratio_at_tick(tick), tick, 5 * 10**18)
    state_b = _v3_state(get_sqrt_ratio_at_tick(tick), tick, 5 * 10**18)

    result, elapsed_ms = local_quote_two_leg(
        tok_quote=TOK_QUOTE, tok_base=TOK_BASE, amount_in=1000 * 10**6,
        pool_meta_cheap=pool_cheap, pool_meta_expensive=pool_expensive,
        state_cheap=state_a, state_expensive=state_b, local_windows={},
    )
    assert not result.ok
    assert "V4_HOOKS_NONZERO_UNTRUSTED_LOCAL" in result.reason


def test_v2_unknown_fee_forces_fallback_not_a_guessed_default():
    pool_v2 = {"pool": "0x" + "55" * 20, "token0": TOK_QUOTE, "token1": TOK_BASE,
               "is_v3": False, "is_v4": False, "factory": "0xunknownfactory", "fee": None}
    pool_v3 = {"pool": "0x" + "66" * 20, "token0": TOK_BASE, "token1": TOK_QUOTE,
               "is_v3": True, "is_v4": False, "fee": 3000, "tickSpacing": 60}
    state_v2 = _v2_state(reserve0=10_000_000 * 10**6, reserve1=4000 * 10**18)
    tick = -80000
    state_v3 = _v3_state(get_sqrt_ratio_at_tick(tick), tick, 5 * 10**18)
    window = LocalTickWindow(ticks={}, min_observed_tick=tick - 100_000, max_observed_tick=tick + 100_000,
                              tick_spacing=60, fee_pips=3000, initialized=True, init_reason="OK")

    result, _ = local_quote_two_leg(
        tok_quote=TOK_QUOTE, tok_base=TOK_BASE, amount_in=1000 * 10**6,
        pool_meta_cheap=pool_v2, pool_meta_expensive=pool_v3,
        state_cheap=state_v2, state_expensive=state_v3,
        local_windows={pool_v3["pool"]: window}, v2_fee_table={},
    )
    assert not result.ok
    assert "UNSUPPORTED_V2_FEE_UNKNOWN" in result.reason


# ---------------------------------------------------------------------------
# Size search
# ---------------------------------------------------------------------------

def test_search_optimal_size_finds_peak_of_concave_profit():
    # A synthetic concave profit function with a known analytic peak at x=4000:
    # profit(x) = -(x - 4000)^2 // 1000 + 50000 (integer parabola).
    def profit_fn(x):
        return -((x - 4000) ** 2) // 1000 + 50000

    best_x, best_p, evals = search_optimal_size(profit_fn, lo=1, hi=10000, min_step=1, max_evals=60)
    assert abs(best_x - 4000) <= 5, f"best_x={best_x} too far from true peak 4000"
    assert evals <= 60


def test_search_optimal_size_handles_infeasible_region():
    # Feasible (returns a real profit) only for x <= 3000; infeasible (None) above.
    def profit_fn(x):
        if x > 3000:
            return None
        return -((x - 2000) ** 2) // 500 + 10000

    best_x, best_p, evals = search_optimal_size(profit_fn, lo=1, hi=10000, min_step=1, max_evals=80)
    assert best_x <= 3000
    assert best_p > 0


def test_search_optimal_size_all_infeasible_reports_sentinel():
    def profit_fn(x):
        return None

    best_x, best_p, evals = search_optimal_size(profit_fn, lo=1, hi=1000, min_step=1, max_evals=20)
    assert best_p == -1


def test_direction_constant_matches_confirmed_contract_semantics():
    """
    Regression guard (coordinator-review finding, 2026-09-26): CONFIRMED
    against contracts/ExecSimArbV4.sol::executeArbMixed -- "Leg 1: swap
    tokenQuote -> tokenBase" executes on `(direction == 1) ? legA : legB`,
    and tools.shadow.calldata.build_exec_sim_arb_v4_calldata always assigns
    legA=pool_cheap, legB=pool_expensive. So direction=1 is REQUIRED for
    leg1 to execute on pool_cheap (the only economically sensible order for
    a same-pair two-pool spread, which tools.shadow.detect.judge_pair
    already fixes). The original R16-LOCALQUOTE submission had this
    constant wrong (set to 2, from an unverified guess), which silently made
    tools/shadow/verify_local_quote.py compare the WRONG pool's output
    against every direction=2 record's "leg1" -- see that module's
    verify_records() docstring/comments for the full writeup. This test
    exists so a future edit cannot silently flip it back without a failing
    test forcing a second look.
    """
    from tools.shadow.local_quote import DIRECTION_QUOTE_ON_CHEAP_FIRST
    assert DIRECTION_QUOTE_ON_CHEAP_FIRST == 1
