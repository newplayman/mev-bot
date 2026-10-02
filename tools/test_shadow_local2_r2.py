"""Tests for shadow local2 round 2 improvements and fixes:
1. Equivalent K17 killer for V2-V3 end-to-end order under N3 state-fingerprint deduplication.
2. CU budget exhaustion behavior: local2 quotes and orders continue even when cu_budget / local_bootstrap_request_cap is exhausted.
3. Local bootstrap request cap rolling hourly budget behavior.
"""
from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock

from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.amm_state import PoolState
from tools.shadow.local_state import LocalTickWindow
from tools.shadow.pipeline import PipelineConfig, SignalPipeline, utc_hour_key
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter
import tools.shadow.amm_math.tickmath as tickmath
from tools.shadow.test_local2 import (
    FEE_TABLE, POOL_A, POOL_B, TOK0, TOK1, _sync_log, _v2_meta, _v3_meta,
)


def _v3_watchlist() -> Dict[str, Dict[str, Any]]:
    mb = _v3_meta(POOL_B, 60, 30)
    mb["fee"] = 3000
    return {POOL_A: _v2_meta(POOL_A), POOL_B: mb}


def _mk_pipe(tmp_path: Path, **cfg_over: Any) -> SignalPipeline:
    cfg = dict(
        eth_price_usd=2500.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="r2-test",
        quote_mode="local2", local2_microbatch=False, local2_verify_sample_pct=0.0, v2_fee_table=FEE_TABLE,
        min_net_profit_usd=0.01, async_quoting=False, local_bootstrap_workers=0,
    )
    cfg.update(cfg_over)
    wl = _v3_watchlist()
    writer = AtomicRotatingJsonlWriter(Path(tmp_path) / "orders.jsonl")
    return SignalPipeline(
        watchlist=wl, client=MagicMock(), writer=writer,
        config=PipelineConfig(**cfg),
    )


def _make_v3_setup(pipe: SignalPipeline, usd_per_eth: float = 3125.0, spacing: int = 60, window_age_s: float = 0.0) -> PoolState:
    raw_price = usd_per_eth * 1e6 / 1e18
    tick = int(math.log(raw_price) / math.log(1.0001))
    tick = (tick // spacing) * spacing
    sqrt = tickmath.get_sqrt_ratio_at_tick(tick)
    ticks = {tick - 40 * spacing: 3 * 10**15, tick + 39 * spacing: -3 * 10**15}
    win = LocalTickWindow(
        ticks=ticks, min_observed_tick=tick - 100 * spacing, max_observed_tick=tick + 100 * spacing,
        tick_spacing=spacing, fee_pips=3000, initialized=True, init_reason="OK", last_refresh_block=99,
        pinned_block=99,
    )
    win.last_refresh_monotonic_ns = time.monotonic_ns() - int(window_age_s * 1e9)
    pipe.local_state_store.windows[POOL_B.lower()] = win
    st = PoolState(
        pool=POOL_B, venue="v3", pair=(TOK0, TOK1), price=raw_price, block_number=100, tx_hash="0x2", log_index=2,
        updated_local_monotonic_ns=time.monotonic_ns(), updated_wall_utc=time.time(), sqrt_price_x96=sqrt,
        tick=tick, liquidity=3 * 10**15,
    )
    pipe.store.states[POOL_B] = st
    return st


def test_K17_equivalent_v2_v3_end_to_end_order(tmp_path: Path):
    """Equivalent K17 killer for N3 state deduplication:
    In round-1 K17, _v3_try called handle_log (emitting an order) and immediately called _try_signal
    with identical pool state fingerprints on the same block. Under N3 deduplication, the second call
    is deduplicated as DEDUP_UNCHANGED_STATE and returns None.
    Here we ensure the second signal's pool state actually updates before calling _try_signal,
    verifying end-to-end V2-V3 ordering, venue tagging, direction, and profit while killing M26.
    """
    pipe = _mk_pipe(tmp_path)
    try:
        st_b = _make_v3_setup(pipe)
        # Initial sync log emits an order
        pipe.handle_log(_sync_log(POOL_A, 100, 10 * 10**18, 25_000 * 10**6, "0x1", 1), 1)
        st_a = pipe.store.states[POOL_A]
        # Modify POOL_A state so that fingerprint changes for the second signal
        st_a_updated = PoolState(
            pool=st_a.pool, venue=st_a.venue, pair=st_a.pair, price=st_a.price,
            block_number=100, tx_hash="0x1", log_index=2,
            updated_local_monotonic_ns=time.monotonic_ns(), updated_wall_utc=time.time(),
            reserve0=int(10.05 * 10**18), reserve1=25_000 * 10**6,
        )
        pipe.store.states[POOL_A] = st_a_updated
        o = pipe._try_signal(st_b, st_a_updated, {"blockHash": "0x" + "ab" * 32, "logIndex": "0x2"}, 2)
        assert o is not None, "Order should be emitted when pool state has changed"
        assert (o.venue_cheap, o.venue_expensive, o.quote_source, o.direction) == ("v2", "v3", "local2", 1)
        assert o.est_net_profit_usd > 0
    finally:
        pipe.close()


def test_local2_cu_budget_exhausted_still_emits_order(tmp_path: Path):
    """Local2 quoting does not consume eth_call for quoting, so exhaustion of --cu-budget
    must NOT block local2 estimates or order emission as long as tick windows are within age gate.
    """
    # Initialize pipeline with cu_budget = 0 (immediately exhausted)
    pipe = _mk_pipe(tmp_path, cu_budget=0, local_bootstrap_request_cap=0)
    try:
        st_b = _make_v3_setup(pipe, window_age_s=10.0)
        # Verify initial stats
        assert pipe.stats.quotes_skipped_cu_budget == 0
        assert pipe.stats.local2_orders_emitted == 0

        # Feed Sync log for POOL_A: triggers _try_signal
        orders = pipe.handle_log(_sync_log(POOL_A, 100, 10 * 10**18, 25_000 * 10**6, "0x1", 1), 1)
        assert len(orders) == 1, "local2 should emit order even when cu_budget is 0"
        assert pipe.stats.local2_orders_emitted == 1
        assert pipe.stats.quotes_skipped_cu_budget == 0

        order = orders[0]
        assert order.quote_source == "local2"
        assert order.est_net_profit_usd > 0
    finally:
        pipe.close()


def test_local2_hourly_rolling_bootstrap_cap(tmp_path: Path):
    """Under local2, local_bootstrap_request_cap rolls hourly instead of acting as a lifetime total."""
    from tools.shadow.pipeline import _BootstrapClient, _BootstrapCapReached
    pipe = _mk_pipe(tmp_path, local_bootstrap_request_cap=2)
    try:
        fake_client = MagicMock()
        fake_client.call_raw.return_value = {"ok": True, "result": "0x"}
        proxy = _BootstrapClient(fake_client, pipe, pinned=None)

        # Force a specific hour key
        pipe._bootstrap_hour_key = "2026100301"
        pipe._bootstrap_issued_current_hour = 0

        # First 2 requests succeed
        res1 = proxy.call_raw("eth_call", [])
        assert res1["ok"] is True
        res2 = proxy.call_raw("eth_call", [])
        assert res2["ok"] is True
        assert pipe._bootstrap_issued_current_hour == 2

        # 3rd request in same hour raises _BootstrapCapReached
        import pytest
        with pytest.raises(_BootstrapCapReached):
            proxy.call_raw("eth_call", [])

        # Roll over to next hour: cap resets and requests succeed again
        pipe._bootstrap_hour_key = "2026100302"
        pipe._bootstrap_issued_current_hour = 0
        res3 = proxy.call_raw("eth_call", [])
        assert res3["ok"] is True
        assert pipe._bootstrap_issued_current_hour == 1
    finally:
        pipe.close()
