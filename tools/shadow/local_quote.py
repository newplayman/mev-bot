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
from dataclasses import dataclass, field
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
    direction: int = 1,
) -> Tuple[QuoteResult, float]:
    """
    state_cheap/state_expensive: tools.shadow.amm_state.PoolState for each
    pool (current reserves for V2, sqrtPriceX96/tick/liquidity for V3/V4).
    local_windows: LocalStateStore.windows -- required for any V3/V4 leg.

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

    # R20-LPAUDIT: support both direction 1 (cheap first) and direction 2 (expensive first)
    if direction == 1:
        meta1, state1 = pool_meta_cheap, state_cheap
        meta2, state2 = pool_meta_expensive, state_expensive
    elif direction == 2:
        meta1, state1 = pool_meta_expensive, state_expensive
        meta2, state2 = pool_meta_cheap, state_cheap
    else:
        return _fail(f"INVALID_DIRECTION:{direction}")

    leg1 = _quote_one_leg(meta1, state1, local_windows, tok_quote, amount_in, v2_fee_table)
    if not leg1.ok:
        return _fail(f"LEG1_{leg1.reason}")

    leg2 = _quote_one_leg(meta2, state2, local_windows, tok_base, leg1.amount_out, v2_fee_table)
    if not leg2.ok:
        return _fail(f"LEG2_{leg2.reason}")

    gross_profit = leg2.amount_out - amount_in
    elapsed_ms = (time.perf_counter_ns() - t0) / 1e6

    def _model_family(meta: Dict[str, Any]) -> int:
        return 3 if meta.get("is_v4") else 2 if meta.get("is_v3") else 1

    result = QuoteResult(
        ok=True, reason="OK", size_quote_units=amount_in, direction=direction,
        leg1_out=leg1.amount_out, leg2_out=leg2.amount_out, gross_profit_quote_units=gross_profit,
        model_cheap=_model_family(pool_meta_cheap), model_expensive=_model_family(pool_meta_expensive),
        tok_quote=tok_quote, tok_base=tok_base, tok_quote_decimals=tok_quote_decimals,
    )
    return result, elapsed_ms


def _quote_one_leg(
    pool_meta: Dict[str, Any], state: Any, local_windows: Dict[str, LocalTickWindow],
    token_in: str, amount_in: int, v2_fee_table: Optional[Dict[str, Any]],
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

    return quote_leg_v3_v4(
        sqrt_price_x96=state.sqrt_price_x96, tick=state.tick, liquidity=state.liquidity,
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
) -> LocalQuoteSignalResult:
    """
    signal: tools.shadow.detect.MispriceSignal (pair, pool_cheap,
    pool_expensive). pool_states: tools.shadow.amm_state.PoolStateStore.states
    (pool_addr(lower) -> PoolState) -- the SAME live state the eth_call path's
    caller already has, just not re-fetched via RPC here. Mirrors
    tools.shadow.quote.quote_signal's asset-resolution logic (USDG/USDC/WETH
    quote-leg identification) so the two paths pick the identical
    tok_quote/tok_base/decimals for the same signal.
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


# ---------------------------------------------------------------------------
# R20-LPAUDIT: local prescreen estimation (two directions, zero RPC)
# ---------------------------------------------------------------------------

@dataclass
class LocalPrescreenResult:
    ok: bool
    reason: str
    latency_ms: float = 0.0
    # Direction 1
    dir1_ok: bool = False
    dir1_size: Optional[int] = None
    dir1_amount_out: Optional[int] = None
    dir1_gross: Optional[int] = None
    dir1_gross_usd: Optional[float] = None
    dir1_net_usd: Optional[float] = None
    # Direction 2
    dir2_ok: bool = False
    dir2_size: Optional[int] = None
    dir2_amount_out: Optional[int] = None
    dir2_gross: Optional[int] = None
    dir2_gross_usd: Optional[float] = None
    dir2_net_usd: Optional[float] = None
    # Best of both directions
    best_dir: Optional[int] = None
    best_size: Optional[int] = None
    best_gross: Optional[int] = None
    best_gross_usd: Optional[float] = None
    best_net_usd: Optional[float] = None
    # Grid results for matching: (direction, size) -> (gross_profit, leg1_out, leg2_out)
    grid_evals: Dict[Tuple[int, int], Tuple[Optional[int], Optional[int], Optional[int]]] = field(default_factory=dict)
    # Context / tax / blocks
    tax_status: str = "UNKNOWN"
    tax_cost_usd: float = 0.0
    block_cheap: Optional[int] = None
    block_expensive: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "reason": self.reason,
            "latency_ms": self.latency_ms,
            "dir1_ok": self.dir1_ok,
            "dir1_size": self.dir1_size,
            "dir1_amount_out": self.dir1_amount_out,
            "dir1_gross": self.dir1_gross,
            "dir1_gross_usd": self.dir1_gross_usd,
            "dir1_net_usd": self.dir1_net_usd,
            "dir2_ok": self.dir2_ok,
            "dir2_size": self.dir2_size,
            "dir2_amount_out": self.dir2_amount_out,
            "dir2_gross": self.dir2_gross,
            "dir2_gross_usd": self.dir2_gross_usd,
            "dir2_net_usd": self.dir2_net_usd,
            "best_dir": self.best_dir,
            "best_size": self.best_size,
            "best_gross": self.best_gross,
            "best_gross_usd": self.best_gross_usd,
            "best_net_usd": self.best_net_usd,
            "grid_evals": self.grid_evals,
            "tax_status": self.tax_status,
            "tax_cost_usd": self.tax_cost_usd,
            "block_cheap": self.block_cheap,
            "block_expensive": self.block_expensive,
        }


def local_prescreen_estimate(
    signal: Any,
    pool_meta_cheap: Dict[str, Any],
    pool_meta_expensive: Dict[str, Any],
    pool_states: Dict[str, Any],
    local_windows: Dict[str, LocalTickWindow],
    eth_price_usd: Optional[float] = None,
    flashloan_cap_wei_by_asset: Optional[Dict[str, int]] = None,
    v2_fee_table: Optional[Dict[str, Any]] = None,
    tax_probe_cache: Any = None,
    base_fee_wei: Optional[int] = None,
    median_gas_used: Optional[int] = None,
    min_net_profit_usd: float = 0.0,
) -> LocalPrescreenResult:
    """R20-LPAUDIT: Pure-local 2-direction sizing & net-profit estimation for prescreen audit.
    Zero RPC requests. Evaluates both direction 1 and direction 2 across the on-chain amount
    grid and golden-section search, then computes net profit using the exact pipeline formula."""
    t0 = time.perf_counter_ns()
    from tools.radar_full_scanner import USDC_ADDR, USDG_ADDR, WETH_ADDR
    from tools.shadow.quote import AMOUNT_GRID_USDG, lookup_cached_tax_status
    from tools.shadow.sizing import compute_net_profit_usd, quote_units_to_usd

    def _elapsed() -> float:
        return (time.perf_counter_ns() - t0) / 1e6

    pair = signal.pair
    if USDG_ADDR in pair:
        tok_quote, decimals = USDG_ADDR, 6
    elif USDC_ADDR in pair:
        tok_quote, decimals = USDC_ADDR, 6
    elif WETH_ADDR in pair:
        tok_quote, decimals = WETH_ADDR, 18
    else:
        return LocalPrescreenResult(ok=False, reason="UNPRICED_TOKEN_PAIR", latency_ms=_elapsed())

    tok_base = pair[0] if pair[1] == tok_quote else pair[1]
    asset_label = "USDG" if tok_quote == USDG_ADDR else "USDC" if tok_quote == USDC_ADDR else "WETH"
    cap = (flashloan_cap_wei_by_asset or {}).get(asset_label)

    state_cheap = pool_states.get(signal.pool_cheap)
    state_expensive = pool_states.get(signal.pool_expensive)
    block_c = getattr(state_cheap, "block_number", None) if state_cheap else None
    block_e = getattr(state_expensive, "block_number", None) if state_expensive else None

    if state_cheap is None or state_expensive is None:
        return LocalPrescreenResult(
            ok=False, reason="MISSING_POOL_STATE", latency_ms=_elapsed(),
            block_cheap=block_c, block_expensive=block_e,
        )

    # V4 hooks check
    if pool_meta_cheap.get("is_v4") and v4_hooks_nonzero(pool_meta_cheap):
        return LocalPrescreenResult(
            ok=False, reason="V4_HOOKS_NONZERO:cheap", latency_ms=_elapsed(),
            block_cheap=block_c, block_expensive=block_e,
        )
    if pool_meta_expensive.get("is_v4") and v4_hooks_nonzero(pool_meta_expensive):
        return LocalPrescreenResult(
            ok=False, reason="V4_HOOKS_NONZERO:expensive", latency_ms=_elapsed(),
            block_cheap=block_c, block_expensive=block_e,
        )

    # V2 fee check
    is_v3_c, is_v4_c = bool(pool_meta_cheap.get("is_v3")), bool(pool_meta_cheap.get("is_v4"))
    if not is_v3_c and not is_v4_c:
        fee_c = resolve_v2_fee(pool_meta_cheap, fee_table=v2_fee_table)
        if not fee_c.ok or not fee_c.verified:
            r = fee_c.reason if not fee_c.ok else f"UNVERIFIED({fee_c.source})"
            return LocalPrescreenResult(
                ok=False, reason=f"UNVERIFIED_V2_FEE:cheap:{r}", latency_ms=_elapsed(),
                block_cheap=block_c, block_expensive=block_e,
            )

    is_v3_e, is_v4_e = bool(pool_meta_expensive.get("is_v3")), bool(pool_meta_expensive.get("is_v4"))
    if not is_v3_e and not is_v4_e:
        fee_e = resolve_v2_fee(pool_meta_expensive, fee_table=v2_fee_table)
        if not fee_e.ok or not fee_e.verified:
            r = fee_e.reason if not fee_e.ok else f"UNVERIFIED({fee_e.source})"
            return LocalPrescreenResult(
                ok=False, reason=f"UNVERIFIED_V2_FEE:expensive:{r}", latency_ms=_elapsed(),
                block_cheap=block_c, block_expensive=block_e,
            )

    # Local tick window check for V3/V4
    if is_v3_c or is_v4_c:
        win_c = local_windows.get(signal.pool_cheap.lower())
        if win_c is None or not win_c.initialized:
            reason = f"LOCAL_STATE_NOT_INITIALIZED:cheap:{win_c.init_reason if win_c else 'NO_LOCAL_TICK_WINDOW'}"
            return LocalPrescreenResult(
                ok=False, reason=reason, latency_ms=_elapsed(),
                block_cheap=block_c, block_expensive=block_e,
            )

    if is_v3_e or is_v4_e:
        win_e = local_windows.get(signal.pool_expensive.lower())
        if win_e is None or not win_e.initialized:
            reason = f"LOCAL_STATE_NOT_INITIALIZED:expensive:{win_e.init_reason if win_e else 'NO_LOCAL_TICK_WINDOW'}"
            return LocalPrescreenResult(
                ok=False, reason=reason, latency_ms=_elapsed(),
                block_cheap=block_c, block_expensive=block_e,
            )

    # Tax lookup
    tax_res = lookup_cached_tax_status(
        persistent_cache=tax_probe_cache, tok_base=tok_base,
        pool_meta_cheap=pool_meta_cheap, pool_meta_expensive=pool_meta_expensive,
        pool_addr_cheap=signal.pool_cheap, pool_addr_expensive=signal.pool_expensive,
    )
    tax_status = tax_res.status
    tax_deficit_bps = tax_res.total_deficit_bps if tax_status == "KNOWN" else 0.0

    # Amounts in candidate grid
    if decimals == 6:
        candidate_units = [s * 10**6 for s in AMOUNT_GRID_USDG]
    else:
        if not eth_price_usd or eth_price_usd <= 0:
            return LocalPrescreenResult(
                ok=False, reason="MISSING_ETH_PRICE", latency_ms=_elapsed(),
                tax_status=tax_status, block_cheap=block_c, block_expensive=block_e,
            )
        candidate_units = [int((s / eth_price_usd) * 10**18) for s in AMOUNT_GRID_USDG]

    amounts_in = [a for a in candidate_units if cap is None or a <= cap]
    if not amounts_in:
        return LocalPrescreenResult(
            ok=False, reason="FLASHLOAN_CAP_TOO_LOW", latency_ms=_elapsed(),
            tax_status=tax_status, block_cheap=block_c, block_expensive=block_e,
        )

    grid_evals: Dict[Tuple[int, int], Tuple[Optional[int], Optional[int], Optional[int]]] = {}

    def _eval_dir(dir_idx: int) -> Tuple[bool, Optional[QuoteResult], Optional[float], Optional[float]]:
        best_q: Optional[QuoteResult] = None
        best_gross = -999_999_999_999_999_999

        # 1) Evaluate on grid
        for amt in amounts_in:
            q, _ = local_quote_two_leg(
                tok_quote=tok_quote, tok_base=tok_base, amount_in=amt,
                pool_meta_cheap=pool_meta_cheap, pool_meta_expensive=pool_meta_expensive,
                state_cheap=state_cheap, state_expensive=state_expensive,
                local_windows=local_windows, v2_fee_table=v2_fee_table,
                tok_quote_decimals=decimals, direction=dir_idx,
            )
            if q.ok:
                grid_evals[(dir_idx, amt)] = (q.gross_profit_quote_units, q.leg1_out, q.leg2_out)
                if q.gross_profit_quote_units > best_gross:
                    best_gross = q.gross_profit_quote_units
                    best_q = q
            else:
                grid_evals[(dir_idx, amt)] = (None, None, None)

        # 2) Continuous golden-section search
        min_probe = min(amounts_in)
        hi = cap if (cap is not None and cap > min_probe) else min_probe * 1000
        quotes_by_amt: Dict[int, QuoteResult] = {}

        def profit_fn(amount_in: int) -> Optional[int]:
            q_res, _ = local_quote_two_leg(
                tok_quote=tok_quote, tok_base=tok_base, amount_in=amount_in,
                pool_meta_cheap=pool_meta_cheap, pool_meta_expensive=pool_meta_expensive,
                state_cheap=state_cheap, state_expensive=state_expensive,
                local_windows=local_windows, v2_fee_table=v2_fee_table,
                tok_quote_decimals=decimals, direction=dir_idx,
            )
            quotes_by_amt[amount_in] = q_res
            return q_res.gross_profit_quote_units if q_res.ok else None

        best_x, _, _ = search_optimal_size(profit_fn, lo=min_probe, hi=hi, max_evals=20)
        continuous_q = quotes_by_amt.get(best_x)
        if continuous_q is not None and continuous_q.ok and continuous_q.gross_profit_quote_units > best_gross:
            best_q = continuous_q
            best_gross = continuous_q.gross_profit_quote_units

        if best_q is None or not best_q.ok:
            return False, None, None, None

        # Compute net profit in USD
        size_usd = quote_units_to_usd(best_q.size_quote_units, decimals, tok_quote, eth_price_usd)
        gross_usd = quote_units_to_usd(best_q.gross_profit_quote_units, decimals, tok_quote, eth_price_usd)
        tax_cost = size_usd * (tax_deficit_bps / 10000.0) if size_usd is not None else 0.0

        net_res = compute_net_profit_usd(
            quote=best_q, eth_price_usd=eth_price_usd,
            base_fee_wei=base_fee_wei if base_fee_wei is not None else 1_000_000_000,
            flashloan_cap_wei_by_asset=flashloan_cap_wei_by_asset if flashloan_cap_wei_by_asset is not None else {},
            tax_cost_usd=tax_cost, median_gas_used=median_gas_used or 180000,
        )
        net_usd = net_res.net_profit_usd if net_res.ok else None
        return True, best_q, gross_usd, net_usd

    ok1, q1, gross_usd1, net_usd1 = _eval_dir(1)
    ok2, q2, gross_usd2, net_usd2 = _eval_dir(2)

    if not ok1 and not ok2:
        return LocalPrescreenResult(
            ok=False, reason="NO_FEASIBLE_SIZE_FOUND", latency_ms=_elapsed(),
            grid_evals=grid_evals, tax_status=tax_status,
            block_cheap=block_c, block_expensive=block_e,
        )

    # Pick best overall
    best_dir = 1
    best_q = q1
    best_gross_usd = gross_usd1
    best_net_usd = net_usd1

    if ok2 and (not ok1 or (q2 is not None and q1 is not None and q2.gross_profit_quote_units > q1.gross_profit_quote_units)):
        best_dir = 2
        best_q = q2
        best_gross_usd = gross_usd2
        best_net_usd = net_usd2

    return LocalPrescreenResult(
        ok=True, reason="OK", latency_ms=_elapsed(),
        dir1_ok=ok1,
        dir1_size=q1.size_quote_units if q1 else None,
        dir1_amount_out=q1.leg2_out if q1 else None,
        dir1_gross=q1.gross_profit_quote_units if q1 else None,
        dir1_gross_usd=gross_usd1,
        dir1_net_usd=net_usd1,
        dir2_ok=ok2,
        dir2_size=q2.size_quote_units if q2 else None,
        dir2_amount_out=q2.leg2_out if q2 else None,
        dir2_gross=q2.gross_profit_quote_units if q2 else None,
        dir2_gross_usd=gross_usd2,
        dir2_net_usd=net_usd2,
        best_dir=best_dir,
        best_size=best_q.size_quote_units if best_q else None,
        best_gross=best_q.gross_profit_quote_units if best_q else None,
        best_gross_usd=best_gross_usd,
        best_net_usd=best_net_usd,
        grid_evals=grid_evals,
        tax_status=tax_status,
        tax_cost_usd=(best_gross_usd - best_net_usd) if (best_gross_usd is not None and best_net_usd is not None) else 0.0,
        block_cheap=block_c,
        block_expensive=block_e,
    )
