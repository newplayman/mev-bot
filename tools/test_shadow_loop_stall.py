"""
tools/test_shadow_loop_stall.py -- R20-LOOPSTALL: zero-network tests for the
event-loop-stall fixes (2026-09-30 S3: FEED_STALLED_LAG lag_feed_stalled=656
in 52 min; the single asyncio loop shared by the Chainstack logs WS reader,
the sequencer-feed reader and the synchronous pipeline callbacks).

  (a) ws_feed yields to the loop after every frame (replayed buffer, live
      frames) and every 50 logs of a getLogs backfill; seq_feed likewise.
  (b) closing tx-sender lookup runs off-loop: record written exactly once,
      after the result is pumped on the caller's thread; RU/RPC accounting
      identical to the synchronous path; shutdown drains or explicitly marks.
  (c) eth_gasPrice refresh runs off-loop and still updates market refs.
  (d) quote_queue_depth_samples is bounded, summary key/shape unchanged.
  (e) event-loop lag probe output; (f) seq_feed adjacent-frame gap stats.
"""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
import types
from pathlib import Path
from typing import Any, List

import pytest

import tools.shadow.seq_feed as seq_feed_mod
import tools.shadow.ws_feed as ws_feed_mod
from tools.shadow.loop_lag import LoopLagProbe
from tools.shadow.pipeline import (
    QUOTE_QUEUE_DEPTH_SAMPLES_MAX, PipelineConfig, SignalPipeline,
)
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter
from tools.test_shadow_pipeline_live_reconcile import (
    POOL_EXP, WATCHLIST, _read_closing_records, _register_order, _seed_states, _sync_log,
)


# ---------------------------------------------------------------------------
# (a) ws_feed / seq_feed per-frame yield
# ---------------------------------------------------------------------------

class _Stop(Exception):
    pass


class _BufferedWs:
    """recv() returns instantly (never yields to the loop) -- a WS whose
    receive buffer already holds every frame, the exact starvation scenario."""

    def __init__(self, frames: List[str]):
        self._frames = list(frames)

    async def send(self, msg: str) -> None:
        pass

    async def recv(self) -> str:
        if not self._frames:
            raise _Stop()
        return self._frames.pop(0)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _log_frame(sub_id: str, block_hex: str) -> str:
    return json.dumps({
        "jsonrpc": "2.0", "method": "eth_subscription",
        "params": {"subscription": sub_id, "result": {
            "address": "0xaaa", "topics": ["0xtopic"], "data": "0x", "blockNumber": block_hex,
            "transactionHash": "0xtx", "logIndex": "0x0",
        }},
    })


class _Ticker:
    """A stand-in for the sequencer-feed coroutine: it can only make progress
    when the loop gets control back. Records the largest gap between turns."""

    def __init__(self):
        self.max_gap = 0.0
        self.ticks = 0

    async def run_until(self, predicate):
        prev = time.monotonic()
        while not predicate():
            await asyncio.sleep(0)
            now = time.monotonic()
            self.max_gap = max(self.max_gap, now - prev)
            prev = now
            self.ticks += 1


def test_ws_feed_yields_to_loop_between_buffered_frames(monkeypatch):
    n_frames = 60
    frames = [json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xLOGSUB"})]
    frames += [_log_frame("0xLOGSUB", hex(100 + i)) for i in range(n_frames)]
    monkeypatch.setitem(
        sys.modules, "websockets", types.SimpleNamespace(connect=lambda url, **kw: _BufferedWs(frames)),
    )
    handled = {"n": 0}

    def slow_on_log(log, ns):
        time.sleep(0.005)  # synchronous pipeline work per frame
        handled["n"] += 1

    runner = ws_feed_mod.WsFeedRunner(
        ws_url="wss://fake", http_client=types.SimpleNamespace(call_raw=lambda m, p: {"ok": False}),
        watch_addresses=["0xaaa"], v4_pool_manager_address=None, topics=["0xtopic"],
        on_log=slow_on_log, on_new_head=None,
    )
    ticker = _Ticker()

    async def scenario():
        task = asyncio.ensure_future(runner.run_forever(max_runtime_seconds=30))
        await ticker.run_until(lambda: handled["n"] >= n_frames)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(scenario())
    assert handled["n"] == n_frames
    # Without the per-frame yield the ticker starves for the whole burst
    # (~60 x 5 ms = 300 ms); with it, at most ~1 frame's worth (5 ms + jitter).
    assert ticker.max_gap < 0.1, ticker.max_gap
    assert ticker.ticks >= n_frames // 2


def test_ws_feed_yields_while_replaying_ack_wait_buffer(monkeypatch):
    n_pushes = 60
    frames = [_log_frame("0xLOGSUB", hex(100 + i)) for i in range(n_pushes)]  # arrive BEFORE the ack
    frames.append(json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xLOGSUB"}))
    monkeypatch.setitem(
        sys.modules, "websockets", types.SimpleNamespace(connect=lambda url, **kw: _BufferedWs(frames)),
    )
    handled = {"n": 0}

    def slow_on_log(log, ns):
        time.sleep(0.005)
        handled["n"] += 1

    runner = ws_feed_mod.WsFeedRunner(
        ws_url="wss://fake", http_client=types.SimpleNamespace(call_raw=lambda m, p: {"ok": False}),
        watch_addresses=["0xaaa"], v4_pool_manager_address=None, topics=["0xtopic"],
        on_log=slow_on_log, on_new_head=None,
    )
    ticker = _Ticker()

    async def scenario():
        task = asyncio.ensure_future(runner.run_forever(max_runtime_seconds=30))
        await ticker.run_until(lambda: handled["n"] >= n_pushes)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(scenario())
    assert runner.ack_wait_pushes_replayed == n_pushes
    assert ticker.max_gap < 0.1, ticker.max_gap


def test_getlogs_backfill_yields_every_50_logs_and_keeps_rpc_accounting():
    from tools.shadow.ru_meter import RuMeter

    logs = [{"blockNumber": hex(i), "logIndex": "0x0"} for i in range(120)]

    class _Client:
        def __init__(self):
            self.calls = []

        def call_raw(self, method, params):
            self.calls.append(method)
            return {"ok": True, "result": list(logs)}

    applied_logs: List[Any] = []
    client = _Client()
    meter = RuMeter()
    runner = ws_feed_mod.WsFeedRunner(
        ws_url="wss://fake", http_client=client, watch_addresses=["0xaaa"], v4_pool_manager_address=None,
        topics=["0xtopic"], on_log=lambda log, ns: applied_logs.append(log), ru_meter=meter,
    )
    ticker = _Ticker()
    result = {}

    async def scenario():
        async def backfill():
            result["r"] = await runner._fallback_get_logs_step_async(1, 200)

        task = asyncio.ensure_future(backfill())
        await ticker.run_until(task.done)
        await task

    asyncio.run(scenario())
    assert result["r"] == (120, True)
    assert len(applied_logs) == 120
    assert ticker.ticks >= 120 // ws_feed_mod.WsFeedRunner.BACKFILL_YIELD_EVERY  # yielded (2x for 120 logs)
    assert client.calls == ["eth_getLogs"]
    assert meter.cumulative_counts == {"eth_getLogs": 1}
    # sync variant is unchanged (same result, no event loop needed)
    assert runner._fallback_get_logs_step(1, 200) == (120, True)


def test_seq_feed_yields_between_buffered_frames(monkeypatch):
    n = 60
    frames = [
        json.dumps({"version": 1, "messages": [{"sequenceNumber": 1000 + i}]}) for i in range(n)
    ]
    monkeypatch.setitem(
        sys.modules, "websockets", types.SimpleNamespace(connect=lambda url, **kw: _BufferedWs(frames)),
    )

    def slow_block(block, ns):
        time.sleep(0.005)

    client = seq_feed_mod.SeqFeedClient(on_block=slow_block)
    ticker = _Ticker()

    async def scenario():
        task = asyncio.ensure_future(client.run_forever(max_runtime_seconds=30))
        await ticker.run_until(lambda: client.stats.blocks_delivered >= n)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(scenario())
    assert client.stats.blocks_delivered == n
    assert ticker.max_gap < 0.1, ticker.max_gap


# ---------------------------------------------------------------------------
# (f) seq_feed adjacent-frame gap stats
# ---------------------------------------------------------------------------

def test_seq_feed_frame_gap_stats(monkeypatch):
    clock = {"t": 1000.0}
    fake_time = types.SimpleNamespace(
        monotonic=lambda: clock["t"], monotonic_ns=lambda: int(clock["t"] * 1e9), time=time.time,
    )
    monkeypatch.setattr(seq_feed_mod, "time", fake_time)
    client = seq_feed_mod.SeqFeedClient(on_block=lambda b, ns: None)
    seq = 100
    for dt in (0.0, 0.25, 0.3, 1.7, 0.4, 2.5):
        clock["t"] += dt
        client._handle_frame(json.dumps({"version": 1, "messages": [{"sequenceNumber": seq}]}))
        seq += 1
    d = client.stats.as_dict()
    assert d["frame_gap_max_s"] == pytest.approx(2.5)
    assert d["frame_gap_gt_1s"] == 2
    # pre-existing keys are all still there
    assert d["messages_received"] == 6 and d["blocks_delivered"] == 6


# ---------------------------------------------------------------------------
# (b) off-loop tx-sender lookup
# ---------------------------------------------------------------------------

class _GatedClient:
    """eth_getTransactionByHash blocks on `gate` (when given) and records the
    thread it ran on; eth_gasPrice returns a fixed value."""

    def __init__(self, tx_from="0xsender123", gate: threading.Event | None = None, raises: bool = False,
                 gas_price_wei: int = 7_000_000_000):
        self.calls: List[tuple] = []
        self.threads: List[str] = []
        self.gate = gate
        self.tx_from = tx_from
        self.raises = raises
        self.gas_price_wei = gas_price_wei
        self.request_count = 0

    def call_raw(self, method, params):
        self.request_count += 1
        self.calls.append((method, params))
        self.threads.append(threading.current_thread().name)
        if self.gate is not None:
            assert self.gate.wait(timeout=10)
        if self.raises:
            raise RuntimeError("boom")
        if method == "eth_getTransactionByHash":
            return {"ok": True, "result": {"from": self.tx_from, "type": "0x2"}}
        if method == "eth_gasPrice":
            return {"ok": True, "result": hex(self.gas_price_wei)}
        return {"ok": True, "result": None}


def _make_pipeline(tmp_path: Path, client, async_side_http: bool, **cfg):
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    closing_path = tmp_path / "orders.live_reconcile.jsonl"
    config = PipelineConfig(
        min_pool_usd_volume=1000.0, eth_price_usd=2000.0, base_fee_wei=1, cu_budget=None, run_mode="live",
        run_id="test", closing_horizon_blocks=600, async_side_http=async_side_http, **cfg,
    )
    pipeline = SignalPipeline(watchlist=dict(WATCHLIST), client=client, writer=writer, config=config,
                              closing_out_path=closing_path)
    return pipeline, closing_path


def _drive_to_closing(pipeline):
    """Registers a watch and drives a real closing log through handle_log()."""
    _seed_states(pipeline, block=100)
    order = _register_order(pipeline, target_block=100, hurdle_bps=60.0)
    pipeline.block_time_table.record(101, order.planned_submit_at_utc - 0.5)
    pipeline.block_time_table.record(102, order.planned_submit_at_utc + 0.5)
    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10**24, reserve1=10**24 * 101 // 100), 0)
    pipeline.handle_log(_sync_log(POOL_EXP, 103, reserve0=10**24, reserve1=10**24, tx_hash="0xclosing"), 0)


def _wait_for_result(pipeline, timeout=5.0):
    deadline = time.monotonic() + timeout
    while pipeline._side_results.empty():
        assert time.monotonic() < deadline, "side-http result never arrived"
        time.sleep(0.005)


def test_tx_sender_lookup_off_loop_writes_record_once_after_pump(tmp_path):
    main_thread = threading.current_thread().name
    gate = threading.Event()
    client = _GatedClient(gate=gate)
    pipeline, closing_path = _make_pipeline(tmp_path, client, async_side_http=True)
    _drive_to_closing(pipeline)  # must NOT block on the gated HTTP call

    # watch resolved + stats updated immediately; the record write is waiting on the lookup
    assert len(pipeline.closing_watches) == 0
    assert pipeline.stats.closing_watches_resolved_win == 1
    assert _read_closing_records(closing_path) == []

    gate.set()
    _wait_for_result(pipeline)
    assert pipeline.pump_side_http_results() == 1
    records = _read_closing_records(closing_path)
    assert len(records) == 1
    rec = records[0]
    assert rec["closing_tx_from"] == "0xsender123"
    assert rec["closing_tx_from_status"] == "OK"
    assert rec["closing_tx_type"] == "0x2"
    assert rec["verdict"] == "WIN" and rec["closing_block_number"] == 103 and rec["closing_tx_hash"] == "0xclosing"
    assert pipeline.stats.closing_tx_sender_lookups_ok == 1
    assert pipeline.ru_meter.cumulative_counts.get("eth_getTransactionByHash") == 1
    assert [c for c in client.calls if c[0] == "eth_getTransactionByHash"] == [("eth_getTransactionByHash", ["0xclosing"])]
    assert all(t != main_thread for t in client.threads)  # really off the caller's thread

    # pumping again / later events never write it a second time
    assert pipeline.pump_side_http_results() == 0
    pipeline.finalize_all_remaining("done")
    assert len(_read_closing_records(closing_path)) == 1
    pipeline.close()
    assert len(_read_closing_records(closing_path)) == 1


def test_tx_sender_async_matches_sync_rpc_and_ru_accounting(tmp_path):
    (tmp_path / "s").mkdir()
    sync_client = _GatedClient()
    sync_pipeline, sync_path = _make_pipeline(tmp_path / "s", sync_client, async_side_http=False)
    _drive_to_closing(sync_pipeline)

    async_client = _GatedClient()
    (tmp_path / "a").mkdir()
    async_pipeline, async_path = _make_pipeline(tmp_path / "a", async_client, async_side_http=True)
    _drive_to_closing(async_pipeline)
    async_pipeline.drain_side_http()

    assert async_client.calls == sync_client.calls
    assert async_pipeline.ru_meter.cumulative_counts == sync_pipeline.ru_meter.cumulative_counts
    assert async_pipeline.stats.closing_tx_sender_lookups_ok == sync_pipeline.stats.closing_tx_sender_lookups_ok == 1
    a = _read_closing_records(async_path)
    s = _read_closing_records(sync_path)
    assert len(a) == len(s) == 1
    volatile = {"closing_local_received_utc", "detected_at_utc", "quote_completed_at_utc", "planned_submit_at_utc",
                "closing_block_arrival_logs_utc", "closing_block_arrival_feed_utc"}
    assert {k: v for k, v in a[0].items() if k not in volatile} == {k: v for k, v in s[0].items() if k not in volatile}


def test_tx_sender_worker_exception_matches_sync_semantics(tmp_path):
    (tmp_path / "s").mkdir()
    (tmp_path / "a").mkdir()
    sync_pipeline, sync_path = _make_pipeline(tmp_path / "s", _GatedClient(raises=True), async_side_http=False)
    _drive_to_closing(sync_pipeline)
    async_pipeline, async_path = _make_pipeline(tmp_path / "a", _GatedClient(raises=True), async_side_http=True)
    _drive_to_closing(async_pipeline)
    async_pipeline.drain_side_http()
    a, s = _read_closing_records(async_path), _read_closing_records(sync_path)
    assert a[0]["closing_tx_from_status"] == s[0]["closing_tx_from_status"] == "LOOKUP_EXCEPTION: RuntimeError"
    assert async_pipeline.stats.closing_tx_sender_lookups_failed == sync_pipeline.stats.closing_tx_sender_lookups_failed == 1
    # the call raised before returning -> no RU recorded, in both paths
    assert async_pipeline.ru_meter.cumulative_counts == sync_pipeline.ru_meter.cumulative_counts == {}


def test_shutdown_drain_waits_for_in_flight_lookup(tmp_path):
    gate = threading.Event()
    pipeline, closing_path = _make_pipeline(tmp_path, _GatedClient(gate=gate), async_side_http=True)
    _drive_to_closing(pipeline)
    assert _read_closing_records(closing_path) == []
    threading.Timer(0.1, gate.set).start()  # the lookup finishes while shutdown is draining
    pipeline.finalize_all_remaining("runner stopped")
    records = _read_closing_records(closing_path)
    assert len(records) == 1 and records[0]["closing_tx_from_status"] == "OK"
    assert pipeline.stats.closing_tx_sender_incomplete_at_shutdown == 0
    pipeline.close()


def test_shutdown_drain_timeout_marks_incomplete_and_never_duplicates(tmp_path):
    gate = threading.Event()
    pipeline, closing_path = _make_pipeline(
        tmp_path, _GatedClient(gate=gate), async_side_http=True, side_http_drain_timeout_seconds=0.05,
    )
    _drive_to_closing(pipeline)
    pipeline.finalize_all_remaining("runner stopped")  # lookup still blocked -> bounded wait, then flag
    records = _read_closing_records(closing_path)
    assert len(records) == 1
    assert records[0]["closing_tx_from_status"] == "LOOKUP_INCOMPLETE_AT_SHUTDOWN"
    assert records[0]["closing_tx_from"] is None
    assert records[0]["verdict"] == "WIN"  # everything else on the record is intact
    assert pipeline.stats.closing_tx_sender_incomplete_at_shutdown == 1
    # the lookup finally returns after the record was flagged: ignored, not written again
    gate.set()
    _wait_for_result(pipeline)
    pipeline.pump_side_http_results()
    pipeline.close()
    assert len(_read_closing_records(closing_path)) == 1


def test_close_without_drain_still_flushes_pending_record(tmp_path):
    gate = threading.Event()
    pipeline, closing_path = _make_pipeline(tmp_path, _GatedClient(gate=gate), async_side_http=True)
    _drive_to_closing(pipeline)
    pipeline.close()
    gate.set()
    records = _read_closing_records(closing_path)
    assert len(records) == 1 and records[0]["closing_tx_from_status"] == "LOOKUP_INCOMPLETE_AT_SHUTDOWN"


def test_tx_sender_lookup_disabled_writes_inline_even_when_async(tmp_path):
    client = _GatedClient()
    pipeline, closing_path = _make_pipeline(tmp_path, client, async_side_http=True, fetch_closing_tx_sender=False)
    _drive_to_closing(pipeline)
    records = _read_closing_records(closing_path)
    assert len(records) == 1 and records[0]["closing_tx_from_status"] == "DISABLED"
    assert client.calls == []
    pipeline.close()


# ---------------------------------------------------------------------------
# (c) off-loop eth_gasPrice refresh
# ---------------------------------------------------------------------------

def _gas_pipeline(tmp_path, client):
    from tools.test_shadow_c4_net_profit import USDG_ADDR, WETH_ADDR
    pool = "0x" + "c1" * 20
    watchlist = {pool: {"pool": pool, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30,
                        "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0}}
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1_000_000_000,
                            market_refs_refresh_interval_seconds=60.0, async_side_http=True)
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=watchlist, client=client, writer=writer, config=config)
    return pipeline, config, pool


def test_gasprice_refresh_off_loop_updates_market_refs_after_pump(tmp_path):
    from tools.test_shadow_c4_net_profit import _sync_log as c4_sync_log
    gate = threading.Event()
    client = _GatedClient(gate=gate, gas_price_wei=9_000_000_000)
    pipeline, config, pool = _gas_pipeline(tmp_path, client)
    pipeline.handle_log(c4_sync_log(pool, 100, 10 * 10**18, 25_000 * 10**6, "0xa"), 1)
    pipeline._last_market_refs_refresh_monotonic = time.monotonic() - 61.0

    t0 = time.monotonic()
    pipeline._maybe_refresh_market_refs()  # must return without waiting for the gated HTTP call
    assert time.monotonic() - t0 < 1.0
    # eth price comes from local pool state, applied synchronously; base fee waits for the result
    assert config.eth_price_usd == pytest.approx(2500.0)
    assert config.base_fee_wei == 1_000_000_000
    pipeline._maybe_refresh_market_refs()  # (interval not elapsed again) -- and never a 2nd call in flight

    gate.set()
    _wait_for_result(pipeline)
    assert pipeline.pump_side_http_results() == 1
    assert config.base_fee_wei == 9_000_000_000
    assert pipeline.last_market_refs["base_fee_wei"] == 9_000_000_000
    assert pipeline.last_market_refs["base_fee_source"] == "eth_gasPrice"
    assert "refreshed_at_utc" in pipeline.last_market_refs
    assert pipeline.stats.market_refs_refreshed == 1
    assert pipeline.stats.market_refs_refresh_failed == 0
    assert pipeline.ru_meter.cumulative_counts.get("eth_gasPrice") == 1
    assert [c for c in client.calls if c[0] == "eth_gasPrice"] == [("eth_gasPrice", [])]
    assert all(t != threading.current_thread().name for t in client.threads)
    pipeline.close()


def test_gasprice_failure_counted_and_base_fee_kept(tmp_path):
    client = _GatedClient(raises=True)
    pipeline, config, _ = _gas_pipeline(tmp_path, client)
    pipeline._last_market_refs_refresh_monotonic = time.monotonic() - 61.0
    pipeline._maybe_refresh_market_refs()
    pipeline.drain_side_http()
    assert pipeline.stats.market_refs_refresh_failed == 1
    assert config.base_fee_wei == 1_000_000_000
    assert pipeline.ru_meter.cumulative_counts.get("eth_gasPrice") is None  # same as sync: raised before RU
    pipeline.close()


# ---------------------------------------------------------------------------
# (d) bounded depth samples
# ---------------------------------------------------------------------------

def test_quote_queue_depth_samples_bounded_and_summary_shape_unchanged(tmp_path):
    pipeline, _ = _make_pipeline(tmp_path, _GatedClient(), async_side_http=False)
    n = QUOTE_QUEUE_DEPTH_SAMPLES_MAX * 3
    for i in range(n):
        pipeline.stats.quote_queue_depth_samples.append(i % 7)
    assert len(pipeline.stats.quote_queue_depth_samples) == QUOTE_QUEUE_DEPTH_SAMPLES_MAX
    summary = pipeline.stats_summary()
    samples = summary["stats"]["quote_queue_depth_samples"]
    assert type(samples) is list and len(samples) == QUOTE_QUEUE_DEPTH_SAMPLES_MAX
    assert samples[-1] == (n - 1) % 7  # newest kept
    json.dumps(summary)  # plain-JSON serialisable (run_summary.json / stats snapshot)
    # every pre-existing top-level summary key is still present, with no extras when no provider is attached
    assert set(summary) == {
        "schema_version", "stats", "block_time_table_entries", "block_time_table_source_counts",
        "last_market_refs", "gas_source", "median_gas_used", "run_mode", "run_id",
        "open_closing_watches_at_write_time", "tax_cache_missing_or_empty",
        "quote_scheduler",  # R20-QSCHED: the one deliberate addition (reports stratify on it)
    }
    pipeline.close()


# ---------------------------------------------------------------------------
# (e) event-loop lag probe
# ---------------------------------------------------------------------------

def test_loop_lag_probe_record_and_summary_are_deterministic():
    p = LoopLagProbe(window=1000)
    for v in [0.1] * 98 + [0.3, 1.5]:
        p.record(v)
    s = p.summary()
    assert s["samples"] == 100
    assert s["max_interval_ms"] == pytest.approx(1500.0)
    assert s["count_gt_250ms"] == 2 and s["count_gt_1000ms"] == 1
    assert s["p50_interval_ms"] == pytest.approx(100.0)
    assert s["p99_interval_ms"] == pytest.approx(1500.0)
    assert s["probe_interval_ms"] == pytest.approx(100.0)


def test_loop_lag_probe_detects_a_blocked_loop_and_reaches_stats_summary(tmp_path):
    probe = LoopLagProbe()
    pipeline, _ = _make_pipeline(tmp_path, _GatedClient(), async_side_http=False,
                                 stats_snapshot_path=tmp_path / "snap.jsonl", stats_snapshot_interval_seconds=300.0)
    pipeline.set_summary_provider("event_loop_lag", probe.summary)

    async def scenario():
        task = asyncio.ensure_future(probe.run())
        await asyncio.sleep(0.35)
        time.sleep(0.4)  # somebody blocks the loop (what a sync HTTP call / handle_log burst does)
        await asyncio.sleep(0.35)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(scenario())
    lag = pipeline.stats_summary()["event_loop_lag"]
    assert lag["max_interval_ms"] >= 350.0
    assert lag["count_gt_250ms"] >= 1
    assert lag["count_gt_1000ms"] == 0
    assert lag["samples"] >= 5
    assert lag["p50_interval_ms"] < 200.0
    # ... and into the stats snapshot line
    record = pipeline.write_stats_snapshot()
    assert record is not None and record["event_loop_lag"]["count_gt_250ms"] >= 1
    line = json.loads((tmp_path / "snap.jsonl").read_text().splitlines()[-1])
    assert "event_loop_lag" in line
    pipeline.close()


def test_summary_provider_failure_is_swallowed(tmp_path):
    pipeline, _ = _make_pipeline(tmp_path, _GatedClient(), async_side_http=False)

    def _boom():
        raise RuntimeError("x")

    pipeline.set_summary_provider("bad", _boom)
    assert "bad" not in pipeline.stats_summary()
    pipeline.close()


# ---------------------------------------------------------------------------
# review follow-ups: flush race, reconnect uses the async backfill, runner wiring
# ---------------------------------------------------------------------------

def test_flush_incomplete_tolerates_concurrent_pop_and_writes_the_rest(tmp_path):
    """The shutdown watchdog thread and the main thread's drain can race on
    _pending_tx_sender: a job another path already popped must be skipped
    (no KeyError), and every remaining record must still be written."""
    pipeline, closing_path = _make_pipeline(
        tmp_path, _GatedClient(gate=threading.Event()), async_side_http=True,
    )
    for i in range(3):
        pipeline._pending_tx_sender[100 + i] = {"closing_tx_hash": f"0x{i}", "closing_tx_from_status": "PENDING"}
    real = pipeline._pending_tx_sender

    class _RacyDict(dict):
        """keys() snapshot still lists job 101, but the 'other thread' pops it first."""

        def pop(self, key, *default):
            if key == 100 and 101 in self:
                dict.pop(self, 101)  # the competing path wins job 101 right before we get to it
            return dict.pop(self, key, *default)

    pipeline._pending_tx_sender = _RacyDict(real)
    pipeline.flush_incomplete_side_http()  # must not raise
    written = _read_closing_records(closing_path)
    assert sorted(r["closing_tx_hash"] for r in written) == ["0x0", "0x2"]  # 0x1 belongs to the other path
    assert all(r["closing_tx_from_status"] == "LOOKUP_INCOMPLETE_AT_SHUTDOWN" for r in written)
    assert pipeline.stats.closing_tx_sender_incomplete_at_shutdown == 2
    assert pipeline._pending_tx_sender == {}
    pipeline.close()


def test_reconnect_backfill_uses_async_step(monkeypatch):
    ack = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xLOGSUB"})
    frames = [ack, _log_frame("0xLOGSUB", "0x64")]  # log at block 100, then _Stop -> reconnect path
    monkeypatch.setitem(
        sys.modules, "websockets", types.SimpleNamespace(connect=lambda url, **kw: _BufferedWs(frames)),
    )

    class _Client:
        def call_raw(self, method, params):
            if method == "eth_blockNumber":
                return {"ok": True, "result": hex(105)}
            return {"ok": True, "result": []}

    runner = ws_feed_mod.WsFeedRunner(
        ws_url="wss://fake", http_client=_Client(), watch_addresses=["0xaaa"], v4_pool_manager_address=None,
        topics=["0xtopic"], on_log=lambda log, ns: None, on_new_head=None,
    )
    calls = {"async": [], "sync": 0}
    real_async = runner._fallback_get_logs_step_async

    async def _spy_async(from_block, to_block):
        calls["async"].append((from_block, to_block))
        return await real_async(from_block, to_block)

    def _spy_sync(from_block, to_block):
        calls["sync"] += 1
        return 0, True

    monkeypatch.setattr(runner, "_fallback_get_logs_step_async", _spy_async)
    monkeypatch.setattr(runner, "_fallback_get_logs_step", _spy_sync)
    asyncio.run(runner.run_forever(max_runtime_seconds=0.05))
    assert calls["async"] == [(101, 105)]
    assert calls["sync"] == 0
    assert runner.reconnect_backfills_ok == 1


def test_runner_live_wires_async_side_http_and_loop_lag_provider(tmp_path, monkeypatch):
    from tools.shadow import runner as runner_mod
    from tools.test_shadow_runner_offsetchecker_wiring import _patch_common

    _patch_common(monkeypatch, tmp_path, block_clock="feed")
    seen = {}
    real_pipeline_cls = runner_mod.SignalPipeline

    def _capture(*a, **kw):
        p = real_pipeline_cls(*a, **kw)
        seen["pipeline"] = p
        return p

    monkeypatch.setattr(runner_mod, "SignalPipeline", _capture)
    runner_mod.main()
    pipeline = seen["pipeline"]
    assert pipeline.config.async_side_http is True
    assert pipeline._side_jobs is not None  # side-http worker machinery actually constructed
    summary = json.loads((tmp_path / "run_summary.json").read_text(encoding="utf-8"))
    # (the recording fake SeqFeedClient has no frame-gap stats, so only event_loop_lag is asserted here)
    assert "event_loop_lag" in summary
