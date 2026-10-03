"""Cross-feature integration tests for r20/engine-final8:
1. unified + ramses venues enabled simultaneously:
   - Single subscription topics0 contains V2/V3/V4 topics and RAMSES_FEE_ADJUSTMENT_TOPIC
   - FeeAdjustment event properly updates on-chain fee
2. late-log-invalidation on + latency-guardrails await-head event on enabled simultaneously:
   - Real Engine dispatch path does not crash
   - Late log invalidation journals dropped_late_log and releases reservations
"""
import time
from pathlib import Path
from unittest.mock import MagicMock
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
from tools.live.test_engine import EE, journal, mk_order, oid_of, order_dict, timing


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


def test_cross_late_log_invalidation_and_latency_guardrails_await_head_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simultaneously enable late-log-invalidation=on and await-head-mode=event:
    - Engine initializes both subsystems cleanly
    - Engine on_new_head hooks trigger without error
    - Late log at send_raw correctly invalidates order, releases reservations, and does not crash
    """
    ee = EE(tmp_path, monkeypatch)
    eng = ee.live(
        stage="window",
        late_log_invalidation="on",
        await_head_mode="event",
        v2_guard_replaces_gate="on",
        executor_version="v2",
    )
    try:
        r = eng.runner
        assert r.cfg.await_head_mode == "event"
        assert eng.late_log_tracker.enabled

        sub = r.submitter._sub
        assert sub.pre_send_hook is not None

        v3_addr = "0x" + "33" * 20
        from tools.live._live_run_test_support import POOL_A, POOL_B
        guards = [
            {"pool": POOL_A, "kind": "v3", "value": 10**18, "block": 77000000, "log_index": 1},
            {"pool": POOL_B, "kind": "v3", "value": 2 * 10**18, "block": 77000000, "log_index": 2},
        ]
        o = mk_order(1, guard_observed=guards)
        oid = oid_of(o)
        qb = o.quote_block_number_used or o.detected_at_block
        eng.late_log_tracker.register_order(oid, qb, o.signal_log_index or 68, {v3_addr})

        orig = sub.on_before_send_raw

        def inject(order_id: str, signed: any) -> None:
            # Inject late log to trigger invalidation during pre_send_hook
            eng.late_log_tracker.on_log(v3_addr, qb, 0)
            if orig:
                orig(order_id, signed)

        sub.on_before_send_raw = inject

        d = order_dict(o)
        d["_engine_timing"] = timing()

        # Dispatch order - should be invalidated without crashing
        eng._dispatch(d)

        rows = journal(eng)
        assert any(row.get("outcome") == "dropped_late_log" for row in rows)
        assert not r.stopped, f"runner unexpectedly stopped: {r.stop_reason}"
        assert r.governor.state.pending_orders == {}
        assert r.ledger.in_flight() == []
        assert sub.in_flight is None
        assert r.m.sent == 0

        # Verify next valid order succeeds normally under event await-head mode
        sub.on_before_send_raw = None
        o2 = mk_order(2, guard_observed=guards)
        d2 = order_dict(o2)
        d2["_engine_timing"] = timing()
        eng._dispatch(d2)

        assert r.m.sent == 1
        assert len(ee.send.payloads) == 1
    finally:
        ee.shutdown_all()
