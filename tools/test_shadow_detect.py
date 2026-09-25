#!/usr/bin/env python3
"""
tools/test_shadow_detect.py -- R16-SHADOW0 requirement 7: zero-network unit
tests for the two-pool mispricing judge in tools/shadow/detect.py, which
reuses tools.radar_full_scanner's MAX_EXCESS_BPS_DEFAULT / MIN_POOL_USD_VOLUME_DEFAULT
constants and its gap_bps/hurdle_bps/excess_bps formula verbatim.
"""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.amm_state import PoolState
from tools.shadow.detect import judge_pair


def _state(pool: str, price: float, block: int = 100) -> PoolState:
    return PoolState(
        pool=pool, venue="v2", pair=("0xtoken0", "0xtoken1"), price=price,
        block_number=block, tx_hash="0xabc", log_index=0,
        updated_local_monotonic_ns=1, updated_wall_utc=0.0,
    )


def test_no_signal_when_prices_equal():
    a, b = _state("pool_a", 100.0), _state("pool_b", 100.0)
    signal = judge_pair(a, b, fee_a_bps=30, fee_b_bps=30, usd_volume_a=5000, usd_volume_b=5000)
    assert signal is None  # gap_bps == 0 <= hurdle_bps -> excess_bps <= 0


def test_no_signal_when_gap_below_hurdle():
    # gap_bps = (101-100)/100*10000 = 100 bps; hurdle = 30+30 = 60 bps -> excess = 40 > 0, IS a signal.
    # Use a smaller gap that stays below hurdle instead:
    a, b = _state("pool_a", 100.0), _state("pool_b", 100.05)  # gap_bps = 5
    signal = judge_pair(a, b, fee_a_bps=30, fee_b_bps=30, usd_volume_a=5000, usd_volume_b=5000)
    assert signal is None  # excess_bps = 5 - 60 < 0


def test_signal_when_excess_positive():
    a, b = _state("pool_a", 100.0), _state("pool_b", 101.0)  # gap_bps = 100
    signal = judge_pair(a, b, fee_a_bps=10, fee_b_bps=10, usd_volume_a=5000, usd_volume_b=5000)
    assert signal is not None
    assert signal.pool_cheap == "pool_a"
    assert signal.pool_expensive == "pool_b"
    assert abs(signal.gap_bps - 100.0) < 1e-9
    assert abs(signal.hurdle_bps - 20.0) < 1e-9
    assert abs(signal.excess_bps - 80.0) < 1e-9


def test_excess_above_max_excess_bps_is_excluded():
    # gap_bps huge (10x price difference == 90000 bps), hurdle tiny -> excess way above any sane cap.
    a, b = _state("pool_a", 1.0), _state("pool_b", 10.0)
    signal = judge_pair(a, b, fee_a_bps=1, fee_b_bps=1, usd_volume_a=5000, usd_volume_b=5000, max_excess_bps=100.0)
    assert signal is None


def test_liquidity_below_min_pool_usd_volume_is_excluded():
    a, b = _state("pool_a", 100.0), _state("pool_b", 101.0)
    signal = judge_pair(a, b, fee_a_bps=10, fee_b_bps=10, usd_volume_a=500.0, usd_volume_b=5000.0, min_pool_usd_volume=1000.0)
    assert signal is None  # min(500, 5000) = 500 < 1000


def test_liquidity_uses_the_weaker_legs_volume():
    a, b = _state("pool_a", 100.0), _state("pool_b", 101.0)
    signal = judge_pair(a, b, fee_a_bps=10, fee_b_bps=10, usd_volume_a=999.0, usd_volume_b=999999.0, min_pool_usd_volume=1000.0)
    assert signal is None  # weaker leg (999) still below the floor even though the other is huge


def test_non_positive_price_never_signals():
    a, b = _state("pool_a", 0.0), _state("pool_b", 101.0)
    assert judge_pair(a, b, fee_a_bps=10, fee_b_bps=10, usd_volume_a=5000, usd_volume_b=5000) is None
    a2, b2 = _state("pool_a", -5.0), _state("pool_b", 101.0)
    assert judge_pair(a2, b2, fee_a_bps=10, fee_b_bps=10, usd_volume_a=5000, usd_volume_b=5000) is None


def test_direction_independent_of_argument_order():
    a, b = _state("pool_a", 101.0), _state("pool_b", 100.0)  # a is now the expensive one
    signal = judge_pair(a, b, fee_a_bps=10, fee_b_bps=10, usd_volume_a=5000, usd_volume_b=5000)
    assert signal is not None
    assert signal.pool_cheap == "pool_b"
    assert signal.pool_expensive == "pool_a"
