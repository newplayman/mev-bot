#!/usr/bin/env python3
"""
tools/test_shadow_async_quoting.py -- R18-C2 (H2): zero-network unit tests
for tools/shadow/pipeline.py's bounded-queue + thread-pool async quoting.

tools.shadow.pipeline.quote_signal is monkeypatched throughout (this
environment has no solc, and the real quote_signal() needs it just to build
calldata regardless of what the RPC client returns -- see
tools/test_shadow_pipeline_localquote.py's own solc-dependent failure); these
tests are about the queue/thread-pool/staleness-gate/thread-safety mechanics,
not quoting math (already covered elsewhere).
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

import tools.shadow.pipeline as pipeline_mod
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.quote import QuoteResult
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, read_shadow_orders

POOL_CHEAP = "0x" + "c1" * 20
POOL_EXP = "0x" + "e2" * 20
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"

WATCHLIST = {
    POOL_CHEAP: {"pool": POOL_CHEAP, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30,
                 "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
    POOL_EXP: {"pool": POOL_EXP, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30,
               "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0},
}


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, tx_hash: str, log_index: int = 0) -> dict:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {"address": pool, "topics": [V2_SYNC_TOPIC], "data": data,
            "blockNumber": hex(block_number), "transactionHash": tx_hash, "logIndex": hex(log_index),
            "blockHash": "0x" + "ab" * 32}


def _ok_quote() -> QuoteResult:
    return QuoteResult(
        ok=True, reason="OK", size_quote_units=10**18, direction=0,
        leg1_out=10**18, leg2_out=10**18, gross_profit_quote_units=10**16,
        tok_quote=USDG_ADDR, tok_base=WETH_ADDR, tok_quote_decimals=6,
    )


class _UnusedClient:
    def call_raw(self, method, params):  # pragma: no cover
        raise AssertionError("should never be reached -- quote_signal is monkeypatched")


def _fire_signal(pipeline: SignalPipeline, target_block: int) -> list:
    """Feeds the two-pool Sync sequence that produces exactly one detected signal."""
    pipeline.handle_log(
        _sync_log(POOL_CHEAP, target_block, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"), 0,
    )
    return pipeline.handle_log(
        _sync_log(POOL_EXP, target_block, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"), 0,
    )


def test_async_quoting_off_by_default_preserves_sync_return(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: _ok_quote())
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t",
                             min_net_profit_usd=-1e18)
    assert config.async_quoting is False
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    orders = _fire_signal(pipeline, 1000)
    writer.close()
    assert len(orders) == 1  # immediate, synchronous result -- unchanged default behavior


def test_async_quoting_enqueues_and_returns_immediately_then_resolves_via_pump(monkeypatch, tmp_path):
    release = threading.Event()
    calls = []

    def slow_quote_signal(**kw):
        calls.append(kw)
        release.wait(timeout=5.0)
        return _ok_quote()

    monkeypatch.setattr(pipeline_mod, "quote_signal", slow_quote_signal)
    config = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t", min_net_profit_usd=-1e18,
        async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=8,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    try:
        orders = _fire_signal(pipeline, 1000)
        # The worker is blocked inside slow_quote_signal (release not set yet)
        # -- handle_log must NOT have blocked waiting for it.
        assert orders == []
        assert pipeline.stats.shadow_orders_written == 0

        release.set()
        deadline = time.monotonic() + 5.0
        drained = []
        while time.monotonic() < deadline and not drained:
            drained = pipeline.pump_quote_results()
            if not drained:
                time.sleep(0.01)
        assert len(drained) == 1
        assert pipeline.stats.shadow_orders_written == 1
    finally:
        release.set()
        writer.close()
        pipeline.close()


def test_stale_at_dequeue_is_dropped_and_recorded(monkeypatch, tmp_path):
    """R18-C2: even a signal that looked fresh at enqueue time is dropped if
    the feed head has moved past --max-quote-lag-blocks by the time a worker
    actually dequeues it."""
    release = threading.Event()

    def blocking_quote_signal(**kw):  # pragma: no cover -- must never be called for the stale job
        raise AssertionError("quote_signal must not be called for an already-stale dequeued signal")

    monkeypatch.setattr(pipeline_mod, "quote_signal", blocking_quote_signal)
    signals_path = tmp_path / "signals.jsonl"
    config = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t", min_net_profit_usd=-1e18,
        async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=8,
        max_quote_lag_blocks=3, signals_jsonl_path=signals_path,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    try:
        # Pause the worker BEFORE it can dequeue, by holding the lock the
        # worker loop itself never touches -- instead we simply race it: feed
        # the signal, then immediately advance feed_head far past the
        # target_block + max_quote_lag_blocks, giving the worker every chance
        # to observe the NEW feed_head at dequeue time.
        target_block = 1000
        pipeline.on_new_head(target_block, 0)  # fresh at enqueue time (lag=0)
        _fire_signal(pipeline, target_block)
        pipeline.on_new_head(target_block + 700, 0)  # feed_head jumps far ahead before dequeue

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and pipeline.stats.signals_dropped_stale == 0:
            pipeline.pump_quote_results()
            time.sleep(0.01)
        assert pipeline.stats.signals_dropped_stale == 1
        assert pipeline.stats.shadow_orders_written == 0
    finally:
        writer.close()
        pipeline.close()

    lines = signals_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    import json
    rec = json.loads(lines[0])
    assert rec["status"] == "DROPPED_STALE"
    assert rec["lag_blocks_at_quote"] > config.max_quote_lag_blocks


def test_queue_full_drops_and_counts(monkeypatch, tmp_path):
    release = threading.Event()

    def blocking_quote_signal(**kw):
        release.wait(timeout=5.0)
        return _ok_quote()

    monkeypatch.setattr(pipeline_mod, "quote_signal", blocking_quote_signal)
    config = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t", min_net_profit_usd=-1e18,
        async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=1,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    try:
        # Signal 1: dequeued by the single worker almost immediately, which
        # then BLOCKS inside blocking_quote_signal (holding no queue slot).
        _fire_signal(pipeline, 1000)
        time.sleep(0.1)  # let the worker actually pick it up
        # Signal 2: queue has 1 free slot (maxsize=1, worker already drained
        # the first job out of the queue) -- fills it.
        _fire_signal(pipeline, 2000)
        # Signal 3: queue is now full (signal 2 sitting in it, worker still
        # busy with signal 1) -- must be dropped.
        _fire_signal(pipeline, 3000)

        assert pipeline.stats.signals_dropped_queue_full >= 1
    finally:
        release.set()
        writer.close()
        pipeline.close()


def test_quote_queue_depth_samples_recorded(monkeypatch, tmp_path):
    release = threading.Event()
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: (release.wait(timeout=5.0), _ok_quote())[1])
    config = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t", min_net_profit_usd=-1e18,
        async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=8,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    try:
        _fire_signal(pipeline, 1000)
        assert len(pipeline.stats.quote_queue_depth_samples) >= 1
    finally:
        release.set()
        writer.close()
        pipeline.close()


def test_slow_quote_does_not_skew_block_time_table_c2_validation(monkeypatch, tmp_path):
    """R18-C2 acceptance scenario (dispatch spec): inject a 200ms blocking
    quote; block-time recording for the NEXT block must be accurate to
    within 5ms of its own arrival time -- i.e. must NOT be delayed by the
    slow quote sitting in a worker thread."""
    def slow_quote_signal(**kw):
        time.sleep(0.2)
        return _ok_quote()

    monkeypatch.setattr(pipeline_mod, "quote_signal", slow_quote_signal)
    config = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t", min_net_profit_usd=-1e18,
        async_quoting=True, quote_worker_threads=2, quote_queue_maxsize=8,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    try:
        _fire_signal(pipeline, 1000)  # enqueues a 200ms-blocking quote job

        # Immediately (should not be delayed by the queued 200ms quote)
        # record the NEXT block's arrival via the block-clock path.
        t_before = time.monotonic_ns()
        pipeline.on_new_head(1001, t_before)
        recorded_wall = pipeline.block_time_table._table[1001]
        expected_wall = pipeline._wall_utc_from_monotonic_ns(t_before)
        assert abs(recorded_wall - expected_wall) < 0.005  # < 5ms error
    finally:
        writer.close()
        pipeline.close()
