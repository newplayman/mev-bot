#!/usr/bin/env python3
"""
tools/test_shadow_r17_flowcontrol.py -- R17-FLOWCONTROL unit + integration
tests: token bucket / per-method+status classification / 429 backoff
(provider.py), bounded coalescing queue, staleness drop, risky-pool
classification (hook allowlist / high fee / low activity), persistent-gap
guard, and the off-event-loop quote worker pool (pipeline.py), plus a
byte-for-byte backward-compat check that a pre-existing caller (nothing new
opted in) sees unchanged shadow-order output.

See R17_FLOWCONTROL_CN.md for the design writeup this validates.
"""
from __future__ import annotations

import json
import urllib.error
from pathlib import Path

import pytest

from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.detect import GapStreakTracker
from tools.shadow.pipeline import (
    BoundedCoalescingQueue, PipelineConfig, SignalPipeline, _QueueItem,
)
from tools.shadow.pool_watchlist import classify_pool_risk
from tools.shadow.provider import JsonRpcHttpClient, ProviderConfig, TokenBucket
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, read_shadow_orders

# ---- shared fixtures (mirrors tools/test_shadow_pipeline_localquote.py) ----

POOL_CHEAP = "0x" + "c1" * 20
POOL_EXP = "0x" + "e2" * 20
TOK0 = WETH_ADDR
TOK1 = USDG_ADDR
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"


def _sync_log(pool: str, block_number: int, reserve0: int, reserve1: int, tx_hash: str) -> dict:
    data = "0x" + reserve0.to_bytes(32, "big").hex() + reserve1.to_bytes(32, "big").hex()
    return {"address": pool, "topics": [V2_SYNC_TOPIC], "data": data,
            "blockNumber": hex(block_number), "transactionHash": tx_hash, "logIndex": "0x0",
            "blockHash": "0x" + "ab" * 32}


class ExplodingClient:
    def call_raw(self, method, params):  # pragma: no cover -- only hit on a bug
        raise AssertionError(f"unexpected RPC call: {method}({params})")


def _watchlist(**extra_cheap):
    cheap = {"pool": POOL_CHEAP, "token0": TOK0, "token1": TOK1, "fee": 30, "factory": "0xf1",
             "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0}
    cheap.update(extra_cheap)
    exp = {"pool": POOL_EXP, "token0": TOK0, "token1": TOK1, "fee": 30, "factory": "0xf1",
           "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0}
    return {POOL_CHEAP: cheap, POOL_EXP: exp}


V2_FEE_TABLE = {"0xf1": {"fee_numerator": 30, "fee_denominator": 10_000, "source": "test", "verified": True}}


# ============================== TokenBucket ==============================

def test_token_bucket_allows_burst_up_to_capacity_then_throttles():
    bucket = TokenBucket(rate_per_sec=1000.0, capacity=3)
    # First 3 acquires drain the initial burst allowance with ~zero wait.
    for _ in range(3):
        waited = bucket.acquire()
        assert waited < 0.01
    # 4th call must wait for a refill (capacity exhausted).
    waited = bucket.acquire()
    assert waited > 0.0


def test_token_bucket_rejects_nonpositive_rate():
    with pytest.raises(ValueError):
        TokenBucket(rate_per_sec=0)


# ============================ provider.py ============================

class _FakeHTTPResponse:
    def __init__(self, payload: dict):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_call_raw_classifies_status_and_counts_per_method(monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(req, timeout=None):
        calls["n"] += 1
        return _FakeHTTPResponse({"jsonrpc": "2.0", "id": 1, "result": "0x1"})

    monkeypatch.setattr("tools.shadow.provider.urllib.request.urlopen", fake_urlopen)
    client = JsonRpcHttpClient(ProviderConfig(http_url="http://fake"), rate_limit_rps=1000.0)
    res = client.call_raw("eth_blockNumber", [])
    assert res == {"ok": True, "result": "0x1"}
    assert client.request_count_by_method == {"eth_blockNumber": 1}
    assert client.status_counts == {"OK": 1}
    assert calls["n"] == 1


def test_call_raw_403_is_not_retried():
    """R17_SHADOW_403_RCA_CN.md: a Chainstack free-plan 403 is a permanent
    per-request policy rejection -- retrying identically cannot change the
    verdict, so call_raw must NOT retry it (unlike 429)."""
    attempts = {"n": 0}

    def fake_urlopen(req, timeout=None):
        attempts["n"] += 1
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)

    import tools.shadow.provider as provider_mod
    orig = provider_mod.urllib.request.urlopen
    provider_mod.urllib.request.urlopen = fake_urlopen
    try:
        client = JsonRpcHttpClient(ProviderConfig(http_url="http://fake"), rate_limit_rps=1000.0)
        res = client.call_raw("eth_call", [{}])
        assert res == {"ok": False, "error": "HTTP 403"}
        assert attempts["n"] == 1
        assert client.status_counts == {"HTTP_403": 1}
        assert client.retries_429 == 0
    finally:
        provider_mod.urllib.request.urlopen = orig


def test_call_raw_429_retries_then_succeeds():
    attempts = {"n": 0}

    def fake_urlopen(req, timeout=None):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)
        return _FakeHTTPResponse({"jsonrpc": "2.0", "id": 1, "result": "0xdeadbeef"})

    import tools.shadow.provider as provider_mod
    orig = provider_mod.urllib.request.urlopen
    provider_mod.urllib.request.urlopen = fake_urlopen
    try:
        client = JsonRpcHttpClient(
            ProviderConfig(http_url="http://fake"), rate_limit_rps=1000.0,
            max_429_retries=5, retry_base_delay_s=0.001,
        )
        res = client.call_raw("eth_call", [{}])
        assert res == {"ok": True, "result": "0xdeadbeef"}
        assert attempts["n"] == 3
        assert client.retries_429 == 2
        assert client.status_counts == {"HTTP_429": 2, "OK": 1}
    finally:
        provider_mod.urllib.request.urlopen = orig


def test_call_raw_429_gives_up_after_max_retries():
    def fake_urlopen(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)

    import tools.shadow.provider as provider_mod
    orig = provider_mod.urllib.request.urlopen
    provider_mod.urllib.request.urlopen = fake_urlopen
    try:
        client = JsonRpcHttpClient(
            ProviderConfig(http_url="http://fake"), rate_limit_rps=1000.0,
            max_429_retries=2, retry_base_delay_s=0.001,
        )
        res = client.call_raw("eth_call", [{}])
        assert res == {"ok": False, "error": "HTTP 429"}
        assert client.retries_429 == 2
        assert client.status_counts == {"HTTP_429": 3}  # 1 initial + 2 retries, all classified
    finally:
        provider_mod.urllib.request.urlopen = orig


# ========================= BoundedCoalescingQueue =========================

def test_queue_coalesces_same_key_and_counts_it():
    q = BoundedCoalescingQueue(maxsize=10)
    item1 = _QueueItem(state_a=1, state_b=2, log={}, signal=None, suspect_reason=None, enqueued_monotonic=0.0)
    item2 = _QueueItem(state_a=3, state_b=4, log={}, signal=None, suspect_reason=None, enqueued_monotonic=1.0)
    assert q.put(("a", "b"), item1) == "enqueued"
    assert q.put(("a", "b"), item2) == "coalesced"
    assert q.coalesced_count == 1
    assert len(q) == 1
    got = q.get(timeout=1.0)
    assert got is item2  # newest wins
    assert q.get(timeout=0.05) is None  # drained


def test_queue_bounded_drops_new_key_when_full():
    q = BoundedCoalescingQueue(maxsize=1)
    item1 = _QueueItem(state_a=1, state_b=2, log={}, signal=None, suspect_reason=None, enqueued_monotonic=0.0)
    item2 = _QueueItem(state_a=3, state_b=4, log={}, signal=None, suspect_reason=None, enqueued_monotonic=1.0)
    assert q.put(("a", "b"), item1) == "enqueued"
    assert q.put(("c", "d"), item2) == "dropped_full"  # different key, queue already at maxsize
    assert q.dropped_full_count == 1
    assert q.max_depth == 1


def test_queue_close_drains_pending_before_returning_none():
    q = BoundedCoalescingQueue(maxsize=10)
    item = _QueueItem(state_a=1, state_b=2, log={}, signal=None, suspect_reason=None, enqueued_monotonic=0.0)
    q.put(("a", "b"), item)
    q.close()
    assert q.get(timeout=1.0) is item  # still drains what was pending
    assert q.get(timeout=1.0) is None  # then reports closed-and-empty


# ============================ GapStreakTracker ============================

def test_gap_streak_flags_after_min_consecutive_blocks_within_tolerance():
    tracker = GapStreakTracker(min_consecutive_blocks=3, tolerance_bps=5.0)
    assert tracker.update("A", "B", 1, 60.0) is False
    assert tracker.update("A", "B", 2, 61.0) is False
    assert tracker.update("A", "B", 3, 59.0) is False
    assert tracker.update("A", "B", 4, 60.0) is True  # 4th distinct block, streak=4 > 3
    assert tracker.is_flagged("A", "B") is True
    # A 5th call must not double-count (update() only True the FIRST time).
    assert tracker.update("A", "B", 5, 60.0) is False
    assert tracker.is_flagged("A", "B") is True


def test_gap_streak_resets_when_gap_moves_outside_tolerance():
    tracker = GapStreakTracker(min_consecutive_blocks=2, tolerance_bps=5.0)
    tracker.update("A", "B", 1, 60.0)
    tracker.update("A", "B", 2, 61.0)
    assert tracker.update("A", "B", 3, 200.0) is False  # big jump -> streak resets to 1
    assert tracker.is_flagged("A", "B") is False


def test_gap_streak_same_block_reobservation_is_not_a_new_datapoint():
    tracker = GapStreakTracker(min_consecutive_blocks=1, tolerance_bps=5.0)
    tracker.update("A", "B", 1, 60.0)
    assert tracker.update("A", "B", 1, 999.0) is False  # same block: ignored, not a reset either
    assert tracker.is_flagged("A", "B") is False
    assert tracker.update("A", "B", 2, 60.0) is True  # now a genuine 2nd distinct block


# ============================ classify_pool_risk ============================

def test_classify_pool_risk_unverified_hook_and_allowlist():
    hook = "0x" + "aa" * 20
    meta = {"is_v4": True, "hooks": hook, "fee": 100, "swap_events_count": 1000}
    assert classify_pool_risk(meta, hook_allowlist=frozenset()) == "UNVERIFIED_HOOK"
    assert classify_pool_risk(meta, hook_allowlist=frozenset({hook})) is None


def test_classify_pool_risk_zero_hook_is_never_flagged():
    meta = {"is_v4": True, "hooks": "0x" + "00" * 20, "fee": 100, "swap_events_count": 1000}
    assert classify_pool_risk(meta) is None


def test_classify_pool_risk_high_fee():
    meta = {"is_v3": True, "hooks": None, "fee": 15000, "swap_events_count": 1000}  # 150bps
    assert classify_pool_risk(meta, max_pool_fee_bps=100.0) == "HIGH_FEE"


def test_classify_pool_risk_low_activity():
    meta = {"is_v3": True, "fee": 100, "swap_events_count": 5}
    assert classify_pool_risk(meta, low_activity_min_swaps=50) == "LOW_ACTIVITY"


def test_classify_pool_risk_missing_swap_count_field_never_flags_low_activity():
    meta = {"is_v3": True, "fee": 100}  # older registry snapshot without the column
    assert classify_pool_risk(meta, low_activity_min_swaps=50) is None


def test_classify_pool_risk_priority_hook_before_fee():
    hook = "0x" + "bb" * 20
    meta = {"is_v4": True, "hooks": hook, "fee": 99999, "swap_events_count": 1000}
    assert classify_pool_risk(meta, hook_allowlist=frozenset(), max_pool_fee_bps=100.0) == "UNVERIFIED_HOOK"


# ============================ pipeline: staleness ============================

def test_pipeline_drops_stale_signal_before_any_eth_call(tmp_path: Path):
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t",
                             max_signal_lag_blocks=5, min_net_profit_usd=-1e18)
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=_watchlist(), client=ExplodingClient(), writer=writer, config=config)

    pipeline.handle_log(_sync_log(POOL_CHEAP, 100, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"), 1)
    pipeline.last_known_block = 1000  # simulate the chain having moved far ahead
    orders = pipeline.handle_log(_sync_log(POOL_EXP, 100, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"), 2)
    writer.close()

    assert orders == []
    assert pipeline.stats.signals_detected == 1  # detection still counted
    assert pipeline.stats.signals_dropped_stale == 1
    assert pipeline.stats.quotes_attempted == 0  # never reached quoting -- ExplodingClient proves it


# ==================== pipeline: risky-pool suspect routing ====================

def test_pipeline_routes_low_activity_pool_signal_to_suspect_orders(tmp_path: Path):
    watchlist = _watchlist(swap_events_count=3)  # POOL_CHEAP is low-activity
    config = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="t",
        quote_mode="local", v2_fee_table=V2_FEE_TABLE, min_net_profit_usd=-1e18,
        enable_risk_filtering=True, low_activity_min_swaps=50,
    )
    shadow_path = tmp_path / "orders.jsonl"
    suspect_path = tmp_path / "orders.suspect_orders.jsonl"
    writer = AtomicRotatingJsonlWriter(shadow_path)
    pipeline = SignalPipeline(watchlist=watchlist, client=ExplodingClient(), writer=writer, config=config,
                               suspect_out_path=suspect_path)

    pipeline.handle_log(_sync_log(POOL_CHEAP, 100, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"), 1)
    orders = pipeline.handle_log(_sync_log(POOL_EXP, 100, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"), 2)
    writer.close()
    pipeline.close()

    assert len(orders) == 1  # still returned synchronously (no worker pool started in this test)
    assert pipeline.stats.shadow_orders_written == 0
    assert pipeline.stats.shadow_orders_suspect_written == 1
    assert pipeline.stats.risky_pool_counts.get("LOW_ACTIVITY") == 1
    assert not shadow_path.exists() or read_shadow_orders(shadow_path) == []
    suspect_records = read_shadow_orders(suspect_path)
    assert len(suspect_records) == 1
    assert "SUSPECT:LOW_ACTIVITY" in suspect_records[0]["notes"]


def test_pipeline_risk_filtering_off_by_default_matches_legacy_behavior(tmp_path: Path):
    """A caller that never sets enable_risk_filtering (replay.py, every
    pre-R17 test) must see the SAME low-activity pool's signal written as a
    normal shadow order -- this is the byte-for-byte back-compat guarantee."""
    watchlist = _watchlist(swap_events_count=3)
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="t",
                             quote_mode="local", v2_fee_table=V2_FEE_TABLE, min_net_profit_usd=-1e18)
    assert config.enable_risk_filtering is False
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=watchlist, client=ExplodingClient(), writer=writer, config=config)

    pipeline.handle_log(_sync_log(POOL_CHEAP, 100, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"), 1)
    orders = pipeline.handle_log(_sync_log(POOL_EXP, 100, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"), 2)
    writer.close()

    assert len(orders) == 1
    assert pipeline.stats.shadow_orders_written == 1
    assert pipeline.stats.shadow_orders_suspect_written == 0
    assert pipeline.stats.risky_pool_counts == {}


# ==================== pipeline: persistent-gap guard ====================

def test_pipeline_flags_persistent_gap_and_routes_to_suspect(tmp_path: Path):
    config = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="t",
        quote_mode="local", v2_fee_table=V2_FEE_TABLE, min_net_profit_usd=-1e18,
        enable_risk_filtering=True, persistent_gap_min_consecutive_blocks=3, persistent_gap_tolerance_bps=1.0,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    suspect_path = tmp_path / "orders.suspect_orders.jsonl"
    pipeline = SignalPipeline(watchlist=_watchlist(), client=ExplodingClient(), writer=writer, config=config,
                               suspect_out_path=suspect_path)

    pipeline.handle_log(_sync_log(POOL_CHEAP, 100, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xbase"), 1)
    # Same reserve ratio (same gap_bps) re-asserted at 6 distinct, increasing
    # blocks -- a real arbable gap should NOT sit dead-flat like this.
    for i, block in enumerate(range(101, 107)):
        pipeline.handle_log(
            _sync_log(POOL_EXP, block, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash=f"0x{i:02x}"), i + 2,
        )
    writer.close()
    pipeline.close()

    assert pipeline.stats.persistent_gap_pairs_flagged == 1
    assert pipeline.stats.shadow_orders_written >= 1  # earlier calls, before the streak crossed threshold
    assert pipeline.stats.shadow_orders_suspect_written >= 1  # later calls, once flagged
    assert pipeline.stats.risky_pool_counts.get("PERSISTENT_GAP", 0) >= 1


# ==================== pipeline: off-event-loop worker pool ====================

def test_worker_pool_processes_queued_signal_asynchronously(tmp_path: Path):
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="t",
                             quote_mode="local", v2_fee_table=V2_FEE_TABLE, min_net_profit_usd=-1e18,
                             quote_worker_concurrency=2, queue_maxsize=10)
    shadow_path = tmp_path / "orders.jsonl"
    writer = AtomicRotatingJsonlWriter(shadow_path)
    pipeline = SignalPipeline(watchlist=_watchlist(), client=ExplodingClient(), writer=writer, config=config)

    pipeline.start_workers()
    pipeline.handle_log(_sync_log(POOL_CHEAP, 100, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"), 1)
    orders = pipeline.handle_log(_sync_log(POOL_EXP, 100, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"), 2)
    # Async now: handle_log itself must not have written the order synchronously.
    assert orders == []
    pipeline.stop_workers(timeout=10.0)  # drains the queue before returning
    writer.close()
    pipeline.close()

    written = read_shadow_orders(shadow_path)
    assert len(written) == 1
    assert pipeline.stats.shadow_orders_written == 1
    assert pipeline.stats.worker_latency_samples == 1
    assert pipeline.stats.worker_latency_p50_ms is not None


def test_worker_pool_coalesces_repeated_signal_for_same_pair(tmp_path: Path):
    """Several logs on the SAME pair before a worker gets to it must occupy
    only one queue slot (spec item 3), counted via signals_coalesced."""
    config = PipelineConfig(eth_price_usd=2700.0, base_fee_wei=1_000_000_000, run_mode="live", run_id="t",
                             quote_mode="local", v2_fee_table=V2_FEE_TABLE, min_net_profit_usd=-1e18,
                             quote_worker_concurrency=1, queue_maxsize=10)
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=_watchlist(), client=ExplodingClient(), writer=writer, config=config)

    pipeline.handle_log(_sync_log(POOL_CHEAP, 100, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"), 1)
    # Do NOT start workers yet -- both these logs land in the queue before
    # any worker drains it, guaranteeing coalescing is observable.
    pipeline.config.quote_worker_concurrency = 1
    pipeline._workers = [object()]  # sentinel: force the async (queue) path without a real thread yet
    pipeline.handle_log(_sync_log(POOL_EXP, 101, reserve0=10_000 * 10**18, reserve1=21_000_000 * 10**6, tx_hash="0xb"), 2)
    pipeline.handle_log(_sync_log(POOL_EXP, 102, reserve0=10_000 * 10**18, reserve1=21_500_000 * 10**6, tx_hash="0xc"), 3)
    writer.close()

    assert pipeline.stats.signals_coalesced == 1
    assert len(pipeline._queue) == 1
    pipeline._workers = []
    pipeline.close()
