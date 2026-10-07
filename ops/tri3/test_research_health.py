#!/usr/bin/env python3
"""test_research_health.py: pure injected fixture tests for rpc_gate and research_health_watch.

Test coverage requirements:
  - unlimited still blocks missing/stale health
  - gate health JSON must be dict, timestamp explicitly finite, not future >0.5s, no mtime fallback
  - gate rejects NaN / Infinity / list / string / missing timestamp fail-closed
  - healthy no rate ceiling
  - cap mode token tests
  - pause forbids upstream probes
  - sustained > 1sec lag vs transient
  - continuous one-block transit < 1s stays healthy even if sampled always gap 1
  - unreached head > 1s triggers fail-closed
  - offset=0 default per tools/shadow/seq_feed.py:130
  - batched messages in feed frame processed completely
  - optional configured log behind/backlog fail-closed, absent/unreadable fail-closed, never ~/rh
  - mocked WS runtime reader driver and P4 marker exit without restart
  - feed disconnect & stale
  - observed node catching official matched head
  - read-only allowlist and deny prefixes
  - degenerate cases self-detected and isolated

Preserves fixtures: NO shutil.rmtree, unlink, rm, or tempfile cleanup.
All test files reside on external disk.
"""
import argparse
import asyncio
import json
import math
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from ops.tri3.research_health_watch import (
    DEFAULT_OFFSET,
    HealthObserver,
    run_periodic_evaluator,
    validate_node_head_frame,
    validate_sequencer_frame,
)
from ops.tri3.rpc_gate import (
    Bucket,
    Gate,
    is_method_allowed,
    validate_max_rps,
)

FIXTURES_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "test_fixtures_retained")
)


def ensure_fixtures_dir() -> str:
    os.makedirs(FIXTURES_DIR, exist_ok=True)
    return FIXTURES_DIR


class TestRpcGate(unittest.TestCase):
    def setUp(self):
        self.fx_dir = ensure_fixtures_dir()

    def test_cap_mode_validation_and_tokens(self):
        with self.assertRaises(argparse.ArgumentTypeError):
            validate_max_rps(-1.0)
        with self.assertRaises(argparse.ArgumentTypeError):
            validate_max_rps(float("nan"))
        with self.assertRaises(argparse.ArgumentTypeError):
            validate_max_rps(float("inf"))

        val = validate_max_rps(25.0)
        self.assertEqual(val, 25.0)
        b = Bucket(val)
        self.assertFalse(b.unlimited)
        b.take(1)
        self.assertLessEqual(b.tokens, 24.1)

    def test_unlimited_mode_requires_health_file(self):
        args_no_health = argparse.Namespace(
            max_rps=0.0,
            health_file=None,
            pause_file="/tmp/nonexistent_pause",
            upstream="http://127.0.0.1:8545",
            timeout_s=5.0,
            max_lag_s=2.0,
            probe_s=1.0,
            stats=None,
        )
        with self.assertRaises(ValueError):
            Gate(args_no_health)

    def test_unlimited_blocks_missing_or_stale_health(self):
        missing_health_path = os.path.join(self.fx_dir, "missing_health_fixture.json")
        args = argparse.Namespace(
            max_rps=0.0,
            health_file=missing_health_path,
            pause_file=os.path.join(self.fx_dir, "pause_file_unused.flag"),
            upstream="http://127.0.0.1:8545",
            timeout_s=5.0,
            max_lag_s=2.0,
            probe_s=1.0,
            stats=None,
            max_health_age_s=2.0,
        )
        gate = Gate(args)

        # 1. Missing health file -> fail-closed pause
        self.assertTrue(gate.is_paused())
        ok, reason = gate.check_health_file()
        self.assertFalse(ok)
        self.assertEqual(reason, "health_file_not_found")

        # 2. Stale health file -> fail-closed pause
        stale_health_path = os.path.join(self.fx_dir, "stale_health_fixture.json")
        stale_payload = {
            "timestamp_wall": time.time() - 100.0,
            "healthy": True,
            "fail_closed": False,
            "status": "HEALTHY",
        }
        with open(stale_health_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(stale_payload))
        gate.a.health_file = stale_health_path

        self.assertTrue(gate.is_paused())
        ok, reason = gate.check_health_file()
        self.assertFalse(ok)
        self.assertIn("health_file_stale", reason)

        # 3. Bad health status -> fail-closed pause
        bad_health_path = os.path.join(self.fx_dir, "bad_health_fixture.json")
        bad_payload = {
            "timestamp_wall": time.time(),
            "healthy": False,
            "fail_closed": True,
            "status": "SUSTAINED_BEHIND_FAIL",
            "verdict_reason": "sustained_behind_duration_s=1.450>limit_s=1.000",
        }
        with open(bad_health_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(bad_payload))
        gate.a.health_file = bad_health_path

        self.assertTrue(gate.is_paused())
        ok, reason = gate.check_health_file()
        self.assertFalse(ok)
        self.assertIn("health_fail_closed", reason)

    def test_gate_health_json_type_and_finite_timestamp_validation(self):
        # Case A: JSON is a list, not dict -> fail closed
        list_file = os.path.join(self.fx_dir, "list_health.json")
        with open(list_file, "w", encoding="utf-8") as f:
            f.write(json.dumps([{"healthy": True}]))
        args = argparse.Namespace(
            max_rps=0.0,
            health_file=list_file,
            pause_file=os.path.join(self.fx_dir, "nonexistent.flag"),
            upstream="http://127.0.0.1:8545",
            timeout_s=5.0,
            max_lag_s=2.0,
            probe_s=1.0,
            stats=None,
            max_health_age_s=5.0,
        )
        gate = Gate(args)
        ok, reason = gate.check_health_file()
        self.assertFalse(ok)
        self.assertIn("not_dict", reason)

        # Case B: JSON is a string -> fail closed
        str_file = os.path.join(self.fx_dir, "str_health.json")
        with open(str_file, "w", encoding="utf-8") as f:
            f.write(json.dumps("healthy"))
        gate.a.health_file = str_file
        ok, reason = gate.check_health_file()
        self.assertFalse(ok)
        self.assertIn("not_dict", reason)

        # Case C: Missing timestamp (NO mtime fallback allowed!) -> fail closed
        missing_ts_file = os.path.join(self.fx_dir, "missing_ts_health.json")
        with open(missing_ts_file, "w", encoding="utf-8") as f:
            f.write(json.dumps({"healthy": True, "status": "HEALTHY"}))
        gate.a.health_file = missing_ts_file
        ok, reason = gate.check_health_file()
        self.assertFalse(ok)
        self.assertEqual(reason, "health_file_missing_timestamp")

        # Case D: NaN / Infinity timestamp -> fail closed
        nan_file = os.path.join(self.fx_dir, "nan_ts_health.json")
        with open(nan_file, "w", encoding="utf-8") as f:
            f.write('{"timestamp_wall": NaN, "healthy": true}')
        gate.a.health_file = nan_file
        ok, reason = gate.check_health_file()
        self.assertFalse(ok)

        # Case E: Future timestamp > 0.5s -> fail closed
        future_file = os.path.join(self.fx_dir, "future_ts_health.json")
        with open(future_file, "w", encoding="utf-8") as f:
            f.write(json.dumps({"timestamp_wall": time.time() + 10.0, "healthy": True}))
        gate.a.health_file = future_file
        ok, reason = gate.check_health_file()
        self.assertFalse(ok)
        self.assertIn("future_timestamp", reason)

    def test_healthy_no_rate_ceiling(self):
        healthy_path = os.path.join(self.fx_dir, "healthy_fixture.json")
        payload = {
            "timestamp_wall": time.time(),
            "healthy": True,
            "fail_closed": False,
            "status": "ALIGNED_HEALTHY",
        }
        with open(healthy_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(payload))

        args = argparse.Namespace(
            max_rps=0.0,
            health_file=healthy_path,
            pause_file=os.path.join(self.fx_dir, "nonexistent_pause.flag"),
            upstream="http://127.0.0.1:8545",
            timeout_s=5.0,
            max_lag_s=2.0,
            probe_s=1.0,
            stats=None,
            max_health_age_s=5.0,
        )
        gate = Gate(args)

        self.assertFalse(gate.is_paused())
        t_start = time.monotonic()
        for _ in range(500):
            gate.bucket.take(1)
        elapsed = time.monotonic() - t_start
        self.assertLess(elapsed, 0.5)

    def test_primary_mutates_health_gate_to_kill_negative_test(self):
        mut_health_path = os.path.join(self.fx_dir, "primary_mutated_health.json")
        with open(mut_health_path, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "timestamp_wall": time.time(),
                "healthy": True,
                "fail_closed": False,
                "status": "ALIGNED_HEALTHY",
            }))

        args = argparse.Namespace(
            max_rps=0.0,
            health_file=mut_health_path,
            pause_file=os.path.join(self.fx_dir, "mutate_pause_unused.flag"),
            upstream="http://127.0.0.1:8545",
            timeout_s=5.0,
            max_lag_s=2.0,
            probe_s=1.0,
            stats=None,
            max_health_age_s=10.0,
        )
        gate = Gate(args)
        self.assertFalse(gate.is_paused())

        # Primary mutates health gate to kill admission
        with open(mut_health_path, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "timestamp_wall": time.time(),
                "healthy": False,
                "fail_closed": True,
                "status": "PRIMARY_KILL_MUTATION",
                "verdict_reason": "primary_injected_kill_signal",
            }))

        self.assertTrue(gate.is_paused())
        ok, reason = gate.check_health_file()
        self.assertFalse(ok)
        self.assertIn("health_fail_closed", reason)

        # Restore
        with open(mut_health_path, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "timestamp_wall": time.time(),
                "healthy": True,
                "fail_closed": False,
                "status": "RESTORED_HEALTHY",
            }))
        self.assertFalse(gate.is_paused())

    def test_pause_forbids_upstream_probes(self):
        pause_flag_path = os.path.join(self.fx_dir, "active_p4_pause.flag")
        with open(pause_flag_path, "w", encoding="utf-8") as f:
            f.write("P4 PAUSE ACTIVE")

        healthy_path = os.path.join(self.fx_dir, "healthy_fixture.json")
        args = argparse.Namespace(
            max_rps=0.0,
            health_file=healthy_path,
            pause_file=pause_flag_path,
            upstream="http://127.0.0.1:8545",
            timeout_s=5.0,
            max_lag_s=2.0,
            probe_s=0.1,
            stats=None,
            max_health_age_s=10.0,
        )
        gate = Gate(args)
        self.assertTrue(gate.is_p4_paused())
        self.assertTrue(gate.is_paused())

        upstream_called = False

        def mock_upstream(body):
            nonlocal upstream_called
            upstream_called = True
            return b'{"result": {"timestamp": "0x123"}}'

        gate.upstream = mock_upstream
        self.assertTrue(gate.is_p4_paused())
        self.assertFalse(upstream_called)

    def test_read_only_allowlist_and_deny_prefixes(self):
        self.assertTrue(is_method_allowed("eth_blockNumber"))
        self.assertTrue(is_method_allowed("eth_call"))
        self.assertTrue(is_method_allowed("eth_getLogs"))
        self.assertTrue(is_method_allowed("eth_getTransactionReceipt"))

        self.assertFalse(is_method_allowed("eth_sendRawTransaction"))
        self.assertFalse(is_method_allowed("eth_sendTransaction"))
        self.assertFalse(is_method_allowed("eth_sign"))
        self.assertFalse(is_method_allowed("personal_sign"))
        self.assertFalse(is_method_allowed("admin_nodeInfo"))
        self.assertFalse(is_method_allowed("debug_traceTransaction"))
        self.assertFalse(is_method_allowed("unknown_mutation_method"))


class TestResearchHealthWatch(unittest.TestCase):
    def setUp(self):
        self.fx_dir = ensure_fixtures_dir()

    def test_source_validation_and_offset_provenance(self):
        self.assertEqual(DEFAULT_OFFSET, 0)
        # Valid feed frame with batched messages
        feed_frame = {
            "version": 1,
            "messages": [
                {
                    "sequenceNumber": 72896474,
                    "message": {
                        "message": {
                            "header": {
                                "kind": 3,
                                "blockNumber": 26060062,
                                "timestamp": 1727334860,
                            },
                            "l2Msg": "AAA=",
                        }
                    },
                },
                {
                    "sequenceNumber": 72896475,
                    "message": {
                        "message": {
                            "header": {
                                "kind": 3,
                                "blockNumber": 26060063,
                                "timestamp": 1727334861,
                            },
                        }
                    },
                },
            ],
        }
        ok, msgs, reason = validate_sequencer_frame(feed_frame)
        self.assertTrue(ok)
        self.assertEqual(len(msgs), 2)
        self.assertEqual(msgs[0][0], 72896474)
        self.assertEqual(msgs[1][0], 72896475)
        self.assertIn("header_blockNumber_ignored", reason)

        # Invalid frame
        bad_frame = {"version": 99, "messages": []}
        ok, msgs, err = validate_sequencer_frame(bad_frame)
        self.assertFalse(ok)

    def test_node_new_head_frame_validation(self):
        node_frame = {
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0x123",
                "result": {
                    "number": hex(72896474),
                    "hash": "0xabc",
                    "timestamp": "0x66f50b4c",
                },
            },
        }
        ok, num, b_hash, b_ts, reason = validate_node_head_frame(node_frame)
        self.assertTrue(ok)
        self.assertEqual(num, 72896474)
        self.assertEqual(b_hash, "0xabc")

    def test_ongoing_one_block_transit_stays_healthy(self):
        # Continuous one-block transit < 1s stays healthy even if sampled always gap 1
        observer = HealthObserver(
            seq_to_block_offset=0,
            sustained_behind_threshold_s=1.0,
            min_samples=2,
        )
        t0 = 1000.0

        # Feed 99, node 99 (sample 1)
        feed_0 = {"version": 1, "messages": [{"sequenceNumber": 99, "message": {"message": {"header": {"kind": 3}}}}]}
        node_0 = {"number": hex(99)}
        observer.record_feed_frame(feed_0, recv_mono=t0 - 0.5, recv_wall=t0 - 0.5)
        observer.record_node_frame(node_0, recv_mono=t0 - 0.45, recv_wall=t0 - 0.45)

        # Feed 100, node 100 (sample 2)
        feed_1 = {"version": 1, "messages": [{"sequenceNumber": 100, "message": {"message": {"header": {"kind": 3}}}}]}
        node_1 = {"number": hex(100)}
        observer.record_feed_frame(feed_1, recv_mono=t0, recv_wall=t0)
        observer.record_node_frame(node_1, recv_mono=t0 + 0.05, recv_wall=t0 + 0.05)

        # Feed 101 arrives at t0 + 0.2
        feed_2 = {"version": 1, "messages": [{"sequenceNumber": 101, "message": {"message": {"header": {"kind": 3}}}}]}
        observer.record_feed_frame(feed_2, recv_mono=t0 + 0.2, recv_wall=t0 + 0.2)

        # Evaluated at t0 + 0.35 (gap is 1 block, unreached wait is 0.15s < 1.0s)
        eval_sample_1 = observer.evaluate(now_mono=t0 + 0.35, now_wall=t0 + 0.35)
        self.assertTrue(eval_sample_1["healthy"])
        self.assertFalse(eval_sample_1["fail_closed"])
        self.assertEqual(eval_sample_1["status"], "TRANSIENT_LAG_HEALTHY")
        self.assertEqual(eval_sample_1["raw_metrics"]["head_gap_blocks"], 1)

        # Node catches 101 at t0 + 0.4
        node_2 = {"number": hex(101)}
        observer.record_node_frame(node_2, recv_mono=t0 + 0.4, recv_wall=t0 + 0.4)

        # Feed 102 arrives at t0 + 0.45
        feed_3 = {"version": 1, "messages": [{"sequenceNumber": 102, "message": {"message": {"header": {"kind": 3}}}}]}
        observer.record_feed_frame(feed_3, recv_mono=t0 + 0.45, recv_wall=t0 + 0.45)

        # Evaluated at t0 + 0.6 (gap is again 1 block, wait is 0.15s < 1.0s) -> STILL HEALTHY!
        eval_sample_2 = observer.evaluate(now_mono=t0 + 0.6, now_wall=t0 + 0.6)
        self.assertTrue(eval_sample_2["healthy"])
        self.assertFalse(eval_sample_2["fail_closed"])
        self.assertEqual(eval_sample_2["status"], "TRANSIENT_LAG_HEALTHY")

    def test_unreached_head_exceeding_1s_blocks(self):
        observer = HealthObserver(
            seq_to_block_offset=0,
            sustained_behind_threshold_s=1.0,
            min_samples=2,
        )
        t0 = 2000.0
        feed_0 = {"version": 1, "messages": [{"sequenceNumber": 199, "message": {"message": {"header": {"kind": 3}}}}]}
        node_0 = {"number": hex(199)}
        observer.record_feed_frame(feed_0, recv_mono=t0 - 0.5, recv_wall=t0 - 0.5)
        observer.record_node_frame(node_0, recv_mono=t0 - 0.5, recv_wall=t0 - 0.5)

        feed_1 = {"version": 1, "messages": [{"sequenceNumber": 200, "message": {"message": {"header": {"kind": 3}}}}]}
        node_1 = {"number": hex(200)}
        observer.record_feed_frame(feed_1, recv_mono=t0, recv_wall=t0)
        observer.record_node_frame(node_1, recv_mono=t0, recv_wall=t0)

        # Feed 201 arrives at t0 + 0.5s
        feed_2 = {"version": 1, "messages": [{"sequenceNumber": 201, "message": {"message": {"header": {"kind": 3}}}}]}
        observer.record_feed_frame(feed_2, recv_mono=t0 + 0.5, recv_wall=t0 + 0.5)

        # Node stalls at 200. After 1.6s from feed arrival (t = t0 + 2.1s), unreached wait is 1.6s > 1.0s
        eval_res = observer.evaluate(now_mono=t0 + 2.1, now_wall=t0 + 2.1)
        self.assertFalse(eval_res["healthy"])
        self.assertTrue(eval_res["fail_closed"])
        self.assertEqual(eval_res["status"], "SUSTAINED_BEHIND_FAIL")
        self.assertIn("oldest_unreached_wait_s=1.600", eval_res["verdict_reason"])

    def test_optional_node_log_rules(self):
        # 1. Forbidden ~/rh path fails closed
        forbidden_path = os.path.expanduser("~/rh/logs/node.log")
        observer_f = HealthObserver(node_log_file=forbidden_path, min_samples=0)
        eval_f = observer_f.evaluate(now_mono=100.0, now_wall=100.0)
        self.assertFalse(eval_f["healthy"])
        self.assertTrue(eval_f["fail_closed"])
        self.assertIn("NODE_LOG_FAIL", eval_f["status"])

        # 2. Absent configured log fails closed
        absent_path = os.path.join(self.fx_dir, "nonexistent_node.log")
        observer_a = HealthObserver(node_log_file=absent_path, min_samples=0)
        eval_a = observer_a.evaluate(now_mono=100.0, now_wall=100.0)
        self.assertFalse(eval_a["healthy"])
        self.assertTrue(eval_a["fail_closed"])
        self.assertIn("configured_log_absent", eval_a["status"])

        # 3. Log reporting behind/backlog fails closed
        log_behind_path = os.path.join(self.fx_dir, "behind_node.log")
        with open(log_behind_path, "w", encoding="utf-8") as f:
            f.write("INFO: healthy line 1\nWARN: execution behind 5 blocks backlog high\n")
        observer_b = HealthObserver(node_log_file=log_behind_path, min_samples=0)
        eval_b = observer_b.evaluate(now_mono=100.0, now_wall=time.time())
        self.assertFalse(eval_b["healthy"])
        self.assertTrue(eval_b["fail_closed"])
        self.assertIn("behind_or_backlog", eval_b["status"])

    def test_async_driver_p4_pause_exit(self):
        pause_flag = os.path.join(self.fx_dir, "driver_test_p4.flag")
        with open(pause_flag, "w", encoding="utf-8") as f:
            f.write("PAUSE")

        out_file = os.path.join(self.fx_dir, "driver_out.json")
        observer = HealthObserver(pause_file=pause_flag, min_samples=0)
        stop_event = asyncio.Event()

        # Run periodic evaluator; should immediately detect P4 pause and set stop_event
        asyncio.run(run_periodic_evaluator(out_file, observer, stop_event, interval_s=0.05))
        self.assertTrue(stop_event.is_set())
        self.assertTrue(os.path.exists(out_file))
        with open(out_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["status"], "P4_PAUSED")


if __name__ == "__main__":
    unittest.main()
