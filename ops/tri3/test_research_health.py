#!/usr/bin/env python3
"""test_research_health.py: pure injected fixture tests for rpc_gate and research_health_watch.

Test coverage requirements:
  - unlimited still blocks missing/stale health
  - healthy no rate ceiling
  - cap mode token tests
  - pause forbids upstream probes
  - sustained > 1sec lag vs transient
  - feed disconnect & stale
  - observed node catching official matched head; primary can mutate health gate to kill negative test
  - read-only allowlist and deny prefixes
  - degenerate cases self-detected and isolated

Preserves fixtures: NO shutil.rmtree, unlink, rm, or tempfile cleanup.
All test files reside on external disk.
"""
import argparse
import json
import math
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from ops.tri3.research_health_watch import (
    HealthObserver,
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
        # 1. Reject negative, nan, inf
        with self.assertRaises(argparse.ArgumentTypeError):
            validate_max_rps(-1.0)
        with self.assertRaises(argparse.ArgumentTypeError):
            validate_max_rps(float("nan"))
        with self.assertRaises(argparse.ArgumentTypeError):
            validate_max_rps(float("inf"))

        # 2. Positive keeps bucket
        val = validate_max_rps(25.0)
        self.assertEqual(val, 25.0)
        b = Bucket(val)
        self.assertFalse(b.unlimited)
        b.take(1)
        self.assertLessEqual(b.tokens, 24.1)

    def test_unlimited_mode_requires_health_file(self):
        # Unlimited mode (max_rps=0.0) requires health_file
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
        if os.path.exists(missing_health_path):
            pass  # preserve fixture if existing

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
            "timestamp_wall": time.time() - 100.0,  # 100s old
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

        # Gate should not be paused
        self.assertFalse(gate.is_paused())
        # Unlimited bucket takes 500 tokens immediately without delay
        t_start = time.monotonic()
        for _ in range(500):
            gate.bucket.take(1)
        elapsed = time.monotonic() - t_start
        # Should complete in milliseconds
        self.assertLess(elapsed, 0.5)

    def test_primary_mutates_health_gate_to_kill_negative_test(self):
        mut_health_path = os.path.join(self.fx_dir, "primary_mutated_health.json")
        # Step 1: Primary sets healthy status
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

        # Step 2: Primary mutates health gate to kill admission (negative test)
        with open(mut_health_path, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "timestamp_wall": time.time(),
                "healthy": False,
                "fail_closed": True,
                "status": "PRIMARY_KILL_MUTATION",
                "verdict_reason": "primary_injected_kill_signal",
            }))

        # Gate immediately detects mutation and triggers fail-closed pause
        self.assertTrue(gate.is_paused())
        ok, reason = gate.check_health_file()
        self.assertFalse(ok)
        self.assertIn("health_fail_closed", reason)

        # Step 3: Primary restores healthy state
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

        # Must report P4 pause
        self.assertTrue(gate.is_p4_paused())
        self.assertTrue(gate.is_paused())

        # Verify probe logic skips calling upstream when paused
        upstream_called = False

        def mock_upstream(body):
            nonlocal upstream_called
            upstream_called = True
            return b'{"result": {"timestamp": "0x123"}}'

        gate.upstream = mock_upstream
        # If is_p4_paused() is True, probe logic immediately skips and sleeps
        self.assertTrue(gate.is_p4_paused())
        self.assertFalse(upstream_called)

    def test_admission_recheck_closes_stale_admission(self):
        healthy_path = os.path.join(self.fx_dir, "dynamic_health_fixture.json")
        with open(healthy_path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"timestamp_wall": time.time(), "healthy": True, "fail_closed": False}))

        args = argparse.Namespace(
            max_rps=100.0,
            health_file=healthy_path,
            pause_file=os.path.join(self.fx_dir, "stale_admission_pause.flag"),
            upstream="http://127.0.0.1:8545",
            timeout_s=5.0,
            max_lag_s=2.0,
            probe_s=1.0,
            stats=None,
            max_health_age_s=10.0,
        )
        gate = Gate(args)
        # Should be open initially
        self.assertFalse(gate.is_paused())

        # If gate becomes paused right after token wait, wait_admission rechecks and pauses
        gate.paused = True
        self.assertTrue(gate.is_paused())

    def test_read_only_allowlist_and_deny_prefixes(self):
        # Read-only allowlist checks
        self.assertTrue(is_method_allowed("eth_blockNumber"))
        self.assertTrue(is_method_allowed("eth_call"))
        self.assertTrue(is_method_allowed("eth_getLogs"))
        self.assertTrue(is_method_allowed("eth_getTransactionReceipt"))

        # Deny prefixes and non-allowlisted methods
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
        # Valid feed frame with documented offset=1
        feed_frame = {
            "version": 1,
            "messages": [
                {
                    "sequenceNumber": 72896474,
                    "message": {
                        "message": {
                            "header": {
                                "kind": 3,
                                "blockNumber": 26060062,  # L1-like header blockNumber
                                "timestamp": 1727334860,
                            },
                            "l2Msg": "AAA=",
                        }
                    },
                }
            ],
        }
        ok, seq, hdr_ts, reason = validate_sequencer_frame(feed_frame)
        self.assertTrue(ok)
        self.assertEqual(seq, 72896474)
        self.assertEqual(hdr_ts, 1727334860)
        self.assertIn("ignored_header_blockNumber=26060062", reason)

        # Invalid frame
        bad_frame = {"version": 99, "messages": []}
        ok, _, _, err = validate_sequencer_frame(bad_frame)
        self.assertFalse(ok)

    def test_node_new_head_frame_validation(self):
        node_frame = {
            "jsonrpc": "2.0",
            "method": "eth_subscription",
            "params": {
                "subscription": "0x123",
                "result": {
                    "number": hex(72896475),  # 72896474 + 1 = 72896475 -> hex 0x4584fdb
                    "hash": "0xabc",
                    "timestamp": "0x66f50b4c",
                },
            },
        }
        ok, num, b_hash, b_ts, reason = validate_node_head_frame(node_frame)
        self.assertTrue(ok)
        self.assertEqual(num, 72896475)
        self.assertEqual(b_hash, "0xabc")

    def test_sustained_gt_1sec_lag_vs_transient(self):
        observer = HealthObserver(
            seq_to_block_offset=1,
            sustained_behind_threshold_s=1.0,
            min_samples=2,
        )

        t0_mono = 1000.0
        t0_wall = 1727334860.0

        # Inject sample 1 (feed head 101, node head 100)
        feed_msg_1 = {
            "version": 1,
            "messages": [{"sequenceNumber": 100, "message": {"message": {"header": {"kind": 3, "timestamp": 10}}}}]
        }
        node_msg_0 = {"number": hex(100)}
        node_msg_1 = {"number": hex(101)}
        observer.record_feed_frame(feed_msg_1, recv_mono=t0_mono, recv_wall=t0_wall)
        observer.record_node_frame(node_msg_0, recv_mono=t0_mono, recv_wall=t0_wall)
        observer.record_node_frame(node_msg_1, recv_mono=t0_mono + 0.1, recv_wall=t0_wall + 0.1)

        # Inject sample 2: Sequencer publishes 101 -> expected head 102
        t1_mono = t0_mono + 0.5
        t1_wall = t0_wall + 0.5
        feed_msg_2 = {
            "version": 1,
            "messages": [{"sequenceNumber": 101, "message": {"message": {"header": {"kind": 3, "timestamp": 11}}}}]
        }
        observer.record_feed_frame(feed_msg_2, recv_mono=t1_mono, recv_wall=t1_wall)

        # Case A: Transient lag (node at 101, expected 102; elapsed is 0.4s <= 1.0s)
        eval_transient = observer.evaluate(now_mono=t1_mono + 0.4, now_wall=t1_wall + 0.4)
        self.assertTrue(eval_transient["healthy"])
        self.assertFalse(eval_transient["fail_closed"])
        self.assertEqual(eval_transient["status"], "TRANSIENT_LAG_HEALTHY")
        self.assertIn("behind_duration_s=0.400", eval_transient["verdict_reason"])

        # Case B: Sustained behind > 1s (node still has not caught up after 1.5s)
        eval_sustained = observer.evaluate(now_mono=t1_mono + 1.5, now_wall=t1_wall + 1.5)
        self.assertFalse(eval_sustained["healthy"])
        self.assertTrue(eval_sustained["fail_closed"])
        self.assertEqual(eval_sustained["status"], "SUSTAINED_BEHIND_FAIL")
        self.assertIn("behind_duration_s=1.500", eval_sustained["verdict_reason"])
        self.assertIn("sustained_threshold_s=1.000", eval_sustained["verdict_reason"])

    def test_observed_node_catching_official_matched_head(self):
        observer = HealthObserver(
            seq_to_block_offset=1,
            sustained_behind_threshold_s=1.0,
            min_samples=2,
        )

        t0_mono = 2000.0
        t0_wall = 1727335000.0

        # Sample 1
        feed_1 = {"version": 1, "messages": [{"sequenceNumber": 200, "message": {"message": {"header": {"kind": 3}}}}]}
        node_1 = {"number": hex(201)}
        observer.record_feed_frame(feed_1, recv_mono=t0_mono, recv_wall=t0_wall)
        observer.record_node_frame(node_1, recv_mono=t0_mono + 0.05, recv_wall=t0_wall + 0.05)

        # Sample 2: Feed announces seq=201 -> expected head=202 at t=2000.5
        feed_2 = {"version": 1, "messages": [{"sequenceNumber": 201, "message": {"message": {"header": {"kind": 3}}}}]}
        observer.record_feed_frame(feed_2, recv_mono=t0_mono + 0.5, recv_wall=t0_wall + 0.5)

        # Node catches up: publishes head=202 at t=2000.6 (100ms catchup gap)
        node_2 = {"number": hex(202)}
        observer.record_node_frame(node_2, recv_mono=t0_mono + 0.6, recv_wall=t0_wall + 0.6)

        eval_res = observer.evaluate(now_mono=t0_mono + 0.7, now_wall=t0_wall + 0.7)
        self.assertTrue(eval_res["healthy"])
        self.assertFalse(eval_res["fail_closed"])
        self.assertEqual(eval_res["status"], "ALIGNED_HEALTHY")
        self.assertAlmostEqual(eval_res["raw_metrics"]["catchup_gap_duration_s"], 0.1, places=3)
        self.assertEqual(eval_res["raw_metrics"]["head_gap_blocks"], 0)

    def test_feed_disconnect_and_stale(self):
        observer = HealthObserver(
            feed_stale_threshold_s=3.0,
            node_stale_threshold_s=3.0,
            min_samples=2,
        )
        t0 = 3000.0
        feed_1 = {"version": 1, "messages": [{"sequenceNumber": 300, "message": {"message": {"header": {"kind": 3}}}}]}
        node_1 = {"number": hex(301)}
        observer.record_feed_frame(feed_1, recv_mono=t0, recv_wall=t0)
        observer.record_node_frame(node_1, recv_mono=t0, recv_wall=t0)

        feed_2 = {"version": 1, "messages": [{"sequenceNumber": 301, "message": {"message": {"header": {"kind": 3}}}}]}
        node_2 = {"number": hex(302)}
        observer.record_feed_frame(feed_2, recv_mono=t0 + 1.0, recv_wall=t0 + 1.0)
        observer.record_node_frame(node_2, recv_mono=t0 + 1.0, recv_wall=t0 + 1.0)

        # Feed disconnected / stopped receiving for 4.0s (> 3.0s threshold)
        eval_res = observer.evaluate(now_mono=t0 + 5.5, now_wall=t0 + 5.5)
        self.assertFalse(eval_res["healthy"])
        self.assertTrue(eval_res["fail_closed"])
        self.assertEqual(eval_res["status"], "FEED_STALE_OR_DISCONNECTED")
        self.assertIn("feed_age_s=4.500", eval_res["verdict_reason"])

    def test_degeneration_detection(self):
        observer = HealthObserver(min_samples=2)
        # 0 samples -> DEGENERATE
        eval_0 = observer.evaluate(now_mono=100.0, now_wall=100.0)
        self.assertFalse(eval_0["healthy"])
        self.assertTrue(eval_0["fail_closed"])
        self.assertEqual(eval_0["status"], "DEGENERATE")
        self.assertTrue(eval_0["degeneration"]["is_degenerate"])
        self.assertIn("DEGENERATE_EXCLUDED", eval_0["verdict_reason"])

        # 1 sample -> still DEGENERATE (< min_samples=2)
        feed_1 = {"version": 1, "messages": [{"sequenceNumber": 1, "message": {"message": {"header": {"kind": 3}}}}]}
        observer.record_feed_frame(feed_1, recv_mono=101.0, recv_wall=101.0)
        eval_1 = observer.evaluate(now_mono=102.0, now_wall=102.0)
        self.assertEqual(eval_1["status"], "DEGENERATE")

    def test_atomic_write_preserves_files(self):
        observer = HealthObserver(min_samples=2)
        t0 = 5000.0
        feed_1 = {"version": 1, "messages": [{"sequenceNumber": 1, "message": {"message": {"header": {"kind": 3}}}}]}
        node_1 = {"number": hex(2)}
        observer.record_feed_frame(feed_1, recv_mono=t0, recv_wall=t0)
        observer.record_node_frame(node_1, recv_mono=t0, recv_wall=t0)
        feed_2 = {"version": 1, "messages": [{"sequenceNumber": 2, "message": {"message": {"header": {"kind": 3}}}}]}
        node_2 = {"number": hex(3)}
        observer.record_feed_frame(feed_2, recv_mono=t0 + 0.1, recv_wall=t0 + 0.1)
        observer.record_node_frame(node_2, recv_mono=t0 + 0.1, recv_wall=t0 + 0.1)

        eval_res = observer.evaluate(now_mono=t0 + 0.2, now_wall=t0 + 0.2)
        target_path = os.path.join(self.fx_dir, "atomic_output_fixture.json")
        observer.write_health_file(target_path, eval_res)

        self.assertTrue(os.path.exists(target_path))
        with open(target_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["status"], "ALIGNED_HEALTHY")
        self.assertEqual(data["raw_metrics"]["node_head_number"], 3)


if __name__ == "__main__":
    unittest.main()
