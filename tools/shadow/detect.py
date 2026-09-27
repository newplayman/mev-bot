#!/usr/bin/env python3
"""
tools/shadow/detect.py -- R16-SHADOW0: two-pool mispricing judge.

The judge formula (gap_bps / hurdle_bps / excess_bps) and the two exclusion
thresholds are NOT reimplemented from scratch -- they are the identical
formula and the identical constants tools/radar_full_scanner.py's own
scan_episodes() uses (radar_full_scanner.py, the gap/hurdle/excess block
right after each pair's two prices are compared, and
MAX_EXCESS_BPS_DEFAULT / MIN_POOL_USD_VOLUME_DEFAULT), imported directly so a
threshold change in the radar automatically propagates here instead of the
two silently drifting apart.

This module only decides WHETHER a pair of pool states constitutes a
mispricing signal worth quoting; it does no network I/O and computes no
profit (that is tools/shadow/quote.py + tools/shadow/sizing.py).
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import (  # noqa: E402
    MAX_EXCESS_BPS_DEFAULT,
    MIN_POOL_USD_VOLUME_DEFAULT,
)
from tools.shadow.amm_state import PoolState  # noqa: E402


@dataclass
class MispriceSignal:
    pool_cheap: str
    pool_expensive: str
    pair: tuple
    price_cheap: float
    price_expensive: float
    gap_bps: float
    hurdle_bps: float
    excess_bps: float
    fee_cheap_bps: float
    fee_expensive_bps: float
    usd_volume_cheap: float
    usd_volume_expensive: float
    block_number: int
    detected_local_monotonic_ns: int
    # R19-RU: set by tools.shadow.pipeline.SignalPipeline._try_signal
    # (judge_pair itself has no notion of market refs) when eth_price_usd or
    # base_fee_wei was still None at the moment this signal was detected --
    # see PipelineStats.signals_warmup's own docstring for why this signal
    # is guaranteed unquotable/unpriced-gas regardless of gap_bps. Mutable
    # (not frozen), defaults False so every existing construction site
    # (including every pre-existing test) is unaffected until the pipeline
    # explicitly marks it.
    warmup: bool = False


def judge_pair(
    state_a: PoolState,
    state_b: PoolState,
    fee_a_bps: float,
    fee_b_bps: float,
    usd_volume_a: float,
    usd_volume_b: float,
    max_excess_bps: float = MAX_EXCESS_BPS_DEFAULT,
    min_pool_usd_volume: float = MIN_POOL_USD_VOLUME_DEFAULT,
) -> Optional[MispriceSignal]:
    """
    Applies the SAME judge tools.radar_full_scanner.scan_episodes() applies
    per pair, per block:

        gap_bps = (max(p1, p2) - min(p1, p2)) / min(p1, p2) * 10000.0
        hurdle_bps = pool_fees[cheap] + pool_fees[expensive]
        excess_bps = gap_bps - hurdle_bps

    (see tools/radar_full_scanner.py, inside scan_episodes(), immediately
    after the two pools' current prices are compared) -- restated here
    verbatim, not approximated, because that block lives inline inside
    scan_episodes() and is not itself an importable function.

    Returns None (not a signal) when:
      - either state's price is non-positive (can't be a real price yet), or
      - excess_bps <= 0 (no arbable spread net of both pools' fees), or
      - excess_bps > max_excess_bps (R14-EXCAP: implausible excess, almost
        always a decode/stale-data artifact rather than a real opportunity --
        excluded, exactly as filter_implausible_excess_episodes() excludes
        it from the radar's own sampling population), or
      - min(usd_volume_a, usd_volume_b) < min_pool_usd_volume (R14-LIQSCAN:
        below the liquidity floor, excluded exactly as
        filter_low_liquidity_episodes() excludes it).

    A negative or zero result here is the expected, correct output for most
    block/pair combinations -- most blocks do not touch a live mispricing.
    """
    p1, p2 = state_a.price, state_b.price
    if p1 is None or p2 is None or p1 <= 0 or p2 <= 0:
        return None

    if p1 >= p2:
        expensive, cheap = state_a, state_b
        fee_expensive, fee_cheap = fee_a_bps, fee_b_bps
        vol_expensive, vol_cheap = usd_volume_a, usd_volume_b
        p_expensive, p_cheap = p1, p2
    else:
        expensive, cheap = state_b, state_a
        fee_expensive, fee_cheap = fee_b_bps, fee_a_bps
        vol_expensive, vol_cheap = usd_volume_b, usd_volume_a
        p_expensive, p_cheap = p2, p1

    gap_bps = (p_expensive - p_cheap) / p_cheap * 10000.0
    hurdle_bps = fee_cheap + fee_expensive
    excess_bps = gap_bps - hurdle_bps

    if excess_bps <= 0:
        return None
    if excess_bps > max_excess_bps:
        return None
    if min(vol_cheap, vol_expensive) < min_pool_usd_volume:
        return None

    block_number = max(state_a.block_number, state_b.block_number)
    detected_ns = max(state_a.updated_local_monotonic_ns, state_b.updated_local_monotonic_ns)

    return MispriceSignal(
        pool_cheap=cheap.pool,
        pool_expensive=expensive.pool,
        pair=state_a.pair,
        price_cheap=p_cheap,
        price_expensive=p_expensive,
        gap_bps=gap_bps,
        hurdle_bps=hurdle_bps,
        excess_bps=excess_bps,
        fee_cheap_bps=fee_cheap,
        fee_expensive_bps=fee_expensive,
        usd_volume_cheap=vol_cheap,
        usd_volume_expensive=vol_expensive,
        block_number=block_number,
        detected_local_monotonic_ns=detected_ns,
    )
