#!/usr/bin/env python3
"""
tools/test_shadow_quote_scheduler.py -- R20-QSCHED: zero-network tests for the
opt-in coalescing/priority quote scheduler (PipelineConfig.quote_scheduler),
the per-order quote_queue_wait_ms observation field, the dropped-big-signal
sampler, and the reference-only trigger-cluster report口径.

tools.shadow.pipeline.quote_signal is monkeypatched throughout (no network,
no solc), exactly like tools/test_shadow_async_quoting.py.
"""
from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

import tools.shadow.pipeline as pipeline_mod
from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.detect import MispriceSignal
from tools.shadow.pipeline import (
    PipelineConfig, SignalPipeline, _PriorityQuoteQueue, _QuoteJob, _QUOTE_WORKER_SHUTDOWN,
)
from tools.shadow.quote import QuoteResult
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter, read_shadow_orders

POOL_CHEAP = "0x" + "c1" * 20
POOL_EXP = "0x" + "e2" * 20
POOL_EXP2 = "0x" + "e3" * 20
V2_SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"


def _meta(pool: str) -> Dict[str, Any]:
    return {"pool": pool, "token0": WETH_ADDR, "token1": USDG_ADDR, "fee": 30,
            "is_v3": False, "is_v4": False, "usd_volume": 1_000_000.0}


WATCHLIST = {p: _meta(p) for p in (POOL_CHEAP, POOL_EXP, POOL_EXP2)}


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


def _fire_signal(pipeline: SignalPipeline, target_block: int, exp_reserve1: int = 21_000_000 * 10**6) -> list:
    pipeline.handle_log(
        _sync_log(POOL_CHEAP, target_block, reserve0=10_000 * 10**18, reserve1=20_000_000 * 10**6, tx_hash="0xa"), 0,
    )
    return pipeline.handle_log(
        _sync_log(POOL_EXP, target_block, reserve0=10_000 * 10**18, reserve1=exp_reserve1, tx_hash="0xb"), 0,
    )


def _cfg(**kw) -> PipelineConfig:
    base = dict(eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t", min_net_profit_usd=-1e18)
    base.update(kw)
    return PipelineConfig(**base)


def _mk_signal(block: int, excess: float, gap: float = 100.0, pool_cheap: str = POOL_CHEAP,
               pool_exp: str = POOL_EXP) -> MispriceSignal:
    return MispriceSignal(
        pool_cheap=pool_cheap, pool_expensive=pool_exp, pair=(WETH_ADDR, USDG_ADDR),
        price_cheap=2000.0, price_expensive=2100.0, gap_bps=gap, hurdle_bps=gap - excess, excess_bps=excess,
        fee_cheap_bps=30.0, fee_expensive_bps=30.0, usd_volume_cheap=1e6, usd_volume_expensive=1e6,
        block_number=block, detected_local_monotonic_ns=0,
    )


def _mk_job(signal: MispriceSignal) -> _QuoteJob:
    return _QuoteJob(
        signal=signal, meta_cheap=WATCHLIST[signal.pool_cheap], meta_expensive=WATCHLIST[signal.pool_expensive],
        block_hash="0x" + "ab" * 32, detected_at=time.time(), est_cu=26, lag_blocks_at_signal=0,
        fee_bps_cheap=30, fee_bps_expensive=30, record_extra={"ru_degrade_level_at_detection": 0},
    )


def _wait_until(pred, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.005)
    return False


# ---------------------------------------------------------------------------
# _PriorityQuoteQueue (pure data structure)
# ---------------------------------------------------------------------------

def _offer(q: _PriorityQuoteQueue, key, excess: float, name: str = ""):
    job = _mk_job(_mk_signal(1, excess))
    job.record_extra["name"] = name or f"{key}:{excess}"
    return job, q.offer(key, excess, job)


def test_pq_serves_highest_excess_first_ties_oldest_first():
    q = _PriorityQuoteQueue(maxsize=10)
    names = {}
    for key, ex in (("a", 10.0), ("b", 30.0), ("c", 20.0), ("d", 30.0)):
        job, res = _offer(q, key, ex, name=key)
        assert res == (True, [])
    got = [q.get().record_extra["name"] for _ in range(4)]
    assert got == ["b", "d", "c", "a"]  # b and d tie on 30 -> b (older) first
    assert q.empty() and q.qsize() == 0


def test_pq_coalesce_keeps_larger_excess_and_reports_loser():
    q = _PriorityQuoteQueue(maxsize=10)
    old, _ = _offer(q, "k", 10.0, name="old")
    hi, res = _offer(q, "k", 25.0, name="hi")
    assert res == (True, [(old, "coalesced")])  # newcomer wins, old is the victim
    assert hi.coalesced_count == 1  # inherited + 1
    lo, res = _offer(q, "k", 5.0, name="lo")
    assert res == (False, [(lo, "coalesced")])  # newcomer loses, is itself the victim
    assert hi.coalesced_count == 2  # the winner counts every merged duplicate
    tie, res = _offer(q, "k", 25.0, name="tie")
    assert res == (False, [(tie, "coalesced")])  # ties keep the OLDER pending task
    assert hi.coalesced_count == 3
    assert q.qsize() == 1
    assert q.get() is hi


def test_pq_full_evicts_lowest_priority_not_newcomer():
    q = _PriorityQuoteQueue(maxsize=3)
    j1, _ = _offer(q, "a", 10.0, "a")
    j2, _ = _offer(q, "b", 20.0, "b")
    j3, _ = _offer(q, "c", 30.0, "c")
    j4, res = _offer(q, "d", 25.0, "d")
    assert res == (True, [(j1, "evicted")])  # lowest (10) displaced by the better newcomer
    assert q.qsize() == 3
    assert [q.get().record_extra["name"] for _ in range(3)] == ["c", "d", "b"]


def test_pq_full_rejects_newcomer_that_ranks_lowest_or_ties_lowest():
    q = _PriorityQuoteQueue(maxsize=2)
    _offer(q, "a", 10.0, "a")
    _offer(q, "b", 20.0, "b")
    low, res = _offer(q, "c", 5.0, "c")
    assert res == (False, [(low, "queue_full")])
    tie, res = _offer(q, "d", 10.0, "d")  # equal to the worst -> newest loses
    assert res == (False, [(tie, "queue_full")])
    assert q.qsize() == 2


def test_pq_eviction_among_equal_lowest_takes_newest():
    q = _PriorityQuoteQueue(maxsize=2)
    old, _ = _offer(q, "a", 10.0, "a")
    new, _ = _offer(q, "b", 10.0, "b")
    _, res = _offer(q, "c", 50.0, "c")
    assert res == (True, [(new, "evicted")])  # newest of the equal-lowest goes first
    assert q.get().record_extra["name"] == "c"
    assert q.get() is old


def test_pq_shutdown_sentinels_come_after_every_real_task_and_never_count_against_maxsize():
    q = _PriorityQuoteQueue(maxsize=1)
    job, _ = _offer(q, "a", 1.0)
    q.put(_QUOTE_WORKER_SHUTDOWN)
    q.put(_QUOTE_WORKER_SHUTDOWN)  # would be queue.Full on a bounded fifo queue; must not block here
    assert q.get() is job
    assert q.get() is _QUOTE_WORKER_SHUTDOWN
    assert q.get() is _QUOTE_WORKER_SHUTDOWN
    with pytest.raises(ValueError):
        q.put(object())


def test_pq_get_blocks_until_offer():
    q = _PriorityQuoteQueue(maxsize=4)
    out: List[Any] = []
    t = threading.Thread(target=lambda: out.append(q.get()), daemon=True)
    t.start()
    time.sleep(0.05)
    assert out == []
    job, _ = _offer(q, "a", 1.0)
    t.join(timeout=2.0)
    assert out == [job]


def test_pq_unbounded_when_maxsize_nonpositive():
    q = _PriorityQuoteQueue(maxsize=0)
    for i in range(500):
        _, res = _offer(q, i, float(i))
        assert res == (True, [])
    assert q.qsize() == 500


def test_pq_thread_safety_every_offered_task_is_delivered_or_reported_exactly_once():
    q = _PriorityQuoteQueue(maxsize=64)
    n_producers, per_producer = 8, 600
    victims: List[Any] = []
    victims_lock = threading.Lock()
    taken: List[Any] = []
    taken_lock = threading.Lock()
    offered: List[Any] = []
    offered_lock = threading.Lock()

    def producer(pid: int) -> None:
        for i in range(per_producer):
            job = _mk_job(_mk_signal(1, float((pid * 7919 + i * 31) % 997)))
            with offered_lock:
                offered.append(job)
            # overlapping keys across producers force coalescing; the rest force eviction
            _queued, vs = q.offer((pid % 3, i % 40), job.signal.excess_bps, job)
            if vs:
                with victims_lock:
                    victims.extend(v for v, _r in vs)

    def consumer() -> None:
        while True:
            job = q.get()
            if job is _QUOTE_WORKER_SHUTDOWN:
                return
            with taken_lock:
                taken.append(job)

    consumers = [threading.Thread(target=consumer, daemon=True) for _ in range(4)]
    producers = [threading.Thread(target=producer, args=(p,), daemon=True) for p in range(n_producers)]
    for t in consumers + producers:
        t.start()
    for t in producers:
        t.join(timeout=30.0)
    for _ in consumers:
        q.put(_QUOTE_WORKER_SHUTDOWN)
    for t in consumers:
        t.join(timeout=30.0)
        assert not t.is_alive()

    assert len(offered) == n_producers * per_producer
    seen = [id(j) for j in taken] + [id(j) for j in victims]
    assert len(seen) == len(set(seen)) == len(offered)  # conservation, no duplicates, nothing lost
    assert q.empty()


# ---------------------------------------------------------------------------
# config / fifo equivalence
# ---------------------------------------------------------------------------

def test_default_scheduler_is_fifo_and_uses_the_original_queue(tmp_path):
    config = _cfg(async_quoting=True, quote_worker_threads=1)
    assert config.quote_scheduler == "fifo"
    writer = AtomicRotatingJsonlWriter(tmp_path / "o.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    try:
        assert type(pipeline._quote_queue) is queue.Queue
    finally:
        pipeline.shutdown_quote_workers()
        writer.close()
        pipeline.close()


def test_invalid_scheduler_rejected(tmp_path):
    writer = AtomicRotatingJsonlWriter(tmp_path / "o.jsonl")
    with pytest.raises(ValueError):
        SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=_cfg(quote_scheduler="lifo"))
    writer.close()


_TIME_DROP_KEYS = {"arb_executor_v1_calldata", "arb_plan", "quote_queue_wait_ms"}


# lag_*_at_quote are read on the worker thread at dequeue time, i.e. they
# legitimately depend on how many blocks the caller had fed by then (a race
# between the two otherwise-identical runs), not on the scheduler.
_RACY_KEYS = {"lag_blocks_at_quote", "lag_at_quote_raw"}


def _normalize(obj: Any) -> Any:
    """Drops wall-clock-dependent data (every *_utc key, arbplan calldata which
    embeds the planned-submit deadline) so two runs can be compared exactly."""
    if isinstance(obj, dict):
        return {k: _normalize(v) for k, v in obj.items()
                if not (k.endswith("_utc") or k in _TIME_DROP_KEYS or k in _RACY_KEYS)}
    if isinstance(obj, list):
        return [_normalize(v) for v in obj]
    return obj


_COUNTER_KEYS = (
    "signals_detected", "signals_dropped_stale", "signals_dropped_queue_full", "quotes_attempted", "quotes_ok",
    "quotes_failed", "shadow_orders_written", "cu_used", "signals_dropped_queue_full_by_type",
    "signals_dropped_stale_by_type", "orders_written_by_type", "signals_detected_by_type",
)


def _run_fifo_scenario(tmp_path: Path, tag: str, scheduler_kwargs: Dict[str, Any], async_quoting: bool,
                       monkeypatch) -> Dict[str, Any]:
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: _ok_quote())
    config = _cfg(async_quoting=async_quoting, quote_worker_threads=1, quote_queue_maxsize=64,
                  max_quote_lag_blocks=1000, **scheduler_kwargs)
    out = tmp_path / f"{tag}.jsonl"
    writer = AtomicRotatingJsonlWriter(out)
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    for i, block in enumerate((1000, 1001, 1002, 1003)):
        _fire_signal(pipeline, block, exp_reserve1=(21_000_000 + 500_000 * i) * 10**6)
    if async_quoting:
        pipeline.shutdown_quote_workers()
    writer.close()
    pipeline.close()
    stats = {k: getattr(pipeline.stats, k) for k in _COUNTER_KEYS}
    orders = [_normalize(o) for o in read_shadow_orders(out)]
    return {"stats": stats, "orders": orders, "raw_lines": out.read_text(encoding="utf-8").splitlines()}


def test_fifo_default_vs_explicit_fifo_identical_orders_and_counters_sync(tmp_path, monkeypatch):
    """R20-QSCHED: the fifo scheduler must not change WHAT is written or
    counted. Only the new observation field quote_queue_wait_ms is allowed to
    differ -- and it is absent from synchronously-quoted orders (no queue),
    so this comparison is over the raw JSON lines up to wall-clock fields."""
    a = _run_fifo_scenario(tmp_path, "a", {}, False, monkeypatch)
    b = _run_fifo_scenario(tmp_path, "b", {"quote_scheduler": "fifo", "dropped_big_signal_bps": 50.0}, False, monkeypatch)
    assert a["stats"] == b["stats"]
    assert a["orders"] == b["orders"] and len(a["orders"]) >= 1
    for line in a["raw_lines"] + b["raw_lines"]:
        assert "quote_queue_wait_ms" not in json.loads(line)  # sync path: JSON shape unchanged


def test_fifo_default_vs_explicit_fifo_identical_orders_and_counters_async(tmp_path, monkeypatch):
    a = _run_fifo_scenario(tmp_path, "a", {}, True, monkeypatch)
    b = _run_fifo_scenario(tmp_path, "b", {"quote_scheduler": "fifo"}, True, monkeypatch)
    assert a["stats"] == b["stats"]
    assert a["orders"] == b["orders"] and len(a["orders"]) >= 1
    # the ONLY new thing on an async order is the observation field
    for line in a["raw_lines"]:
        assert json.loads(line)["quote_queue_wait_ms"] >= 0.0


def test_fifo_new_scheduler_counters_stay_zero(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: _ok_quote())
    config = _cfg(async_quoting=True, quote_worker_threads=1, max_quote_lag_blocks=1000)
    writer = AtomicRotatingJsonlWriter(tmp_path / "o.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    try:
        for block in (1000, 1001):
            _fire_signal(pipeline, block)
        pipeline.shutdown_quote_workers()
    finally:
        writer.close()
        pipeline.close()
    assert pipeline.stats.signals_coalesced == 0
    assert pipeline.stats.queue_evicted_low_priority == 0


def test_fifo_queue_full_behaviour_unchanged_rejects_newcomer_and_counts(tmp_path, monkeypatch):
    release = threading.Event()
    started = threading.Event()

    def blocking(**kw):
        started.set()
        release.wait(timeout=5.0)
        return _ok_quote()

    monkeypatch.setattr(pipeline_mod, "quote_signal", blocking)
    config = _cfg(async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=1, max_quote_lag_blocks=1000)
    writer = AtomicRotatingJsonlWriter(tmp_path / "o.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    try:
        pipeline._quote_queue.put_nowait(_mk_job(_mk_signal(1, 10.0)))
        assert started.wait(timeout=5.0)  # worker holds job 1, queue empty
        pipeline._quote_queue.put_nowait(_mk_job(_mk_signal(2, 10.0)))  # fills the single slot
        _fire_signal(pipeline, 3000)  # real signal -> queue full -> newcomer rejected (fifo semantics)
        assert pipeline.stats.signals_dropped_queue_full == 1
        assert pipeline.stats.queue_evicted_low_priority == 0
    finally:
        release.set()
        pipeline.shutdown_quote_workers()
        writer.close()
        pipeline.close()


# ---------------------------------------------------------------------------
# quote_queue_wait_ms + per-task timestamps
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("scheduler", ["fifo", "priority"])
def test_quote_queue_wait_ms_written_on_orders_and_reflects_actual_wait(tmp_path, monkeypatch, scheduler):
    first_started = threading.Event()
    release = threading.Event()
    calls = {"n": 0}

    def quote(**kw):
        calls["n"] += 1
        if calls["n"] == 1:
            first_started.set()
            release.wait(timeout=5.0)
        return _ok_quote()

    monkeypatch.setattr(pipeline_mod, "quote_signal", quote)
    config = _cfg(async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=8,
                  max_quote_lag_blocks=1000, quote_scheduler=scheduler)
    out = tmp_path / "o.jsonl"
    writer = AtomicRotatingJsonlWriter(out)
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    try:
        j1 = _mk_job(_mk_signal(1000, 50.0))
        j2 = _mk_job(_mk_signal(1001, 40.0))
        for j in (j1, j2):
            j.enqueued_at_utc = time.time()
            if scheduler == "priority":
                pipeline._enqueue_priority(j)
            else:
                pipeline._quote_queue.put_nowait(j)
            if j is j1:
                assert first_started.wait(timeout=5.0)
        time.sleep(0.25)  # j2 sits in the queue while the worker is busy with j1
        release.set()
        assert _wait_until(lambda: (pipeline.pump_quote_results(), j2.dequeued_at_utc is not None)[1])
        pipeline.shutdown_quote_workers()
    finally:
        release.set()
        writer.close()
        pipeline.close()

    # each task carries its OWN enqueue/dequeue stamps
    assert j1.enqueued_at_utc is not None and j1.dequeued_at_utc is not None
    assert j2.dequeued_at_utc - j2.enqueued_at_utc >= 0.2
    assert j1.dequeued_at_utc - j1.enqueued_at_utc < 0.2
    orders = read_shadow_orders(out)
    waits = sorted(o["quote_queue_wait_ms"] for o in orders)
    assert len(waits) == 2 and waits[0] < 200.0 and waits[1] >= 200.0


def test_quote_queue_wait_ms_absent_for_synchronous_orders(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: _ok_quote())
    out = tmp_path / "o.jsonl"
    writer = AtomicRotatingJsonlWriter(out)
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=_cfg())
    orders = _fire_signal(pipeline, 1000)
    writer.close()
    pipeline.close()
    assert len(orders) == 1 and orders[0].quote_queue_wait_ms is None
    assert "quote_queue_wait_ms" not in json.loads(out.read_text(encoding="utf-8").splitlines()[0])


# ---------------------------------------------------------------------------
# priority scheduler inside the pipeline
# ---------------------------------------------------------------------------

def _priority_pipeline(tmp_path, monkeypatch, *, maxsize=8, quote=None, **cfg_kw):
    monkeypatch.setattr(pipeline_mod, "quote_signal", quote or (lambda **kw: _ok_quote()))
    cfg_kw.setdefault("max_quote_lag_blocks", 1000)
    config = _cfg(async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=maxsize,
                  quote_scheduler="priority", **cfg_kw)
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    return pipeline, writer


def _blocked_quote(order_log: List[float], started: threading.Event, release: threading.Event):
    def quote(**kw):
        order_log.append(kw["signal"].excess_bps)
        started.set()
        release.wait(timeout=5.0)
        return _ok_quote()
    return quote


def test_priority_pipeline_uses_priority_queue_and_quotes_highest_excess_first(tmp_path, monkeypatch):
    log: List[float] = []
    started, release = threading.Event(), threading.Event()
    pipeline, writer = _priority_pipeline(tmp_path, monkeypatch, quote=_blocked_quote(log, started, release))
    assert isinstance(pipeline._quote_queue, _PriorityQuoteQueue)
    try:
        pipeline._enqueue_priority(_mk_job(_mk_signal(1000, 500.0)))
        assert started.wait(timeout=5.0)  # worker now busy with the 500 task
        for block, ex in ((1001, 10.0), (1002, 30.0), (1003, 20.0), (1004, 40.0)):
            pipeline._enqueue_priority(_mk_job(_mk_signal(block, ex)))
        release.set()
        assert _wait_until(lambda: len(log) == 5)
    finally:
        release.set()
        pipeline.shutdown_quote_workers()
        writer.close()
        pipeline.close()
    assert log == [500.0, 40.0, 30.0, 20.0, 10.0]
    assert pipeline.stats.signals_coalesced == 0
    assert pipeline.stats.signals_dropped_queue_full == 0


def test_priority_coalesces_same_key_keeping_larger_excess(tmp_path, monkeypatch):
    log: List[float] = []
    started, release = threading.Event(), threading.Event()
    pipeline, writer = _priority_pipeline(tmp_path, monkeypatch, quote=_blocked_quote(log, started, release))
    try:
        pipeline._enqueue_priority(_mk_job(_mk_signal(1000, 500.0)))
        assert started.wait(timeout=5.0)
        # same key (pool_cheap, pool_expensive, block=1001) x3 + a different key
        for ex in (10.0, 60.0, 30.0):
            pipeline._enqueue_priority(_mk_job(_mk_signal(1001, ex)))
        pipeline._enqueue_priority(_mk_job(_mk_signal(1001, 5.0, pool_exp=POOL_EXP2)))
        assert pipeline.stats.signals_coalesced == 2  # 10 replaced by 60; 30 lost to 60
        assert pipeline._quote_queue.qsize() == 2
        release.set()
        assert _wait_until(lambda: len(log) == 3)
    finally:
        release.set()
        pipeline.shutdown_quote_workers()
        writer.close()
        pipeline.close()
    assert log == [500.0, 60.0, 5.0]  # 60 survived the merge and ranks above the other key
    assert pipeline.stats.signals_dropped_queue_full == 0  # merges are NOT queue_full


def test_priority_full_queue_evicts_lowest_and_counts_both_counters(tmp_path, monkeypatch):
    log: List[float] = []
    started, release = threading.Event(), threading.Event()
    pipeline, writer = _priority_pipeline(
        tmp_path, monkeypatch, maxsize=2, quote=_blocked_quote(log, started, release),
    )
    try:
        pipeline._enqueue_priority(_mk_job(_mk_signal(1000, 500.0)))
        assert started.wait(timeout=5.0)
        pipeline._enqueue_priority(_mk_job(_mk_signal(1001, 10.0)))
        pipeline._enqueue_priority(_mk_job(_mk_signal(1002, 20.0)))
        pipeline._enqueue_priority(_mk_job(_mk_signal(1003, 30.0)))  # full -> evicts the 10
        assert pipeline.stats.signals_dropped_queue_full == 1
        assert pipeline.stats.queue_evicted_low_priority == 1
        pipeline._enqueue_priority(_mk_job(_mk_signal(1004, 5.0)))  # ranks below everything -> rejected
        assert pipeline.stats.signals_dropped_queue_full == 2
        assert pipeline.stats.queue_evicted_low_priority == 1  # rejection of the newcomer is not an eviction
        assert sum(pipeline.stats.signals_dropped_queue_full_by_type.values()) == 2
        release.set()
        assert _wait_until(lambda: len(log) == 3)
    finally:
        release.set()
        pipeline.shutdown_quote_workers()
        writer.close()
        pipeline.close()
    assert log == [500.0, 30.0, 20.0]


def test_priority_stale_checked_at_enqueue_and_again_at_dequeue(tmp_path, monkeypatch):
    log: List[float] = []
    started, release = threading.Event(), threading.Event()
    signals_path = tmp_path / "signals.jsonl"
    pipeline, writer = _priority_pipeline(
        tmp_path, monkeypatch, quote=_blocked_quote(log, started, release),
        max_quote_lag_blocks=3, signals_jsonl_path=signals_path,
    )
    try:
        # enqueue-time check: head already far ahead -> never reaches the queue
        pipeline.on_new_head(5000, 0)
        _fire_signal(pipeline, 1000)
        assert pipeline.stats.signals_dropped_stale == 1
        assert pipeline._quote_queue.qsize() == 0 and log == []

        # dequeue-time check: fresh when enqueued, stale by the time a worker takes it
        pipeline._enqueue_priority(_mk_job(_mk_signal(5000, 900.0)))
        assert started.wait(timeout=5.0)  # worker busy with the fresh block-5000 task
        pipeline._enqueue_priority(_mk_job(_mk_signal(4999, 100.0)))
        pipeline.on_new_head(5600, 0)  # head jumps; the pending 4999 task is now stale
        release.set()
        assert _wait_until(lambda: (pipeline.pump_quote_results(), pipeline.stats.signals_dropped_stale == 2)[1])
    finally:
        release.set()
        pipeline.shutdown_quote_workers()
        writer.close()
        pipeline.close()
    assert log == [900.0]  # the stale pending task was never quoted
    lines = [json.loads(x) for x in signals_path.read_text(encoding="utf-8").splitlines()]
    assert [r["status"] for r in lines] == ["DROPPED_STALE", "DROPPED_STALE"]


def test_priority_end_to_end_real_signal_produces_order_with_wait_field(tmp_path, monkeypatch):
    pipeline, writer = _priority_pipeline(tmp_path, monkeypatch)
    try:
        assert _fire_signal(pipeline, 1000) == []
        assert _wait_until(lambda: (pipeline.pump_quote_results(), pipeline.stats.shadow_orders_written >= 1)[1])
    finally:
        pipeline.shutdown_quote_workers()
        writer.close()
        pipeline.close()
    orders = read_shadow_orders(tmp_path / "orders.jsonl")
    assert len(orders) >= 1 and all(o["quote_queue_wait_ms"] >= 0.0 for o in orders)


def test_worker_thread_never_mutates_pipeline_state_before_pump(tmp_path, monkeypatch):
    """Workers only take tasks and post results; every stats/file mutation
    happens in pump_quote_results() on the caller's thread."""
    done = threading.Event()

    def quote(**kw):
        done.set()
        return _ok_quote()

    pipeline, writer = _priority_pipeline(tmp_path, monkeypatch, quote=quote)
    try:
        pipeline._enqueue_priority(_mk_job(_mk_signal(1000, 50.0)))
        assert done.wait(timeout=5.0)
        assert _wait_until(lambda: not pipeline._quote_results.empty())
        assert pipeline.stats.shadow_orders_written == 0
        assert pipeline.stats.quotes_ok == 0 and pipeline.stats.cu_used == 0
        assert writer.lines_written == 0
        assert len(pipeline.pump_quote_results()) == 1
        assert pipeline.stats.shadow_orders_written == 1
    finally:
        pipeline.shutdown_quote_workers()
        writer.close()
        pipeline.close()


def test_priority_shutdown_drains_every_queued_task(tmp_path, monkeypatch):
    pipeline, writer = _priority_pipeline(tmp_path, monkeypatch, maxsize=16)
    for block in range(1000, 1008):
        pipeline._enqueue_priority(_mk_job(_mk_signal(block, float(block))))
    orders = pipeline.shutdown_quote_workers()
    writer.close()
    pipeline.close()
    assert len(orders) + pipeline.stats.signals_dropped_stale == 8
    assert all(not t.is_alive() for t in pipeline._quote_workers)


# ---------------------------------------------------------------------------
# dropped_big_signals.jsonl
# ---------------------------------------------------------------------------

def _big_pipeline(tmp_path, monkeypatch, **cfg_kw):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: _ok_quote())
    path = tmp_path / "dropped_big_signals.jsonl"
    config = _cfg(dropped_big_signals_path=path, **cfg_kw)
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    return pipeline, writer, path


def _read(path: Path) -> List[Dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_dropped_big_signal_threshold_reason_counts_and_per_pair_block_dedup(tmp_path, monkeypatch):
    pipeline, writer, path = _big_pipeline(tmp_path, monkeypatch, dropped_big_signal_bps=50.0)
    try:
        big_a = _mk_signal(1000, 80.0, gap=140.0)
        big_b = _mk_signal(1000, 70.0, gap=130.0, pool_exp=POOL_EXP2)  # same pair + block as big_a
        small = _mk_signal(1000, 10.0, gap=49.9)
        other_block = _mk_signal(1001, 80.0, gap=140.0)
        pipeline._note_dropped_signal(big_a, "stale")
        pipeline._note_dropped_signal(big_b, "queue_full")
        pipeline._note_dropped_signal(small, "stale")  # below threshold: ignored entirely
        pipeline._note_dropped_signal(other_block, "coalesced")
    finally:
        pipeline.shutdown_quote_workers()
        writer.close()
        pipeline.close()
    assert pipeline.stats.dropped_big_signals_by_reason == {"stale": 1, "queue_full": 1, "coalesced": 1}
    rows = _read(path)
    assert [(r["block_number"], r["reason"]) for r in rows] == [(1000, "stale"), (1001, "coalesced")]
    assert pipeline.stats.dropped_big_signals_written == 2
    assert rows[0]["pair"] == [WETH_ADDR, USDG_ADDR] and rows[0]["gap_bps"] == 140.0


def test_dropped_big_signal_line_cap_is_hard_but_counts_continue(tmp_path, monkeypatch):
    pipeline, writer, path = _big_pipeline(tmp_path, monkeypatch, dropped_big_signals_max_lines=5)
    try:
        for block in range(2000, 2020):
            pipeline._note_dropped_signal(_mk_signal(block, 80.0, gap=140.0), "stale")
    finally:
        writer.close()
        pipeline.close()
    assert len(_read(path)) == 5
    assert pipeline.stats.dropped_big_signals_written == 5
    assert pipeline.stats.dropped_big_signals_by_reason == {"stale": 20}  # stats keep counting past the cap
    assert len(pipeline._dropped_big_seen) == 5  # bounded memory


def test_dropped_big_signal_counts_without_a_path_and_writes_no_file(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: _ok_quote())
    writer = AtomicRotatingJsonlWriter(tmp_path / "orders.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=_cfg())
    pipeline._note_dropped_signal(_mk_signal(1, 80.0, gap=140.0), "stale")
    writer.close()
    pipeline.close()
    assert pipeline.stats.dropped_big_signals_by_reason == {"stale": 1}
    assert pipeline.stats.dropped_big_signals_written == 0
    assert not (tmp_path / "dropped_big_signals.jsonl").exists()


def test_dropped_big_signals_hooked_into_stale_path_fifo_and_queue_full_and_coalesced(tmp_path, monkeypatch):
    # stale at the quote gate (fifo/sync path shares it)
    pipeline, writer, path = _big_pipeline(tmp_path, monkeypatch, dropped_big_signal_bps=50.0, max_quote_lag_blocks=3)
    pipeline.on_new_head(9000, 0)
    _fire_signal(pipeline, 1000)  # ~500 bps gap, stale
    writer.close()
    pipeline.close()
    assert pipeline.stats.signals_dropped_stale == 1
    assert pipeline.stats.dropped_big_signals_by_reason.get("stale") == 1
    assert [r["reason"] for r in _read(path)] == ["stale"]

    # priority: coalesced + evicted/queue_full
    sub = tmp_path / "p"
    sub.mkdir()
    log: List[float] = []
    started, release = threading.Event(), threading.Event()
    pipeline2, writer2 = _priority_pipeline(
        sub, monkeypatch, maxsize=1, quote=_blocked_quote(log, started, release),
        dropped_big_signals_path=sub / "big.jsonl", dropped_big_signal_bps=50.0,
    )
    try:
        pipeline2._enqueue_priority(_mk_job(_mk_signal(1000, 900.0, gap=990.0)))
        assert started.wait(timeout=5.0)
        pipeline2._enqueue_priority(_mk_job(_mk_signal(1001, 100.0, gap=160.0)))
        pipeline2._enqueue_priority(_mk_job(_mk_signal(1001, 90.0, gap=150.0)))   # coalesced loser
        pipeline2._enqueue_priority(_mk_job(_mk_signal(1002, 300.0, gap=360.0)))  # evicts the 1001 task
    finally:
        release.set()
        pipeline2.shutdown_quote_workers()
        writer2.close()
        pipeline2.close()
    by_reason = pipeline2.stats.dropped_big_signals_by_reason
    assert by_reason == {"coalesced": 1, "queue_full": 1}
    assert pipeline2.stats.signals_coalesced == 1 and pipeline2.stats.queue_evicted_low_priority == 1


def test_fifo_queue_full_feeds_dropped_big_signals(tmp_path, monkeypatch):
    release, started = threading.Event(), threading.Event()

    def blocking(**kw):
        started.set()
        release.wait(timeout=5.0)
        return _ok_quote()

    monkeypatch.setattr(pipeline_mod, "quote_signal", blocking)
    config = _cfg(async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=1, max_quote_lag_blocks=1000,
                  dropped_big_signals_path=tmp_path / "big.jsonl")
    writer = AtomicRotatingJsonlWriter(tmp_path / "o.jsonl")
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=config)
    try:
        pipeline._quote_queue.put_nowait(_mk_job(_mk_signal(2999, 1.0)))
        assert started.wait(timeout=5.0)
        pipeline._quote_queue.put_nowait(_mk_job(_mk_signal(3000, 1.0)))
        _fire_signal(pipeline, 3000)
    finally:
        release.set()
        pipeline.shutdown_quote_workers()
        writer.close()
        pipeline.close()
    assert pipeline.stats.dropped_big_signals_by_reason == {"queue_full": 1}
    assert [r["reason"] for r in _read(tmp_path / "big.jsonl")] == ["queue_full"]


def test_stats_summary_exposes_new_counters(tmp_path, monkeypatch):
    pipeline, writer, _ = _big_pipeline(tmp_path, monkeypatch)
    summary = pipeline.stats_summary()
    writer.close()
    pipeline.close()
    st = summary["stats"]
    for k in ("signals_coalesced", "queue_evicted_low_priority", "dropped_big_signals_by_reason",
              "dropped_big_signals_written"):
        assert k in st


def test_runner_cli_flags_defaults():
    from tools.shadow import runner
    import inspect
    src = inspect.getsource(runner)
    assert '"--quote-scheduler", choices=["fifo", "priority"], default="fifo"' in src
    assert '"--dropped-big-signal-bps", type=float, default=50.0' in src


# ---------------------------------------------------------------------------
# reports: trigger-cluster口径 (reference only; gate decisions unchanged)
# ---------------------------------------------------------------------------

from tools.shadow.sensitivity import (  # noqa: E402
    aggregate_verdicts_by_cluster, compute_sensitivity, load_block_time_table, trigger_cluster_key, trigger_pool_of,
)


def _cl_order(i: int, block: int, trigger: str, counterparty: str, *, trigger_role: str = "cheap",
              direction: int = 1, log_index: int = 7, with_snapshots: bool = True) -> Dict[str, Any]:
    pool_cheap, pool_exp = (trigger, counterparty) if trigger_role == "cheap" else (counterparty, trigger)
    o: Dict[str, Any] = {
        "schema_version": "r16-shadow0/1.0",
        "target_block": block, "detected_at_block": block, "direction": direction,
        "pool_cheap": pool_cheap, "pool_expensive": pool_exp, "venue_cheap": "v2", "venue_expensive": "v2",
        "detected_at_utc": 100.0 + i, "quote_completed_at_utc": 100.5 + (block - 500),
        "lag_blocks_at_quote": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
        "ru_degrade_level_at_detection": 0, "warmup": False,
        "est_net_profit_usd": 10.0, "gas_cost_usd": 1.0, "gas_source": "t",
        "signal_log_index": log_index,
    }
    if with_snapshots:
        trig_snap = {"pool": trigger, "block_number": block, "log_index": log_index}
        other_snap = {"pool": counterparty, "block_number": block, "log_index": log_index - 3}
        o["pool_state_cheap_pre_quote"], o["pool_state_expensive_pre_quote"] = (
            (trig_snap, other_snap) if trigger_role == "cheap" else (other_snap, trig_snap)
        )
    return o


def test_trigger_pool_identification_uses_signal_log_index_and_block():
    o = _cl_order(0, 500, "0xT", "0xA")
    assert trigger_pool_of(o) == ("0xT", "cheap")
    o2 = _cl_order(0, 500, "0xT", "0xA", trigger_role="expensive")
    assert trigger_pool_of(o2) == ("0xT", "expensive")
    # same logIndex but a snapshot from a DIFFERENT block is not the trigger
    o3 = _cl_order(0, 500, "0xT", "0xA")
    o3["pool_state_cheap_pre_quote"]["block_number"] = 499
    assert trigger_pool_of(o3) is None
    assert trigger_pool_of(_cl_order(0, 500, "0xT", "0xA", with_snapshots=False)) is None


def test_trigger_cluster_key_merges_fanout_and_separates_block_direction_role_and_trigger():
    base = [trigger_cluster_key(_cl_order(i, 500, "0xT", f"0xA{i}")) for i in range(6)]
    assert len(set(base)) == 1  # six counterparties, one trigger log -> one cluster
    assert trigger_cluster_key(_cl_order(0, 501, "0xT", "0xA0")) not in base  # other block
    assert trigger_cluster_key(_cl_order(0, 500, "0xU", "0xA0")) not in base  # other trigger pool
    assert trigger_cluster_key(_cl_order(0, 500, "0xT", "0xA0", direction=2)) not in base  # other direction
    assert trigger_cluster_key(_cl_order(0, 500, "0xT", "0xA0", trigger_role="expensive")) not in base
    # unidentifiable trigger degrades to the pair-level event key (never merges more than per-event does)
    a = trigger_cluster_key(_cl_order(0, 500, "0xT", "0xA", with_snapshots=False))
    b = trigger_cluster_key(_cl_order(1, 500, "0xT", "0xB", with_snapshots=False))
    assert a != b


def test_aggregate_verdicts_by_cluster_priority_and_mixed():
    k1, k2 = ("k1",), ("k2",)
    res = aggregate_verdicts_by_cluster([
        {"cluster_key": k1, "verdict": "LOSE"}, {"cluster_key": k1, "verdict": "WIN"},
        {"cluster_key": k2, "verdict": "LOSE"}, {"cluster_key": k2, "verdict": "LOSE"},
    ])
    assert res["total_orders"] == 4 and res["total_trigger_clusters"] == 2
    assert res["per_cluster_counts"] == {"WIN": 1, "LOSE": 1}
    assert res["mixed_verdict_clusters"] == 1


def _closing_for(o: Dict[str, Any]) -> Dict[str, Any]:
    # closing block = target + 2 so the order is a WIN at 30ms (est submit block = target + 1)
    return {"target_block": o["target_block"], "pool_cheap": o["pool_cheap"], "pool_expensive": o["pool_expensive"],
            "detected_at_utc": o["detected_at_utc"], "verdict": "WIN", "closing_block_number": o["target_block"] + 2}


def _multi_fanout_joined():
    """Block 500: one trigger log fans out to 6 counterparties (6 orders,
    6 distinct pool pairs -> 6 per-EVENT groups but 1 cluster). Block 501: 3
    orders from trigger 0xT again (1 cluster) + 1 order triggered by the
    other leg (2nd cluster)."""
    orders = [_cl_order(k, 500, "0xT", f"0xA{k}") for k in range(6)]
    orders += [_cl_order(6 + k, 501, "0xT", f"0xB{k}") for k in range(3)]
    orders.append(_cl_order(9, 501, "0xT", "0xC", trigger_role="expensive"))
    return [(o, _closing_for(o)) for o in orders]


def test_compute_sensitivity_reports_cluster_counts_beside_unchanged_order_and_event_counts():
    joined = _multi_fanout_joined()
    table = load_block_time_table(None)
    for b, t in ((499, 99.0), (500, 100.0), (501, 101.0), (502, 102.0), (503, 103.0)):
        table.record(b, t, source="block_clock")
    run_data = {"joined": joined, "block_time_table": table}
    res = compute_sensitivity(run_data, (30.0,), valid_predicate=lambda o, c: True)["30.0"]
    per_order = sum(res["per_order_valid"].values())
    per_event = sum(res["per_event_valid"].values())
    per_cluster = sum(res["per_cluster_valid"].values())
    assert per_order == 10
    assert per_event == 10  # every order has a distinct pool pair: old event口径 cannot dedupe this fan-out
    assert per_cluster == 3 == res["total_trigger_clusters_valid"]
    assert res["total_trigger_clusters"] == 3
    assert res["per_order_valid"].get("WIN", 0) + res["per_order_valid"].get("LOSE", 0) \
        + res["per_order_valid"].get("TIE", 0) + res["per_order_valid"].get("STILL_OPEN", 0) == 10


def test_daily_report_cluster_summary_and_markdown_section(tmp_path):
    from tools.shadow.daily_report import build_report, compute_trigger_cluster_summary, render_markdown
    from tools.test_shadow_gate_check import _write_session_dir

    joined = _multi_fanout_joined()
    orders = [dict(o, quote_queue_wait_ms=float(10 * n)) for n, (o, _c) in enumerate(joined)]
    closings = [c for _o, c in joined]
    arrivals = [{"block_number": b, "source": "block_clock", "arrival_utc": t}
                for b, t in ((499, 99.0), (500, 100.0), (501, 101.0), (502, 102.0), (503, 103.0))]
    _write_session_dir(tmp_path, orders, closings, arrivals)
    (tmp_path / "run_summary.json").write_text(json.dumps({"stats": {
        "signals_coalesced": 4, "queue_evicted_low_priority": 2, "signals_dropped_queue_full": 5,
        "signals_dropped_stale": 9, "dropped_big_signals_by_reason": {"stale": 3}, "dropped_big_signals_written": 2,
    }}), encoding="utf-8")
    report = build_report(tmp_path)
    tc = report["trigger_cluster"]
    assert tc["orders_level0"] == 10 and tc["trigger_clusters_level0"] == 3
    assert tc["valid_orders_level0"] == 10 and tc["valid_trigger_clusters_level0"] == 3
    assert tc["quote_queue_wait_ms"]["orders_with_wait"] == 10
    assert tc["scheduler_counters"]["signals_coalesced"] == 4
    # the existing per-order figures are untouched by the new口径
    assert report["orders"]["total_orders_level0"] == 10 == tc["orders_level0"]
    md = render_markdown(report)
    assert "触发簇口径" in md and "订单口径" in md and "不参与任何门槛判定" in md
    assert compute_trigger_cluster_summary([], {})["orders_level0"] == 0


def test_gate_check_cluster_reference_is_reference_only_and_gate2_still_reads_event_figures(tmp_path):
    from tools.shadow.gate_check import build_session_report, build_gate_report, compute_trigger_cluster_reference, render_markdown
    from tools.test_shadow_gate_check import _write_session_dir

    joined = _multi_fanout_joined()
    orders = [o for o, _ in joined]
    closings = [c for _o, c in joined]
    arrivals = [{"block_number": b, "source": "block_clock", "arrival_utc": t}
                for b, t in ((499, 99.0), (500, 100.0), (501, 101.0), (502, 102.0), (503, 103.0))]
    _write_session_dir(tmp_path / "s1", orders, closings, arrivals)
    sess = build_session_report(tmp_path / "s1")
    assert sess["complete"] is True
    ref = sess["trigger_cluster_reference"]
    assert ref["reference_only"] is True
    assert ref["orders_in_scope"] == 10 and ref["trigger_clusters_in_scope"] == 3
    assert ref["win_cluster_count"] == 3
    assert ref["win_profit_total_usd"] == 30.0 and ref["gas_cost_total_usd"] == 3.0
    # gate 2's own (decision) inputs keep the old per-event口径: 10 distinct pool pairs -> 10 events
    assert sess["gate2_inputs"]["win_event_count"] == 10
    assert sess["gate2_inputs"]["gas_cost_total_usd"] == 10.0

    report = build_gate_report([tmp_path / "s1"])
    md = render_markdown(report)
    assert "触发簇口径" in md and "不参与任何门槛判定" in md
    assert report["gates"]["2"]["total_win_event_count"] == 10  # decision read the unchanged口径

    # degraded/warmup orders stay out of the cluster reference just like gate 2
    bad = dict(orders[0], warmup=True)
    table = load_block_time_table(None)
    ref2 = compute_trigger_cluster_reference({"joined": [(bad, closings[0])], "block_time_table": table}, valid_only=False)
    assert ref2["orders_in_scope"] == 0


# ---------------------------------------------------------------------------
# fifo regression vs the f38f3cb baseline snapshot
# ---------------------------------------------------------------------------

_FIXTURE_DIR = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "fifo_regression_f38f3cb"
_NEW_ORDER_FIELDS = {"quote_queue_wait_ms", "quote_scheduler", "coalesced_count"}


def _load_scenario():
    import importlib.util
    spec = importlib.util.spec_from_file_location("fifo_regression_scenario", _FIXTURE_DIR / "scenario.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_fifo_matches_f38f3cb_baseline_snapshot_except_new_observation_fields(tmp_path):
    """snapshot.json was generated by running tests/fixtures/fifo_regression_f38f3cb/scenario.py
    against `git archive f38f3cb` (gen_snapshot.sh). The NEW code in default
    (fifo) mode must reproduce every order field and every counter exactly;
    the ONLY allowed difference is the three new observation fields
    quote_queue_wait_ms / quote_scheduler / coalesced_count."""
    snap = json.loads((_FIXTURE_DIR / "snapshot.json").read_text(encoding="utf-8"))
    got = _load_scenario().run(tmp_path)
    for section in ("sync", "async_fifo"):
        assert got[section]["counters"] == snap[section]["counters"], section
        assert len(got[section]["orders"]) == len(snap[section]["orders"]) >= 1, section
        for new_o, base_o in zip(got[section]["orders"], snap[section]["orders"]):
            assert _NEW_ORDER_FIELDS - set(base_o) == _NEW_ORDER_FIELDS  # baseline has none of them
            assert new_o.get("quote_scheduler") == "fifo" and new_o.get("coalesced_count") == 0
            stripped = {k: v for k, v in new_o.items() if k not in _NEW_ORDER_FIELDS}
            assert stripped == base_o, section
    assert got["sync"]["dropped_signals"] == snap["sync"]["dropped_signals"]
    assert all("quote_queue_wait_ms" not in o for o in got["sync"]["orders"])  # sync: no queue
    assert all(o["quote_queue_wait_ms"] >= 0 for o in got["async_fifo"]["orders"])


# ---------------------------------------------------------------------------
# quote_scheduler / coalesced_count recorded
# ---------------------------------------------------------------------------

def test_quote_scheduler_in_stats_summary_run_summary_and_orders(tmp_path, monkeypatch):
    pipeline, writer = _priority_pipeline(tmp_path, monkeypatch)
    try:
        _fire_signal(pipeline, 1000)
        assert _wait_until(lambda: (pipeline.pump_quote_results(), pipeline.stats.shadow_orders_written >= 1)[1])
        summary = pipeline.stats_summary()
    finally:
        pipeline.shutdown_quote_workers()
        writer.close()
        pipeline.close()
    assert summary["quote_scheduler"] == "priority" and summary["stats"]["quote_scheduler"] == "priority"
    assert all(o["quote_scheduler"] == "priority" for o in read_shadow_orders(tmp_path / "orders.jsonl"))


def test_default_orders_and_summary_say_fifo(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: _ok_quote())
    out = tmp_path / "o.jsonl"
    writer = AtomicRotatingJsonlWriter(out)
    pipeline = SignalPipeline(watchlist=WATCHLIST, client=_UnusedClient(), writer=writer, config=_cfg())
    _fire_signal(pipeline, 1000)
    summary = pipeline.stats_summary()
    writer.close()
    pipeline.close()
    assert summary["quote_scheduler"] == "fifo"
    rec = json.loads(out.read_text(encoding="utf-8").splitlines()[0])
    assert rec["quote_scheduler"] == "fifo" and rec["coalesced_count"] == 0


def test_coalesced_count_lands_on_the_quoted_order(tmp_path, monkeypatch):
    log: List[float] = []
    started, release = threading.Event(), threading.Event()
    pipeline, writer = _priority_pipeline(tmp_path, monkeypatch, quote=_blocked_quote(log, started, release))
    try:
        pipeline._enqueue_priority(_mk_job(_mk_signal(1000, 500.0)))
        assert started.wait(timeout=5.0)
        for ex in (10.0, 60.0, 30.0, 70.0, 5.0):  # five same-key signals -> one task, four merged away
            pipeline._enqueue_priority(_mk_job(_mk_signal(1001, ex)))
        release.set()
        assert _wait_until(lambda: len(log) == 2)
        assert _wait_until(lambda: (pipeline.pump_quote_results(), pipeline.stats.shadow_orders_written >= 2)[1])
    finally:
        release.set()
        pipeline.shutdown_quote_workers()
        writer.close()
        pipeline.close()
    by_excess = {o["excess_bps"]: o for o in read_shadow_orders(tmp_path / "orders.jsonl")}
    assert by_excess[70.0]["coalesced_count"] == 4
    assert by_excess[500.0]["coalesced_count"] == 0
    assert pipeline.stats.signals_coalesced == 4


# ---------------------------------------------------------------------------
# aging: stale tasks are purged before queue_full eviction
# ---------------------------------------------------------------------------

def test_priority_full_queue_purges_stale_tasks_first_and_counts_them_stale_not_queue_full(tmp_path, monkeypatch):
    log: List[float] = []
    started, release = threading.Event(), threading.Event()
    signals_path = tmp_path / "signals.jsonl"
    pipeline, writer = _priority_pipeline(
        tmp_path, monkeypatch, maxsize=2, quote=_blocked_quote(log, started, release),
        max_quote_lag_blocks=3, signals_jsonl_path=signals_path,
    )
    try:
        pipeline.on_new_head(1000, 0)
        pipeline._enqueue_priority(_mk_job(_mk_signal(1000, 900.0)))
        assert started.wait(timeout=5.0)  # worker busy
        # two pending tasks; by the time we enqueue the third, both are aged out
        pipeline._enqueue_priority(_mk_job(_mk_signal(999, 50.0)))
        pipeline._enqueue_priority(_mk_job(_mk_signal(998, 40.0)))
        pipeline.on_new_head(1010, 0)  # head 1010, max lag 3 -> blocks < 1007 are stale
        pipeline._enqueue_priority(_mk_job(_mk_signal(1010, 1.0)))  # LOWEST excess of all, yet must be admitted
        assert pipeline.stats.signals_dropped_stale == 2
        assert pipeline.stats.signals_dropped_queue_full == 0
        assert pipeline.stats.queue_evicted_low_priority == 0
        assert pipeline._quote_queue.qsize() == 1
        release.set()
        assert _wait_until(lambda: len(log) == 2)
    finally:
        release.set()
        pipeline.shutdown_quote_workers()
        writer.close()
        pipeline.close()
    assert log == [900.0, 1.0]  # the stale tasks never reached quote_signal
    recs = [json.loads(x) for x in signals_path.read_text(encoding="utf-8").splitlines()]
    assert [r["status"] for r in recs] == ["DROPPED_STALE", "DROPPED_STALE"]
    assert all(r["lag_blocks_at_quote"] > 3 for r in recs)


def test_priority_full_queue_with_no_stale_tasks_still_evicts_by_priority(tmp_path, monkeypatch):
    log: List[float] = []
    started, release = threading.Event(), threading.Event()
    pipeline, writer = _priority_pipeline(
        tmp_path, monkeypatch, maxsize=1, quote=_blocked_quote(log, started, release), max_quote_lag_blocks=3,
    )
    try:
        pipeline.on_new_head(1000, 0)
        pipeline._enqueue_priority(_mk_job(_mk_signal(1000, 900.0)))
        assert started.wait(timeout=5.0)
        pipeline._enqueue_priority(_mk_job(_mk_signal(1000, 10.0, pool_exp=POOL_EXP2)))
        pipeline._enqueue_priority(_mk_job(_mk_signal(1000, 20.0)))  # fresh queue: priority eviction, not stale
        assert pipeline.stats.signals_dropped_stale == 0
        assert pipeline.stats.signals_dropped_queue_full == 1 and pipeline.stats.queue_evicted_low_priority == 1
    finally:
        release.set()
        pipeline.shutdown_quote_workers()
        writer.close()
        pipeline.close()


def test_pq_offer_stale_purge_is_queue_level_and_respects_boundary():
    q = _PriorityQuoteQueue(maxsize=2)
    old1 = _mk_job(_mk_signal(10, 5.0)); q.offer("a", 5.0, old1)
    fresh = _mk_job(_mk_signal(20, 6.0)); q.offer("b", 6.0, fresh)
    new = _mk_job(_mk_signal(21, 1.0, pool_exp=POOL_EXP2))
    queued, victims = q.offer("c", 1.0, new, stale_below_block=20)  # block < 20 is stale; 20 is not
    assert queued and victims == [(old1, "stale")]
    assert q.qsize() == 2


# ---------------------------------------------------------------------------
# dropped_big_signals: boundary, lazy file, batched flush
# ---------------------------------------------------------------------------

def test_dropped_big_signal_boundary_gap_equal_to_threshold_counts(tmp_path, monkeypatch):
    pipeline, writer, path = _big_pipeline(tmp_path, monkeypatch, dropped_big_signal_bps=50.0)
    try:
        pipeline._note_dropped_signal(_mk_signal(1, 10.0, gap=50.0), "stale")            # == threshold: counts
        pipeline._note_dropped_signal(_mk_signal(2, 10.0, gap=49.999999), "stale")       # just below: ignored
        pipeline._note_dropped_signal(_mk_signal(3, 10.0, gap=50.000001), "queue_full")  # just above: counts
    finally:
        writer.close()
        pipeline.close()
    assert pipeline.stats.dropped_big_signals_by_reason == {"stale": 1, "queue_full": 1}
    assert [r["block_number"] for r in _read(path)] == [1, 3]


def test_dropped_big_signals_file_not_created_until_first_line(tmp_path, monkeypatch):
    pipeline, writer, path = _big_pipeline(tmp_path, monkeypatch)
    pipeline._note_dropped_signal(_mk_signal(1, 1.0, gap=10.0), "stale")  # below threshold
    assert not path.exists()
    pipeline.stats_summary()
    writer.close()
    pipeline.close()
    assert not path.exists()  # zero lines -> no empty file, in any scheduler mode


def test_dropped_big_signals_flush_is_batched_not_per_line(tmp_path, monkeypatch):
    pipeline, writer, path = _big_pipeline(tmp_path, monkeypatch)
    try:
        for block in range(3000, 3010):
            pipeline._note_dropped_signal(_mk_signal(block, 80.0, gap=140.0), "stale")
        # 10 lines written into the buffer, none forced out yet (limits: 100 lines / 2 s)
        assert pipeline._dropped_big_unflushed == 10
        assert pipeline.stats.dropped_big_signals_written == 10
        pipeline.stats_summary()  # snapshot/summary flushes
        assert pipeline._dropped_big_unflushed == 0 and len(_read(path)) == 10
        for block in range(4000, 4100):  # the 100-line batch limit triggers a flush by itself
            pipeline._note_dropped_signal(_mk_signal(block, 80.0, gap=140.0), "stale")
        assert pipeline._dropped_big_unflushed < 100
    finally:
        writer.close()
        pipeline.close()
    assert len(_read(path)) == 110  # close() flushes the tail


def test_dropped_big_signals_time_based_flush(tmp_path, monkeypatch):
    pipeline, writer, path = _big_pipeline(tmp_path, monkeypatch)
    try:
        pipeline._note_dropped_signal(_mk_signal(1, 80.0, gap=140.0), "stale")
        assert pipeline._dropped_big_unflushed == 1
        pipeline._dropped_big_last_flush -= 3.0  # pretend 3 s passed since the last flush
        pipeline._note_dropped_signal(_mk_signal(2, 80.0, gap=140.0), "stale")
        assert pipeline._dropped_big_unflushed == 0 and len(_read(path)) == 2
    finally:
        writer.close()
        pipeline.close()


# ---------------------------------------------------------------------------
# reports: scheduler stratification, mixed -> warning / UNKNOWN, never pooled
# ---------------------------------------------------------------------------

def _sched_session(dir_: Path, modes: List[str], n_per_mode: int = 2, run_summary_mode: Any = "auto"):
    """A session dir whose orders carry the given quote_scheduler values."""
    from tools.test_shadow_gate_check import _write_session_dir
    orders, closings = [], []
    for mi, mode in enumerate(modes):
        for k in range(n_per_mode):
            i = mi * 100 + k
            o = _cl_order(i, 500 + 10 * mi + k, "0xT", f"0xA{i}")
            o["quote_scheduler"] = mode
            o["detected_at_utc"] = 100.0 + i
            orders.append(o)
            closings.append(_closing_for(o))
    arrivals = [{"block_number": b, "source": "block_clock", "arrival_utc": 99.0 + (b - 499)}
                for b in range(499, 530)]
    _write_session_dir(dir_, orders, closings, arrivals)
    stats = {"quote_scheduler": modes[0]} if run_summary_mode == "auto" else {}
    summary = {"stats": stats}
    if run_summary_mode == "auto":
        summary["quote_scheduler"] = modes[0]
    (dir_ / "run_summary.json").write_text(json.dumps(summary), encoding="utf-8")


def test_daily_report_single_mode_states_scheduler_and_comparability_note(tmp_path):
    from tools.shadow.daily_report import build_report, render_markdown
    _sched_session(tmp_path, ["priority"])
    rep = build_report(tmp_path)
    assert rep["quote_scheduler"]["mode"] == "priority" and rep["quote_scheduler"]["mixed"] is False
    md = render_markdown(rep)
    assert "quote_scheduler" in md and "不能直接比较或合并" in md and "coalesced_count" in md
    assert "口径：stats 按**信号**计数" in md or "口径：stats 按" in md


def test_daily_report_mixed_modes_warns_and_never_pools(tmp_path):
    from tools.shadow.daily_report import build_report, render_markdown
    _sched_session(tmp_path, ["fifo", "priority"], run_summary_mode=None)
    rep = build_report(tmp_path)
    assert rep["mixed_quote_scheduler"] is True and "MIXED" in rep["quote_scheduler"]["warning"]
    assert "orders" not in rep and "sensitivity" not in rep  # no pooled headline exists
    assert set(rep["by_scheduler"]) == {"fifo", "priority"}
    for mode, sub in rep["by_scheduler"].items():
        assert sub["orders"]["total_orders"] == 2 and sub["quote_scheduler"]["mode"] == mode
    md = render_markdown(rep)
    assert "WARNING" in md and "quote_scheduler = fifo" in md and "quote_scheduler = priority" in md


def test_missing_quote_scheduler_on_old_orders_counts_as_fifo(tmp_path):
    from tools.shadow.daily_report import build_report
    from tools.test_shadow_gate_check import _write_session_dir
    o = _cl_order(0, 500, "0xT", "0xA0")
    assert "quote_scheduler" not in o
    _write_session_dir(tmp_path, [o], [_closing_for(o)], [{"block_number": 500, "source": "block_clock", "arrival_utc": 100.0}])
    rep = build_report(tmp_path)
    assert rep["quote_scheduler"]["mode"] == "fifo" and rep["quote_scheduler"]["order_counts"] == {"fifo": 1}


def test_sensitivity_mixed_modes_reports_per_mode_only(tmp_path):
    from tools.shadow.sensitivity import render_markdown_for_report, run_sensitivity
    _sched_session(tmp_path, ["fifo", "priority"], run_summary_mode=None)
    report, run_data = run_sensitivity(tmp_path, (30.0,))
    assert report["quote_scheduler"]["mixed"] is True
    assert report["submit_latency_ms_results"] == {} and set(report["by_scheduler"]) == {"fifo", "priority"}
    md = render_markdown_for_report(tmp_path, run_data, report)
    assert "WARNING" in md and "quote_scheduler = priority" in md
    # single mode: unchanged shape, plus the scheduler line
    single = tmp_path / "one"
    _sched_session(single, ["fifo"])
    rep1, _ = run_sensitivity(single, (30.0,))
    assert rep1["quote_scheduler"]["mode"] == "fifo" and "30.0" in rep1["submit_latency_ms_results"]


def test_gate_check_single_mode_sessions_are_judged_normally(tmp_path):
    from tools.shadow.gate_check import build_gate_report
    _sched_session(tmp_path / "s1", ["priority"])
    report = build_gate_report([tmp_path / "s1"])
    assert report["quote_scheduler_modes"] == ["priority"] and report["quote_scheduler_gate_block"] is None
    assert "quote_scheduler" not in str(report["gates"]["1"].get("note"))  # not blocked by the scheduler rule


def test_gate_check_mixed_session_makes_gates_unknown_with_reason(tmp_path):
    from tools.shadow.gate_check import build_gate_report, render_markdown
    _sched_session(tmp_path / "s1", ["fifo", "priority"], run_summary_mode=None)
    report = build_gate_report([tmp_path / "s1"])
    assert report["decision"] == "NO-GO"
    for g in ("1", "2", "3"):
        assert report["gates"][g]["verdict"] == "UNKNOWN"
        assert "quote_scheduler" in report["gates"][g]["note"]
    md = render_markdown(report)
    assert "UNKNOWN" in md and "不能直接比较或合并" in md


def test_gate_check_sessions_of_different_modes_are_not_pooled(tmp_path):
    from tools.shadow.gate_check import build_gate_report
    _sched_session(tmp_path / "s1", ["fifo"])
    _sched_session(tmp_path / "s2", ["priority"])
    report = build_gate_report([tmp_path / "s1", tmp_path / "s2"])
    assert report["quote_scheduler_modes"] == ["fifo", "priority"]
    assert {report["gates"][g]["verdict"] for g in ("1", "2", "3")} == {"UNKNOWN"}
    assert "different quote_scheduler modes" in report["quote_scheduler_gate_block"]
