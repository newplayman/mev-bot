#!/usr/bin/env python3
"""
tools/shadow/slipstream_fee.py -- Aerodrome Slipstream dynamic fee modeling for V3 forks.

Supports CLFactory forks (e.g. 0x5481... and 0xaa58... on Robinhood chain).

Mechanics & Verified Formula (MODELING_FEASIBILITY_CN.md §1):
    twapTick = trunc_toward_zero((tickCum(now) - tickCum(now - 600)) / 600)
    delta    = |slot0.tick - twapTick|
    fee      = min(cap, base + delta * scale // 1_000_000)      (scale == 0 -> fee = base)

Configuration per pool:
    module.dynamicFeeConfig(pool) -> (baseFee, feeCap, scalingFactor)
    baseFee == 0        -> factory.tickSpacingToFee(ts)
    feeCap == 0         -> module.defaultFeeCap()
    scalingFactor == 0  -> module.defaultScalingFactor()

Tick timeline reconstruction:
    Reconstructed from Swap event ticks + block timestamps (integer seconds).
    If multiple Swaps land in the same integer second, the last Swap's tick takes effect.
    If observations are insufficient (window < 600s, gap, or missing config),
    the pool is untrusted and fails closed (unless fallback getFee is enabled).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Optional, Tuple


# Selectors (verified via Keccak256 against on-chain code)
SEL_SWAP_FEE_MODULE = "0x23c43a51"          # swapFeeModule() on CLFactory
SEL_DYNAMIC_FEE_CONFIG = "0x5bb525ff"       # dynamicFeeConfig(address) on DynamicSwapFeeModule
SEL_GET_FEE = "0xb88c9148"                  # getFee(address) on DynamicSwapFeeModule
SEL_DEFAULT_FEE_CAP = "0xdcf4eb27"          # defaultFeeCap() on DynamicSwapFeeModule
SEL_DEFAULT_SCALING_FACTOR = "0xba743e38"   # defaultScalingFactor() on DynamicSwapFeeModule
SEL_SECONDS_AGO = "0x633dd145"              # secondsAgo() on DynamicSwapFeeModule
SEL_TICK_SPACING_TO_FEE = "0x380dc1c2"      # tickSpacingToFee(int24) on CLFactory

# Known Aerodrome Slipstream factories on RH chain
FACTORY_5481 = (
    "0x5481864ddd46a2d798df"
    "0925c23b7846e776e5e3"
)
FACTORY_AA58 = (
    "0xaa5865dc3a60b25d3052"
    "26d66fd573021f0d8ffb"
)
DEFAULT_SLIPSTREAM_FACTORIES: FrozenSet[str] = frozenset({FACTORY_5481, FACTORY_AA58})

# Known module addresses and default parameters
MODULE_5481 = (
    "0x8649d7a63499a6cd5e40"
    "0ef2ddb4ad317359c23c"
)
MODULE_AA58 = (
    "0x0dca13b1039277d82b27"
    "add86d06195b8e9bbfdb"
)

DEFAULT_MODULE_FOR_FACTORY: Dict[str, str] = {
    FACTORY_5481: MODULE_5481,
    FACTORY_AA58: MODULE_AA58,
}

DEFAULT_FACTORY_PARAMS: Dict[str, Dict[str, int]] = {
    FACTORY_5481: {"cap": 10000, "scale": 10_000_000},
    FACTORY_AA58: {"cap": 50000, "scale": 0},
}

WINDOW_SECONDS = 600
SCALING_PRECISION = 1_000_000


def trunc_div(a: int, b: int) -> int:
    """Solidity signed integer division truncates toward zero."""
    if b == 0:
        raise ZeroDivisionError("division by zero")
    q = abs(a) // abs(b)
    if (a < 0) ^ (b < 0):
        return -q
    return q


def compute_slipstream_fee(
    cfg: Tuple[int, int, int],
    default_cap: int,
    default_scale: int,
    tick: int,
    twap_tick: int,
    tick_spacing_fee: int = 0,
) -> int:
    """
    Computes effective fee (in pips) from DynamicSwapFeeModule configuration.
    fee = min(cap, base + |tick - twapTick| * scale // 1_000_000)
    """
    base, cap, scale = cfg
    base = base if base != 0 else tick_spacing_fee
    cap = cap if cap != 0 else default_cap
    scale = scale if scale != 0 else default_scale
    if scale == 0:
        return base
    delta = abs(tick - twap_tick)
    fee = base + (delta * scale) // SCALING_PRECISION
    return min(cap, fee)


class SlipstreamTimeline:
    """
    Per-pool timeline of ticks on integer seconds.
    Step function tick(t) represents tick in effect from that second until next swap.
    """

    def __init__(self, t0: Optional[int] = None, tick0: Optional[int] = None) -> None:
        self.pts: deque[Tuple[int, int]] = deque()
        self._reset_ts: Optional[int] = None
        if t0 is not None and tick0 is not None:
            self.pts.append((int(t0), int(tick0)))
            self._reset_ts = int(t0)
        self.gap_detected: bool = False
        self.gap_resets: int = 0

    def reset(self, t0: Optional[int] = None, tick0: Optional[int] = None) -> None:
        self.pts.clear()
        if t0 is not None and tick0 is not None:
            self.pts.append((int(t0), int(tick0)))
            self._reset_ts = int(t0)
        else:
            self._reset_ts = None
        self.gap_detected = False

    def feed(self, ts: int, tick_after: int) -> None:
        ts = int(ts)
        tick_after = int(tick_after)
        if not self.pts:
            self.pts.append((ts, tick_after))
            if self._reset_ts is None:
                self._reset_ts = ts
        elif self.pts[-1][0] == ts:
            # Same integer second: last swap executed in this second wins
            self.pts[-1] = (ts, tick_after)
        elif ts > self.pts[-1][0]:
            self.pts.append((ts, tick_after))
            if self.gap_detected and self._reset_ts is not None and ts - self._reset_ts >= WINDOW_SECONDS:
                self.gap_detected = False
        else:
            # Timestamp went backward -> out-of-order / sequence disruption
            self.reset(ts, tick_after)
            self.gap_resets += 1
            self.gap_detected = True

    def integral(self, a: int, b: int) -> int:
        if a >= b or not self.pts:
            return 0
        tot = 0
        pts_list = list(self.pts)
        for i, (t, tk) in enumerate(pts_list):
            nxt = pts_list[i + 1][0] if i + 1 < len(pts_list) else b
            lo, hi = max(t, a), min(nxt, b)
            if hi > lo:
                tot += tk * (hi - lo)
        return tot

    def twap_tick(self, now: int, window_seconds: int = WINDOW_SECONDS) -> Optional[int]:
        if self.gap_detected or not self.pts:
            return None
        now = int(now)
        # Needs anchor older than or equal to window start (now - window_seconds)
        if self.pts[0][0] > now - window_seconds:
            return None
        integ = self.integral(now - window_seconds, now)
        return trunc_div(integ, window_seconds)

    def prune(self, now: int, window_seconds: int = WINDOW_SECONDS) -> None:
        cutoff = int(now) - window_seconds
        while len(self.pts) > 1 and self.pts[1][0] <= cutoff:
            self.pts.popleft()


@dataclass
class SlipstreamPoolTracker:
    """Tracks state and dynamic fee computation for a single Slipstream pool."""

    pool: str
    factory: str
    module: Optional[str] = None
    cfg: Optional[Tuple[int, int, int]] = None  # (base, cap, scale)
    tick_spacing_fee: int = 0
    default_cap: int = 10000
    default_scale: int = 10_000_000
    timeline: SlipstreamTimeline = field(default_factory=SlipstreamTimeline)
    last_effective_fee: Optional[int] = None
    last_untrusted_reason: Optional[str] = None
    window_seconds: int = WINDOW_SECONDS
    last_block_number: Optional[int] = None

    def on_swap(self, block_ts: Optional[int], tick: int, block_number: Optional[int] = None) -> None:
        if block_ts is None:
            self.timeline.pts.clear()
            self.timeline.gap_resets += 1
            self.last_untrusted_reason = "SLIPSTREAM_NO_TIMESTAMP"
        if block_ts is None:
            self.timeline.gap_detected = True
            return

        if block_number is not None:
            if self.last_block_number is not None and block_number < self.last_block_number:
                # Log block number went backward -> backfill / reorg disruption
                self.timeline.reset(block_ts, tick)
                self.timeline.gap_resets += 1
                self.timeline.gap_detected = True
                self.last_block_number = block_number
                self.last_untrusted_reason = "SLIPSTREAM_SEQUENCE_GAP"
                return
            self.last_block_number = block_number

        if self.timeline.gap_detected and not self.timeline.pts:
            self.timeline.reset(block_ts, tick)
            self.timeline.gap_detected = True
        else:
            self.timeline.feed(block_ts, tick)
        self.timeline.prune(block_ts, self.window_seconds)

    def mark_gap(self) -> None:
        self.timeline.pts.clear()
        self.timeline.gap_detected = True
        self.timeline.gap_resets += 1
        self.last_untrusted_reason = "SLIPSTREAM_SEQUENCE_GAP"

    def set_anchor(self, anchor_ts: int, anchor_tick: int, block_number: Optional[int] = None) -> None:
        """Seeds initial timeline anchor from bootstrap slot0 tick and pinned block timestamp."""
        if not self.timeline.pts:
            self.timeline.reset(anchor_ts, anchor_tick)
            if block_number is not None:
                self.last_block_number = block_number

    def get_effective_fee(
        self, now_ts: Optional[int], current_tick: Optional[int]
    ) -> Tuple[Optional[int], Optional[str]]:
        if self.cfg is None:
            self.last_untrusted_reason = "SLIPSTREAM_CONFIG_MISSING"
            return None, "SLIPSTREAM_CONFIG_MISSING"
        if now_ts is None:
            self.last_untrusted_reason = "SLIPSTREAM_NO_TIMESTAMP"
            return None, "SLIPSTREAM_NO_TIMESTAMP"
        if current_tick is None:
            self.last_untrusted_reason = "SLIPSTREAM_NO_TICK"
            return None, "SLIPSTREAM_NO_TICK"
        if self.timeline.gap_detected:
            self.last_untrusted_reason = "SLIPSTREAM_SEQUENCE_GAP"
        if self.timeline.gap_detected:
            return None, "SLIPSTREAM_SEQUENCE_GAP"
        if not self.timeline.pts or self.timeline.pts[0][0] > int(now_ts) - self.window_seconds:
            self.last_untrusted_reason = "SLIPSTREAM_WINDOW_NOT_FULL"
            return None, "SLIPSTREAM_WINDOW_NOT_FULL"
        twap = self.timeline.twap_tick(int(now_ts), self.window_seconds)
        if twap is None:
            self.last_untrusted_reason = "SLIPSTREAM_TWAP_UNAVAILABLE"
            return None, "SLIPSTREAM_TWAP_UNAVAILABLE"
        fee = compute_slipstream_fee(
            cfg=self.cfg,
            default_cap=self.default_cap,
            default_scale=self.default_scale,
            tick=int(current_tick),
            twap_tick=twap,
            tick_spacing_fee=self.tick_spacing_fee,
        )
        self.last_effective_fee = fee
        self.last_untrusted_reason = None
        return fee, None
