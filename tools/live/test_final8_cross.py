"""Cross-feature integration tests for r20/engine-final8:
1. unified + ramses venues enabled simultaneously:
   - Single subscription topics0 contains V2/V3/V4 topics and RAMSES_FEE_ADJUSTMENT_TOPIC
   - FeeAdjustment event properly updates on-chain fee
2. Genuine cross: late-log x await-head=event x hook (m2):
   - Engine live window + late_log_invalidation=on + await_head_mode=event
   - Condition wait entered and released by feed thread via engine on_new_head hook
   - Late log injected during await-head drops order without sending; control without late log sends normally
"""
import threading
import time
from pathlib import Path
from typing import Any, List
import pytest

from tools.shadow.runner import (
    configure_feed_subscriptions,
    SUBSCRIBE_TOPICS_V2V3,
    SUBSCRIBE_TOPICS_V4,
)
from tools.shadow.local_state import (
    RAMSES_FEE_ADJUSTMENT_TOPIC,
)
from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS
from tools.shadow.test_onchain_fee import (
    POOL_RAMSES,
    FeeChain,
    _boot,
    _close,
    _fee_adj_log,
    _models,
    _wl,
)
from tools.live.test_engine import EE, journal, mk_order, oid_of, order_dict, timing, real_sleep
from tools.live._live_run_test_support import L2_HEAD, POOL_A, POOL_B


def test_cross_unified_and_ramses_venues(tmp_path: Path) -> None:
    """Unified v4 subscription + ramses fee venues:
    - Unique subscription topics0 contains V2/V3/V4 swap events and FeeAdjustment topic
    - No split v4 filters created
    - FeeAdjustment log properly updates fee on initialized window
    """
    v4_pools = ["0x" + "a1" * 32, "0x" + "b2" * 32]
    mgr, topics, filters, count = configure_feed_subscriptions(
        ws_v4_subscription="unified",
        v4_pool_ids=v4_pools,
        quote_mode="local2",
        local_prescreen="off",
        v3_onchain_fee_venues=frozenset({"ramses_v3"}),
    )

    # 1. Feed subscription checks
    assert mgr == V4_POOL_MANAGER_ADDRESS
    assert filters == []
    assert RAMSES_FEE_ADJUSTMENT_TOPIC in topics
    for t in SUBSCRIBE_TOPICS_V2V3:
        assert t in topics
    for t in SUBSCRIBE_TOPICS_V4:
        assert t in topics

    # 2. Fee adjustment event updates fee in pipeline
    chain = FeeChain({POOL_RAMSES: 1000}, v3=_models())
    pipe, win = _boot(tmp_path, chain, _wl())
    try:
        assert win.pinned_block == 200
        assert win.onchain_fee_pips == 1000

        # FeedAdjustment log at block 205 (> pinned_block 200)
        adj_log = _fee_adj_log(POOL_RAMSES, old_fee=1000, new_fee=1800, block=205, log_index=1)
        res = pipe.handle_log(adj_log, time.monotonic_ns())
        assert res == []
        assert win.onchain_fee_pips == 1800
        assert win.fee_source == "fee_event"
        assert pipe.stats.v3_fee_events_applied == 1
    finally:
        _close(pipe)


# --------------------------------------------------------------------------- C. genuine cross: late-log x await-head=event x hook (m2)
def _cross(tmp_path, monkeypatch, inject_late_log: bool):
    ee = EE(tmp_path, monkeypatch)
    eng = ee.live(stage="window", late_log_invalidation="on", await_head_mode="event", v2_guard_replaces_gate="on", executor_version="v2",
                  max_head_wait_ms=3000, head_poll_ms=1000)
    r = eng.runner
    node = ee.node
    quote_blk = L2_HEAD + 2
    tracker = eng.late_log_tracker

    class Pipe:
        def __init__(self):
            self.feed_head = L2_HEAD
            self.late_log_tracker = object()  # engine.on_started must replace it with ITS tracker (single owner)

        def current_feed_head(self):
            return self.feed_head

        def on_new_head(self, n, ns):
            # what SignalPipeline.handle_log does for a late log of a leg pool, running on the feed thread BEFORE feed_head advances
            if inject_late_log:
                self.late_log_tracker.on_log(LEG, quote_blk, 0)
            self.feed_head = n

    LEG = "0x" + "33" * 20
    pipe = Pipe()
    eng.on_started(pipe, None)
    assert pipe.late_log_tracker is tracker, "engine must hand its single tracker to the pipeline"
    waits: List[float] = []
    orig_wait = r._head_cond.wait

    class CondSpy:
        def __init__(self, c):
            self.c = c

        def __enter__(self):
            return self.c.__enter__()

        def __exit__(self, *a):
            return self.c.__exit__(*a)

        def wait(self, timeout=None):
            waits.append(timeout)
            return self.c.wait(timeout)

        def notify_all(self):
            return self.c.notify_all()

    r._head_cond = CondSpy(r._head_cond)
    guards = [{"pool": POOL_A, "kind": "v3", "value": 10**18, "block": 77000000, "log_index": 1},
              {"pool": POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2}]
    o = mk_order(1, detected_at_block=quote_blk, quote_block_number_used=quote_blk, guard_observed=guards)
    oid = oid_of(o)
    tracker.register_order(oid, quote_blk, o.signal_log_index or 68, {LEG})
    d = order_dict(o)
    d["_engine_timing"] = timing()
    node.block = L2_HEAD  # RPC head behind the quote block: only the feed (hook) can release the wait

    def feed():
        real_sleep(0.3)
        pipe.on_new_head(quote_blk, time.monotonic_ns())
        node.block = quote_blk

    th = threading.Thread(target=feed)
    th.start()
    t0 = time.perf_counter()
    eng._dispatch(d)
    el = time.perf_counter() - t0
    th.join()
    rows = journal(eng)
    return ee, eng, r, rows, waits, el


def test_C_cross_late_log_x_event_wait_x_hook_drops_without_send(tmp_path, monkeypatch):
    ee, eng, r, rows, waits, el = _cross(tmp_path, monkeypatch, inject_late_log=True)
    try:
        assert waits, "the event-mode condition wait was never entered: not a cross test"
        assert el < 2.5, f"the wait was not released by the hook notify (took {el:.2f}s)"
        assert any(x.get("outcome") == "dropped_late_log" for x in rows), rows
        assert r.m.sent == 0 and r.governor.state.pending_orders == {} and r.ledger.in_flight() == []
        assert not r.stopped
    finally:
        ee.shutdown_all()


def test_C_control_same_flow_without_late_log_sends(tmp_path, monkeypatch):
    ee, eng, r, rows, waits, el = _cross(tmp_path / "ctl", monkeypatch, inject_late_log=False)
    try:
        assert waits and el < 2.5
        assert r.m.sent == 1, rows
        assert not any(x.get("outcome") == "dropped_late_log" for x in rows)
    finally:
        ee.shutdown_all()
