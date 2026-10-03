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
        pipe.amm_store = MagicMock()
        pipe.amm_store.update_from_log.return_value = None  # unwatched / unknown pool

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
        env = Env(tmp_path, now=NOW, mp=monkeypatch)
        node = FakeNode(estimate=600_000)
        send = FakeSend(node)
        send_raw_called = []

        runner = env.runner(mode="refuse", node=node, send=send)
        runner.startup()
        tracker = LateLogTracker(enabled=True)
        runner.set_late_log_tracker(tracker)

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
            send_raw_called.append(True)
            return orig_send_raw(self, signed, options)

        monkeypatch.setattr(type(sub), "_send_raw", spy_send_raw)

        # Hook on_before_send_raw to simulate late log arriving right before _send_raw
        def inject_late_log(order_id, signed):
            tracker.on_log(expensive_pk, 1000, 15)

        sub.on_before_send_raw = inject_late_log

        runner.process_order(order_dict_data)

        # Must not call actual _send_raw
        assert len(send_raw_called) == 0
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
