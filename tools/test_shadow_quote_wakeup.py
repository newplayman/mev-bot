#!/usr/bin/env python3
"""
tools/test_shadow_quote_wakeup.py -- tests for quote result immediate wakeup
(Task A of r20/engine-prep).

Validates:
1. Default off mode preserves existing behavior (pump only runs on handle_log/on_new_head).
2. Wakeup on mode processes result within <=50ms without incoming logs using real asyncio loop.
3. Coalescing wakeups does not drop results (100 consecutive results all pumped).
4. Safely degrades without exception when event loop is None or closed.
5. Pickup latency metrics (p50/p90/p99/max/n) are recorded in both off and on modes.
6. Runner CLI flag --quote-result-wakeup {off,on} parsing and wiring.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import threading
import time

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tools.shadow.pipeline as pipeline_mod
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.quote import QuoteResult
from tools.shadow.runner import build_parser
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter

POOL_CHEAP = "0x" + "c1" * 20
POOL_EXP = "0x" + "e2" * 20
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"

WATCHLIST = {
    POOL_CHEAP: {
        "pool": POOL_CHEAP,
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
        "fee": 30,
        "is_v3": False,
        "is_v4": False,
        "usd_volume": 1_000_000.0,
    },
    POOL_EXP: {
        "pool": POOL_EXP,
        "token0": WETH_ADDR,
        "token1": USDG_ADDR,
        "fee": 30,
        "is_v3": False,
        "is_v4": False,
        "usd_volume": 1_000_000.0,
    },
}


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, tx_hash: str, log_index: int = 0) -> dict:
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


def _ok_quote() -> QuoteResult:
    return QuoteResult(
        ok=True,
        reason="OK",
        size_quote_units=10**18,
        direction=0,
        leg1_out=10**18,
        leg2_out=10**18,
        gross_profit_quote_units=10**16,
        tok_quote=USDG_ADDR,
        tok_base=WETH_ADDR,
        tok_quote_decimals=6,
    )


class _UnusedClient:
    def call_raw(self, method, params):  # pragma: no cover
        raise AssertionError("should never be reached")


def _fire_signal(pipeline: SignalPipeline, target_block: int) -> list:
    pipeline.handle_log(
        _sync_log(POOL_CHEAP, target_block, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"), 0
    )
    return pipeline.handle_log(
        _sync_log(POOL_EXP, target_block, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"), 0
    )


def test_quote_result_wakeup_off_does_not_wake_up_without_log(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: _ok_quote())
    config = PipelineConfig(
        eth_price_usd=2700.0,
        base_fee_wei=1,
        run_mode="live",
        run_id="t",
        min_net_profit_usd=-1e18,
        async_quoting=True,
        quote_worker_threads=1,
        quote_queue_maxsize=8,
        quote_result_wakeup="off",
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)

    loop = asyncio.new_event_loop()
    loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
    loop_thread.start()
    pipeline.set_event_loop(loop)

    try:
        orders = _fire_signal(pipeline, 1000)
        assert orders == []
        # Wait 100ms: with wakeup off, the worker finished quoting, but loop is never woken up
        time.sleep(0.1)
        assert pipeline.stats.shadow_orders_written == 0

        # Only drained when pump_quote_results() is called explicitly or via new log
        drained = pipeline.pump_quote_results()
        assert len(drained) == 1
        assert pipeline.stats.shadow_orders_written == 1

        # Check pickup stats recorded even when off
        summary = pipeline.quote_result_pickup_summary()
        assert summary["n"] == 1
        assert summary["p50"] is not None
        assert summary["p50"] >= 0.0
    finally:
        loop.call_soon_threadsafe(loop.stop)
        loop_thread.join(timeout=2.0)
        loop.close()
        writer.close()
        pipeline.close()


def test_quote_result_wakeup_on_processes_within_50ms_without_new_log(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: _ok_quote())
    config = PipelineConfig(
        eth_price_usd=2700.0,
        base_fee_wei=1,
        run_mode="live",
        run_id="t",
        min_net_profit_usd=-1e18,
        async_quoting=True,
        quote_worker_threads=2,
        quote_queue_maxsize=8,
        quote_result_wakeup="on",
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)

    loop = asyncio.new_event_loop()
    loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
    loop_thread.start()
    pipeline.set_event_loop(loop)

    try:
        t0 = time.monotonic()
        _fire_signal(pipeline, 1000)

        # Wait without firing any new logs: must be pumped within <= 50ms
        deadline = t0 + 0.050
        while time.monotonic() < deadline:
            if pipeline.stats.shadow_orders_written >= 1:
                break
            time.sleep(0.001)

        elapsed_ms = (time.monotonic() - t0) * 1000.0
        assert pipeline.stats.shadow_orders_written == 1
        assert elapsed_ms <= 50.0, f"Expected order within 50ms, took {elapsed_ms:.2f}ms"

        # Check pickup summary
        summary = pipeline.quote_result_pickup_summary()
        assert summary["n"] == 1
        assert summary["p50"] is not None
        assert summary["p50"] <= 50.0
    finally:
        loop.call_soon_threadsafe(loop.stop)
        loop_thread.join(timeout=2.0)
        loop.close()
        writer.close()
        pipeline.close()


def test_quote_result_wakeup_coalescing_does_not_drop_results(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: _ok_quote())
    count = 100
    config = PipelineConfig(
        eth_price_usd=2700.0,
        base_fee_wei=1,
        run_mode="live",
        run_id="t",
        min_net_profit_usd=-1e18,
        async_quoting=True,
        quote_worker_threads=4,
        quote_queue_maxsize=256,
        max_quote_lag_blocks=10000,
        quote_result_wakeup="on",
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)

    loop = asyncio.new_event_loop()
    loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
    loop_thread.start()
    pipeline.set_event_loop(loop)

    try:
        # Initialize POOL_CHEAP once
        pipeline.handle_log(
            _sync_log(POOL_CHEAP, 999, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xinit"), 0
        )
        # Rapidly fire 100 distinct blocks so wakeups are heavily coalesced
        for b in range(1000, 1000 + count):
            pipeline.handle_log(
                _sync_log(POOL_EXP, b, reserve0=10_000 * 10**18, reserve1=(21_000_000 + b) * 10**6, tx_hash=hex(b)), 0
            )

        assert pipeline.stats.signals_detected == count

        # Wait up to 5s for all 100 results to be pumped by the event loop
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if pipeline.stats.shadow_orders_written >= count:
                break
            time.sleep(0.005)

        assert pipeline.stats.shadow_orders_written == count
        summary = pipeline.quote_result_pickup_summary()
        assert summary["n"] == count
        assert summary["p50"] is not None
        assert summary["p90"] is not None
        assert summary["p99"] is not None
        assert summary["max"] is not None
        assert summary["p50"] <= summary["p90"] <= summary["p99"] <= summary["max"]
    finally:
        loop.call_soon_threadsafe(loop.stop)
        loop_thread.join(timeout=2.0)
        loop.close()
        writer.close()
        pipeline.close()


def test_quote_result_wakeup_loop_closed_or_none_does_not_raise(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: _ok_quote())
    config = PipelineConfig(
        eth_price_usd=2700.0,
        base_fee_wei=1,
        run_mode="live",
        run_id="t",
        min_net_profit_usd=-1e18,
        async_quoting=True,
        quote_worker_threads=1,
        quote_queue_maxsize=8,
        quote_result_wakeup="on",
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")

    # Case 1: loop is None
    pipeline1 = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    pipeline1.set_event_loop(None)
    _fire_signal(pipeline1, 1000)
    time.sleep(0.05)
    # Safely drains manually without error
    assert len(pipeline1.pump_quote_results()) == 1
    pipeline1.close()

    # Case 2: loop is closed
    pipeline2 = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    closed_loop = asyncio.new_event_loop()
    closed_loop.close()
    pipeline2.set_event_loop(closed_loop)
    _fire_signal(pipeline2, 1001)
    time.sleep(0.05)
    assert len(pipeline2.pump_quote_results()) == 1
    pipeline2.close()
    writer.close()


def test_quote_result_wakeup_cli_parser_defaults_and_override():
    base_args = [
        "--registry-file", "a", "--liquidity-state-file", "b", "--out", "c",
        "--max-runtime-seconds", "1", "--cu-budget", "1",
    ]
    # Default is off
    args_default = build_parser().parse_args(base_args)
    assert args_default.quote_result_wakeup == "off"

    # Explicit on
    args_on = build_parser().parse_args([*base_args, "--quote-result-wakeup", "on"])
    assert args_on.quote_result_wakeup == "on"

    # Explicit off
    args_off = build_parser().parse_args([*base_args, "--quote-result-wakeup", "off"])
    assert args_off.quote_result_wakeup == "off"
