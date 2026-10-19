#!/usr/bin/env python3
"""
Unit tests for RH Morpho Shadow Observer v3.2.
Validates SPEC RH_SHADOW_V32 requirements:
1. No RPC budget limits: RpcClient does not raise budget errors regardless of call count.
2. Node lag backoff guardrail: When head lag behind wall clock > 50 blocks (~5s), drops concurrency
   to 1, writes alert to alerts.jsonl, and automatically recovers to target concurrency once lag clears.
3. FastLane acceleration: FastLane re-audits positions every 2.0 seconds (FASTLANE_CHECK_INTERVAL = 2.0).
4. Head timing output: strictly writes dated head_timing_YYYYMMDD.jsonl and no legacy duplicate file.

Pure local offline execution, zero external RPC required.
"""

import datetime
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from typing import Any, Dict
from unittest.mock import patch, MagicMock

# Ensure we can import predict and rh_shadow_observer_v32
HERE = os.path.dirname(os.path.abspath(__file__))
V3_DIR = os.path.abspath(os.path.join(HERE, "..", "RH_SHADOW_V3_agy"))
if V3_DIR not in sys.path:
    sys.path.insert(0, V3_DIR)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from rh_shadow_observer_v32 import (
    RpcClient,
    BudgetExceededError,
    CycleBudgetExceededError,
    HeadTimingTracker,
    FastLane,
    ShadowObserverV3,
    FASTLANE_CHECK_INTERVAL,
    MAX_NODE_LAG_BLOCKS,
    MAX_NODE_LAG_SECONDS,
    DEFAULT_CONCURRENCY,
    write_alert,
    ALERTS_FILE,
)


class TestShadowObserverV32(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_v32_")

    def tearDown(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def test_no_budget_limits_enforced(self):
        """Test 1: RpcClient enforces zero budget caps on own node, never raising BudgetExceededError."""
        print("\n--- Test 1: No RPC Budget Limits on Own Node ---")
        rpc = RpcClient(url="http://127.0.0.1:8547", min_interval=0.0)

        # Pre-set call counters way beyond previous v3.1 limits (1,000,000 daily, 2,500 cycle)
        rpc.daily_calls = 5_000_000
        rpc.cycle_calls = 50_000
        rpc.total_calls = 10_000_000

        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_resp = MagicMock()
            mock_resp.read.return_value = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x58799a9"}).encode()
            mock_urlopen.return_value.__enter__.return_value = mock_resp

            # 1. Single call should succeed without raising any budget exception
            res = rpc.call("eth_blockNumber", [])
            self.assertEqual(res, "0x58799a9")
            self.assertEqual(rpc.daily_calls, 5_000_001)
            self.assertEqual(rpc.cycle_calls, 50_001)
            self.assertEqual(rpc.total_calls, 10_000_001)
            print(f"Single call succeeded: daily_calls={rpc.daily_calls}, cycle_calls={rpc.cycle_calls}, total_calls={rpc.total_calls}")

            # 2. Batch call should also succeed without budget exceptions and increment counters
            mock_batch_resp = MagicMock()
            mock_batch_resp.read.return_value = json.dumps([
                {"jsonrpc": "2.0", "id": 10_000_002, "result": "0x111"},
                {"jsonrpc": "2.0", "id": 10_000_003, "result": "0x222"},
            ]).encode()
            mock_urlopen.return_value.__enter__.return_value = mock_batch_resp

            batch_res = rpc.batch_call([
                ("eth_call", [{"to": "0x123", "data": "0xabc"}, "latest"]),
                ("eth_call", [{"to": "0x456", "data": "0xdef"}, "latest"]),
            ])
            self.assertEqual(len(batch_res), 2)
            self.assertEqual(rpc.daily_calls, 5_000_003)
            self.assertEqual(rpc.cycle_calls, 50_003)
            self.assertEqual(rpc.total_calls, 10_000_003)
            print(f"Batch call (2 items) succeeded: daily_calls={rpc.daily_calls}, cycle_calls={rpc.cycle_calls}")

        print("PASS: No budget limits are enforced; calls succeed and counters track accurately.")

    def test_node_lag_backoff_and_recovery(self):
        """Test 2: When head lag > 50 blocks (~5s), drops concurrency to 1 and logs alert; recovers when lag clears."""
        print("\n--- Test 2: Node Lag Backoff Guardrail and Automatic Recovery ---")
        alerts_path = os.path.join(self.temp_dir, "alerts.jsonl")

        with patch("rh_shadow_observer_v32.ALERTS_FILE", alerts_path), \
             patch("rh_shadow_observer_v32.time.sleep") as mock_sleep:

            rpc = RpcClient(url="http://127.0.0.1:8547", min_interval=0.0)
            with patch.object(ShadowObserverV3, "_load_markets"), \
                 patch.object(ShadowObserverV3, "_load_borrowers"), \
                 patch.object(ShadowObserverV3, "_load_checkpoint"):
                observer = ShadowObserverV3(rpc_client=rpc, concurrency=8)

            self.assertEqual(observer.target_concurrency, 8)
            self.assertEqual(observer.current_concurrency, 8)

            # Step A: Simulate head lag > 50 blocks (6 seconds lag = ~60 blocks)
            # arrival_ts = 1792428000.0, head_ts = 1792427994 (lag = 6.0s > 5.0s)
            arrival_ts_stale = 1792428000.0
            call_count = 0

            def mock_rpc_call(method, params):
                nonlocal call_count
                call_count += 1
                if method == "eth_blockNumber":
                    return "0x58799a9"  # 92772777
                elif method == "eth_getBlockByNumber":
                    # First check returns stale block timestamp
                    if call_count <= 2:
                        return {"timestamp": hex(int(arrival_ts_stale - 6.0))}  # 6s lag
                    # Second check returns fresh caught-up block timestamp
                    return {"timestamp": hex(int(arrival_ts_stale - 1.0))}  # 1s lag (normal)
                return "0x0"

            with patch.object(rpc, "call", side_effect=mock_rpc_call), \
                 patch("rh_shadow_observer_v32.time.time", return_value=arrival_ts_stale):

                head_num, head_ts = observer.check_node_health()

            # Verify that backoff occurred during the stale check
            self.assertTrue(mock_sleep.called)
            mock_sleep.assert_called_with(5.0)

            # Verify alert file written
            self.assertTrue(os.path.exists(alerts_path), "alerts.jsonl must be created on stale head lag")
            with open(alerts_path, "r", encoding="utf-8") as f:
                alert_lines = [json.loads(line) for line in f]
            self.assertEqual(len(alert_lines), 1)
            alert = alert_lines[0]
            self.assertEqual(alert["type"], "NODE_LAG_BEHIND")
            self.assertEqual(alert["concurrency"], 1)
            self.assertGreater(alert["lag_seconds"], 5.0)
            print(f"Alert written upon lag > 50 blocks: {alert['message']}")

            # Verify that concurrency recovered back to target (8) once head caught up
            self.assertEqual(observer.current_concurrency, 8)
            self.assertEqual(observer.target_concurrency, 8)
            self.assertEqual(head_num, int("0x58799a9", 16))
            print(f"Concurrency successfully recovered to target: {observer.current_concurrency}")

        print("PASS: Concurrency drops to 1 with alert on head lag > 50 blocks, then restores to 8 upon recovery.")

    def test_fastlane_2s_interval(self):
        """Test 3: FastLane checks positions every 2 seconds (FASTLANE_CHECK_INTERVAL = 2.0)."""
        print("\n--- Test 3: FastLane 2.0s Interval ---")
        self.assertEqual(FASTLANE_CHECK_INTERVAL, 2.0, "FASTLANE_CHECK_INTERVAL must be 2.0s")

        rpc = RpcClient(url="http://127.0.0.1:8547", min_interval=0.0)
        mock_observer = MagicMock()
        mock_observer.active_predictions = {
            "mkt1_user1": {"market": "0x111", "borrower": "0x222", "health_ratio": 1.002}
        }
        mock_observer.market_map = {}

        fastlane = FastLane(rpc_client=rpc, observer=mock_observer)
        self.assertEqual(fastlane.last_check_ts, 0.0)

        # Call at t = 100.0: should execute and update last_check_ts
        with patch("rh_shadow_observer_v32.time.time", return_value=100.0):
            fastlane.check_fastlane_positions(current_head=1000, current_ts=100)
            self.assertEqual(fastlane.last_check_ts, 100.0)
            print(f"Initial check at t=100.0: last_check_ts={fastlane.last_check_ts}")

        # Call at t = 101.0 (1.0s elapsed < 2.0s): must be skipped, last_check_ts unchanged
        with patch("rh_shadow_observer_v32.time.time", return_value=101.0):
            fastlane.check_fastlane_positions(current_head=1001, current_ts=101)
            self.assertEqual(fastlane.last_check_ts, 100.0, "Check must be skipped when elapsed < 2.0s")
            print(f"Skipped check at t=101.0: last_check_ts still {fastlane.last_check_ts}")

        # Call at t = 102.1 (2.1s elapsed >= 2.0s): must execute and update last_check_ts
        with patch("rh_shadow_observer_v32.time.time", return_value=102.1):
            fastlane.check_fastlane_positions(current_head=1002, current_ts=102)
            self.assertEqual(fastlane.last_check_ts, 102.1, "Check must trigger when elapsed >= 2.0s")
            print(f"Triggered check at t=102.1: last_check_ts updated to {fastlane.last_check_ts}")

        print("PASS: FastLane interval is strictly 2.0 seconds.")

    def test_head_timing_dated_only(self):
        """Test 4: Head timing writes only dated head_timing_YYYYMMDD.jsonl and NO legacy head_timing.jsonl."""
        print("\n--- Test 4: Head Timing Dated File Only ---")
        tracker = HeadTimingTracker(output_dir=self.temp_dir)

        arrival_sec = 1792459425.123
        record = {
            "block": 21000000,
            "ts": 1792459424,
            "arrival_ns": int(arrival_sec * 1e9),
            "lag_first_ms": 123.0,
            "source": "ws",
            "kind": "first_of_second"
        }

        tracker._write_timing_record(record, arrival_sec)

        dated_file = os.path.join(self.temp_dir, "head_timing_20261020.jsonl")
        legacy_file = os.path.join(self.temp_dir, "head_timing.jsonl")

        self.assertTrue(os.path.exists(dated_file), f"Dated file must exist: {dated_file}")
        self.assertFalse(os.path.exists(legacy_file), f"Legacy head_timing.jsonl must NOT exist: {legacy_file}")

        with open(dated_file, "r", encoding="utf-8") as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 1)
        parsed = json.loads(lines[0])
        self.assertEqual(parsed["block"], 21000000)
        self.assertEqual(parsed["kind"], "first_of_second")
        print(f"Dated file created: {os.path.basename(dated_file)} with content: {parsed}")
        print("Confirmed: legacy head_timing.jsonl was NOT generated.")
        print("PASS: Head timing strictly outputs dated file only.")


if __name__ == "__main__":
    unittest.main()
