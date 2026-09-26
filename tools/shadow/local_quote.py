#!/usr/bin/env python3
"""
tools/shadow/local_quote.py -- R16-LOCALQUOTE: the local (zero eth_call on
the hot path) two-leg quoter and integer size search.

quote_leg_v2 / quote_leg_v3_v4 compute ONE leg's exact output from in-memory
state (tools.shadow.amm_state.PoolState for V2 reserves / V3-V4
sqrtPriceX96-tick-liquidity, tools.shadow.local_state.LocalTickWindow for
V3/V4 initialized-tick liquidityNet) using tools.shadow.amm_math -- the same
integer math Uniswap's own contracts execute, so a correct implementation
should reproduce the on-chain quoter/executor's output wei-for-wei (this is
exactly what deliverable 3's replay against real quoted/executed records
checks).

local_quote_two_leg mirrors tools.shadow.quote.QuoteResult's shape/fields so
tools/shadow/pipeline.py can treat a local result and an eth_call result
interchangeably at the call site.

search_optimal_size finds the trade size that maximizes ROUND-TRIP OUTPUT
MINUS INPUT (a proxy for gross profit in tok_quote units, before gas/tax --
matching tools/shadow/sizing.py's later net-profit step) over
[1, cap_wei] using a golden-section search. This assumes the round-trip
profit function is unimodal (concave) in size -- true for two AMM legs of
the SAME curvature family (V2 constant-product or V3/V4 concentrated
liquidity both have strictly diminishing marginal output on every leg), but
NOT proven true in general for an arbitrary/adversarial liquidity
distribution (e.g. a deliberately crafted non-monotonic tick layout) --
tools/test_shadow_local_quote.py documents this assumption's test coverage
(a smooth two-leg V3 case plus a multi-tick-crossing case) rather than
claiming an unconditional global-optimum guarantee.
"""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.amm_math.swapmath import compute_swap_step  # noqa: E402
from tools.shadow.amm_math.tickmath import get_sqrt_ratio_at_tick  # noqa: E402
from tools.shadow.amm_math.v2_math import V2FeeResolution, get_v2_amount_out, resolve_v2_fee  # noqa: E402
from tools.shadow.local_state import LocalTickWindow, v4_hooks_nonzero  # noqa: E402
from tools.shadow.quote import DEFAULT_MEDIAN_GAS_USED, QuoteResult  # noqa: E402

# CONFIRMED against contracts/ExecSimArbV4.sol::executeArbMixed (coordinator
# review follow-up, 2026-09-26): "Leg 1: swap tokenQuote -> tokenBase" is
# executed on `(direction == 1) ? legA : legB` (and leg 2, tokenBase ->
# tokenQuote, on whichever of legA/legB direction==1 did NOT pick). Every
# caller of tools.shadow.calldata.build_exec_sim_arb_v4_calldata (see that
# module: `leg_a = leg_bytes_for_pool(pool_cheap_key, ...)`,
# `leg_b = leg_bytes_for_pool(pool_expensive_key, ...)`) assigns
# legA=pool_cheap, legB=pool_expensive -- so direction=1 is the one that
# makes leg 1 execute on pool_cheap, matching tools.shadow.detect.judge_pair's
# already-fixed economically sensible order (spend tok_quote on pool_cheap
# first, receive tok_quote back from pool_expensive). This constant was
# WRONGLY set to 2 in the original R16-LOCALQUOTE submission (an unverified
# guess from a small, misleading sample where pool_a happened to be cheap in
# direction=2 records too) -- verify_local_quote.py's initial wei-exact
# comparison silently used the WRONG pool for "leg1" on every direction=2
# record because of this same error, which is what actually produced that
# task's reported "local is 2-8% low" bias (not a local-math bug: see that
# module's updated docstring and R16-LOCALQUOTE's PR #50 for the full
# writeup of this finding).
DIRECTION_QUOTE_ON_CHEAP_FIRST = 1


@dataclass
class LocalLegResult:
    ok: bool
    reason: str
    amount_out: int = 0
    ticks_crossed: int = 0
    sqrt_price_after: Optional[int] = None


def quote_leg_v2(reserve_in: int, reserve_out: int, amount_in: int, fee: V2FeeResolution) -> LocalLegResult:
    if not fee.ok:
        return LocalLegResult(ok=False, reason=fee.reason)
    if reserve_in is None or reserve_out is None or reserve_in <= 0 or reserve_out <= 0:
        return LocalLegResult(ok=False, reason="MISSING_OR_ZERO_V2_RESERVES")
    if amount_in <= 0:
        return LocalLegResult(ok=False, reason="ZERO_AMOUNT_IN")
    out = get_v2_amount_out(amount_in, reserve_in, reserve_out, fee)
    return LocalLegResult(ok=True, reason="OK", amount_out=out)


def quote_leg_v3_v4(
    sqrt_price_x96: int, tick: int, liquidity: int, fee_pips: int, tick_spacing: int,
    window: LocalTickWindow, zero_for_one: bool, amount_in: int,
) -> LocalLegResult:
    if amount_in <= 0:
        return LocalLegResult(ok=False, reason="ZERO_AMOUNT_IN")
    if not window.initialized:
        return LocalLegResult(ok=False, reason=f"LOCAL_STATE_NOT_INITIALIZED: {window.init_reason}")
    if sqrt_price_x96 is None or liquidity is None or tick is None:
        return LocalLegResult(ok=False, reason="MISSING_V3V4_STATE")

    curr_price = sqrt_price_x96
    curr_tick = tick
    curr_liq = liquidity
    rem = amount_in
    total_out = 0
    ticks_crossed = 0
    sorted_ticks = sorted(window.ticks.keys())

    # Bound iterations: at most one step per initialized tick in range, plus
    # one final partial step -- a runaway loop would indicate a state bug,
    # not legitimate math, so this is a defensive cap, not a tuning knob.
    max_iterations = len(sorted_ticks) + 4
    iterations = 0

    while rem > 0:
        iterations += 1
        if iterations > max_iterations:
            return LocalLegResult(ok=False, reason="ITERATION_CAP_EXCEEDED")
        if curr_tick < window.min_observed_tick or curr_tick > window.max_observed_tick:
            return LocalLegResult(ok=False, reason="STATE_RANGE_INCOMPLETE")

        if zero_for_one:
            candidates = [t for t in sorted_ticks if t <= curr_tick]
            next_tick = candidates[-1] if candidates else window.min_observed_tick
        else:
            candidates = [t for t in sorted_ticks if t > curr_tick]
            next_tick = candidates[0] if candidates else window.max_observed_tick

        if next_tick < window.min_observed_tick or next_tick > window.max_observed_tick:
            return LocalLegResult(ok=False, reason="STATE_RANGE_INCOMPLETE")

        next_price = get_sqrt_ratio_at_tick(next_tick)

        if curr_liq == 0:
            # No liquidity active at the current tick: jump straight to the
            # next initialized tick (matches Uniswap core's own zero-
            # liquidity fast path in Pool.swap's step loop).
            curr_price = next_price
            if curr_price == sqrt_price_x96 and rem == amount_in:
                pass  # first iteration, no-op guard against infinite loop on identical price
            liq_net = window.ticks.get(next_tick, 0)
            if zero_for_one:
                curr_liq -= liq_net
                curr_tick = next_tick - 1
            else:
                curr_liq += liq_net
                curr_tick = next_tick
            ticks_crossed += 1
            continue

        sqrt_price_next, amount_in_used, amount_out, _fee_amount = compute_swap_step(
            curr_price, next_price, curr_liq, rem, fee_pips, zero_for_one,
        )
        rem -= amount_in_used
        total_out += amount_out
        curr_price = sqrt_price_next

        if curr_price == next_price:
            if ((zero_for_one and next_tick <= window.min_observed_tick)
                    or (not zero_for_one and next_tick >= window.max_observed_tick)) and rem > 0:
                return LocalLegResult(ok=False, reason="STATE_RANGE_INCOMPLETE")
            liq_net = window.ticks.get(next_tick, 0)
            if zero_for_one:
                curr_liq -= liq_net
                curr_tick = next_tick - 1
            else:
                curr_liq += liq_net
                curr_tick = next_tick
            ticks_crossed += 1
        elif amount_in_used == 0 and amount_out == 0:
            # No progress possible (liquidity exhausted mid-range) -- avoid
            # spinning forever; report honestly rather than looping.
            return LocalLegResult(ok=False, reason="NO_PROGRESS_INSUFFICIENT_LIQUIDITY")

    return LocalLegResult(ok=True, reason="OK", amount_out=total_out, ticks_crossed=ticks_crossed, sqrt_price_after=curr_price)


def local_quote_two_leg(
    tok_quote: str, tok_base: str, amount_in: int,
    pool_meta_cheap: Dict[str, Any], pool_meta_expensive: Dict[str, Any],
    state_cheap: Any, state_expensive: Any,
    local_windows: Dict[str, LocalTickWindow],
    v2_fee_table: Optional[Dict[str, Any]] = None,
    tok_quote_decimals: int = 18,
    current_block: Optional[int] = None,
    max_window_snapshot_age_blocks: Optional[int] = None,
) -> Tuple[QuoteResult, float]:
    """
    state_cheap/state_expensive: tools.shadow.amm_state.PoolState for each
    pool (current reserves for V2, sqrtPriceX96/tick/liquidity for V3/V4).
    local_windows: LocalStateStore.windows -- required for any V3/V4 leg.

    current_block / max_window_snapshot_age_blocks: R17-LOCALQUOTE-
    CORRECTNESS (P3) freshness gate on the window-bootstrap-snapshot
    fallback inside _quote_one_leg -- see that function's docstring. Both
    None (the default) disables the gate entirely (pre-existing behavior,
    still exercised by every test that does not pass these two).

    Returns (QuoteResult, elapsed_ms). ok=False (with a specific `reason`)
    for any fallback case: hooks!=0, uninitialized state, tick-range
    exhaustion, unknown V2 fee -- callers are expected to fall back to
    eth_call quoting on ok=False, exactly as documented in the R16-
    LOCALQUOTE task background. elapsed_ms is measured (wall, perf_counter)
    for BOTH the ok and not-ok path, since "how long did local quoting take
    before it had to give up and fall back" is itself a real latency figure
    worth recording (see tools/shadow/bench_local_quote.py).
    """
    t0 = time.perf_counter_ns()

    def _fail(reason: str) -> Tuple[QuoteResult, float]:
        elapsed = (time.perf_counter_ns() - t0) / 1e6
        return QuoteResult(ok=False, reason=reason), elapsed

    if pool_meta_cheap.get("is_v4") and v4_hooks_nonzero(pool_meta_cheap):
        return _fail("V4_HOOKS_NONZERO_UNTRUSTED_LOCAL:cheap")
    if pool_meta_expensive.get("is_v4") and v4_hooks_nonzero(pool_meta_expensive):
        return _fail("V4_HOOKS_NONZERO_UNTRUSTED_LOCAL:expensive")

    leg1 = _quote_one_leg(pool_meta_cheap, state_cheap, local_windows, tok_quote, amount_in, v2_fee_table,
                           current_block, max_window_snapshot_age_blocks)
    if not leg1.ok:
        return _fail(f"LEG1_{leg1.reason}")

    leg2 = _quote_one_leg(pool_meta_expensive, state_expensive, local_windows, tok_base, leg1.amount_out, v2_fee_table,
                           current_block, max_window_snapshot_age_blocks)
    if not leg2.ok:
        return _fail(f"LEG2_{leg2.reason}")

    gross_profit = leg2.amount_out - amount_in
    elapsed_ms = (time.perf_counter_ns() - t0) / 1e6

    result = QuoteResult(
        ok=True, reason="OK", size_quote_units=amount_in, direction=DIRECTION_QUOTE_ON_CHEAP_FIRST,
        leg1_out=leg1.amount_out, leg2_out=leg2.amount_out, gross_profit_quote_units=gross_profit,
        model_cheap=2, model_expensive=2, tok_quote=tok_quote, tok_base=tok_base,
        tok_quote_decimals=tok_quote_decimals,
    )
    return result, elapsed_ms


def _quote_one_leg(
    pool_meta: Dict[str, Any], state: Any, local_windows: Dict[str, LocalTickWindow],
    token_in: str, amount_in: int, v2_fee_table: Optional[Dict[str, Any]],
    current_block: Optional[int] = None,
    max_window_snapshot_age_blocks: Optional[int] = None,
) -> LocalLegResult:
    is_v3 = bool(pool_meta.get("is_v3"))
    is_v4 = bool(pool_meta.get("is_v4"))
    token_in = token_in.lower()

    if not is_v3 and not is_v4:
        fee = resolve_v2_fee(pool_meta, fee_table=v2_fee_table)
        token0 = pool_meta.get("token0", "").lower()
        if token_in == token0:
            reserve_in, reserve_out = state.reserve0, state.reserve1
        else:
            reserve_in, reserve_out = state.reserve1, state.reserve0
        return quote_leg_v2(reserve_in, reserve_out, amount_in, fee)

    pool_key = pool_meta.get("pool", "").lower()
    window = local_windows.get(pool_key)
    if window is None:
        return LocalLegResult(ok=False, reason="NO_LOCAL_TICK_WINDOW")

    token0 = pool_meta.get("token0", "").lower()
    zero_for_one = (token_in == token0)
    fee_pips = int(pool_meta.get("fee", 0))
    tick_spacing = int(pool_meta.get("tickSpacing", 1) or 1)

    # R17-LOCALQUOTE-BOOTSTRAP root cause: tools.shadow.amm_state.PoolState
    # (state.sqrt_price_x96/tick/liquidity) is populated ONLY by observing a
    # live Swap log on THIS EXACT pool (see amm_state.update_from_log) -- for
    # a pool that has not itself swapped since this process started, those
    # fields stay None indefinitely, even once local_state.py's bootstrap
    # (init_v3_window/init_v4_window) has already fetched slot0()/liquidity()
    # via eth_call for exactly this purpose and snapshotted them onto the
    # LocalTickWindow itself (see that dataclass's docstring: "Snapshotted AT
    # BOOTSTRAP TIME"). Before this fix, quote_leg_v3_v4 only ever looked at
    # `state`, so a correctly-bootstrapped window with real ticks data was
    # still reported as MISSING_V3V4_STATE and fell back to eth_call -- this
    # was the dominant real-world fallback reason (LEG1_MISSING_V3V4_STATE,
    # 384/639 signals in the pre-fix R17 smoke run). Prefer the live,
    # continuously-updated state (freshest, reflects every swap since
    # bootstrap); fall back to the window's own bootstrap-time snapshot
    # (staler, refreshed every --local-state-refresh-interval-seconds) only
    # when the live state has never been populated. All three fields are
    # taken from the SAME source together (never mixed) so a quote is never
    # computed from a live price paired with a stale window liquidity or
    # vice versa.
    #
    # R17-LOCALQUOTE-CORRECTNESS (P3): the window-snapshot fallback branch
    # additionally requires the snapshot to be FRESH -- current_block minus
    # window.last_refresh_block must be within max_window_snapshot_age_blocks
    # (both None disables this gate, matching pre-P3 behavior). This was
    # investigated as a candidate cause of a live run's 8/8 local-vs-verify
    # mismatch; the ACTUAL primary cause of that mismatch was found to be a
    # sizing mismatch between local's own continuously-searched amount_in
    # and verify's fixed-grid on-chain quoter call (fixed separately in
    # tools/shadow/pipeline.py's local+verify audit -- see
    # R17_LOCALQUOTE_CORRECTNESS_CN.md), but this freshness gate is still a
    # real, independent correctness requirement the task explicitly asked
    # for and is added regardless.
    if state.sqrt_price_x96 is not None and state.tick is not None and state.liquidity is not None:
        sqrt_price_x96, tick, liquidity = state.sqrt_price_x96, state.tick, state.liquidity
    elif (window.initialized and window.sqrt_price_x96 is not None
          and window.tick is not None and window.liquidity is not None):
        if (max_window_snapshot_age_blocks is not None and current_block is not None
                and window.last_refresh_block is not None
                and (current_block - window.last_refresh_block) > max_window_snapshot_age_blocks):
            return LocalLegResult(
                ok=False,
                reason=(f"WINDOW_SNAPSHOT_STALE:age_blocks={current_block - window.last_refresh_block}"
                        f">max={max_window_snapshot_age_blocks}"),
            )
        sqrt_price_x96, tick, liquidity = window.sqrt_price_x96, window.tick, window.liquidity
    else:
        sqrt_price_x96, tick, liquidity = state.sqrt_price_x96, state.tick, state.liquidity

    return quote_leg_v3_v4(
        sqrt_price_x96=sqrt_price_x96, tick=tick, liquidity=liquidity,
        fee_pips=fee_pips, tick_spacing=tick_spacing, window=window,
        zero_for_one=zero_for_one, amount_in=amount_in,
    )


# ---------------------------------------------------------------------------
# Integer size search (golden-section) under a flashloan cap
# ---------------------------------------------------------------------------

_GOLDEN_RATIO = (5 ** 0.5 - 1) / 2  # ~0.618


def search_optimal_size(
    profit_fn, lo: int, hi: int, min_step: int = 1, max_evals: int = 60,
) -> Tuple[int, int, int]:
    """
    profit_fn(amount_in:int) -> Optional[int] (round-trip profit in
    tok_quote units, or None if this size is infeasible -- e.g. exceeds the
    locally-loaded tick window or a flashloan cap). Two phases:

      1. Feasibility-boundary bisection: this assumes feasibility is
         MONOTONIC in size (true for this task's actual feasibility causes
         -- exceeding the locally-loaded tick window, or exceeding a
         flashloan cap -- both of which become MORE likely, never less, as
         size grows), so it finds the largest x in [lo, hi] for which
         profit_fn(x) is not None via bisection, in O(log(hi-lo)) evals. If
         profit_fn(lo) itself is None, nothing in range is feasible and
         this returns immediately (sentinel below) -- this phase does NOT
         assume unimodality, only monotonic feasibility.
      2. Golden-section search for the profit-maximizing size within
         [lo, feasible_hi], assuming profit_fn is unimodal there (see
         module docstring) -- every evaluation in this phase is feasible by
         construction, so no infeasible-tie-breaking ambiguity remains.

    Returns (best_amount_in, best_profit, evaluations_used). best_profit is
    -1 (sentinel, never a real profit value since profit_fn returns an int
    or None) if lo itself is infeasible.
    """
    evals = 0
    best_x, best_p = lo, -1

    def probe(x: int) -> Optional[int]:
        nonlocal evals, best_x, best_p
        evals += 1
        p = profit_fn(x)
        if p is not None and p > best_p:
            best_x, best_p = x, p
        return p

    if hi <= lo:
        probe(lo)
        return best_x, best_p, evals

    p_lo = probe(lo)
    if p_lo is None:
        return lo, -1, evals  # nothing in [lo, hi] is feasible

    # Phase 1: bisect for the feasibility boundary (largest feasible x).
    feasible_hi = lo
    a, b = lo, hi
    while b - a > 1 and evals < max_evals:
        mid = (a + b) // 2
        if probe(mid) is not None:
            a = mid
            feasible_hi = mid
        else:
            b = mid
    feasible_hi = max(feasible_hi, lo)

    # Phase 2: golden-section search for the profit peak within [lo, feasible_hi].
    a, b = lo, feasible_hi
    while (b - a) > min_step and evals < max_evals:
        c = b - int(round((b - a) * _GOLDEN_RATIO))
        d = a + int(round((b - a) * _GOLDEN_RATIO))
        if c <= a:
            c = a + 1
        if d >= b:
            d = b - 1
        if c >= d:
            probe(c)
            break
        fc, fd = probe(c), probe(d)
        fc = fc if fc is not None else -(1 << 200)
        fd = fd if fd is not None else -(1 << 200)
        if fc > fd:
            b = d
        else:
            a = c

    return best_x, best_p, evals


# ---------------------------------------------------------------------------
# High-level entrypoint mirroring tools.shadow.quote.quote_signal's
# interface, for tools/shadow/pipeline.py's --quote-mode branch.
# ---------------------------------------------------------------------------

@dataclass
class LocalQuoteSignalResult:
    quote: QuoteResult
    latency_ms: float
    search_evals: int
    fallback_reason: str  # "" when quote.ok is True


def local_quote_signal(
    signal: Any,
    pool_meta_cheap: Dict[str, Any],
    pool_meta_expensive: Dict[str, Any],
    pool_states: Dict[str, Any],
    local_windows: Dict[str, LocalTickWindow],
    eth_price_usd: Optional[float],
    flashloan_cap_wei_by_asset: Dict[str, int],
    v2_fee_table: Optional[Dict[str, Any]] = None,
    min_probe_amount_units: int = 1_000,
    max_search_evals: int = 40,
    current_block: Optional[int] = None,
    max_window_snapshot_age_blocks: Optional[int] = None,
) -> LocalQuoteSignalResult:
    """
    signal: tools.shadow.detect.MispriceSignal (pair, pool_cheap,
    pool_expensive). pool_states: tools.shadow.amm_state.PoolStateStore.states
    (pool_addr(lower) -> PoolState) -- the SAME live state the eth_call path's
    caller already has, just not re-fetched via RPC here. Mirrors
    tools.shadow.quote.quote_signal's asset-resolution logic (USDG/USDC/WETH
    quote-leg identification) so the two paths pick the identical
    tok_quote/tok_base/decimals for the same signal.

    current_block / max_window_snapshot_age_blocks: forwarded unchanged to
    local_quote_two_leg / _quote_one_leg -- see local_quote_two_leg's
    docstring (R17-LOCALQUOTE-CORRECTNESS P3).
    """
    t0 = time.perf_counter_ns()
    from tools.radar_full_scanner import USDC_ADDR, USDG_ADDR, WETH_ADDR  # noqa: E402 (avoid import cycle at module load)

    pair = signal.pair
    if USDG_ADDR in pair:
        tok_quote, decimals = USDG_ADDR, 6
    elif USDC_ADDR in pair:
        tok_quote, decimals = USDC_ADDR, 6
    elif WETH_ADDR in pair:
        tok_quote, decimals = WETH_ADDR, 18
    else:
        elapsed = (time.perf_counter_ns() - t0) / 1e6
        return LocalQuoteSignalResult(
            quote=QuoteResult(ok=False, reason="UNPRICED_TOKEN_PAIR: pair has no USDG/USDC/WETH leg to price in"),
            latency_ms=elapsed, search_evals=0, fallback_reason="UNPRICED_TOKEN_PAIR",
        )
    tok_base = pair[0] if pair[1] == tok_quote else pair[1]
    asset_label = {"USDG": USDG_ADDR, "USDC": USDC_ADDR, "WETH": WETH_ADDR}
    asset_name = next((k for k, v in asset_label.items() if v == tok_quote), None)
    cap = flashloan_cap_wei_by_asset.get(asset_name) if asset_name else None

    state_cheap = pool_states.get(signal.pool_cheap)
    state_expensive = pool_states.get(signal.pool_expensive)
    if state_cheap is None or state_expensive is None:
        elapsed = (time.perf_counter_ns() - t0) / 1e6
        return LocalQuoteSignalResult(
            quote=QuoteResult(ok=False, reason="MISSING_POOL_STATE"),
            latency_ms=elapsed, search_evals=0, fallback_reason="MISSING_POOL_STATE",
        )

    def try_amount(amount_in: int) -> Tuple[QuoteResult, float]:
        return local_quote_two_leg(
            tok_quote=tok_quote, tok_base=tok_base, amount_in=amount_in,
            pool_meta_cheap=pool_meta_cheap, pool_meta_expensive=pool_meta_expensive,
            state_cheap=state_cheap, state_expensive=state_expensive,
            local_windows=local_windows, v2_fee_table=v2_fee_table, tok_quote_decimals=decimals,
            current_block=current_block, max_window_snapshot_age_blocks=max_window_snapshot_age_blocks,
        )

    hi = cap if (cap is not None and cap > min_probe_amount_units) else min_probe_amount_units * 1000
    last_quote_by_amount: Dict[int, QuoteResult] = {}

    def profit_fn(amount_in: int) -> Optional[int]:
        q, _elapsed = try_amount(amount_in)
        last_quote_by_amount[amount_in] = q
        if not q.ok:
            return None
        return q.gross_profit_quote_units

    best_x, best_p, evals = search_optimal_size(profit_fn, lo=min_probe_amount_units, hi=hi, max_evals=max_search_evals)
    elapsed_ms = (time.perf_counter_ns() - t0) / 1e6

    best_quote = last_quote_by_amount.get(best_x)
    if best_quote is None or not best_quote.ok:
        # Every probed size was infeasible (e.g. hooks!=0, uninitialized
        # local state, or the smallest probed size already exceeds the
        # locally-loaded tick window) -- surface the LARGEST-amount probe's
        # failure reason (most informative: min_probe_amount_units itself
        # failing is the base-case diagnostic, e.g. LOCAL_STATE_NOT_INITIALIZED).
        base_quote, _ = try_amount(min_probe_amount_units)
        reason = base_quote.reason if not base_quote.ok else "SIZE_SEARCH_FOUND_NO_FEASIBLE_POSITIVE_SIZE"
        return LocalQuoteSignalResult(
            quote=QuoteResult(ok=False, reason=reason), latency_ms=elapsed_ms,
            search_evals=evals, fallback_reason=reason,
        )

    return LocalQuoteSignalResult(quote=best_quote, latency_ms=elapsed_ms, search_evals=evals, fallback_reason="")
