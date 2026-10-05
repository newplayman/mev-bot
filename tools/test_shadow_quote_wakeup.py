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
from types import SimpleNamespace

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
        full_summ = pipeline.stats_summary()
        assert "quote_result_pickup_ms" not in full_summ
        assert "quote_result_wakeup" not in full_summ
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


# ============================================================================
# Engine-prep review extra wakeup PoC tests (ported from test_extra_wakeup.py)
# ============================================================================

def _mk_pipeline(tmp_path, wakeup="on", threads=1, qsize=256):
    cfg = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t", min_net_profit_usd=-1e18,
        async_quoting=True, quote_worker_threads=threads, quote_queue_maxsize=qsize,
        max_quote_lag_blocks=10000, quote_result_wakeup=wakeup,
    )
    w = AtomicRotatingJsonlWriter(tmp_path / f"o_{time.time_ns()}.jsonl")
    p = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=w, config=cfg)
    return p, w


def _seed_pool(p):
    p.handle_log(_sync_log(POOL_CHEAP, 999, 10_000 * 10**18, 20_000_000 * 10**6, "0xinit"), 0)


def _sig_pool(p, b):
    p.handle_log(_sync_log(POOL_EXP, b, 10_000 * 10**18, (21_000_000 + b) * 10**6, hex(b)), 0)


async def _wait_orders_count(p, n, timeout):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if p.stats.shadow_orders_written >= n:
            return True
        await asyncio.sleep(0.001)
    return p.stats.shadow_orders_written >= n


def test_thread_affinity_finalize_only_on_loop_thread(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: (time.sleep(0.01), _ok_quote())[1])
    p, w = _mk_pipeline(tmp_path, threads=2)
    idents = []
    orig = p._finalize_quote_result

    def spy(*a, **k):
        idents.append(threading.get_ident())
        return orig(*a, **k)
    p._finalize_quote_result = spy

    async def main():
        loop_ident = threading.get_ident()
        p.set_event_loop(asyncio.get_running_loop())
        _seed_pool(p)
        for b in range(1000, 1010):
            _sig_pool(p, b)
        assert await _wait_orders_count(p, 10, 3.0)
        return loop_ident

    loop_ident = asyncio.run(main())
    p.shutdown_quote_workers()
    p.close()
    w.close()
    assert idents and all(i == loop_ident for i in idents), (idents, loop_ident)


def test_coalescing_schedules_one_callback_for_burst(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: _ok_quote())
    p, w = _mk_pipeline(tmp_path, threads=4)
    n = 40

    async def main():
        loop = asyncio.get_running_loop()
        calls = []
        orig = loop.call_soon_threadsafe

        def spy(cb, *a, **k):
            if getattr(cb, "__name__", "") == "_on_wakeup_pump":
                calls.append(1)
            return orig(cb, *a, **k)
        loop.call_soon_threadsafe = spy
        p.set_event_loop(loop)
        _seed_pool(p)
        for b in range(1000, 1000 + n):
            _sig_pool(p, b)
        t0 = time.monotonic()
        while p._quote_queue.qsize() > 0 and time.monotonic() - t0 < 2:
            time.sleep(0.001)
        time.sleep(0.15)
        scheduled_before_yield = len(calls)
        assert await _wait_orders_count(p, n, 3.0)
        return scheduled_before_yield

    sched = asyncio.run(main())
    p.shutdown_quote_workers()
    p.close()
    w.close()
    assert sched <= 2, f"wakeup callbacks scheduled for one burst: {sched}"


def test_flag_cleared_before_pump_no_lost_wakeup(monkeypatch, tmp_path):
    gate2 = threading.Event()
    n_calls = {"n": 0}

    def quoter(**kw):
        n_calls["n"] += 1
        if n_calls["n"] == 2:
            gate2.wait(5)
        return _ok_quote()

    monkeypatch.setattr(pipeline_mod, "quote_signal", quoter)
    p, w = _mk_pipeline(tmp_path, threads=1)
    sched_done = threading.Event()
    orig_sched = p._schedule_quote_result_wakeup
    seen = {"n": 0}

    def sched_spy():
        orig_sched()
        seen["n"] += 1
        if seen["n"] == 2:
            sched_done.set()
    p._schedule_quote_result_wakeup = sched_spy
    orig_pump = p.pump_quote_results
    injected = {"done": False}
    in_cb = {"v": False}
    orig_cb = p._on_wakeup_pump

    def cb_spy():
        in_cb["v"] = True
        try:
            return orig_cb()
        finally:
            in_cb["v"] = False
    p._on_wakeup_pump = cb_spy

    def pump_spy():
        r = orig_pump()
        if not injected["done"] and in_cb["v"] and seen["n"] == 1:
            injected["done"] = True
            gate2.set()
            sched_done.wait(2)
        return r
    p.pump_quote_results = pump_spy

    async def main():
        p.set_event_loop(asyncio.get_running_loop())
        _seed_pool(p)
        _sig_pool(p, 1000)
        _sig_pool(p, 1001)
        return await _wait_orders_count(p, 2, 1.0)

    ok = asyncio.run(main())
    gate2.set()
    p.shutdown_quote_workers()
    p.close()
    w.close()
    assert ok, "second result stranded in queue (lost wakeup)"


def test_wakeup_each_result_without_new_logs_sequential(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: (time.sleep(0.02), _ok_quote())[1])
    p, w = _mk_pipeline(tmp_path, threads=1)

    async def main():
        p.set_event_loop(asyncio.get_running_loop())
        _seed_pool(p)
        res = []
        for i, b in enumerate(range(1000, 1004), start=1):
            _sig_pool(p, b)
            res.append(await _wait_orders_count(p, i, 0.5))
        return res

    res = asyncio.run(main())
    p.shutdown_quote_workers()
    p.close()
    w.close()
    assert all(res), res


@pytest.mark.parametrize("wakeup", ["off", "on"])
def test_pickup_measures_enqueue_to_pump_not_quote_duration(monkeypatch, tmp_path, wakeup):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: (time.sleep(0.05), _ok_quote())[1])
    p, w = _mk_pipeline(tmp_path, wakeup=wakeup, threads=1)

    async def main():
        p.set_event_loop(asyncio.get_running_loop())
        _seed_pool(p)
        _sig_pool(p, 1000)
        await asyncio.sleep(0.25)
        p.pump_quote_results()

    asyncio.run(main())
    s = p.quote_result_pickup_summary()
    p.shutdown_quote_workers()
    p.close()
    w.close()
    if wakeup == "off":
        assert 100.0 <= s["p50"] <= 250.0, s
    else:
        assert 0.0 <= s["p50"] <= 20.0, s


def test_no_unhandled_thread_exception_when_loop_closed(monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: _ok_quote())
    errs = []
    old = threading.excepthook
    threading.excepthook = lambda a: errs.append(a)
    try:
        p, w = _mk_pipeline(tmp_path, threads=1)
        lp = asyncio.new_event_loop()
        lp.close()
        p.set_event_loop(lp)
        _seed_pool(p)
        _sig_pool(p, 1000)
        time.sleep(0.1)
        assert len(p.pump_quote_results()) == 1
        p.shutdown_quote_workers()
        p.close()
        w.close()
    finally:
        threading.excepthook = old
    assert not errs, errs


# ============================================================================
# Wiring tests (runner/ws_feed loop injection, runner flag, STALE pickup)
# ============================================================================

def test_stale_path_records_pickup_sample(monkeypatch, tmp_path):
    """When a job is dropped as STALE in worker dequeue, it must record pickup sample."""
    p, w = _mk_pipeline(tmp_path, wakeup="on", threads=1)
    worker_gate = threading.Event()

    def slow_quoter(**kw):
        worker_gate.wait(2.0)
        return _ok_quote()

    monkeypatch.setattr(pipeline_mod, "quote_signal", slow_quoter)

    p.config.max_quote_lag_blocks = 5
    p.feed_head = 1000

    async def main():
        p.set_event_loop(asyncio.get_running_loop())
        _seed_pool(p)
        # block 1000 with feed_head 1000: lag=0 <= 5 -> enqueued to worker!
        _sig_pool(p, 1000)
        # Now bump feed_head so when worker dequeues it sees lag=10 > 5 -> STALE!
        p.feed_head = 1010
        worker_gate.set()
        t0 = time.monotonic()
        while p.stats.signals_dropped_stale == 0 and time.monotonic() - t0 < 2.0:
            await asyncio.sleep(0.01)

    asyncio.run(main())
    worker_gate.set()
    assert p.stats.signals_dropped_stale >= 1
    s = p.quote_result_pickup_summary()
    p.shutdown_quote_workers()
    p.close()
    w.close()
    assert s["n"] >= 1
    assert s["p50"] is not None


def test_runner_wires_event_loop_and_flag(monkeypatch, tmp_path):
    """Test that runner passes quote_result_wakeup flag to pipeline and wires the event loop."""
    import tools.shadow.runner as runner_mod
    from tools.shadow.runner import build_parser, run_session, SessionHooks

    reg_file = tmp_path / "reg.json"
    reg_file.write_text("{}", encoding="utf-8")
    liq_file = tmp_path / "liq.json"
    liq_file.write_text("{}", encoding="utf-8")
    out_file = tmp_path / "out.jsonl"
    sec_file = tmp_path / "sec.json"
    sec_file.write_text("{}", encoding="utf-8")

    args = build_parser().parse_args([
        "--registry-file", str(reg_file),
        "--liquidity-state-file", str(liq_file),
        "--out", str(out_file),
        "--secrets-file", str(sec_file),
        "--max-runtime-seconds", "1",
        "--cu-budget", "1",
        "--eth-price-usd", "2700.0",
        "--block-clock", "newheads",
        "--quote-result-wakeup", "on",
    ])
    assert args.quote_result_wakeup == "on"

    recorded = {}

    monkeypatch.setattr(runner_mod, "build_runtime_watchlist", lambda *a, **kw: ({}, {"after_prune": {"pricing_ref_pools": 1}}))
    monkeypatch.setattr(runner_mod, "load_v2_fee_table", lambda *a, **kw: {})
    monkeypatch.setattr(runner_mod, "load_default_gas_estimate", lambda *a, **kw: (150000, "default"))
    monkeypatch.setattr(runner_mod, "load_provider_config", lambda *a, **kw: SimpleNamespace(ws_url="ws://127.0.0.1:8546"))

    class FakeClient:
        request_count = 0
        def stats(self):
            return {}

    monkeypatch.setattr(runner_mod, "JsonRpcHttpClient", lambda *a, **kw: FakeClient())

    class FakeFeed:
        message_counts = {}
        async def run_forever(self, max_runtime_seconds=None):
            pass
        def is_alive(self):
            return True
        def stats(self):
            return {}
        def health(self):
            return {"healthy": True}

    monkeypatch.setattr(runner_mod, "WsFeedRunner", lambda *a, **kw: FakeFeed())

    orig_init = runner_mod.SignalPipeline.__init__
    def spy_init(self, *a, **kw):
        recorded["config"] = kw.get("config")
        orig_init(self, *a, **kw)
    monkeypatch.setattr(runner_mod.SignalPipeline, "__init__", spy_init)

    orig_set_loop = runner_mod.SignalPipeline.set_event_loop
    def spy_set_loop(self, loop):
        recorded["loop"] = loop
        return orig_set_loop(self, loop)
    monkeypatch.setattr(runner_mod.SignalPipeline, "set_event_loop", spy_set_loop)

    hooks = SessionHooks(
        on_started=lambda pipe, loop: recorded.update({"started_pipe": pipe, "started_loop": loop})
    )

    ret = run_session(args, hooks=hooks)
    assert ret == 0
    assert recorded["config"].quote_result_wakeup == "on"
    assert recorded["loop"] is not None
    assert recorded["started_loop"] is recorded["loop"]


