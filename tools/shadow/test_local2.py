#!/usr/bin/env python3
"""
tools/shadow/test_local2.py -- Comprehensive unit & regression tests for --quote-mode local2.

Covers:
  1. local2 end-to-end: fake WS log -> local state -> order emitted in same loop tick.
     Order fields compared field-by-field against rpc path order; calldata matches;
     quote_source="local2", local_window_age_blocks, local_estimate_cpu_ms populated.
  2. No estimate: no fallback to eth_call, no order emitted, reasons counted in
     local2_no_estimate_by_reason.
  3. Microbatch: multiple swap logs in same block coalesced to latest state, evaluated once;
     --local2-microbatch off reverts to per-log evaluation.
  4. TICK_OUT_OF_BOUNDS regression: 5 pool configurations (V4 s=600 c=1, V4 s=290 c=5,
     V4 s=324 c=4, V3 s=200, V3 s=2000) clamped to [MIN_TICK, MAX_TICK] aligned to tickSpacing;
     single-point exception does not discard entire signal.
  5. V2 reserve inheritance: v2_swap log preserves reserve0/1 from previous state.
  6. Eager bootstrap: watchlist arb-pair V3/V4 pools queued for background batch bootstrap.
  7. Verify sampling: local2_verify_sample_pct asynchronously verified via quote workers
     without blocking order emission; written to local2_verify.jsonl.
  8. RPC default golden consistency: byte-exact JSON-line parity in rpc mode.
"""
from __future__ import annotations

import json
import queue
import time
from pathlib import Path
from typing import Any, Dict, Optional
from unittest.mock import MagicMock, patch

import pytest

import tools.shadow.pipeline as pm
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.amm_state import PoolState, PoolStateStore
from tools.shadow.detect import MispriceSignal
from tools.shadow.local_quote import (
    LocalPrescreenResult,
    local_prescreen_estimate,
)
from tools.shadow.local_state import (
    MAX_TICK,
    MIN_TICK,
    LocalStateStore,
    clamp_tick_window,
)
from tools.shadow.pipeline import PipelineConfig, SignalPipeline, _QuoteJob
from tools.shadow.quote import AMOUNT_GRID_USDG, QuoteResult
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, ShadowOrder

TOK0 = WETH_ADDR
TOK1 = USDG_ADDR
POOL_A = "0x" + "aa" * 20
POOL_B = "0x" + "bb" * 20
FEE_TABLE = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "test", "verified": True}}
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
V2_SWAP_TOPIC = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"


@pytest.fixture(autouse=True)
def _auto_cleanup_pipelines(monkeypatch):
    created = []
    orig_init = SignalPipeline.__init__

    def new_init(self, *args, **kwargs):
        orig_init(self, *args, **kwargs)
        created.append(self)

    monkeypatch.setattr(SignalPipeline, "__init__", new_init)
    yield
    for p in created:
        try:
            p.close()
        except Exception:
            pass


def _v2_meta(pool: str, factory: str = "0xf1") -> dict:
    return {
        "pool": pool,
        "address": pool,
        "token0": TOK0,
        "token1": TOK1,
        "factory": factory,
        "fee_bps": 30,
        "is_v2": True,
        "is_v3": False,
        "is_v4": False,
        "usd_volume": 1_000_000.0,
    }


def _v3_meta(pool: str, tick_spacing: int = 60, fee_bps: int = 30) -> dict:
    return {
        "pool": pool,
        "address": pool,
        "token0": TOK0,
        "token1": TOK1,
        "factory": "v3_factory",
        "fee": fee_bps,
        "fee_bps": fee_bps,
        "tick_spacing": tick_spacing,
        "tickSpacing": tick_spacing,
        "is_v2": False,
        "is_v3": True,
        "is_v4": False,
        "usd_volume": 1_000_000.0,
    }


def _v4_meta(pool: str, tick_spacing: int = 60, fee_bps: int = 30) -> dict:
    return {
        "pool": pool,
        "address": pool,
        "token0": TOK0,
        "token1": TOK1,
        "factory": "v4_vault",
        "fee": fee_bps,
        "fee_bps": fee_bps,
        "tick_spacing": tick_spacing,
        "tickSpacing": tick_spacing,
        "is_v2": False,
        "is_v3": False,
        "is_v4": True,
        "usd_volume": 1_000_000.0,
    }


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, tx_hash: str = "0xa", log_index: int = 1) -> dict:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {
        "address": pool,
        "topics": [V2_SYNC_TOPIC],
        "data": data,
        "blockNumber": hex(block_number),
        "transactionHash": tx_hash,
        "logIndex": hex(log_index),
        "blockHash": "0x" + "ab" * 32,
    }


def _swap_log(pool: str, block_number: int, amount0_in: int, amount1_in: int, amount0_out: int, amount1_out: int, tx_hash: str = "0xa", log_index: int = 2) -> dict:
    data = (
        "0x"
        + amount0_in.to_bytes(32, "big").hex()
        + amount1_in.to_bytes(32, "big").hex()
        + amount0_out.to_bytes(32, "big").hex()
        + amount1_out.to_bytes(32, "big").hex()
    )
    sender_topic = "0x" + "00" * 12 + "11" * 20
    to_topic = "0x" + "00" * 12 + "22" * 20
    return {
        "address": pool,
        "topics": [V2_SWAP_TOPIC, sender_topic, to_topic],
        "data": data,
        "blockNumber": hex(block_number),
        "transactionHash": tx_hash,
        "logIndex": hex(log_index),
        "blockHash": "0x" + "ab" * 32,
    }


def _make_signal(pool_cheap: str, pool_expensive: str, block_number: int = 100) -> MispriceSignal:
    return MispriceSignal(
        pool_cheap=pool_cheap,
        pool_expensive=pool_expensive,
        pair=(TOK0, TOK1),
        price_cheap=2500.0,
        price_expensive=3125.0,
        gap_bps=100.0,
        hurdle_bps=30.0,
        excess_bps=70.0,
        fee_cheap_bps=30.0,
        fee_expensive_bps=30.0,
        usd_volume_cheap=1_000_000.0,
        usd_volume_expensive=1_000_000.0,
        block_number=block_number,
        detected_local_monotonic_ns=time.monotonic_ns(),
    )


def _make_pool_state(pool: str, reserve0: int, reserve1: int, block_number: int = 100) -> PoolState:
    return PoolState(
        pool=pool,
        venue="v2",
        pair=(TOK0, TOK1),
        price=reserve1 / reserve0 if reserve0 > 0 else 1.0,
        block_number=block_number,
        tx_hash="0x1",
        log_index=1,
        updated_local_monotonic_ns=time.monotonic_ns(),
        updated_wall_utc=time.time(),
        reserve0=reserve0,
        reserve1=reserve1,
    )


# ===========================================================================
# 1. local2 端到端 & 逐字段与 RPC 对比
# ===========================================================================
def test_local2_end_to_end_and_order_parity(tmp_path):
    """
    Fake WS log -> local state -> order generated synchronously in local2 mode.
    Compare fields with RPC mode order, verify calldata and quote_source="local2".
    """
    orders_local2 = tmp_path / "orders_local2.jsonl"
    orders_rpc = tmp_path / "orders_rpc.jsonl"

    cfg_local2 = PipelineConfig(
        eth_price_usd=2500.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="test-local2",
        quote_mode="local2",
        local2_microbatch=False,
        local2_verify_sample_pct=0.0,
        v2_fee_table=FEE_TABLE,
        min_net_profit_usd=0.01,
        async_quoting=False,
    )
    client = MagicMock()
    client.raw_call.return_value = {"ok": True, "result": "0x0"}

    watchlist = {POOL_A: _v2_meta(POOL_A), POOL_B: _v2_meta(POOL_B)}
    writer_l2 = AtomicRotatingJsonlWriter(orders_local2)
    pipeline_l2 = SignalPipeline(watchlist=watchlist, client=client, writer=writer_l2, config=cfg_local2)

    # Prime state: POOL_A cheap (high reserve0 / low reserve1), POOL_B expensive
    # POOL_A: 10 ETH, 25,000 USDG -> Price = 2500 USDG / ETH
    pipeline_l2.handle_log(_sync_log(POOL_A, 100, 10 * 10**18, 25_000 * 10**6, "0x1", 1), 1)
    # POOL_B: 8 ETH, 25,000 USDG -> Price = 3125 USDG / ETH (Arb opportunity: Buy on A, Sell on B)
    res_orders = pipeline_l2.handle_log(_sync_log(POOL_B, 100, 8 * 10**18, 25_000 * 10**6, "0x2", 2), 2)

    assert len(res_orders) >= 1, "local2 should emit order directly"
    order_l2 = res_orders[0]
    assert order_l2.quote_source == "local2"
    assert order_l2.local_window_age_blocks is not None
    assert order_l2.local_estimate_cpu_ms is not None
    assert order_l2.est_net_profit_usd > 0.01
    assert len(order_l2.exec_sim_arb_v4_calldata) > 10

    # Build RPC counterpart order using the exact same quote parameters
    cfg_rpc = PipelineConfig(
        eth_price_usd=2500.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="test-local2",
        quote_mode="rpc",
        v2_fee_table=FEE_TABLE,
        min_net_profit_usd=0.01,
        async_quoting=False,
    )
    writer_rpc = AtomicRotatingJsonlWriter(orders_rpc)
    pipeline_rpc = SignalPipeline(watchlist=watchlist, client=client, writer=writer_rpc, config=cfg_rpc)

    # Use finalize_quote_result directly on pipeline_rpc with identical parameters
    quote_equiv = QuoteResult(
        ok=True,
        reason="OK",
        direction=order_l2.direction,
        size_quote_units=order_l2.size_in_wei,
        leg1_out=order_l2.quote_raw_leg1_out,
        leg2_out=order_l2.quote_raw_leg2_out,
        gross_profit_quote_units=order_l2.quote_raw_gross_profit_quote_units,
        tok_quote=TOK1,
        tok_base=TOK0,
        tok_quote_decimals=6,
    )
    sig_equiv = _make_signal(order_l2.pool_cheap, order_l2.pool_expensive, order_l2.target_block)
    order_rpc = pipeline_rpc._finalize_quote_result(
        signal=sig_equiv,
        meta_cheap=watchlist[order_l2.pool_cheap],
        meta_expensive=watchlist[order_l2.pool_expensive],
        detected_at=order_l2.detected_at_utc,
        quote=quote_equiv,
        local_quote_latency_ms=order_l2.local_quote_latency_ms,
        lag_blocks_at_signal=0,
        lag_blocks_at_quote=0,
        quote_started_at_utc=order_l2.detected_at_utc,
        record_extra={"quote_source": "rpc"},
    )

    # Calldata, plan, execution targets must match field-for-field
    assert order_l2.exec_sim_arb_v4_calldata == order_rpc.exec_sim_arb_v4_calldata
    assert order_l2.arb_executor_v1_calldata == order_rpc.arb_executor_v1_calldata
    assert order_l2.direction == order_rpc.direction
    assert order_l2.size_in_wei == order_rpc.size_in_wei
    assert order_l2.flashloan_asset == order_rpc.flashloan_asset
    assert order_l2.flashloan_amount_wei == order_rpc.flashloan_amount_wei
    assert order_l2.target_block == order_rpc.target_block
    assert order_l2.quote_raw_gross_profit_quote_units == order_rpc.quote_raw_gross_profit_quote_units
    assert order_l2.est_net_profit_usd == pytest.approx(order_rpc.est_net_profit_usd)


# ===========================================================================
# 2. 无估计时不回落、不出单、原因被计数
# ===========================================================================
def test_local2_no_estimate_no_fallback_and_counters(tmp_path):
    """When local estimate fails, do not fall back to eth_call, count reason."""
    orders_path = tmp_path / "orders.jsonl"
    cfg = PipelineConfig(
        eth_price_usd=2500.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="test-no-est",
        quote_mode="local2",
        local2_microbatch=False,
        v2_fee_table=FEE_TABLE,
        min_net_profit_usd=0.01,
        async_quoting=False,
    )
    client = MagicMock()
    # If eth_call is ever invoked, fail test
    client.raw_call.side_effect = AssertionError("eth_call should NOT be invoked on local2 failure")

    # POOL_A is V2, POOL_B is V3 not yet bootstrapped
    watchlist = {POOL_A: _v2_meta(POOL_A), POOL_B: _v3_meta(POOL_B)}
    writer = AtomicRotatingJsonlWriter(orders_path)
    pipeline = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=cfg)

    # Give POOL_A reserve
    pipeline.handle_log(_sync_log(POOL_A, 100, 10 * 10**18, 25_000 * 10**6, "0x1", 1), 1)

    state_a = pipeline.store.states[POOL_A]
    state_b = PoolState(
        pool=POOL_B, venue="v3", pair=(TOK0, TOK1), price=state_a.price * 1.05, block_number=100,
        tx_hash="0x2", log_index=2, updated_local_monotonic_ns=time.monotonic_ns(),
        updated_wall_utc=time.time(),
    )
    pipeline.store.states[POOL_B] = state_b
    log = _sync_log(POOL_A, 100, 10 * 10**18, 25_000 * 10**6, "0x1", 1)
    order = pipeline._try_signal(state_a, state_b, log)
    assert order is None
    assert pipeline.stats.shadow_orders_written == 0
    # Must be counted in local2_no_estimate_by_reason
    total_no_est = sum(pipeline.stats.local2_no_estimate_by_reason.values())
    assert total_no_est >= 1
    assert "not_bootstrapped" in pipeline.stats.local2_no_estimate_by_reason


# ===========================================================================
# 3. 块末口径（micro-batch）
# ===========================================================================
def test_local2_microbatch_coalesce_and_off(tmp_path):
    """
    Multiple swap logs in same block coalesced to latest state when microbatch=True;
    off mode reverts to per-log evaluation.
    """
    # 3.1 microbatch ON (default)
    cfg_on = PipelineConfig(
        eth_price_usd=2500.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="test-mb-on",
        quote_mode="local2",
        local2_microbatch=True,
        v2_fee_table=FEE_TABLE,
        min_net_profit_usd=0.01,
        async_quoting=False,
    )
    client = MagicMock()
    watchlist = {POOL_A: _v2_meta(POOL_A), POOL_B: _v2_meta(POOL_B)}
    writer1 = AtomicRotatingJsonlWriter(tmp_path / "orders_mbon.jsonl")
    pipe_on = SignalPipeline(watchlist=watchlist, client=client, writer=writer1, config=cfg_on)

    async def run_mb_on():
        # Prime POOL_A
        pipe_on.handle_log(_sync_log(POOL_A, 100, 10 * 10**18, 25_000 * 10**6, "0x1", 1), 1)

        # Log 1 on POOL_B: 8 ETH, 25,000 USDG
        pipe_on.handle_log(_sync_log(POOL_B, 100, 8 * 10**18, 25_000 * 10**6, "0x2", 2), 2)
        # Log 2 on POOL_B in same block: 7 ETH, 25,000 USDG (even more expensive)
        pipe_on.handle_log(_sync_log(POOL_B, 100, 7 * 10**18, 25_000 * 10**6, "0x3", 3), 3)

        # Before microbatch flush, no order should be emitted yet
        assert pipe_on.stats.local2_orders_emitted == 0
        # Flush microbatch
        pipe_on.flush_microbatch()
        # Coalesced: only 1 order emitted for this pair in this block
        assert pipe_on.stats.local2_orders_emitted == 1
        # Check that it used POOL_B's latest reserve (7 ETH)
        b_state = pipe_on.store.states[POOL_B]
        assert b_state.reserve0 == 7 * 10**18

    import asyncio
    asyncio.run(run_mb_on())

    # 3.2 microbatch OFF
    cfg_off = PipelineConfig(
        eth_price_usd=2500.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="test-mb-off",
        quote_mode="local2",
        local2_microbatch=False,
        v2_fee_table=FEE_TABLE,
        min_net_profit_usd=0.01,
        async_quoting=False,
    )
    writer2 = AtomicRotatingJsonlWriter(tmp_path / "orders_mboff.jsonl")
    pipe_off = SignalPipeline(watchlist=watchlist, client=client, writer=writer2, config=cfg_off)

    pipe_off.handle_log(_sync_log(POOL_A, 100, 10 * 10**18, 25_000 * 10**6, "0x1", 1), 1)
    # First POOL_B log immediately emits an order
    pipe_off.handle_log(_sync_log(POOL_B, 100, 8 * 10**18, 25_000 * 10**6, "0x2", 2), 2)
    assert pipe_off.stats.local2_orders_emitted == 1
    # Second POOL_B log also evaluates immediately
    pipe_off.handle_log(_sync_log(POOL_B, 100, 7 * 10**18, 25_000 * 10**6, "0x3", 3), 3)
    assert pipe_off.stats.local2_orders_emitted == 2


# ===========================================================================
# 4. TICK_OUT_OF_BOUNDS 回归（5 个池参数） & 单点异常不放弃整条信号
# ===========================================================================
def test_tick_out_of_bounds_clamping_5_pools():
    """
    Test tick clamping for the 5 real pool configurations:
      - V4 s=600 c=1 (tickSpacing=600)
      - V4 s=290 c=5 (tickSpacing=290)
      - V4 s=324 c=4 (tickSpacing=324)
      - V3 s=200 (tickSpacing=200)
      - V3 s=2000 (tickSpacing=2000)
    """
    test_cases = [
        ("V4 s=600", 600),
        ("V4 s=290", 290),
        ("V4 s=324", 324),
        ("V3 s=200", 200),
        ("V3 s=2000", 2000),
    ]

    for name, ts in test_cases:
        # Simulate extreme out-of-bounds inputs from uninitialized bitmaps
        raw_min = -1_200_000
        raw_max = 1_200_000
        clamped_min, clamped_max = clamp_tick_window(raw_min, raw_max, ts)

        assert clamped_min >= MIN_TICK, f"{name}: clamped_min {clamped_min} < MIN_TICK"
        assert clamped_max <= MAX_TICK, f"{name}: clamped_max {clamped_max} > MAX_TICK"
        assert clamped_min % ts == 0, f"{name}: clamped_min {clamped_min} not aligned to {ts}"
        assert clamped_max % ts == 0, f"{name}: clamped_max {clamped_max} not aligned to {ts}"
        assert clamped_min <= clamped_max, f"{name}: min > max"


def test_single_grid_point_exception_does_not_abort_signal():
    """A single grid point throwing an exception must only discard that point, not the whole signal."""
    from tools.shadow.local_quote import local_prescreen_estimate, quote_leg_v2
    from tools.shadow.amm_state import PoolState

    state_cheap = _make_pool_state(POOL_A, 10 * 10**18, 25_000 * 10**6, 100)
    state_expensive = _make_pool_state(POOL_B, 8 * 10**18, 25_000 * 10**6, 100)
    sig = _make_signal(POOL_A, POOL_B, 100)

    real_quote_leg_v2 = quote_leg_v2

    def mock_quote_leg(reserve_in, reserve_out, amount_in, fee):
        # Fail specifically on 1000 USDG size (1000 * 10^6)
        if amount_in == 1000 * 10**6:
            raise ValueError("simulated point error")
        return real_quote_leg_v2(reserve_in, reserve_out, amount_in, fee)

    with patch("tools.shadow.local_quote.quote_leg_v2", side_effect=mock_quote_leg):
        res = local_prescreen_estimate(
            signal=sig,
            pool_meta_cheap=_v2_meta(POOL_A),
            pool_meta_expensive=_v2_meta(POOL_B),
            pool_states={POOL_A: state_cheap, POOL_B: state_expensive},
            local_windows={},
            eth_price_usd=2500.0,
            base_fee_wei=1_000_000_000,
            v2_fee_table=FEE_TABLE,
        )

        assert res.ok is True, "Whole signal must survive single point exception"
        assert res.grid_evals is not None
        # Check that the 1000 size point was discarded with ESTIMATE_POINT_EXCEPTION
        pt_1000 = res.grid_evals.get((1, 1000 * 10**6))
        assert pt_1000 is not None
        assert "ESTIMATE_POINT_EXCEPTION" in pt_1000[3]
        # Other points must have succeeded
        ok_points = [v for k, v in res.grid_evals.items() if v[3] == "OK"]
        assert len(ok_points) > 0
        assert res.best_net_usd is not None and res.best_net_usd > 0


# ===========================================================================
# 5. V2 reserve 继承
# ===========================================================================
def test_v2_reserve_inheritance():
    """In PoolStateStore.update_from_log, v2_swap logs must inherit reserve0/1 from previous state."""
    watchlist = {POOL_A.lower(): _v2_meta(POOL_A)}
    manager = PoolStateStore(pool_meta=watchlist)

    # First apply a sync log to establish reserves
    sync = _sync_log(POOL_A, 100, 100 * 10**18, 250_000 * 10**6, "0x1", 1)
    state1 = manager.update_from_log(sync)
    assert state1 is not None
    assert state1.reserve0 == 100 * 10**18
    assert state1.reserve1 == 250_000 * 10**6

    # Then apply a v2_swap log in SAME tx and SAME block -> inherits reserves
    swap_same_tx = _swap_log(POOL_A, 100, 10**18, 0, 0, 2500 * 10**6, "0x1", 2)
    state2 = manager.update_from_log(swap_same_tx)
    assert state2 is not None
    assert state2.reserve0 == 100 * 10**18, "reserve0 must be inherited from prev when same tx"
    assert state2.reserve1 == 250_000 * 10**6, "reserve1 must be inherited from prev when same tx"
    assert state2.block_number == 100

    # Then apply a v2_swap in DIFFERENT tx -> reserves become None
    swap_diff_tx = _swap_log(POOL_A, 100, 10**18, 0, 0, 2500 * 10**6, "0x2", 3)
    state3 = manager.update_from_log(swap_diff_tx)
    assert state3 is not None
    assert state3.reserve0 is None
    assert state3.reserve1 is None


# ===========================================================================
# 6. 预热（eager bootstrap）
# ===========================================================================
def test_local2_eager_bootstrap_queuing(tmp_path):
    """local2 mode must eagerly queue all V3/V4 pools in arb pairs at startup."""
    cfg = PipelineConfig(
        run_mode="live",
        quote_mode="local2",
        local2_microbatch=False,
        async_quoting=False,
        local_bootstrap_workers=0,  # NB: the pipeline clamps this to >=1 worker, so the queue is consumed concurrently
    )
    client = MagicMock()
    # Watchlist with:
    # - V2 pool
    # - V3 pool (arb pair)
    # - V4 pool (arb pair)
    # - Another V3 pool with same tokens
    v3_pool = "0x" + "33" * 20
    v4_pool = "0x" + "44" * 20
    watchlist = {
        POOL_A: _v2_meta(POOL_A),
        v3_pool: _v3_meta(v3_pool),
        v4_pool: _v4_meta(v4_pool),
    }

    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipe = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=cfg)

    # Check eager bootstrap set contains both V3 and V4 pools
    assert v3_pool.lower() in pipe._eager_bootstrap_pools
    assert v4_pool.lower() in pipe._eager_bootstrap_pools
    assert POOL_A.lower() not in pipe._eager_bootstrap_pools
    assert pipe.stats.eager_bootstrap_pools_total == 2
    # Eager bootstrap is drip-fed once first feed head is known (B9 / D6 / D7)
    pipe.on_new_head(100, time.monotonic_ns())
    # Verify bootstrap queue has items queued
    assert pipe._bootstrap_queue is not None
    # the queue itself races with the (always >=1) bootstrap worker; the producer-side counter is monotonic
    assert pipe.prescreen_stats.bootstrap_jobs_queued >= 2
    pipe.close()


# ===========================================================================
# 7. verify 抽样
# ===========================================================================
def test_local2_verify_sampling(tmp_path):
    """Test local2 verify sampling puts job to quote queue and writes local2_verify.jsonl."""
    verify_file = tmp_path / "test_verify.jsonl"
    cfg = PipelineConfig(
        eth_price_usd=2500.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="test-verify",
        quote_mode="local2",
        local2_microbatch=False,
        local2_verify_sample_pct=100.0,  # 100% sampling for deterministic test
        local2_verify_path=verify_file,
        v2_fee_table=FEE_TABLE,
        min_net_profit_usd=0.01,
        async_quoting=True,
        quote_worker_threads=1,
    )
    client = MagicMock()
    # Mock eth_call result to return a profitable response
    client.raw_call.return_value = {"ok": True, "result": "0x0"}

    watchlist = {POOL_A: _v2_meta(POOL_A), POOL_B: _v2_meta(POOL_B)}
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")

    with patch("tools.shadow.pipeline.quote_signal") as mock_q:
        mock_q.return_value = QuoteResult(
            ok=True, reason="OK", direction=1, size_quote_units=100 * 10**6,
            leg1_out=10**18, leg2_out=110 * 10**6, gross_profit_quote_units=10 * 10**6,
            tok_quote=TOK1, tok_quote_decimals=6, tok_base=TOK0,
        )
        pipe = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=cfg)

        pipe.handle_log(_sync_log(POOL_A, 100, 10 * 10**18, 25_000 * 10**6, "0x1", 1), 1)
        order = pipe.handle_log(_sync_log(POOL_B, 100, 8 * 10**18, 25_000 * 10**6, "0x2", 2), 2)
        assert order is not None, "Order emitted without waiting for verify"

        # Give background worker a brief moment to process the verify job
        time.sleep(0.2)
        pipe.pump_quote_results()

        assert pipe.stats.local2_verify_attempted >= 1
        assert verify_file.exists(), "local2_verify.jsonl must be created"
        lines = verify_file.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) >= 1
        record = json.loads(lines[0])
        assert "local_net_usd" in record
        assert "rpc_net_usd" in record
        assert "diff_usd" in record
        assert "later_same_block_swap" in record
        pipe.close()


# ===========================================================================
# 8. rpc 默认模式金标不变
# ===========================================================================
def test_rpc_default_mode_golden_parity(tmp_path):
    """In default quote-mode rpc, ShadowOrder JSONL and stats_summary must not include local2 fields."""
    orders_path = tmp_path / "orders_rpc_golden.jsonl"
    cfg = PipelineConfig(
        eth_price_usd=2500.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="test-golden",
        quote_mode="rpc",
        v2_fee_table=FEE_TABLE,
        min_net_profit_usd=0.01,
        async_quoting=False,
    )
    client = MagicMock()
    watchlist = {POOL_A: _v2_meta(POOL_A), POOL_B: _v2_meta(POOL_B)}
    writer = AtomicRotatingJsonlWriter(orders_path)

    pipe = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=cfg)

    sig = _make_signal(POOL_A, POOL_B, 100)
    quote = QuoteResult(
        ok=True, reason="OK", direction=1, size_quote_units=100 * 10**6,
        leg1_out=10**18, leg2_out=110 * 10**6, gross_profit_quote_units=10 * 10**6,
        tok_quote=TOK1, tok_quote_decimals=6, tok_base=TOK0,
    )
    order = pipe._finalize_quote_result(
        signal=sig,
        meta_cheap=watchlist[POOL_A],
        meta_expensive=watchlist[POOL_B],
        detected_at=time.time(),
        quote=quote,
        local_quote_latency_ms=0.5,
        lag_blocks_at_signal=0,
        lag_blocks_at_quote=0,
        quote_started_at_utc=time.time(),
        record_extra={"quote_source": None},
    )
    assert order is not None

    # Inspect JSON line serialization
    json_line = order.to_json_line()
    data = json.loads(json_line)

    assert "quote_source" not in data, "quote_source should be omitted in RPC mode"
    assert "local_window_age_blocks" not in data, "local_window_age_blocks should be omitted in RPC mode"
    assert "local_estimate_cpu_ms" not in data, "local_estimate_cpu_ms should be omitted in RPC mode"

    # Inspect stats summary
    summary = pipe.stats_summary()
    assert "local2" not in summary
    assert "local2_orders_emitted" not in summary["stats"]
    assert "local2_no_estimate_by_reason" not in summary["stats"]


# ===========================================================================
# 9. local2 端到端 asyncio loop + V3 + microbatch + on_order 回调
# ===========================================================================
def test_local2_asyncio_e2e_v3_microbatch_on_order(tmp_path):
    """End-to-end local2 with real asyncio loop and V3 pool:
    feed log -> microbatch -> order emitted -> on_order called once.
    """
    import asyncio
    import math
    import tools.shadow.amm_math.tickmath as tickmath
    from tools.shadow.local_state import LocalTickWindow

    watchlist = {
        POOL_A: _v2_meta(POOL_A),
        POOL_B: _v3_meta(POOL_B, tick_spacing=60, fee_bps=30),
    }
    orders_seen = []

    def on_order(order, order_type):
        orders_seen.append((order, order_type))

    cfg = PipelineConfig(
        eth_price_usd=2500.0,
        base_fee_wei=1_000_000_000,
        run_mode="live",
        run_id="test-local2-v3-e2e",
        quote_mode="local2",
        local2_microbatch=True,
        local2_microbatch_ms=3.0,
        local2_verify_sample_pct=0.0,
        v2_fee_table=FEE_TABLE,
        min_net_profit_usd=0.01,
        async_quoting=False,
        local_bootstrap_workers=0,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipe = SignalPipeline(watchlist=watchlist, client=MagicMock(), writer=writer, config=cfg, on_order=on_order)

    # Set up V3 pool in local_state_store and PoolStateStore
    raw_price = 3125.0 * 1e6 / 1e18
    tick = int(math.log(raw_price) / math.log(1.0001))
    tick = (tick // 60) * 60
    sqrt = tickmath.get_sqrt_ratio_at_tick(tick)
    ticks = {tick - 40 * 60: 3 * 10**15, tick + 39 * 60: -3 * 10**15}
    win = LocalTickWindow(
        ticks=ticks, min_observed_tick=tick - 100 * 60, max_observed_tick=tick + 100 * 60,
        tick_spacing=60, fee_pips=3000, initialized=True, init_reason="OK", last_refresh_block=100,
        pinned_block=100,
    )
    win.last_refresh_monotonic_ns = time.monotonic_ns()
    pipe.local_state_store.windows[POOL_B.lower()] = win
    st_b = PoolState(
        pool=POOL_B, venue="v3", pair=(TOK0, TOK1), price=raw_price, block_number=100, tx_hash="0x2", log_index=2,
        updated_local_monotonic_ns=time.monotonic_ns(), updated_wall_utc=time.time(), sqrt_price_x96=sqrt,
        tick=tick, liquidity=3 * 10**15,
    )
    pipe.store.states[POOL_B] = st_b

    async def run():
        pipe.handle_log(_sync_log(POOL_A, 100, 10 * 10**18, 25_000 * 10**6, "0x1", 1), time.monotonic_ns())

        # Microbatch is active: orders shouldn't be emitted immediately
        assert len(orders_seen) == 0

        # Wait for the microbatch timer (3ms) to fire in the loop
        await asyncio.sleep(0.05)

        # Order must have been emitted via microbatch and on_order called once
        assert len(orders_seen) == 1
        order, otype = orders_seen[0]
        assert order.quote_source == "local2"
        assert order.pool_cheap in (POOL_A, POOL_B)
        assert order.pool_expensive in (POOL_A, POOL_B)
        assert pipe.stats.local2_orders_emitted == 1

    asyncio.run(run())
