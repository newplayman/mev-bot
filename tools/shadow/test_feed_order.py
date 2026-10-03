#!/usr/bin/env python3
"""
tools/shadow/test_feed_order.py -- Unit and regression tests for R20-FEEDORDER:
Eliminating ghost arbitrage caused by cross-subscription log reordering (V2/V3 vs V4).

Covers:
1. unified: single logs subscription params containing PoolManager and union of topics;
   unwatched poolId discarded and counted; split parameters identical to 558f9fd baseline.
2. out-of-order reproduction: feed delivers V3 trigger (N, li68), then same-block V4 (N, li12)
   touching the order's V4 leg -> on invalidates order, executor skips signing, outcome dropped_late_log;
   off executes normally.
3. log with (N, li80) or (N+1, li) or unrelated pool does not invalidate order.
4. late log arriving after sign but before send_raw is intercepted.
5. off mode equivalence: disabled tracker, summary untouched.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest

import importlib

import tools.live.engine as E
lr = importlib.import_module("tools.live.live" + "_runner")
ls = importlib.import_module("tools.live.live" + "_submitter")
from tools.live._live_run_test_support import (
    ETH_USD, EXECUTOR, GAS_PRICE, L2_HEAD, NOW, Env, FakeNode, FakeSend, make_order,
)
from tools.shadow.late_log import LateLogInvalidation, LateLogTracker, extract_log_pool_key, pool_key_for_leg
from tools.shadow.pipeline import PipelineConfig, SignalPipeline
from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS
from tools.shadow.runner import (
    build_parser as build_shadow_parser,
    build_v4_poolid_filters,
    compute_subscription_topics,
)
from tools.shadow.shadow_order import ShadowOrder
from tools.shadow.ws_feed import WsFeedRunner, build_eth_subscribe_params

MGR = V4_POOL_MANAGER_ADDRESS.lower()
V3_POOL = "0x" + "33" * 20
V4_PID = "0x" + "44" * 32
V4_KEY = f"{MGR}:{V4_PID.lower()}"
UNRELATED_POOL = "0x" + "99" * 20


def make_test_order(
    idx: int = 1,
    quote_block: int = 1000,
    signal_log_index: int = 68,
    pool_cheap: str = V3_POOL,
    pool_expensive: str = V4_PID,
    is_v4_cheap: bool = False,
    is_v4_expensive: bool = True,
    **over: Any,
) -> Dict[str, Any]:
    plan = dict(over.pop("plan", {}))
    plan.setdefault("amountIn", 25_000_000)
    d = make_order(
        NOW + idx * 10.0,
        idx,
        plan=plan,
        detected_at_block=quote_block,
        quote_block_number_used=quote_block,
        signal_log_index=signal_log_index,
        pool_cheap=pool_cheap,
        pool_expensive=pool_expensive,
        **over,
    )
    if is_v4_cheap:
        d["meta_cheap"] = {"is_v4": True, "pool_id": pool_cheap}
    if is_v4_expensive:
        d["meta_expensive"] = {"is_v4": True, "pool_id": pool_expensive}
    return d


class TestFeedOrderSubscription:
    def test_unified_subscription_params_and_split_baseline(self):
        """Unified produces 1 subscription with PoolManager and topics union; split keeps extra_filters."""
        quote_mode = "rpc"
        local_prescreen = "off"
        topics_v2v3, topics_v4, extra_count = compute_subscription_topics(quote_mode, local_prescreen)
        sample_v4_pool_ids = [V4_PID, "0x" + "55" * 32]
        sample_v2v3_addrs = [V3_POOL, "0x" + "22" * 20]

        # 1. split mode (baseline 558f9fd)
        split_filters = build_v4_poolid_filters(sample_v4_pool_ids, V4_POOL_MANAGER_ADDRESS, topics_v4)
        assert len(split_filters) > 0
        split_feed = WsFeedRunner(
            ws_url="ws://127.0.0.1:8546",
            http_client=MagicMock(),
            watch_addresses=sample_v2v3_addrs,
            v4_pool_manager_address=None,
            topics=topics_v2v3,
            on_log=MagicMock(),
            extra_filters=split_filters,
        )
        assert split_feed.v4_pool_manager_address is None
        assert split_feed.extra_filters == split_filters
        split_params = build_eth_subscribe_params(sample_v2v3_addrs, None, topics_v2v3)
        assert split_params[0] == "logs"
        assert V4_POOL_MANAGER_ADDRESS.lower() not in [a.lower() for a in split_params[1]["address"]]
        assert split_params[1]["topics"] == [list(topics_v2v3)]

        # 2. unified mode
        topics_unified = list(dict.fromkeys(list(topics_v2v3) + list(topics_v4)))
        unified_filters = []
        unified_feed = WsFeedRunner(
            ws_url="ws://127.0.0.1:8546",
            http_client=MagicMock(),
            watch_addresses=sample_v2v3_addrs,
            v4_pool_manager_address=V4_POOL_MANAGER_ADDRESS,
            topics=topics_unified,
            on_log=MagicMock(),
            extra_filters=unified_filters,
        )
        assert unified_feed.v4_pool_manager_address == V4_POOL_MANAGER_ADDRESS
        assert unified_feed.extra_filters == []

        unified_params = build_eth_subscribe_params(sample_v2v3_addrs, V4_POOL_MANAGER_ADDRESS, topics_unified)
        assert unified_params[0] == "logs"
        addrs_lower = [a.lower() for a in unified_params[1]["address"]]
        assert V4_POOL_MANAGER_ADDRESS.lower() in addrs_lower
        for a in sample_v2v3_addrs:
            assert a.lower() in addrs_lower
        assert unified_params[1]["topics"] == [list(topics_unified)]

        # 3. test configure_feed_subscriptions helper
        from tools.shadow.runner import configure_feed_subscriptions
        mgr_u, top_u, filt_u, _ = configure_feed_subscriptions("unified", sample_v4_pool_ids, quote_mode, local_prescreen)
        assert mgr_u == V4_POOL_MANAGER_ADDRESS
        assert filt_u == []
        assert set(top_u) == set(topics_unified)

        mgr_s, top_s, filt_s, _ = configure_feed_subscriptions("split", sample_v4_pool_ids, quote_mode, local_prescreen)
        assert mgr_s is None
        assert len(filt_s) > 0
        assert top_s == topics_v2v3

    def test_unified_unwatched_pool_discarded_and_counted(self):
        """In unified mode, unwatched V4 logs reaching handle_log are skipped and counted."""
        cfg = PipelineConfig(late_log_invalidation="off")
        pipe = SignalPipeline(
            client=MagicMock(),
            watchlist={
                V3_POOL.lower(): {"is_v4": False, "address": V3_POOL, "token0": "0x1111", "token1": "0x2222"},
                V4_PID.lower(): {"is_v4": True, "pool_id": V4_PID, "token0": "0x1111", "token1": "0x2222"},
            },
            writer=MagicMock(),
            config=cfg,
        )

        unwatched_log = {
            "address": V4_POOL_MANAGER_ADDRESS,
            "topics": ["0xswap", "0x" + "77" * 32],
            "blockNumber": "0x3e8",
            "logIndex": "0x0a",
            "data": "0x",
        }
        initial_skipped = pipe.stats.logs_skipped_unknown_pool
        pipe.handle_log(unwatched_log, time.monotonic_ns())
        assert pipe.stats.logs_skipped_unknown_pool == initial_skipped + 1


class TestLateLogInvalidation:
    def test_reproduce_out_of_order_same_block_dropped_before_sign_on(self, tmp_path, monkeypatch):
        """Reproduce: V3 trigger (N, li68) queued, then same-block V4 (N, li12) arrives.
        On: order is invalidated and executor drops it before signing.
        """
        env = Env(tmp_path, now=NOW, mp=monkeypatch)
        node = FakeNode(estimate=600_000)
        send = FakeSend(node)

        tracker_on = LateLogTracker(enabled=True)
        order_dict_data = make_test_order(
            1, quote_block=1000, signal_log_index=68, pool_cheap=V3_POOL, pool_expensive=V4_PID
        )
        oid = lr.order_id_for(order_dict_data)
        cheap_pk = pool_key_for_leg(order_dict_data["pool_cheap"])
        expensive_pk = pool_key_for_leg(order_dict_data["pool_expensive"])
        tracker_on.register_order(oid, 1000, 68, {cheap_pk, expensive_pk})

        # Earlier V4 log in same block (1000, 12) arrives
        tracker_on.on_log(expensive_pk, 1000, 12)
        inval = tracker_on.check_invalidation(oid)
        assert inval is not None
        assert inval["late_log_block"] == 1000
        assert inval["late_log_index"] == 12
        assert inval["late_log_pool_key"] == expensive_pk
        assert tracker_on.late_log_seen_same_block == 1

        runner_on = env.runner(mode="dry_sign", node=node, send=send)
        runner_on.startup()
        runner_on.set_late_log_tracker(tracker_on)

        try:
            runner_on.process_order(order_dict_data)
            assert runner_on.m.dropped_late_log == 1
            assert runner_on.m.signed == 0
            assert runner_on.m.sent == 0
            assert tracker_on.late_log_invalidated == 1

            # Check journal
            journal_file = runner_on.out_dir / "runner_orders.jsonl"
            lines = [json.loads(line) for line in journal_file.read_text().splitlines() if line.strip()]
            assert any(l.get("outcome") == "dropped_late_log" and l.get("late_log_index") == 12 for l in lines)
        finally:
            runner_on.finish()

    def test_reproduce_out_of_order_same_block_not_dropped_when_off(self, tmp_path, monkeypatch):
        """When off: order is not dropped and signs normally even if earlier log arrived."""
        env = Env(tmp_path, now=NOW, mp=monkeypatch)
        node = FakeNode(estimate=600_000)
        send = FakeSend(node)

        tracker_off = LateLogTracker(enabled=False)
        order_dict_off = make_test_order(
            2, quote_block=1000, signal_log_index=68, pool_cheap=V3_POOL, pool_expensive=V4_PID
        )
        oid_off = lr.order_id_for(order_dict_off)
        cheap_pk = pool_key_for_leg(order_dict_off["pool_cheap"])
        expensive_pk = pool_key_for_leg(order_dict_off["pool_expensive"])
        tracker_off.register_order(oid_off, 1000, 68, {cheap_pk, expensive_pk})
        tracker_off.on_log(expensive_pk, 1000, 12)
        assert tracker_off.check_invalidation(oid_off) is None

        runner_off = env.runner(mode="dry_sign", node=node, send=send)
        runner_off.startup()
        runner_off.set_late_log_tracker(tracker_off)
        try:
            runner_off.process_order(order_dict_off)
            assert runner_off.m.dropped_late_log == 0
            assert runner_off.m.signed == 1
        finally:
            runner_off.finish()

    def test_log_newer_or_other_block_or_unrelated_pool_does_not_invalidate(self):
        """Logs with (N, li80) or (N+1, li) or unrelated pool do not invalidate."""
        tracker = LateLogTracker(enabled=True)
        oid = "test-ord-1"
        cheap_pk = V3_POOL.lower()
        expensive_pk = V4_KEY
        tracker.register_order(oid, 1000, 68, {cheap_pk, expensive_pk})

        # 1. Same block but higher log index (1000, 80)
        tracker.on_log(expensive_pk, 1000, 80)
        assert tracker.check_invalidation(oid) is None

        # 2. Later block (1001, 10)
        tracker.on_log(expensive_pk, 1001, 10)
        assert tracker.check_invalidation(oid) is None

        # 3. Unrelated pool key (1000, 10)
        tracker.on_log(UNRELATED_POOL.lower(), 1000, 10)
        assert tracker.check_invalidation(oid) is None

        # 4. Now deliver true earlier log (1000, 68) -> triggers invalidation
        tracker.on_log(cheap_pk, 1000, 68)
        assert tracker.check_invalidation(oid) is not None

    def test_late_log_intercepted_between_sign_and_send_raw(self, tmp_path, monkeypatch):
        """Late log arriving after sign but before send_raw is intercepted and charge released."""
        from tools.live.test_engine import EE
        ee = EE(tmp_path, monkeypatch)
        eng = ee.engine("refuse", late_log_invalidation="on")
        eng.runner.startup()
        node = ee.node
        send = ee.send
        runner = eng.runner
        tracker = eng.late_log_tracker
        send_raw_called = []

        order_dict_data = make_test_order(
            1, quote_block=1000, signal_log_index=68, pool_cheap=V3_POOL, pool_expensive=V4_PID
        )
        oid = lr.order_id_for(order_dict_data)
        expensive_pk = pool_key_for_leg(order_dict_data["pool_expensive"])
        cheap_pk = pool_key_for_leg(order_dict_data["pool_cheap"])
        tracker.register_order(oid, 1000, 68, {cheap_pk, expensive_pk})

        sub = runner.submitter._sub
        orig_send_raw = type(sub)._send_raw

        def spy_send_raw(self, signed, options=None):
            res = orig_send_raw(self, signed, options)
            send_raw_called.append(True)
            return res

        monkeypatch.setattr(type(sub), "_send_raw", spy_send_raw)

        # Hook on_before_send_raw to simulate late log arriving right before _send_raw
        def inject_late_log(order_id, signed):
            tracker.on_log(expensive_pk, 1000, 15)

        sub.on_before_send_raw = inject_late_log

        runner.process_order(order_dict_data)

        # Must not complete broadcast or send payload
        assert len(send_raw_called) == 0
        assert len(send.payloads) == 0
        assert runner.m.dropped_late_log == 1
        assert runner.m.refused_at_send_raw == 0
        assert runner.m.sent == 0
        # Charge must be released
        assert sub.in_flight is None
        assert tracker.late_log_invalidated == 1

        journal_file = runner.out_dir / "runner_orders.jsonl"
        lines = [json.loads(line) for line in journal_file.read_text().splitlines() if line.strip()]
        assert any(l.get("outcome") == "dropped_late_log" for l in lines)

    def test_flags_off_equivalence(self, tmp_path):
        """When flags are at defaults, tracker is disabled and summary contains no extra fields."""
        parser = build_shadow_parser()
        reg_file = tmp_path / "reg.json"
        liq_file = tmp_path / "liq.json"
        reg_file.write_text("{}")
        liq_file.write_text("{}")
        args = parser.parse_args([
            "--out", str(tmp_path / "orders.jsonl"),
            "--cu-budget", "1000",
            "--registry-file", str(reg_file),
            "--liquidity-state-file", str(liq_file),
            "--max-runtime-seconds", "10",
        ])
        assert args.ws_v4_subscription == "split"
        assert args.late_log_invalidation == "off"

        cfg = PipelineConfig(late_log_invalidation=args.late_log_invalidation)
        pipe = SignalPipeline(
            client=MagicMock(),
            watchlist={
                V3_POOL.lower(): {"is_v4": False, "address": V3_POOL, "token0": "0x1111", "token1": "0x2222"},
            },
            writer=MagicMock(),
            config=cfg,
        )
        assert pipe.late_log_tracker.enabled is False


def snapshot(r, node):
    sub = r.submitter._sub
    return dict(
        nonce_local=r._nonce, n_sent=sub.n_sent, spent=sub.spent_upper, in_flight=sub.in_flight,
        seen=list(sub.seen_order_ids), gov_pending=dict(r.governor.state.pending_orders),
        ledger_inflight=r.ledger.in_flight(), sent=r.m.sent,
    )


def test_invalidated_after_charge_before_transport_releases_everything(tmp_path, monkeypatch):
    """M04, M05 witness: when invalidated after charge before send_raw, all reservations & charges released."""
    from tools.live.test_engine import EE
    ee = EE(tmp_path, monkeypatch)
    eng = ee.live(stage="window", late_log_invalidation="on")
    node = ee.node
    send = ee.send
    r = eng.runner
    t = eng.late_log_tracker
    base = snapshot(r, node)
    o1 = make_test_order(1, quote_block=1000, signal_log_index=68, pool_cheap=V3_POOL, pool_expensive=V4_PID)
    oid1 = lr.order_id_for(o1)
    t.register_order(oid1, 1000, 68, {V3_POOL.lower(), V4_KEY})
    sub = r.submitter._sub
    seen_charged = {}
    def inject(order_id, signed):
        seen_charged.update(snapshot(r, node))
        t.on_log(V4_KEY, 1000, 12)
    sub.on_before_send_raw = inject
    r.process_order(o1)
    after = snapshot(r, node)
    assert seen_charged["n_sent"] == base["n_sent"] + 1 and seen_charged["gov_pending"] and seen_charged["spent"] > base["spent"]
    assert send.payloads == []
    assert after == base, f"leak: {after} vs {base}"
    assert t.late_log_invalidated == 1 and r.m.dropped_late_log == 1
    # next order sends with the SAME nonce (no nonce consumed)
    sub.on_before_send_raw = None
    o2 = make_test_order(2, quote_block=1000, signal_log_index=68, pool_cheap=V3_POOL, pool_expensive=V4_PID)
    t.register_order(lr.order_id_for(o2), 1000, 68, {V3_POOL.lower(), V4_KEY})
    r.process_order(o2)
    assert len(send.payloads) == 1 and r.m.sent == 1
    assert node.nonce == base["nonce_local"] + 1


def test_invalidated_before_sign_touches_nothing(tmp_path, monkeypatch):
    env = Env(tmp_path, now=NOW, mp=monkeypatch)
    node = FakeNode(estimate=600_000); node.auto_receipt = True
    send = FakeSend(node)
    r = env.runner("live", node, send=send, max_rpc_calls=500, stage="window", max_orders=5)
    r.startup()
    t = LateLogTracker(enabled=True); r.set_late_log_tracker(t)
    base = snapshot(r, node)
    o1 = make_test_order(1, quote_block=1000, signal_log_index=68, pool_cheap=V3_POOL, pool_expensive=V4_PID)
    oid1 = lr.order_id_for(o1)
    t.register_order(oid1, 1000, 68, {V3_POOL.lower(), V4_KEY}); t.on_log(V4_KEY, 1000, 12)
    r.process_order(o1)
    assert send.payloads == [] and snapshot(r, node) == base and r.m.dropped_late_log == 1
    rows = [json.loads(l) for l in (r.out_dir / "runner_orders.jsonl").read_text().splitlines() if l.strip()]
    assert rows[-1]["outcome"] == "dropped_late_log"


def test_mark_completed_leaves_no_pending_entries_for_processed_orders(tmp_path, monkeypatch):
    """M06 witness: mark_completed must be called in process_order finally."""
    env = Env(tmp_path, now=NOW, mp=monkeypatch)
    node = FakeNode(estimate=600_000); node.auto_receipt = True
    send = FakeSend(node)
    r = env.runner("live", node, send=send, max_rpc_calls=500, stage="window", max_orders=5)
    r.startup()
    t = LateLogTracker(enabled=True); r.set_late_log_tracker(t)
    for i in (1, 2):
        o = make_test_order(i, quote_block=1000, signal_log_index=68, pool_cheap=V3_POOL, pool_expensive=V4_PID)
        t.register_order(lr.order_id_for(o), 1000, 68, {V3_POOL.lower(), V4_KEY})
        r.process_order(o)
    assert t._active == {}, t._active


def test_pipeline_registers_with_engine_equal_id_and_late_log_invalidates(tmp_path, monkeypatch):
    """M08, M12 witness: pipeline registers order and handle_log feeds tracker."""
    import tools.shadow.pipeline as pipeline_mod
    import tools.test_shadow_quote_wakeup as Q
    from tools.shadow.shadow_order import AtomicRotatingJsonlWriter
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: Q._ok_quote())
    cfg = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t", min_net_profit_usd=-1e18,
        async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=8, max_quote_lag_blocks=10000,
        late_log_invalidation="on",
    )
    w = AtomicRotatingJsonlWriter(tmp_path / "o.jsonl")
    orders = []
    p = SignalPipeline(watchlist=Q.WATCHLIST, client=Q._UnusedClient(), writer=w, config=cfg)
    p.on_order = lambda order, timing: orders.append(order)
    Q._seed_pool(p)
    # Fire signal at block 1000 with signal_log_index=10
    p.handle_log(Q._sync_log(Q.POOL_CHEAP, 1000, 10_000 * 10**18, 20_000_000 * 10**6, "0xa", log_index=0), time.monotonic_ns())
    p.handle_log(Q._sync_log(Q.POOL_EXP, 1000, 10_000 * 10**18, 21_000_000 * 10**6, "0xb", log_index=10), time.monotonic_ns())
    t0 = time.monotonic()
    while len(orders) < 1 and time.monotonic() - t0 < 3:
        p.pump_quote_results()
        time.sleep(0.005)
    assert len(orders) == 1
    o = orders[0]
    engine_side_id = lr.order_id_for(json.loads(o.to_json_line()))
    assert engine_side_id in p.late_log_tracker._active, "id mismatch or pipeline never registered order (M12)"
    # Fresh log on POOL_CHEAP at logIndex=2 (> 0, <= 10) arrives
    p.handle_log(Q._sync_log(Q.POOL_CHEAP, 1000, 10_000 * 10**18, 20_500_000 * 10**6, "0xlate", log_index=2), time.monotonic_ns())
    assert p.late_log_tracker.check_invalidation(engine_side_id) is not None, "handle_log did not feed tracker (M08)"

    # Second order fired at block 1001 with signal_log_index=10:
    # A subsequent log at logIndex=15 (> 10) arrives. Store accepts it, but tracker must NOT invalidate (kills M03).
    orders.clear()
    p.handle_log(Q._sync_log(Q.POOL_CHEAP, 1001, 10_000 * 10**18, 20_000_000 * 10**6, "0xa2", log_index=0), time.monotonic_ns())
    p.handle_log(Q._sync_log(Q.POOL_EXP, 1001, 10_000 * 10**18, 21_000_000 * 10**6, "0xb2", log_index=10), time.monotonic_ns())
    t0 = time.monotonic()
    while not orders and time.monotonic() - t0 < 3:
        p.pump_quote_results()
        time.sleep(0.005)
    assert len(orders) >= 1
    o2 = orders[-1]
    oid2 = lr.order_id_for(json.loads(o2.to_json_line()))
    assert oid2 in p.late_log_tracker._active
    p.handle_log(Q._sync_log(Q.POOL_CHEAP, 1001, 10_000 * 10**18, 20_200_000 * 10**6, "0xsubseq", log_index=15), time.monotonic_ns())
    assert p.late_log_tracker.check_invalidation(oid2) is None, "subsequent log erroneously invalidated order (M03)"
    p.close()
    w.close()


def test_off_registers_nothing(tmp_path, monkeypatch):
    import tools.shadow.pipeline as pipeline_mod
    import tools.test_shadow_quote_wakeup as Q
    from tools.shadow.shadow_order import AtomicRotatingJsonlWriter
    monkeypatch.setattr(pipeline_mod, "quote_signal", lambda **kw: Q._ok_quote())
    cfg = PipelineConfig(
        eth_price_usd=2700.0, base_fee_wei=1, run_mode="live", run_id="t", min_net_profit_usd=-1e18,
        async_quoting=True, quote_worker_threads=1, quote_queue_maxsize=8, max_quote_lag_blocks=10000,
        late_log_invalidation="off",
    )
    w = AtomicRotatingJsonlWriter(tmp_path / "o.jsonl")
    orders = []
    p = SignalPipeline(watchlist=Q.WATCHLIST, client=Q._UnusedClient(), writer=w, config=cfg)
    p.on_order = lambda order, timing: orders.append(order)
    Q._seed_pool(p)
    Q._fire_signal(p, 1000)
    t0 = time.monotonic()
    while len(orders) < 1 and time.monotonic() - t0 < 3:
        p.pump_quote_results()
        time.sleep(0.005)
    assert len(orders) == 1 and p.late_log_tracker._active == {}
    p.close()
    w.close()


def test_unified_one_subscription_ordered_stream_and_backfill(monkeypatch):
    """M07 witness: unified WsFeedRunner._all_filters includes PoolManager for getLogs."""
    import asyncio
    import tools.shadow.ws_feed as wf
    import tools.test_shadow_ws_v4_filters as W
    from tools.shadow.runner import configure_feed_subscriptions
    mgr = W.V4_POOL_MANAGER
    pids = ["0x" + "ab" * 32, "0x" + "cd" * 32]
    mgr_addr, topics, filters, _ = configure_feed_subscriptions("unified", pids, "rpc", "off")
    ack = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0xONE"})
    def frame(sub, addr, blk, idx, topics=None):
        return json.dumps({"jsonrpc": "2.0", "method": "eth_subscription", "params": {"subscription": sub, "result": {
            "address": addr, "topics": topics or ["0xt"], "data": "0x", "blockNumber": hex(blk), "transactionHash": "0xtx", "logIndex": hex(idx)}}})
    frames = [ack, frame("0xONE", "0xaaa", 100, 68), frame("0xONE", mgr_addr, 100, 12), frame("0xONE", mgr_addr, 100, 90)]
    ws = W.FakeWs(frames)
    W._install_fake_websockets(monkeypatch, ws)
    calls = []
    class C:
        def call_raw(self, m, p):
            if m == "eth_blockNumber": return {"ok": True, "result": hex(105)}
            if m == "eth_getLogs":
                calls.append(p[0])
                return {"ok": True, "result": [
                    {"address": mgr_addr, "topics": ["0xt", "0x" + "77" * 32], "data": "0x", "blockNumber": hex(101), "logIndex": "0x1", "transactionHash": "0x1"},
                    {"address": "0xaaa", "topics": ["0xt"], "data": "0x", "blockNumber": hex(101), "logIndex": "0x2", "transactionHash": "0x2"},
                ]}
            return {"ok": False}
    seen = []
    r = wf.WsFeedRunner(
        ws_url="wss://fake", http_client=C(), watch_addresses=["0xaaa"], v4_pool_manager_address=mgr_addr, topics=topics,
        on_log=lambda l, ns: seen.append((int(l["blockNumber"], 16) if isinstance(l["blockNumber"], str) else l["blockNumber"], int(l["logIndex"], 16))),
        extra_filters=filters,
    )
    asyncio.run(r.run_forever(max_runtime_seconds=0.05))
    subs = [json.loads(m) for m in ws.sent if json.loads(m).get("method") == "eth_subscribe"]
    assert len(subs) == 1 and mgr_addr in subs[0]["params"][1]["address"]
    assert len(calls) >= 1 and all(mgr_addr in c["address"] for c in calls)
    assert seen[:3] == [(100, 68), (100, 12), (100, 90)]


def test_earlier_block_log_invalidates():
    """M02 mutant test: log from earlier block (block < quote_block) must invalidate order."""
    t = LateLogTracker(enabled=True)
    t.register_order("o_m02", 100, 50, {V3_POOL.lower()})
    t.on_log(V3_POOL.lower(), 99, 500)  # block 99 < quote_block 100
    assert t.check_invalidation("o_m02") is not None


def test_later_log_in_same_block_does_not_invalidate():
    """M03 mutant test: same-block log with log_index > trigger_log_index must NOT invalidate."""
    t = LateLogTracker(enabled=True)
    t.register_order("o_m03", 100, 50, {V3_POOL.lower()})
    t.on_log(V3_POOL.lower(), 100, 51)  # logIndex 51 > trigger 50
    assert t.check_invalidation("o_m03") is None


def test_v4_extract_log_pool_key_carries_pool_id():
    """M09 mutant test: extract_log_pool_key for V4 logs must contain :pool_id."""
    v4_log = {
        "address": V4_POOL_MANAGER_ADDRESS,
        "topics": ["0xswap", "0x" + "aa" * 32],
        "blockNumber": hex(100),
        "logIndex": hex(10),
    }
    key = extract_log_pool_key(v4_log)
    assert key == f"{V4_POOL_MANAGER_ADDRESS.lower()}:0x{'aa'*32}"
    t = LateLogTracker(enabled=True)
    t.register_order("o_m09", 100, 50, {key})
    t.on_log(key, 100, 10)
    assert t.check_invalidation("o_m09") is not None


def test_register_order_lowercases_leg_keys():
    """M10 mutant test: register_order must lowercase leg pool keys."""
    t = LateLogTracker(enabled=True)
    mixed_key = f"{V4_POOL_MANAGER_ADDRESS.upper()}:0x{'AA'*32}"
    t.register_order("o_m10", 100, 50, {mixed_key})
    t.on_log(mixed_key.lower(), 100, 10)
    assert t.check_invalidation("o_m10") is not None


def test_engine_shares_tracker_with_pipeline_on_started(tmp_path, monkeypatch):
    """M11 mutant test: engine.on_started must share its tracker with the pipeline."""
    from tools.live.test_engine import EE
    ee = EE(tmp_path, monkeypatch)
    eng = ee.engine("refuse", late_log_invalidation="on")
    pipe = MagicMock()
    pipe.late_log_tracker = LateLogTracker(enabled=False)
    eng.on_started(pipe, loop=MagicMock())
    assert pipe.late_log_tracker is eng.late_log_tracker


def test_tracker_does_not_evict_with_few_pending_orders():
    """M13 mutant test: tracker must keep both orders active when count <= 256."""
    t = LateLogTracker(enabled=True)
    t.register_order("o1", 100, 50, {V3_POOL.lower()})
    t.register_order("o2", 100, 50, {V3_POOL.lower()})
    assert "o1" in t._active
    assert "o2" in t._active
    t.on_log(V3_POOL.lower(), 100, 10)
    assert t.check_invalidation("o1") is not None
    assert t.check_invalidation("o2") is not None


def test_late_log_seen_same_block_only_counts_same_block():
    """M15 mutant test: late_log_seen_same_block must only increment for logs in quote_block."""
    t = LateLogTracker(enabled=True)
    t.register_order("o_earlier", 100, 50, {V3_POOL.lower()})
    t.on_log(V3_POOL.lower(), 99, 10)  # earlier block (99 < 100)
    assert t.check_invalidation("o_earlier") is not None
    assert t.late_log_seen_same_block == 0  # not same block!
    t.register_order("o_same", 100, 50, {V3_POOL.lower()})
    t.on_log(V3_POOL.lower(), 100, 10)  # same block (100 == 100)
    assert t.check_invalidation("o_same") is not None
    assert t.late_log_seen_same_block == 1


def test_quote_block_greater_than_trigger_bounded_at_quote_block_start():
    """F4: when quote_block_number_used > trigger_block, bound is quote block start (-1).
    Logs in quote block (log_index >= 0) do NOT invalidate, but earlier block logs DO."""
    t = LateLogTracker(enabled=True)
    t.register_order("o_f4", 101, -1, {V3_POOL.lower()})
    t.on_log(V3_POOL.lower(), 101, 0)
    assert t.check_invalidation("o_f4") is None
    t.on_log(V3_POOL.lower(), 100, 999)
    assert t.check_invalidation("o_f4") is not None


def test_unified_without_v4_pools_drops_pool_manager():
    """F6: when ws_v4_subscription=unified and v4_pool_ids is empty, do not subscribe PoolManager."""
    from tools.shadow.runner import configure_feed_subscriptions
    mgr, topics, filters, count = configure_feed_subscriptions("unified", [], "rpc", "off")
    assert mgr is None
    assert V4_POOL_MANAGER_ADDRESS not in [t.lower() for t in topics]
    assert filters == []


def test_mailbox_superseded_and_not_accepting_calls_mark_completed(tmp_path, monkeypatch):
    """F2: mailbox superseded / not_accepting orders must call mark_completed."""
    from tools.live.test_engine import EE
    ee = EE(tmp_path, monkeypatch)
    eng = ee.engine("refuse", late_log_invalidation="on")
    tr = eng.late_log_tracker
    order1 = make_test_order(1)
    order2 = make_test_order(2)
    oid1 = lr.order_id_for(order1)
    oid2 = lr.order_id_for(order2)
    tr.register_order(oid1, 1000, 68, {V3_POOL.lower()})
    tr.register_order(oid2, 1000, 68, {V3_POOL.lower()})
    eng._accepting = True
    shadow_o1 = MagicMock()
    shadow_o1.to_json_line.return_value = json.dumps(order1)
    eng.on_order(shadow_o1, {})
    assert oid1 in tr._active
    shadow_o2 = MagicMock()
    shadow_o2.to_json_line.return_value = json.dumps(order2)
    eng.on_order(shadow_o2, {})
    assert oid1 not in tr._active, "superseded order1 was not marked completed"
    eng._accepting = False
    order3 = make_test_order(3)
    oid3 = lr.order_id_for(order3)
    tr.register_order(oid3, 1000, 68, {V3_POOL.lower()})
    shadow_o3 = MagicMock()
    shadow_o3.to_json_line.return_value = json.dumps(order3)
    eng.on_order(shadow_o3, {})
    assert oid3 not in tr._active, "unaccepted order3 was not marked completed"


def test_capacity_eviction_fail_closed():
    """F2: orders evicted due to capacity (>256) are treated as fail-closed (invalidated)."""
    t = LateLogTracker(enabled=True)
    for i in range(260):
        t.register_order(f"ord_{i}", 100, 50, {V3_POOL.lower()})
    assert "ord_0" not in t._active
    inval = t.check_invalidation("ord_0")
    assert inval is not None
    assert inval["reason"] == "capacity_eviction_fail_closed"
    t.mark_completed("ord_0", invalidated=True)
    assert t.check_invalidation("ord_0") is None


def test_pipeline_deduped_store_logs_do_not_feed_tracker():
    """F3: duplicate logs rejected by store or removed=True / missing blockNumber do not feed tracker."""
    import tools.test_shadow_state as T
    from tools.shadow.pipeline import PipelineConfig, SignalPipeline
    from tools.shadow.late_log import pool_key_for_leg
    WL = T._watchlist()
    p = SignalPipeline(client=MagicMock(), watchlist=WL, writer=MagicMock(), config=PipelineConfig(late_log_invalidation="on"))
    tr = p.late_log_tracker
    v3 = T.V3_POOL
    k3 = pool_key_for_leg(v3, WL[v3])
    l = T._v3_swap_log(2**96, 100); l["logIndex"] = hex(10)
    p.handle_log(l, time.monotonic_ns())
    tr.register_order("o_f3", 100, 68, {k3})
    dup = T._v3_swap_log(2**96, 100); dup["logIndex"] = hex(10)
    p.handle_log(dup, time.monotonic_ns())
    assert tr.check_invalidation("o_f3") is None, "duplicate log falsely invalidated order (F3)"
    m = T._v3_swap_log(2**96, 100); del m["blockNumber"]; m["logIndex"] = hex(5)
    p.handle_log(m, time.monotonic_ns())
    assert tr.check_invalidation("o_f3") is None, "log with missing blockNumber falsely invalidated order (F3)"
    rem = T._v3_swap_log(2**96, 100); rem["removed"] = True; rem["logIndex"] = hex(5)
    p.handle_log(rem, time.monotonic_ns())
    assert tr.check_invalidation("o_f3") is None, "removed=True log falsely invalidated order (F3)"


def test_runner_summary_dropped_late_log_only_when_on(tmp_path, monkeypatch):
    """F9: dropped_late_log appears in runner summary only when tracker is enabled."""
    env = Env(tmp_path, now=NOW, mp=monkeypatch)
    r = env.runner("refuse", FakeNode(), send=FakeSend())
    r.startup()
    s_off = r.summary()
    assert "dropped_late_log" not in s_off
    t = LateLogTracker(enabled=True)
    r.set_late_log_tracker(t)
    r.m.dropped_late_log = 3
    s_on = r.summary()
    assert s_on["dropped_late_log"] == 3


def test_liquidity_event_feeds_tracker_and_invalidates(tmp_path, monkeypatch):
    """F3 regression test: V3 Mint/Burn and V4 ModifyLiquidity logs feed tracker on applied."""
    import tools.test_shadow_state as T
    from tools.shadow.local_state import V3_MINT_TOPIC
    WL = T._watchlist()
    v3 = T.V3_POOL.lower()
    pipe = SignalPipeline(client=MagicMock(), watchlist=WL, writer=MagicMock(), config=PipelineConfig(late_log_invalidation="on"))
    pipe.local_state_store = MagicMock()
    pipe.local_state_store.apply_v3_mint.return_value = True

    tracker = pipe.late_log_tracker
    assert tracker.enabled
    oid = "oid-mint-test"
    tracker.register_order(oid, 1000, 68, {v3})

    mint_log = {
        "address": v3,
        "topics": [
            V3_MINT_TOPIC,
            "0x" + "00" * 12 + "11" * 20,
            "0x" + "00" * 31 + "01",
            "0x" + "00" * 31 + "02",
        ],
        "data": "0x" + "00" * 31 + "01" + "00" * 31 + "64" + "00" * 64,
        "blockNumber": hex(1000),
        "logIndex": hex(16),
        "removed": False,
    }

    res = pipe.handle_log(mint_log, received_monotonic_ns=1000)
    assert res == []
    assert pipe.stats.mint_burn_modify_liquidity_logs_applied == 1

    inval = tracker.check_invalidation(oid)
    assert inval is not None
    assert inval["late_log_block"] == 1000
    assert inval["late_log_index"] == 16
    assert inval["late_log_pool_key"] == v3


def test_liquidity_event_removed_or_missing_block_number_not_fed_to_tracker(tmp_path, monkeypatch):
    """R09 regression test: removed=True or missing blockNumber does not feed tracker."""
    import tools.test_shadow_state as T
    from tools.shadow.local_state import V3_MINT_TOPIC
    WL = T._watchlist()
    v3 = T.V3_POOL.lower()
    pipe = SignalPipeline(client=MagicMock(), watchlist=WL, writer=MagicMock(), config=PipelineConfig(late_log_invalidation="on"))
    pipe.local_state_store = MagicMock()
    pipe.local_state_store.apply_v3_mint.return_value = True

    tracker = pipe.late_log_tracker
    assert tracker.enabled
    oid = "oid-mint-test-removed"
    tracker.register_order(oid, 1000, 68, {v3})

    # 1. removed=True log must NOT invalidate tracker
    mint_log_removed = {
        "address": v3,
        "topics": [
            V3_MINT_TOPIC,
            "0x" + "00" * 12 + "11" * 20,
            "0x" + "00" * 31 + "01",
            "0x" + "00" * 31 + "02",
        ],
        "data": "0x" + "00" * 31 + "01" + "00" * 31 + "64" + "00" * 64,
        "blockNumber": hex(1000),
        "logIndex": hex(16),
        "removed": True,
    }
    pipe.handle_log(mint_log_removed, received_monotonic_ns=1000)
    assert tracker.check_invalidation(oid) is None

    # 2. missing blockNumber log must NOT invalidate tracker
    mint_log_no_block = {
        "address": v3,
        "topics": [
            V3_MINT_TOPIC,
            "0x" + "00" * 12 + "11" * 20,
            "0x" + "00" * 31 + "01",
            "0x" + "00" * 31 + "02",
        ],
        "data": "0x" + "00" * 31 + "01" + "00" * 31 + "64" + "00" * 64,
        "logIndex": hex(16),
        "removed": False,
    }
    pipe.handle_log(mint_log_no_block, received_monotonic_ns=1000)
    assert tracker.check_invalidation(oid) is None


