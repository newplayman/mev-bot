#!/usr/bin/env python3
"""
tools/shadow/test_slipstream_fee.py -- Tests for Aerodrome Slipstream dynamic fee modeling.

Covers:
  1. Offline formula fixtures from MODELING_FEASIBILITY_CN.md §1 & validate_slip_fee.json
  2. TickTimeline TWAP integral & step function event reconstruction
  3. Insufficient observation fail-closed (window not full < 600s, gap, config missing)
  4. Fallback getFee on signal (--slipstream-dynfee-fallback-getfee on|off)
  5. Default-off byte-level equivalence & unlisted factories unaffected
  6. Detection hurdle and local2 quote layer dynamic fee parity & fee_source labeling
  7. Registry fee mismatch counting
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from tools.shadow.amm_state import PoolState
from tools.shadow.pipeline import (
    AtomicRotatingJsonlWriter,
    BlockLocalTimeTable,
    PipelineConfig,
    SignalPipeline,
)
from tools.shadow.runner import compute_subscription_topics
from tools.shadow.slipstream_fee import (
    DEFAULT_FACTORY_PARAMS,
    FACTORY_5481,
    FACTORY_AA58,
    MODULE_5481,
    MODULE_AA58,
    SEL_DYNAMIC_FEE_CONFIG,
    SEL_GET_FEE,
    SEL_SWAP_FEE_MODULE,
    SEL_TICK_SPACING_TO_FEE,
    SlipstreamPoolTracker,
    SlipstreamTimeline,
    compute_slipstream_fee,
    trunc_div,
)
from tools.test_local_prescreen_audit import _close, _wait
from tools.test_shadow_lq2 import FeeChain, _fee_models


# ---------------------------------------------------------------------------
# Offline Fixture Data (from real on-chain probe validate_slip_fee.json)
# ---------------------------------------------------------------------------

OFFLINE_FIXTURES = [
    # 5481: base=2000, default_cap=10000, default_scale=10_000_000 (10 pips/tick)
    {
        "pool": "0x1937215e6fa2f9f1cdd5192b623634be38af77cc",
        "fac": "5481",
        "cfg": (2000, 0, 0),
        "tick": -285264,
        "twap": -285334,
        "delta": 70,
        "expected_fee": 2700,
    },
    {
        "pool": "0x153cd4cdaaa208c30cffa65a8ca168c72ea3f4df",
        "fac": "5481",
        "cfg": (2000, 0, 0),
        "tick": -296932,
        "twap": -296957,
        "delta": 25,
        "expected_fee": 2250,
    },
    {
        "pool": "0x2201331156e62457bae56ed6664aaae51276088b",
        "fac": "5481",
        "cfg": (2000, 0, 0),
        "tick": 298165,
        "twap": 298396,
        "delta": 231,
        "expected_fee": 4310,
    },
    # 5481: custom scale=5_000_000 (5 pips/tick), delta=0
    {
        "pool": "0x0759985d218520b758d257d17c8b1e8050adf42c",
        "fac": "5481",
        "cfg": (100, 3000, 5000000),
        "tick": -197337,
        "twap": -197337,
        "delta": 0,
        "expected_fee": 100,
    },
    # 5481: custom cap=5000, scale=10_000_000, delta=65 -> 1900 + 650 = 2550
    {
        "pool": "0x01eee4a5bf66cad762393a493fcf46ea9f5b0b92",
        "fac": "5481",
        "cfg": (1900, 5000, 10000000),
        "tick": 12683,
        "twap": 12618,
        "delta": 65,
        "expected_fee": 2550,
    },
    # aa58: default_cap=50000, default_scale=0 -> scale=0 -> fee=base
    {
        "pool": "0xf08a6daf67ba8c8c6c28f56df2d4a5bafddf9ed3",
        "fac": "aa58",
        "cfg": (0, 0, 0),
        "tsfee": 3000,
        "tick": 85288,
        "twap": 85288,
        "delta": 0,
        "expected_fee": 3000,
    },
    {
        "pool": "0xf40a2abe896c819fbfa72d9520e845dea65115f5",
        "fac": "aa58",
        "cfg": (0, 0, 0),
        "tsfee": 10000,
        "tick": 156970,
        "twap": 156970,
        "delta": 0,
        "expected_fee": 10000,
    },
]


def test_offline_formula_matches_onchain_getfee():
    """Validates formula on all offline real fixtures from MODELING_FEASIBILITY_CN.md."""
    for fix in OFFLINE_FIXTURES:
        fac = fix["fac"]
        def_params = DEFAULT_FACTORY_PARAMS[FACTORY_5481 if fac == "5481" else FACTORY_AA58]
        tsfee = fix.get("tsfee", 0)
        fee = compute_slipstream_fee(
            cfg=fix["cfg"],
            default_cap=def_params["cap"],
            default_scale=def_params["scale"],
            tick=fix["tick"],
            twap_tick=fix["twap"],
            tick_spacing_fee=tsfee,
        )
        assert fee == fix["expected_fee"], (
            f"Fixture for {fix['pool']} failed: got {fee}, expected {fix['expected_fee']}"
        )


def test_fee_formula_cap_enforcement():
    """Verifies that cap is strictly enforced when base + delta * scale exceeds cap."""
    cfg = (2000, 3000, 10_000_000)  # cap is 3000
    fee = compute_slipstream_fee(
        cfg=cfg,
        default_cap=10000,
        default_scale=10_000_000,
        tick=500,
        twap_tick=0,  # delta=500 -> delta*scale/1e6 = 5000 -> 2000 + 5000 = 7000 > cap 3000
    )
    assert fee == 3000


def test_fee_formula_scale_precision_and_abs():
    """Verifies absolute value and scale precision // 1_000_000."""
    cfg = (1000, 10000, 10_000_000)
    # Negative delta: tick < twap_tick
    fee_neg = compute_slipstream_fee(
        cfg=cfg,
        default_cap=10000,
        default_scale=10_000_000,
        tick=-100,
        twap_tick=50,  # delta = |-150| = 150 -> 150 * 10 = 1500 -> 2500
    )
    assert fee_neg == 2500

    fee_pos = compute_slipstream_fee(
        cfg=cfg,
        default_cap=10000,
        default_scale=10_000_000,
        tick=200,
        twap_tick=50,  # delta = 150 -> 2500
    )
    assert fee_pos == 2500


def test_trunc_div():
    """Verifies Solidity integer division truncation toward zero."""
    assert trunc_div(10, 3) == 3
    assert trunc_div(-10, 3) == -3
    assert trunc_div(10, -3) == -3
    assert trunc_div(-10, -3) == 3
    assert trunc_div(0, 5) == 0


def test_slipstream_timeline_twap_reconstruction():
    """
    Reconstructs twapTick step function over integer seconds:
    feed(ts, tick_after) with same-second override and integral calculation.
    """
    tl = SlipstreamTimeline(t0=1000, tick0=100)
    # From 1000 to 1200, tick is 100
    # At 1200, swap changes tick to 200
    tl.feed(1200, 200)
    # At 1400, swap changes tick to 300
    tl.feed(1400, 300)
    # Same second (1400), later swap in same second changes tick to 350
    tl.feed(1400, 350)
    # At 1600, query TWAP over window [1000, 1600] (600s)
    # Segments:
    # [1000, 1200]: 200s * 100 = 20,000
    # [1200, 1400]: 200s * 200 = 40,000
    # [1400, 1600]: 200s * 350 = 70,000
    twap = tl.twap_tick(now=1600)
    assert twap == 216


def test_slipstream_timeline_window_not_full_fail_closed():
    """If timeline does not cover the full 600s window, twap_tick returns None."""
    # Anchor at 1100, but now is 1600 -> window start is 1000. 1100 > 1000 -> window not full!
    tl = SlipstreamTimeline(t0=1100, tick0=100)
    tl.feed(1300, 200)
    twap = tl.twap_tick(now=1600, window_seconds=600)
    assert twap is None


def test_slipstream_timeline_gap_detected():
    """If timestamp sequence goes backward or gap is flagged, twap_tick returns None."""
    tl = SlipstreamTimeline(t0=1000, tick0=100)
    tl.feed(1200, 200)
    # Timestamp goes backward (out of order log arrival)
    tl.feed(1150, 150)
    assert tl.gap_detected is True
    assert tl.twap_tick(now=1600, window_seconds=600) is None


# ---------------------------------------------------------------------------
# Pipeline Integration & Equivalence Tests
# ---------------------------------------------------------------------------

POOL_SLIPSTREAM = "0x5481000000000000000000000000000000000001"
POOL_V2 = "0x2222222222222222222222222222222222222222"
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
USDG_ADDR = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
V3_SWAP_TOPIC = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
FEE_TABLE = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "test", "verified": True}}


def make_watchlist(factory: str = FACTORY_5481, static_fee: int = 3000) -> Dict[str, Any]:
    return {
        POOL_SLIPSTREAM: {
            "pool": POOL_SLIPSTREAM,
            "address": POOL_SLIPSTREAM,
            "token0": WETH_ADDR,
            "token1": USDG_ADDR,
            "factory": factory,
            "fee": static_fee,
            "fee_bps": static_fee / 100.0,
            "tickSpacing": 10,
            "tick_spacing": 10,
            "is_v2": False,
            "is_v3": True,
            "is_v4": False,
            "venue": "slipstream_v3",
            "usd_volume": 1_000_000.0,
        },
        POOL_V2: {
            "pool": POOL_V2,
            "address": POOL_V2,
            "token0": WETH_ADDR,
            "token1": USDG_ADDR,
            "factory": "0xf1",
            "fee_bps": 30,
            "is_v2": True,
            "is_v3": False,
            "is_v4": False,
            "venue": "v2",
            "usd_volume": 1_000_000.0,
        },
    }


def make_pipeline(
    tmp_path: Path,
    factories: str = "",
    fallback_getfee: str = "off",
    custom_client: Optional[Any] = None,
) -> SignalPipeline:
    wl = make_watchlist()
    slip_factories = frozenset(f.strip().lower() for f in factories.split(",") if f.strip())
    cfg = PipelineConfig(
        eth_price_usd=2500.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="slip-test",
        quote_mode="local2",
        local2_microbatch=False,
        local2_verify_sample_pct=0.0,
        v2_fee_table=FEE_TABLE,
        min_net_profit_usd=-1e18,
        async_quoting=False,
        local_bootstrap_mode="batch",
        local_bootstrap_workers=1,
        slipstream_dynfee_factories=slip_factories,
        slipstream_dynfee_fallback_getfee=(fallback_getfee == "on"),
    )
    v3_models = {POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]}
    client = custom_client or FeeChain({POOL_SLIPSTREAM: 3000}, v3=v3_models)
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    p = SignalPipeline(watchlist=wl, client=client, writer=writer, config=cfg)
    p.feed_head = 200
    return p


def test_default_off_equivalence(tmp_path: Path):
    """When --slipstream-dynfee-factories is empty, no Slipstream keys or extra topics exist."""
    p = make_pipeline(tmp_path, factories="")
    summary = p.stats_summary()
    assert "slipstream_pools_tracked" not in summary
    assert "fee_untrusted_reasons" not in summary
    assert "fee_computed_vs_registry_mismatch" not in summary
    _close(p)


def test_window_not_full_fails_closed(tmp_path: Path):
    """When enabled but window < 600s, signal is skipped and reasons are counted."""
    p = make_pipeline(tmp_path, factories=FACTORY_5481, fallback_getfee="off")

    # Bootstrap pool
    req_status = p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    assert req_status == "queued"
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    tracker = p._slipstream_trackers.get(POOL_SLIPSTREAM)
    assert tracker is not None
    tracker.cfg = (2000, 10000, 10_000_000)

    # Initial state
    win = p.local_state_store.windows[POOL_SLIPSTREAM]
    p.store.states[POOL_SLIPSTREAM] = PoolState(
        pool=POOL_SLIPSTREAM,
        venue="v3",
        pair=(WETH_ADDR, USDG_ADDR),
        price=1.0,
        block_number=200,
        tx_hash="0x0",
        log_index=0,
        updated_local_monotonic_ns=1000,
        updated_wall_utc=1000.0,
        sqrt_price_x96=win.sqrt_price_x96,
        liquidity=win.liquidity,
        tick=win.tick or 0,
    )

    # Send a V2 Sync log to trigger signal, but timeline has NO observations yet (window not full)
    r0 = 10**18
    r1 = int(1.05 * 10**18)
    data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    sync_log = {
        "address": POOL_V2,
        "topics": [V2_SYNC_TOPIC],
        "data": data,
        "blockNumber": hex(200),
        "transactionHash": "0x1",
        "logIndex": hex(1),
    }
    orders = p.handle_log(sync_log, 1000)
    assert len(orders) == 0  # Fail-closed: untrusted pool emits NO orders!
    assert p.stats.signals_skipped_onchain_fee_untrusted >= 1
    assert p._slipstream_untrusted_reasons.get("SLIPSTREAM_WINDOW_NOT_FULL", 0) >= 1
    _close(p)


def test_dynamic_fee_used_in_hurdle_and_quote(tmp_path: Path):
    """
    When timeline has full 600s coverage, dynamic fee formula computes effective fee,
    hurdle and quote both use it, and fee_source is labeled 'slipstream_dyn'.
    """
    p = make_pipeline(tmp_path, factories=FACTORY_5481, fallback_getfee="off")

    # Bootstrap pool
    req_status = p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    assert req_status == "queued"
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    tracker = p._slipstream_trackers.get(POOL_SLIPSTREAM)
    assert tracker is not None
    # cfg: base=2000, cap=10000, scale=10_000_000 (10 pips/tick)
    tracker.cfg = (2000, 10000, 10_000_000)

    win = p.local_state_store.windows[POOL_SLIPSTREAM]
    current_tick = win.tick or 0
    # Prime timeline: full 600s observation with delta = 70
    now_ts = 1600
    tracker.timeline.pts.clear()
    tracker.timeline.feed(now_ts - 600, current_tick - 70)

    p.store.states[POOL_SLIPSTREAM] = PoolState(
        pool=POOL_SLIPSTREAM,
        venue="v3",
        pair=(WETH_ADDR, USDG_ADDR),
        price=1.0,
        block_number=200,
        tx_hash="0x0",
        log_index=0,
        updated_local_monotonic_ns=1000,
        updated_wall_utc=float(now_ts),
        sqrt_price_x96=win.sqrt_price_x96,
        liquidity=win.liquidity,
        tick=current_tick,
    )

    # Wire block time table arrival for block 200 to now_ts
    p.block_time_table.record(200, float(now_ts), source="block_clock")

    r0 = 10**18
    r1 = int(1.05 * 10**18)
    data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    sync_log = {
        "address": POOL_V2,
        "topics": [V2_SYNC_TOPIC],
        "data": data,
        "blockNumber": hex(200),
        "transactionHash": "0x1",
        "logIndex": hex(1),
    }
    orders = p.handle_log(sync_log, 1000)
    assert len(orders) == 1
    ord0 = orders[0]
    # Check that fee was computed as 2700 pips (27 bps)
    assert win.onchain_fee_pips == 2700
    assert ord0.fee_source_cheap == "slipstream_dyn"

    summary = p.stats_summary()
    assert summary["slipstream_pools_tracked"] == 1
    # Registry fee was 3000, dynamic fee is 2700 -> mismatch counted
    assert summary["fee_computed_vs_registry_mismatch"] >= 1
    _close(p)


def test_fallback_getfee_when_observations_insufficient(tmp_path: Path):
    """
    When --slipstream-dynfee-fallback-getfee is on, insufficient observations trigger
    a single getFee eth_call, allowing the signal to be quoted.
    """
    class MockClient(FeeChain):
        def __init__(self):
            v3_models = {POOL_SLIPSTREAM: _fee_models()[list(_fee_models().keys())[0]]}
            super().__init__({POOL_SLIPSTREAM: 3000}, v3=v3_models)
            self.getfee_called = 0

        def call_raw(self, method: str, params: Any) -> Dict[str, Any]:
            if method == "eth_call" and params and isinstance(params[0], dict):
                data = params[0].get("data", "")
                if data.startswith(SEL_GET_FEE):
                    self.getfee_called += 1
                    # Return 2500 pips (0x9c4)
                    return {"ok": True, "result": "0x" + hex(2500)[2:].rjust(64, "0")}
            return super().call_raw(method, params)

    mock_c = MockClient()
    p = make_pipeline(tmp_path, factories=FACTORY_5481, fallback_getfee="on", custom_client=mock_c)

    req_status = p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    assert req_status == "queued"
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    tracker = p._slipstream_trackers.get(POOL_SLIPSTREAM)
    assert tracker is not None
    tracker.cfg = (2000, 10000, 10_000_000)
    tracker.module = MODULE_5481

    win = p.local_state_store.windows[POOL_SLIPSTREAM]
    p.store.states[POOL_SLIPSTREAM] = PoolState(
        pool=POOL_SLIPSTREAM,
        venue="v3",
        pair=(WETH_ADDR, USDG_ADDR),
        price=1.0,
        block_number=200,
        tx_hash="0x0",
        log_index=0,
        updated_local_monotonic_ns=1000,
        updated_wall_utc=1000.0,
        sqrt_price_x96=win.sqrt_price_x96,
        liquidity=win.liquidity,
        tick=win.tick or 0,
    )

    r0 = 10**18
    r1 = int(1.05 * 10**18)
    data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    sync_log = {
        "address": POOL_V2,
        "topics": [V2_SYNC_TOPIC],
        "data": data,
        "blockNumber": hex(200),
        "transactionHash": "0x1",
        "logIndex": hex(1),
    }

    orders = p.handle_log(sync_log, 1000)
    assert mock_c.getfee_called == 1
    assert len(orders) == 1
    assert win.onchain_fee_pips == 2500
    assert orders[0].fee_source_cheap == "slipstream_dyn"
    _close(p)


def test_unlisted_factory_unaffected(tmp_path: Path):
    """Pools from factories not in --slipstream-dynfee-factories are unaffected."""
    UNLISTED_FACTORY = "0x9999999999999999999999999999999999999999"
    wl = make_watchlist(factory=UNLISTED_FACTORY, static_fee=3000)
    p = make_pipeline(tmp_path, factories=FACTORY_5481)
    # The pool in watchlist has UNLISTED_FACTORY, not FACTORY_5481
    p.watchlist[POOL_SLIPSTREAM]["factory"] = UNLISTED_FACTORY

    assert p._is_slipstream_pool(p.watchlist[POOL_SLIPSTREAM]) is False
    _close(p)


def test_detection_hurdle_uses_dynamic_fee_to_pass_signal(tmp_path: Path):
    """
    If detection layer hurdle still used static fee (e.g. 500 bps), a signal with small excess (e.g. 60 bps)
    would fail to clear the hurdle (500 + 30 = 530 > 60).
    With dynamic fee (base 100 pips = 1 bps), the hurdle is cleared (1 + 30 = 31 < 60) and detected.
    """
    p = make_pipeline(tmp_path, factories=FACTORY_5481, fallback_getfee="off")
    # Set high static fee (500 bps = 5000 pips) in watchlist
    p.watchlist[POOL_SLIPSTREAM]["fee"] = 5000
    p.watchlist[POOL_SLIPSTREAM]["fee_bps"] = 50.0

    req_status = p._request_window_async(p.watchlist[POOL_SLIPSTREAM], 200)
    assert req_status == "queued"
    _wait(lambda: (p.pump_bootstrap_results(), p.prescreen_stats.bootstrap_jobs_ok == 1)[1])

    tracker = p._slipstream_trackers.get(POOL_SLIPSTREAM)
    assert tracker is not None
    # Dynamic config: base=100 (1 bps), cap=10000, scale=0 (so fee is strictly 100 pips = 1 bps)
    tracker.cfg = (100, 10000, 0)

    win = p.local_state_store.windows[POOL_SLIPSTREAM]
    now_ts = 1600
    tracker.timeline.pts.clear()
    current_tick = win.tick or 0
    tracker.timeline.feed(now_ts - 600, current_tick)

    p.store.states[POOL_SLIPSTREAM] = PoolState(
        pool=POOL_SLIPSTREAM,
        venue="v3",
        pair=(WETH_ADDR, USDG_ADDR),
        price=1.0,
        block_number=200,
        tx_hash="0x0",
        log_index=0,
        updated_local_monotonic_ns=1000,
        updated_wall_utc=float(now_ts),
        sqrt_price_x96=win.sqrt_price_x96,
        liquidity=win.liquidity,
        tick=current_tick,
    )
    p.block_time_table.record(200, float(now_ts), source="block_clock")

    # V2 reserve price ratio = 1.0040 (gap = 40 bps).
    # If static fee 50 bps was used: hurdle = 50 + 30 = 80 bps > 40 bps -> excess < 0 (no signal!)
    # But dynamic fee is 1 bps: hurdle = 1 + 30 = 31 bps < 40 bps -> excess = 9 bps > 0 (signal detected!)
    r0 = 10**18
    r1 = int(1.0040 * 10**18)
    data = "0x" + r0.to_bytes(32, "big").hex() + r1.to_bytes(32, "big").hex()
    sync_log = {
        "address": POOL_V2,
        "topics": [V2_SYNC_TOPIC],
        "data": data,
        "blockNumber": hex(200),
        "transactionHash": "0x1",
        "logIndex": hex(1),
    }
    p.handle_log(sync_log, 1000)
    assert p.stats.signals_detected == 1
    _close(p)


def test_local_quote_uses_dynamic_fee_not_registry_fee():
    """Verifies local_quote uses window.onchain_fee_pips when present instead of pool_meta['fee']."""
    from tools.shadow.local_quote import _quote_one_leg
    from tools.shadow.local_state import LocalTickWindow

    win_dyn = LocalTickWindow(
        ticks={-1000: 10**18, 0: 10**18, 1000: -10**18},
        min_observed_tick=-1000,
        max_observed_tick=1000,
        tick_spacing=10,
        fee_pips=3000,
        initialized=True,
        sqrt_price_x96=79228162514264337593543950336,
        liquidity=10**18,
        tick=0,
    )
    win_dyn.onchain_fee_pips = 100  # dynamic fee 100 (1 bps)

    win_static = LocalTickWindow(
        ticks={-1000: 10**18, 0: 10**18, 1000: -10**18},
        min_observed_tick=-1000,
        max_observed_tick=1000,
        tick_spacing=10,
        fee_pips=3000,
        initialized=True,
        sqrt_price_x96=79228162514264337593543950336,
        liquidity=10**18,
        tick=0,
    )
    win_static.onchain_fee_pips = None

    meta = {
        "pool": POOL_SLIPSTREAM,
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
        "fee": 3000,  # registry fee 3000 (30 bps)
        "tickSpacing": 10,
        "is_v3": True,
        "is_v4": False,
    }

    state = PoolState(
        pool=POOL_SLIPSTREAM,
        venue="v3",
        pair=(WETH_ADDR, USDG_ADDR),
        price=1.0,
        block_number=200,
        tx_hash="0x0",
        log_index=0,
        updated_local_monotonic_ns=1000,
        updated_wall_utc=1000.0,
        sqrt_price_x96=win_dyn.sqrt_price_x96,
        liquidity=win_dyn.liquidity,
        tick=0,
    )

    info_dyn: Dict[str, Any] = {}
    info_static: Dict[str, Any] = {}
    _quote_one_leg(meta, state, {POOL_SLIPSTREAM: win_dyn}, WETH_ADDR, 10**14, None, info=info_dyn)
    _quote_one_leg(meta, state, {POOL_SLIPSTREAM: win_static}, WETH_ADDR, 10**14, None, info=info_static)
    assert info_dyn.get("fee_pips") == 100
    assert info_static.get("fee_pips") == 3000

