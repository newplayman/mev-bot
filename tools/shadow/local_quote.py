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

import math
import sys
import time
from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import normalize_token_addr  # noqa: E402
from tools.shadow.amm_math.swapmath import compute_swap_step  # noqa: E402
from tools.shadow.amm_math.tickmath import MAX_TICK, MIN_TICK, get_sqrt_ratio_at_tick  # noqa: E402
from tools.shadow.amm_math.v2_math import V2FeeResolution, get_v2_amount_out, resolve_v2_fee  # noqa: E402
from tools.shadow.local_state import LocalTickWindow, v4_hooks_nonzero  # noqa: E402
from tools.shadow.quote import DEFAULT_MEDIAN_GAS_USED, QuoteResult  # noqa: E402
from tools.shadow.unsupported_variants import UnsupportedV3Variants, load_unsupported_v3_variants  # noqa: E402,F401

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


# R20-LPAUDIT (review fix): UniversalOpportunityQuoter.sol:48-51 --
# MODEL_V3_EXACT = 1, MODEL_V2_ADAPTER_VERIFIED_FEE = 2, MODEL_V4_EXACT = 3.
# History: 3c0dad2 (R16-LOCALQUOTE) hard-coded model_cheap/expensive=2 for
# every local quote (wrong for V3/V4 -- a known "small problem" in the
# readiness doc); the first R20-LPAUDIT commit (4d4b115) replaced it with a
# mapping that was the INVERSE of the contract (V3=2, V2=1). Now contract-
# correct. Only the informational quote_model_* order fields of --quote-mode
# local orders are affected (nothing decides on them).
MODEL_UNSUPPORTED = 0
MODEL_V3_EXACT = 1
MODEL_V2_ADAPTER_VERIFIED_FEE = 2
MODEL_V4_EXACT = 3


def model_family(meta: Dict[str, Any]) -> int:
    if meta.get("is_v4"):
        return MODEL_V4_EXACT
    if meta.get("is_v3"):
        return MODEL_V3_EXACT
    return MODEL_V2_ADAPTER_VERIFIED_FEE


@dataclass
class LocalLegResult:
    ok: bool
    reason: str
    amount_out: int = 0
    ticks_crossed: int = 0
    sqrt_price_after: Optional[int] = None


# ---------------------------------------------------------------------------
# R20-LQFIX: V4 native-ETH token normalisation and V4 effective swap fee
# ---------------------------------------------------------------------------

PIPS_DENOMINATOR = 1_000_000
V4_DYNAMIC_FEE_FLAG = 0x800000  # v4-core LPFeeLibrary.DYNAMIC_FEE_FLAG (key.fee flag, not a fee)


def norm_token(addr: Any) -> str:
    """lower-case + native ETH sentinel (address(0), what V4 pools use as
    currency0 for native ETH) mapped to WETH -- the SAME mapping
    tools.radar_full_scanner.normalize_token_addr applies to pairs and that
    contracts/UniversalOpportunityQuoter.sol applies (currency0==address(0) ->
    WETH) before comparing token order. Without it, a WETH input into a native
    ETH pool compared unequal to token0 (0x0), so zero_for_one was inverted and
    the whole leg was quoted in the opposite direction (SQ1 audit)."""
    return normalize_token_addr(str(addr or ""))


def v4_protocol_fee_for_direction(protocol_fee_24: int, zero_for_one: bool) -> int:
    """v4-core ProtocolFeeLibrary.getZeroForOneFee / getOneForZeroFee: slot0's
    24-bit protocolFee packs two 12-bit fees -- low 12 bits for zeroForOne
    swaps, high 12 bits for oneForZero swaps."""
    if zero_for_one:
        return protocol_fee_24 & 0xFFF
    return (protocol_fee_24 >> 12) & 0xFFF


def v4_calculate_swap_fee(protocol_fee: int, lp_fee: int) -> int:
    """v4-core ProtocolFeeLibrary.calculateSwapFee(protocolFee, lpFee):
        swapFee = protocolFee + lpFee - (protocolFee * lpFee) / 1_000_000   (floor)
    (Pool.swap uses plain lpFee when the directional protocolFee is 0.) The
    combined swapFee -- not the registry LP fee -- is what
    SwapMath.computeSwapStep charges the swapper; it is also exactly the `fee`
    field of the PoolManager Swap event."""
    protocol_fee &= 0xFFF
    lp_fee &= 0xFFFFFF
    if protocol_fee == 0:
        return lp_fee
    return protocol_fee + lp_fee - (protocol_fee * lp_fee) // PIPS_DENOMINATOR


FEE_SRC_SWAP_LOG = "SWAP_LOG"
FEE_SRC_SLOT0 = "SLOT0"
FEE_SRC_REGISTRY = "REGISTRY"


def v4_effective_fee_pips(
    pool_meta: Dict[str, Any], state: Any, window: Any, zero_for_one: bool,
) -> Tuple[Optional[int], str]:
    """Actual V4 swapFee (pips) for a swap in the given direction. Priority:
      1. the last Swap-log `fee` seen for THIS direction (PoolState.v4_swap_fee_zfo/ofz);
      2. slot0 (window.v4_protocol_fee / v4_lp_fee, read at bootstrap) combined per
         v4_calculate_swap_fee with the direction's 12-bit protocolFee;
      3. the registry `fee` (LP fee only) -- the pre-R20-LQFIX behaviour. A registry
         dynamic-fee flag (0x800000) is not a fee: returns (None, ...) so the leg fails
         instead of quoting with a garbage fee.
    Returns (fee_pips or None, source)."""
    logged = getattr(state, "v4_swap_fee_zfo" if zero_for_one else "v4_swap_fee_ofz", None)
    if isinstance(logged, int) and not isinstance(logged, bool) and 0 <= logged < PIPS_DENOMINATOR:
        return logged, FEE_SRC_SWAP_LOG
    pf = getattr(window, "v4_protocol_fee", None)
    lp = getattr(window, "v4_lp_fee", None)
    if isinstance(pf, int) and isinstance(lp, int) and not isinstance(pf, bool) and not isinstance(lp, bool):
        fee = v4_calculate_swap_fee(v4_protocol_fee_for_direction(pf, zero_for_one), lp)
        if 0 <= fee < PIPS_DENOMINATOR:
            return fee, FEE_SRC_SLOT0
    reg = int(pool_meta.get("fee", 0) or 0)
    if reg & V4_DYNAMIC_FEE_FLAG or not (0 <= reg < PIPS_DENOMINATOR):
        return None, FEE_SRC_REGISTRY
    return reg, FEE_SRC_REGISTRY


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
    word_boundary_steps: bool = False,
) -> LocalLegResult:
    if amount_in <= 0:
        return LocalLegResult(ok=False, reason="ZERO_AMOUNT_IN")
    if not window.initialized:
        return LocalLegResult(ok=False, reason=f"LOCAL_STATE_NOT_INITIALIZED: {window.init_reason}")
    if sqrt_price_x96 is None or liquidity is None or tick is None:
        return LocalLegResult(ok=False, reason="MISSING_V3V4_STATE")

    from tools.shadow.fastpath import is_rust_fastpath_enabled
    if is_rust_fastpath_enabled():
        import rh_fastpath
        sorted_ticks = sorted(window.ticks.keys())
        sorted_liq_nets = [window.ticks[t] for t in sorted_ticks]
        ok, reason, amount_out, ticks_crossed, sqrt_price_after = rh_fastpath.quote_leg_v3_v4_step_loop(
            sqrt_price_x96,
            tick,
            liquidity,
            fee_pips,
            tick_spacing,
            window.min_observed_tick,
            window.max_observed_tick,
            sorted_ticks,
            sorted_liq_nets,
            zero_for_one,
            amount_in,
            word_boundary_steps,
        )
        if not ok:
            return LocalLegResult(ok=False, reason=reason)
        return LocalLegResult(
            ok=True,
            reason=reason,
            amount_out=amount_out,
            ticks_crossed=ticks_crossed,
            sqrt_price_after=sqrt_price_after,
        )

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
    # When word_boundary_steps is enabled, uninitialized word boundaries may also be stepped through.
    if word_boundary_steps:
        if tick_spacing is None or tick_spacing <= 0:
            return LocalLegResult(ok=False, reason="INVALID_TICK_SPACING")
        ts = int(tick_spacing)
        max_words = max(1, (window.max_observed_tick - window.min_observed_tick) // (256 * ts) + 4)
        max_iterations = len(sorted_ticks) + max_words + 8
    else:
        max_iterations = len(sorted_ticks) + 4
    iterations = 0

    while rem > 0:
        iterations += 1
        if iterations > max_iterations:
            return LocalLegResult(ok=False, reason="ITERATION_CAP_EXCEEDED")
        if curr_tick < window.min_observed_tick or curr_tick > window.max_observed_tick:
            return LocalLegResult(ok=False, reason="STATE_RANGE_INCOMPLETE")

        # R20-LQFIX: bisect instead of re-scanning sorted_ticks each iteration (same
        # result: zfo -> greatest tick <= curr_tick; oneForZero -> smallest tick > curr_tick).
        idx = bisect_right(sorted_ticks, curr_tick)
        step_initialized = True
        if word_boundary_steps:
            if zero_for_one:
                word_pos = (curr_tick // ts) >> 8
                word_boundary_tick = (word_pos * 256) * ts
                cand = sorted_ticks[idx - 1] if idx > 0 else None
                if cand is not None and cand >= word_boundary_tick:
                    next_tick = cand
                    step_initialized = True
                else:
                    next_tick = max(MIN_TICK, word_boundary_tick)
                    step_initialized = False
            else:
                next_comp = (curr_tick // ts) + 1
                word_pos = next_comp >> 8
                word_boundary_tick = (word_pos * 256 + 255) * ts
                cand = sorted_ticks[idx] if idx < len(sorted_ticks) else None
                if cand is not None and cand <= word_boundary_tick:
                    next_tick = cand
                    step_initialized = True
                else:
                    next_tick = min(MAX_TICK, word_boundary_tick)
                    step_initialized = False
        else:
            if zero_for_one:
                next_tick = sorted_ticks[idx - 1] if idx > 0 else max(MIN_TICK, window.min_observed_tick)
            else:
                next_tick = sorted_ticks[idx] if idx < len(sorted_ticks) else min(MAX_TICK, window.max_observed_tick)
            step_initialized = True

        if next_tick < MIN_TICK or next_tick > MAX_TICK:
            return LocalLegResult(ok=False, reason="TICK_OUT_OF_BOUNDS")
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
            if step_initialized:
                liq_net = window.ticks.get(next_tick, 0)
                if zero_for_one:
                    curr_liq -= liq_net
                    curr_tick = next_tick - 1
                else:
                    curr_liq += liq_net
                    curr_tick = next_tick
                ticks_crossed += 1
            else:
                if zero_for_one:
                    curr_tick = next_tick - 1
                else:
                    curr_tick = next_tick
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
            if step_initialized:
                liq_net = window.ticks.get(next_tick, 0)
                if zero_for_one:
                    curr_liq -= liq_net
                    curr_tick = next_tick - 1
                else:
                    curr_liq += liq_net
                    curr_tick = next_tick
                ticks_crossed += 1
            else:
                if zero_for_one:
                    curr_tick = next_tick - 1
                else:
                    curr_tick = next_tick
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
    leg_info: Optional[Dict[str, Any]] = None,
    word_boundary_steps: bool = False,
) -> Tuple[QuoteResult, float]:
    """
    R20-LQ2: `leg_info` (optional out-dict, default None = nothing recorded, behaviour unchanged) receives
    ticks_crossed_leg1/2 (None for a V2 leg) and fee_pips_leg1/2 (the fee the local math really used).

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

    info1: Dict[str, Any] = {}
    info2: Dict[str, Any] = {}
    leg1 = _quote_one_leg(meta1, state1, local_windows, tok_quote, amount_in, v2_fee_table, info1, word_boundary_steps=word_boundary_steps)
    if not leg1.ok:
        return _fail(f"LEG1_{leg1.reason}")

    leg2 = _quote_one_leg(meta2, state2, local_windows, tok_base, leg1.amount_out, v2_fee_table, info2, word_boundary_steps=word_boundary_steps)
    if not leg2.ok:
        return _fail(f"LEG2_{leg2.reason}")
    if leg_info is not None:
        leg_info["ticks_crossed_leg1"] = info1.get("ticks_crossed")
        leg_info["ticks_crossed_leg2"] = info2.get("ticks_crossed")
        leg_info["fee_pips_leg1"] = info1.get("fee_pips")
        leg_info["fee_pips_leg2"] = info2.get("fee_pips")

    gross_profit = leg2.amount_out - amount_in
    elapsed_ms = (time.perf_counter_ns() - t0) / 1e6

    result = QuoteResult(
        ok=True, reason="OK", size_quote_units=amount_in, direction=direction,
        leg1_out=leg1.amount_out, leg2_out=leg2.amount_out, gross_profit_quote_units=gross_profit,
        model_cheap=model_family(pool_meta_cheap), model_expensive=model_family(pool_meta_expensive),
        tok_quote=tok_quote, tok_base=tok_base, tok_quote_decimals=tok_quote_decimals,
        fee_pips_leg1=info1.get("fee_pips"),
        fee_pips_leg2=info2.get("fee_pips"),
    )
    return result, elapsed_ms


def _quote_one_leg(
    pool_meta: Dict[str, Any], state: Any, local_windows: Dict[str, LocalTickWindow],
    token_in: str, amount_in: int, v2_fee_table: Optional[Dict[str, Any]],
    info: Optional[Dict[str, Any]] = None,
    word_boundary_steps: bool = False,
) -> LocalLegResult:
    """R20-LQ2: `info` (optional out-dict) gets `fee_pips` (the fee used; V2 converted to pips) and
    `ticks_crossed` (V3/V4 only) when the leg ran."""
    is_v3 = bool(pool_meta.get("is_v3"))
    is_v4 = bool(pool_meta.get("is_v4"))
    # R20-LQFIX: normalise BOTH sides of the comparison (native ETH 0x0 -> WETH).
    token_in = norm_token(token_in)

    if not is_v3 and not is_v4:
        fee = resolve_v2_fee(pool_meta, fee_table=v2_fee_table)
        token0 = norm_token(pool_meta.get("token0", ""))
        if token_in == token0:
            reserve_in, reserve_out = state.reserve0, state.reserve1
        else:
            reserve_in, reserve_out = state.reserve1, state.reserve0
        if info is not None and fee.ok and fee.fee_denominator > 0:
            info["fee_pips"] = int(round(fee.fee_numerator * PIPS_DENOMINATOR / fee.fee_denominator))
        return quote_leg_v2(reserve_in, reserve_out, amount_in, fee)

    pool_key = pool_meta.get("pool", "").lower()
    window = local_windows.get(pool_key)
    if window is None:
        return LocalLegResult(ok=False, reason="NO_LOCAL_TICK_WINDOW")

    token0 = norm_token(pool_meta.get("token0", ""))
    zero_for_one = (token_in == token0)
    if is_v4:
        hook_model = pool_meta.get("hook_model_instance")
        if hook_model is not None:
            pid = pool_meta.get("pool") or pool_meta.get("id") or pool_meta.get("pool_id")
            if not hook_model.is_trusted(pid):
                return LocalLegResult(ok=False, reason="HOOK_MODEL_UNTRUSTED")
            tick_spacing = int(pool_meta.get("tickSpacing", 1) or 1)
            res = hook_model.quote_leg(
                pool_id=pid,
                pool_meta=pool_meta,
                pool_state=state,
                window=window,
                zero_for_one=zero_for_one,
                amount_in=amount_in,
                tick_spacing=tick_spacing,
            )
            if info is not None:
                info["fee_pips"] = int(hook_model.effective_fee_bps(pid, zero_for_one, state) * 100)
                if res.ok:
                    info["ticks_crossed"] = getattr(res, "ticks_crossed", 0)
            return res
        # R20-LQFIX: the actual swapFee (Swap-log fee > slot0 protocol+lp fee > registry LP fee).
        fee_opt, _fee_src = v4_effective_fee_pips(pool_meta, state, window, zero_for_one)
        if fee_opt is None:
            return LocalLegResult(ok=False, reason="V4_DYNAMIC_FEE_UNRESOLVED")
        fee_pips = fee_opt
    else:
        if getattr(window, "onchain_fee_required", False) and getattr(window, "onchain_fee_pips", None) is None:
            return LocalLegResult(ok=False, reason="ONCHAIN_FEE_READ_FAILED")
        fee_pips = int(pool_meta.get("fee", 0))
        # R20-LQ2: the pool's own fee() (read by the batch bootstrap, audit/on only) beats the registry fee.
        onchain_fee = getattr(window, "onchain_fee_pips", None)
        if onchain_fee is not None:
            fee_pips = int(onchain_fee)
            if getattr(window, "onchain_fee_margin_pips", 0):
                fee_pips += int(getattr(window, "onchain_fee_margin_pips", 0))
    # R20-TICKWORD: tick_spacing resolution. Production V3 registry/watchlist rows carry no tickSpacing;
    # the true spacing is read during bootstrap into window.tick_spacing.
    # Prefer window.tick_spacing, fall back to meta, and only then default to 1 for off mode.
    # If unresolvable in on mode with word boundary steps, fail-closed.
    window_ts = getattr(window, "tick_spacing", 0) or 0
    meta_ts = pool_meta.get("tickSpacing", 0) or 0
    tick_spacing = int(window_ts or meta_ts or 0)
    if word_boundary_steps and tick_spacing <= 0:
        return LocalLegResult(ok=False, reason="INVALID_TICK_SPACING")
    if tick_spacing <= 0:
        tick_spacing = 1

    res = quote_leg_v3_v4(
        sqrt_price_x96=state.sqrt_price_x96, tick=state.tick, liquidity=state.liquidity,
        fee_pips=fee_pips, tick_spacing=tick_spacing, window=window,
        zero_for_one=zero_for_one, amount_in=amount_in,
        word_boundary_steps=word_boundary_steps,
    )
    if info is not None:
        info["fee_pips"] = fee_pips
        if res.ok:
            info["ticks_crossed"] = res.ticks_crossed
    return res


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
    word_boundary_steps: bool = False,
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
            word_boundary_steps=word_boundary_steps,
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

# A local result is "untrusted" (analysis treats it as PASS, never as a drop)
# for every ok=False reason. These prefixes are the known structural causes.
UNTRUSTED_REASON_PREFIXES = (
    "V4_HOOKS_NONZERO", "UNVERIFIED_V2_FEE", "LOCAL_STATE_NOT_INITIALIZED", "MISSING_POOL_STATE",
    "MISSING_ETH_PRICE", "MISSING_BASE_FEE", "FLASHLOAN_CAP_TOO_LOW", "UNPRICED_TOKEN_PAIR",
    "NO_FEASIBLE_SIZE_FOUND", "MISSING_TICK_WINDOW", "UNSUPPORTED_V2_FACTORY",
    "UNSUPPORTED_V3_VARIANT",  # R20-LQ2
)

# R20-LQFIX: the subset of untrusted reasons that is a *drop candidate* -- the signal
# is known to be un-tradable, so a future "on" mode / analyze can treat it as a drop
# instead of a pass. UNSUPPORTED_V2_FACTORY: a V2-style factory that is not in
# v2_fee_table.toml and whose registry fee is 0 (e.g. 0xc802... = a Solidly-style
# non-constant-product pool; every one of its 1,562 SQ1 rows reverted on-chain:
# UniversalOpportunityQuoter.quoteV2 requires feeBps > 0). V4_HOOKS_NONZERO: all 972
# on-chain-ok hooked-V4 rows in SQ1 had net < 0. Matching is by reason prefix.
from tools.shadow.local_audit import DROP_CANDIDATE_REASON_PREFIXES, is_drop_candidate_reason  # noqa: E402,F401

# grid_evals value: (gross, leg1_out, leg2_out, reason) -- reason "OK" or the failure.
GridEval = Tuple[Optional[int], Optional[int], Optional[int], str]


@dataclass
class LocalPrescreenResult:
    ok: bool
    reason: str
    latency_ms: float = 0.0
    # Direction 1
    dir1_ok: bool = False
    dir1_size: Optional[int] = None
    dir1_size_usd: Optional[float] = None
    dir1_amount_out: Optional[int] = None
    dir1_gross: Optional[int] = None
    dir1_gross_usd: Optional[float] = None
    dir1_net_usd: Optional[float] = None
    # Direction 2
    dir2_ok: bool = False
    dir2_size: Optional[int] = None
    dir2_size_usd: Optional[float] = None
    dir2_amount_out: Optional[int] = None
    dir2_gross: Optional[int] = None
    dir2_gross_usd: Optional[float] = None
    dir2_net_usd: Optional[float] = None
    # Best of both directions
    best_dir: Optional[int] = None
    best_size: Optional[int] = None
    best_size_usd: Optional[float] = None
    best_gross: Optional[int] = None
    best_gross_usd: Optional[float] = None
    best_net_usd: Optional[float] = None
    # Grid results for matching: (direction, size) -> (gross, leg1_out, leg2_out, reason)
    grid_evals: Dict[Tuple[int, int], GridEval] = field(default_factory=dict)
    grid_net_usd: Dict[Tuple[int, int], Optional[float]] = field(default_factory=dict)
    # Context / tax / blocks
    tax_status: str = "UNKNOWN"
    tax_cost_usd: float = 0.0
    block_cheap: Optional[int] = None
    block_expensive: Optional[int] = None
    # Window provenance (None for a V2 leg)
    window_last_refresh_block_cheap: Optional[int] = None
    window_last_refresh_block_expensive: Optional[int] = None
    window_age_s_cheap: Optional[float] = None
    window_age_s_expensive: Optional[float] = None
    window_pinned_cheap: Optional[bool] = None
    window_pinned_expensive: Optional[bool] = None
    # R20-LQ2: (direction, size) -> {ticks_crossed_leg1/2, fee_pips_leg1/2} for every OK grid point, and the
    # number of initialized ticks in each pool's window (None for a V2 leg / no window).
    grid_leg_info: Dict[Tuple[int, int], Dict[str, Any]] = field(default_factory=dict)
    window_n_ticks_cheap: Optional[int] = None
    window_n_ticks_expensive: Optional[int] = None
    # R20-LPON-FIX2: partial_grid_reason(grid_evals) of an OK estimate (None = grid fully judged); stored so audit rows
    # (local_partial_grid_reason) carry the input the on-mode decision uses and analyze can replay it.
    partial_grid_reason: Optional[str] = None
    best_quote: Optional[QuoteResult] = None

    @property
    def trusted(self) -> bool:
        return self.ok

    def to_dict(self) -> Dict[str, Any]:
        d = {k: getattr(self, k) for k in self.__dataclass_fields__}
        return d


def _window_provenance(win: Optional[LocalTickWindow]) -> Tuple[Optional[int], Optional[float], Optional[bool]]:
    if win is None:
        return None, None, None
    age = None
    if win.last_refresh_monotonic_ns is not None:
        age = round((time.monotonic_ns() - win.last_refresh_monotonic_ns) / 1e9, 3)
    return win.last_refresh_block, age, bool(win.pinned_block)


# R20-LQFIX: mid-price direction pruning (opt-in). A direction is skipped only when its
# fee-adjusted mid-price round trip loses MORE than this fraction (50 bps).
PRUNE_MARGIN = 0.005


def _mid_out_per_in(meta: Dict[str, Any], state: Any, tok_in: str) -> Optional[float]:
    """Raw output units per raw input unit at the pool's MID price (no fee, no impact)
    when swapping tok_in for the pool's other token; None if state is unusable."""
    t0 = norm_token(meta.get("token0", ""))
    if meta.get("is_v3") or meta.get("is_v4"):
        sp = getattr(state, "sqrt_price_x96", None)
        if not sp or sp <= 0:
            return None
        p = (sp / float(1 << 96)) ** 2  # token1 per token0 (raw units)
    else:
        r0, r1 = getattr(state, "reserve0", None), getattr(state, "reserve1", None)
        if not r0 or not r1 or r0 <= 0 or r1 <= 0:
            return None
        p = r1 / r0
    if p <= 0:
        return None
    return p if norm_token(tok_in) == t0 else 1.0 / p


def _leg_fee_fraction(meta: Dict[str, Any], state: Any, win: Optional[LocalTickWindow], tok_in: str,
                      v2_fee_table: Optional[Dict[str, Any]]) -> Optional[float]:
    if meta.get("is_v4"):
        zfo = norm_token(tok_in) == norm_token(meta.get("token0", ""))
        hook_model = meta.get("hook_model_instance")
        if hook_model is not None:
            pid = meta.get("pool") or meta.get("id") or meta.get("pool_id")
            if not hook_model.is_trusted(pid):
                return None
            return hook_model.effective_fee_bps(pid, zfo, state) / 10000.0
        fee, _src = v4_effective_fee_pips(meta, state, win, zfo)
        return None if fee is None else fee / PIPS_DENOMINATOR
    if meta.get("is_v3"):
        if getattr(win, "onchain_fee_required", False) and getattr(win, "onchain_fee_pips", None) is None:
            return None
        onchain_fee = getattr(win, "onchain_fee_pips", None)  # R20-LQ2
        margin = int(getattr(win, "onchain_fee_margin_pips", 0) or 0)
        return (int(meta.get("fee", 0) or 0) if onchain_fee is None else (int(onchain_fee) + margin)) / PIPS_DENOMINATOR
    fee = resolve_v2_fee(meta, fee_table=v2_fee_table)
    if not fee.ok or fee.fee_denominator <= 0:
        return None
    return fee.fee_numerator / fee.fee_denominator


def _promising_directions(
    tok_quote: str, tok_base: str, meta_c: Dict[str, Any], meta_e: Dict[str, Any],
    state_c: Any, state_e: Any, win_c: Optional[LocalTickWindow], win_e: Optional[LocalTickWindow],
    v2_fee_table: Optional[Dict[str, Any]],
) -> Tuple[int, ...]:
    """Directions worth a full local evaluation. dir 1 = quote->base on cheap, base->quote on
    expensive; dir 2 = the reverse. Falls back to (1, 2) whenever any input is missing."""
    qc, bc = _mid_out_per_in(meta_c, state_c, tok_quote), _mid_out_per_in(meta_c, state_c, tok_base)
    qe, be = _mid_out_per_in(meta_e, state_e, tok_quote), _mid_out_per_in(meta_e, state_e, tok_base)
    fqc = _leg_fee_fraction(meta_c, state_c, win_c, tok_quote, v2_fee_table)
    fbc = _leg_fee_fraction(meta_c, state_c, win_c, tok_base, v2_fee_table)
    fqe = _leg_fee_fraction(meta_e, state_e, win_e, tok_quote, v2_fee_table)
    fbe = _leg_fee_fraction(meta_e, state_e, win_e, tok_base, v2_fee_table)
    if None in (qc, bc, qe, be, fqc, fbc, fqe, fbe):
        return (1, 2)
    f1 = qc * (1.0 - fqc) * be * (1.0 - fbe)  # leg1 quote->base on cheap, leg2 base->quote on expensive
    f2 = qe * (1.0 - fqe) * bc * (1.0 - fbc)  # leg1 quote->base on expensive, leg2 base->quote on cheap
    keep = tuple(d for d, f in ((1, f1), (2, f2)) if f >= 1.0 - PRUNE_MARGIN)
    if not keep:
        keep = (1,) if f1 >= f2 else (2,)
    return keep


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
    prune_directions: bool = False,
    unsupported_v3_variants: Optional[UnsupportedV3Variants] = None,
    word_boundary_steps: bool = False,
) -> LocalPrescreenResult:
    """R20-LPAUDIT: pure-local 2-direction sizing & net-profit estimation for
    the prescreen audit. Zero RPC. Evaluates direction 1 (leg 1 on
    pool_cheap) and direction 2 (leg 1 on pool_expensive) across the
    on-chain amount grid plus a golden-section search, then computes net
    profit with the SAME formula/inputs as the on-chain path's
    _finalize_quote_result: median_gas_used (falling back to
    DEFAULT_MEDIAN_GAS_USED, like the pipeline), the real base_fee_wei
    (MISSING_BASE_FEE, never a fabricated 1 gwei), cached tax status.

    R20-LQFIX: sizes are evaluated ONLY on the on-chain amount grid (the quoter
    never tries any other size; SQ1: 100% of local_best sizes were grid points). The
    former bisection + golden-section search with hi = flashloan cap ($48M) spent
    ~77% of the quote calls on probes that blow the tick window. `prune_directions`
    (default False = both directions, unchanged audit semantics): when True, a
    direction whose mid-price round trip, net of both legs' fees, loses more than
    PRUNE_MARGIN is not evaluated (at least one direction is always evaluated)."""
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

    is_v3_c, is_v4_c = bool(pool_meta_cheap.get("is_v3")), bool(pool_meta_cheap.get("is_v4"))
    is_v3_e, is_v4_e = bool(pool_meta_expensive.get("is_v3")), bool(pool_meta_expensive.get("is_v4"))
    win_c = local_windows.get(signal.pool_cheap.lower()) if (is_v3_c or is_v4_c) else None
    win_e = local_windows.get(signal.pool_expensive.lower()) if (is_v3_e or is_v4_e) else None
    lrb_c, age_c, pin_c = _window_provenance(win_c)
    lrb_e, age_e, pin_e = _window_provenance(win_e)
    nt_c = len(win_c.ticks) if win_c is not None else None  # R20-LQ2
    nt_e = len(win_e.ticks) if win_e is not None else None

    def _fail(reason: str, tax_status: str = "UNKNOWN", grid: Optional[Dict] = None) -> LocalPrescreenResult:
        return LocalPrescreenResult(
            ok=False, reason=reason, latency_ms=_elapsed(), tax_status=tax_status,
            grid_evals=grid or {}, block_cheap=block_c, block_expensive=block_e,
            window_last_refresh_block_cheap=lrb_c, window_last_refresh_block_expensive=lrb_e,
            window_age_s_cheap=age_c, window_age_s_expensive=age_e,
            window_pinned_cheap=pin_c, window_pinned_expensive=pin_e,
            window_n_ticks_cheap=nt_c, window_n_ticks_expensive=nt_e,
        )

    if state_cheap is None or state_expensive is None:
        return _fail("MISSING_POOL_STATE")

    if is_v4_c and v4_hooks_nonzero(pool_meta_cheap):
        return _fail("V4_HOOKS_NONZERO:cheap")
    if is_v4_e and v4_hooks_nonzero(pool_meta_expensive):
        return _fail("V4_HOOKS_NONZERO:expensive")

    # R20-LQFIX: a V2-style pool whose factory is NOT in the fee table and whose registry fee
    # is 0 is a "factory we cannot model" (e.g. 0xc802...: Solidly-style, non-constant-product;
    # quoteV2 requires feeBps > 0 so it always reverts on-chain). Own reason code, checked
    # before the generic UNVERIFIED_V2_FEE so a drop candidate is never masked by the other side.
    for side, meta, v3, v4 in (("cheap", pool_meta_cheap, is_v3_c, is_v4_c),
                               ("expensive", pool_meta_expensive, is_v3_e, is_v4_e)):
        if not v3 and not v4:
            fee = resolve_v2_fee(meta, fee_table=v2_fee_table)
            if fee.ok and fee.fee_numerator <= 0 and not str(fee.source).startswith("v2_fee_table.toml"):
                factory = str(meta.get("factory", "")).strip().lower() or "UNKNOWN"
                return _fail(f"UNSUPPORTED_V2_FACTORY:{side}:{factory}:FEE0_NOT_IN_V2_FEE_TABLE")

    # R20-LQ2: a V3-style pool of a hand-listed factory/pool that has no slot0() (config/
    # unsupported_v3_variants.toml) is its own drop candidate, checked before the generic reasons so it is never
    # masked by the other side. Static list only -- never fed by runtime failures.
    if unsupported_v3_variants is not None:
        for side, meta in (("cheap", pool_meta_cheap), ("expensive", pool_meta_expensive)):
            hit = unsupported_v3_variants.match(meta)
            if hit is not None:
                return _fail(f"UNSUPPORTED_V3_VARIANT:{side}:{hit}")

    for side, meta, v3, v4 in (("cheap", pool_meta_cheap, is_v3_c, is_v4_c),
                               ("expensive", pool_meta_expensive, is_v3_e, is_v4_e)):
        if not v3 and not v4:
            fee = resolve_v2_fee(meta, fee_table=v2_fee_table)
            if not fee.ok or not fee.verified:
                r = fee.reason if not fee.ok else f"UNVERIFIED({fee.source})"
                return _fail(f"UNVERIFIED_V2_FEE:{side}:{r}")

    for side, is_tick_pool, win in (("cheap", is_v3_c or is_v4_c, win_c), ("expensive", is_v3_e or is_v4_e, win_e)):
        if is_tick_pool and (win is None or not win.initialized):
            return _fail(f"LOCAL_STATE_NOT_INITIALIZED:{side}:{win.init_reason if win else 'NO_LOCAL_TICK_WINDOW'}")

    # On-chain net-profit inputs: a missing base fee is a reason, never a default.
    if base_fee_wei is None:
        return _fail("MISSING_BASE_FEE")
    if not eth_price_usd or eth_price_usd <= 0:
        return _fail("MISSING_ETH_PRICE")
    gas_units = median_gas_used or DEFAULT_MEDIAN_GAS_USED

    tax_res = lookup_cached_tax_status(
        persistent_cache=tax_probe_cache, tok_base=tok_base,
        pool_meta_cheap=pool_meta_cheap, pool_meta_expensive=pool_meta_expensive,
        pool_addr_cheap=signal.pool_cheap, pool_addr_expensive=signal.pool_expensive,
    )
    tax_status = tax_res.status
    tax_deficit_bps = tax_res.total_deficit_bps if tax_status == "KNOWN" else 0.0

    if decimals == 6:
        candidate_units = [s * 10**6 for s in AMOUNT_GRID_USDG]
    else:
        candidate_units = [int((s / eth_price_usd) * 10**18) for s in AMOUNT_GRID_USDG]
    amounts_in = [a for a in candidate_units if cap is None or a <= cap]
    if not amounts_in:
        return _fail("FLASHLOAN_CAP_TOO_LOW", tax_status)

    grid_evals: Dict[Tuple[int, int], GridEval] = {}
    grid_net_usd: Dict[Tuple[int, int], Optional[float]] = {}
    grid_leg_info: Dict[Tuple[int, int], Dict[str, Any]] = {}
    fail_reasons: Dict[str, int] = {}

    def _two_leg(amount_in: int, dir_idx: int) -> QuoteResult:
        info: Dict[str, Any] = {}
        try:
            q, _ = local_quote_two_leg(
                tok_quote=tok_quote, tok_base=tok_base, amount_in=amount_in,
                pool_meta_cheap=pool_meta_cheap, pool_meta_expensive=pool_meta_expensive,
                state_cheap=state_cheap, state_expensive=state_expensive,
                local_windows=local_windows, v2_fee_table=v2_fee_table,
                tok_quote_decimals=decimals, direction=dir_idx, leg_info=info,
                word_boundary_steps=word_boundary_steps,
            )
            if q.ok:
                grid_leg_info[(dir_idx, amount_in)] = info
            return q
        except Exception as exc:
            return QuoteResult(ok=False, reason=f"ESTIMATE_POINT_EXCEPTION:{type(exc).__name__}")

    def _eval_dir(dir_idx: int):
        best_q: Optional[QuoteResult] = None
        best_gross = None
        for amt in amounts_in:
            q = _two_leg(amt, dir_idx)
            if q.ok:
                grid_evals[(dir_idx, amt)] = (q.gross_profit_quote_units, q.leg1_out, q.leg2_out, "OK")
                sz_usd = quote_units_to_usd(q.size_quote_units, decimals, tok_quote, eth_price_usd)
                tx_cost = sz_usd * (tax_deficit_bps / 10000.0) if sz_usd is not None else 0.0
                nr = compute_net_profit_usd(
                    quote=q, eth_price_usd=eth_price_usd, base_fee_wei=base_fee_wei,
                    flashloan_cap_wei_by_asset=flashloan_cap_wei_by_asset if flashloan_cap_wei_by_asset is not None else {},
                    tax_cost_usd=tx_cost, median_gas_used=gas_units,
                )
                if nr.ok:
                    grid_net_usd[(dir_idx, amt)] = nr.net_profit_usd
                if best_gross is None or q.gross_profit_quote_units > best_gross:
                    best_gross = q.gross_profit_quote_units
                    best_q = q
            else:
                grid_evals[(dir_idx, amt)] = (None, None, None, q.reason)
                fail_reasons[q.reason] = fail_reasons.get(q.reason, 0) + 1

        if best_q is None:
            return None
        size_usd = quote_units_to_usd(best_q.size_quote_units, decimals, tok_quote, eth_price_usd)
        gross_usd = quote_units_to_usd(best_q.gross_profit_quote_units, decimals, tok_quote, eth_price_usd)
        tax_cost = size_usd * (tax_deficit_bps / 10000.0) if size_usd is not None else 0.0
        net_res = compute_net_profit_usd(
            quote=best_q, eth_price_usd=eth_price_usd, base_fee_wei=base_fee_wei,
            flashloan_cap_wei_by_asset=flashloan_cap_wei_by_asset if flashloan_cap_wei_by_asset is not None else {},
            tax_cost_usd=tax_cost, median_gas_used=gas_units,
        )
        return best_q, size_usd, gross_usd, (net_res.net_profit_usd if net_res.ok else None), tax_cost

    dirs_to_eval = (1, 2)
    if prune_directions:
        dirs_to_eval = _promising_directions(
            tok_quote, tok_base, pool_meta_cheap, pool_meta_expensive, state_cheap, state_expensive,
            win_c, win_e, v2_fee_table,
        )
        for d in (1, 2):
            if d not in dirs_to_eval:
                for amt in amounts_in:
                    grid_evals[(d, amt)] = (None, None, None, "DIRECTION_PRUNED_BY_MID")
    r1 = _eval_dir(1) if 1 in dirs_to_eval else None
    r2 = _eval_dir(2) if 2 in dirs_to_eval else None
    if r1 is None and r2 is None:
        top = max(fail_reasons.items(), key=lambda kv: kv[1])[0] if fail_reasons else "NO_POINT"
        return _fail(f"NO_FEASIBLE_SIZE_FOUND:{top}", tax_status, grid_evals)

    best_dir, best = (1, r1)
    if r2 is not None and (r1 is None or r2[0].gross_profit_quote_units > r1[0].gross_profit_quote_units):
        best_dir, best = (2, r2)
    bq, b_size_usd, b_gross_usd, b_net_usd, b_tax = best

    def _f(r, idx):
        return None if r is None else r[idx]

    return LocalPrescreenResult(
        ok=True, reason="OK", latency_ms=_elapsed(),
        dir1_ok=r1 is not None,
        dir1_size=r1[0].size_quote_units if r1 else None, dir1_size_usd=_f(r1, 1),
        dir1_amount_out=r1[0].leg2_out if r1 else None,
        dir1_gross=r1[0].gross_profit_quote_units if r1 else None,
        dir1_gross_usd=_f(r1, 2), dir1_net_usd=_f(r1, 3),
        dir2_ok=r2 is not None,
        dir2_size=r2[0].size_quote_units if r2 else None, dir2_size_usd=_f(r2, 1),
        dir2_amount_out=r2[0].leg2_out if r2 else None,
        dir2_gross=r2[0].gross_profit_quote_units if r2 else None,
        dir2_gross_usd=_f(r2, 2), dir2_net_usd=_f(r2, 3),
        best_dir=best_dir, best_size=bq.size_quote_units, best_size_usd=b_size_usd,
        best_gross=bq.gross_profit_quote_units, best_gross_usd=b_gross_usd, best_net_usd=b_net_usd,
        grid_evals=grid_evals, grid_net_usd=grid_net_usd, tax_status=tax_status, tax_cost_usd=b_tax,
        block_cheap=block_c, block_expensive=block_e,
        window_last_refresh_block_cheap=lrb_c, window_last_refresh_block_expensive=lrb_e,
        window_age_s_cheap=age_c, window_age_s_expensive=age_e,
        window_pinned_cheap=pin_c, window_pinned_expensive=pin_e,
        grid_leg_info=grid_leg_info, window_n_ticks_cheap=nt_c, window_n_ticks_expensive=nt_e,
        partial_grid_reason=partial_grid_reason(grid_evals),
        best_quote=bq,
    )


# ---------------------------------------------------------------------------
# R20-LPON: local prescreen decision logic (pure functions, zero RPC)
# ---------------------------------------------------------------------------

def prescreen_margin_usd(size_usd: Optional[float], m_abs_usd: float = 0.02, m_bps: float = 5.0) -> float:
    """R20-LPON: additive margin = max(m_abs_usd, (m_bps / 10000.0) * size_usd).
    Clamped to m_abs_usd when size_usd is None or non-positive."""
    sz = float(size_usd) if (size_usd is not None and size_usd > 0) else 0.0
    return max(float(m_abs_usd), (float(m_bps) / 10000.0) * sz)


def prescreen_drop_bucket(reason: str) -> str:
    """R20-LPON: categorize drop reason into one of: 'local_net', 'unsupported_factory', 'hooked'."""
    r = reason.removeprefix("HOLDOUT:")
    if "UNSUPPORTED_V2_FACTORY" in r:
        return "unsupported_factory"
    if "UNSUPPORTED_V3_VARIANT" in r:  # R20-LQ2
        return "unsupported_v3_variant"
    if "HOOKED" in r or "V4_HOOKS" in r:
        return "hooked"
    return "local_net"


# R20-LPON-FIX: a grid point failing for one of these reasons is a REAL on-chain infeasibility (the pool genuinely
# cannot absorb the size), so the on-chain quoter would fail there too. Every other local failure (window range,
# iteration cap, unresolved V4 fee, missing window/state, ...) is local-only: the local estimate simply has no
# answer there while the on-chain quoter may, so a grid with such holes is not trustworthy (fail-open).
REAL_INFEASIBLE_REASON_MARKERS = ("NO_PROGRESS_INSUFFICIENT_LIQUIDITY",)


def partial_grid_reason(grid_evals: Any) -> Optional[str]:
    """R20-LPON-FIX: None when every EVALUATED direction's grid points either succeeded or failed for a real
    infeasibility; else a short description of the first local-only failure. Directions pruned by the mid-price
    filter (DIRECTION_PRUNED_BY_MID) were never evaluated and are skipped. An EMPTY grid -> None (nothing was
    evaluated); an ABSENT grid (None) -> "GRID_EVALS_MISSING": the grid cannot be judged, so the caller must treat the
    result as untrusted (fail-open). ZERO_AMOUNT_IN failures are not special-cased: they stay local-only holes."""
    if grid_evals is None:
        return "GRID_EVALS_MISSING"
    if not grid_evals:
        return None
    for key in sorted(grid_evals, key=lambda k: (k[0], k[1]) if isinstance(k, tuple) else (0, 0)):
        ev = grid_evals[key]
        if not isinstance(ev, (tuple, list)) or len(ev) < 4:
            continue
        gross, reason = ev[0], str(ev[3])
        if gross is not None or reason == "DIRECTION_PRUNED_BY_MID":
            continue
        if any(m in reason for m in REAL_INFEASIBLE_REASON_MARKERS):
            continue
        return f"{key}:{reason}"
    return None


def is_partial_grid_interior(res: Any) -> bool:
    """R20-L2COV: True when the evaluated optimum in `res` is strictly interior.
    Strictly interior means:
      - Evaluated best_dir and best_size exist.
      - There exists at least one computable grid point in best_dir with size > best_size
        whose profit (net profit if available, else gross profit) is strictly lower than
        the optimum's profit (i.e. the profit curve has crested and started declining).
    If the best size is at the maximum computable size (the curve may still be rising),
    or no evaluated larger size has strictly lower profit, returns False.
    """
    if res is None:
        return False

    def _g(name: str) -> Any:
        return getattr(res, name, None) if not isinstance(res, dict) else res.get(name)

    best_dir = _g("best_dir")
    best_size = _g("best_size")
    grid_evals = _g("grid_evals")
    if best_dir is None or best_size is None or not grid_evals:
        return False

    best_gross = _g("best_gross")
    best_net = _g("best_net_usd")
    grid_net = _g("grid_net_usd") or {}

    best_pt = grid_evals.get((best_dir, best_size))
    if best_pt is None or best_pt[0] is None:
        return False
    base_gross = best_gross if best_gross is not None else best_pt[0]

    for (d, sz), ev in grid_evals.items():
        if d != best_dir or sz <= best_size:
            continue
        if not isinstance(ev, (tuple, list)) or len(ev) < 1 or ev[0] is None:
            continue
        sz_net = grid_net.get((d, sz))
        if sz_net is not None and best_net is not None:
            if sz_net < best_net:
                return True
        elif ev[0] < base_gross:
            return True

    return False


def prescreen_decide(
    res: Any,
    is_hooked: bool = False,
    hooked_policy: str = "pass",
    min_net_profit_usd: float = 0.0,
    m_abs_usd: float = 0.02,
    m_bps: float = 5.0,
    holdout_pct: float = 2.0,
    rng: Optional[Any] = None,
    max_window_age_s: float = 0.0,
) -> Tuple[str, bool, Optional[float], float, str]:
    """R20-LPON: pure decision function for --local-prescreen on.
    Supports either LocalPrescreenResult or dict as `res`.

    Returns:
        (decision, holdout, max_local_net, margin, reason)
        where decision is one of:
          - "pass": local trusted and max(dir1_net, dir2_net) >= thr - margin
          - "untrusted_pass": untrusted local state, missing estimate, or hooked V4 with policy pass
          - "holdout": candidate would drop, but selected via holdout_pct random sampling
          - "drop": local rejected, not selected for holdout
    """
    max_net: Optional[float] = None
    margin = float(m_abs_usd)

    if is_hooked:
        if hooked_policy == "drop":
            cand_drop = True
            drop_reason = "HOOKED_V4_POLICY_DROP"
        else:
            return "untrusted_pass", False, None, margin, "HOOKED_V4_POLICY_PASS"
    else:
        cand_drop = False
        drop_reason = ""

    if not cand_drop:
        if res is None:
            return "untrusted_pass", False, None, margin, "UNTRUSTED:SKIPPED_BUDGET_OR_RATE_LIMIT"

        res_ok = getattr(res, "ok", None) if not isinstance(res, dict) else res.get("ok")
        r_str = str(getattr(res, "reason", "") if not isinstance(res, dict) else res.get("reason", ""))

        if not res_ok:
            if r_str.startswith(("UNSUPPORTED_V2_FACTORY", "UNSUPPORTED_V3_VARIANT")):  # R20-LQ2: V3 variant = same drop semantics
                cand_drop = True
                drop_reason = f"DROP_CANDIDATE:{r_str}"
            elif r_str.startswith("V4_HOOKS_NONZERO"):
                if hooked_policy == "drop":
                    cand_drop = True
                    drop_reason = f"HOOKED_V4_POLICY_DROP:{r_str}"
                else:
                    return "untrusted_pass", False, None, margin, f"HOOKED_V4_POLICY_PASS:{r_str}"
            else:
                return "untrusted_pass", False, None, margin, f"UNTRUSTED:{r_str or 'NO_ESTIMATE'}"
        else:
            def _g(name: str) -> Any:
                return getattr(res, name, None) if not isinstance(res, dict) else res.get(name)

            d1_net, d1_sz, d2_net, d2_sz = _g("dir1_net_usd"), _g("dir1_size_usd"), _g("dir2_net_usd"), _g("dir2_size_usd")
            best_sz = _g("best_size_usd")

            # R20-LPON-FIX (fail-open): anything that makes the local answer less than trustworthy passes.
            if max_window_age_s and max_window_age_s > 0:
                ages = [a for a in (_g("window_age_s_cheap"), _g("window_age_s_expensive")) if a is not None]
                if ages and max(ages) > max_window_age_s:
                    return "untrusted_pass", False, None, margin, "UNTRUSTED:WINDOW_STALE"
            # R20-LPON-FIX2: the partial-grid verdict may come precomputed (`partial_grid_reason`, as stored on a
            # LocalPrescreenResult / an audit row) or from the grid itself; a dict carrying neither cannot be judged
            # -> untrusted (fail-open). analyze_local_audit replays audit rows through THIS function.
            pg = _g("partial_grid_reason")
            if pg is None:
                grid = _g("grid_evals")
                if grid or not (isinstance(res, dict) and "partial_grid_reason" in res):
                    pg = partial_grid_reason(grid)
            if pg is not None:
                return "untrusted_pass", False, None, margin, "UNTRUSTED:PARTIAL_GRID"

            candidates: List[Tuple[float, Optional[float]]] = []
            if d1_net is not None:
                candidates.append((d1_net, d1_sz))
            if d2_net is not None:
                candidates.append((d2_net, d2_sz))

            if not candidates:
                return "untrusted_pass", False, None, margin, "UNTRUSTED:NO_DIRECTION_NET"
            if not all(isinstance(n, (int, float)) and math.isfinite(n) for n, _sz in candidates):
                return "untrusted_pass", False, None, margin, "UNTRUSTED:NONFINITE_NET"

            # R20-LPON-FIX: per-direction margin -- a direction passes when ITS net clears the threshold less ITS OWN
            # margin (scaled by that direction's best size); drop only when no usable direction does.
            thr = float(min_net_profit_usd)
            best_pass: Optional[Tuple[float, float]] = None  # (net, margin) of the best passing direction
            best_any: Optional[Tuple[float, float]] = None  # (net, margin) of the max-net direction
            for net_d, sz_d in candidates:
                m_d = prescreen_margin_usd(sz_d if sz_d is not None else (best_sz or 0.0), m_abs_usd, m_bps)
                if best_any is None or net_d > best_any[0]:
                    best_any = (net_d, m_d)
                if net_d >= thr - m_d and (best_pass is None or net_d > best_pass[0]):
                    best_pass = (net_d, m_d)
            if best_pass is not None:
                return "pass", False, best_pass[0], best_pass[1], "OK"
            max_net, margin = best_any  # type: ignore[misc]
            cand_drop = True
            drop_reason = f"LOCAL_NET_BELOW_THRESHOLD:net={max_net:.6f}<thr={thr:.6f}-margin={margin:.6f}"

    # Handle drop candidate -> holdout sampling
    if holdout_pct > 0 and rng is not None and (rng.random() * 100.0 < holdout_pct):
        return "holdout", True, max_net, margin, f"HOLDOUT:{drop_reason}"

    return "drop", False, max_net, margin, drop_reason

