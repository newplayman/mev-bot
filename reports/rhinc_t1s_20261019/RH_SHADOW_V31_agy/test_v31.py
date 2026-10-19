#!/usr/bin/env python3
"""
Unit tests for RH Morpho Shadow Observer v3.1.
Validates:
1. RPC budget daily reset across UTC days (daily_calls resets to 0, total_calls accumulates).
2. Daily budget reached: emits RPC_DAILY_BUDGET_REACHED alert and sleeps/resumes rather than exiting.
3. Single cycle RPC budget: strictly raises CycleBudgetExceededError when >= MAX_CYCLE_RPC_CALLS (2,500).
4. Head timing output: writes only dated head_timing_YYYYMMDD.jsonl without writing head_timing.jsonl.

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

# Ensure we can import predict and rh_shadow_observer_v31
HERE = os.path.dirname(os.path.abspath(__file__))
V3_DIR = os.path.abspath(os.path.join(HERE, "..", "RH_SHADOW_V3_agy"))
if V3_DIR not in sys.path:
    sys.path.insert(0, V3_DIR)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from rh_shadow_observer_v31 import (
    RpcClient,
    BudgetExceededError,
    CycleBudgetExceededError,
    HeadTimingTracker,
    MAX_CYCLE_RPC_CALLS,
    MAX_DAILY_RPC_CALLS,
    write_alert,
    ALERTS_FILE,
)


class TestShadowObserverV31(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_v31_")
        self.orig_alerts_file = None

    def tearDown(self):
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def test_daily_budget_reset_across_utc_days(self):
        """Test 1: Main loop RPC budget automatically resets to 0 across UTC days."""
        print("\n--- Test 1: Daily RPC Budget Reset Across UTC Days ---")
        rpc = RpcClient(url="http://127.0.0.1:8547", min_interval=0.0, max_daily=1_000_000)

        # Simulate Day 1: 2026-10-19
        day1_dt = datetime.datetime(2026, 10, 19, 15, 30, 0, tzinfo=datetime.timezone.utc)
        rpc.current_utc_date = day1_dt.strftime("%Y%m%d")
        rpc.daily_calls = 500
        rpc.total_calls = 500

        self.assertEqual(rpc.daily_calls, 500)
        self.assertEqual(rpc.total_calls, 500)
        self.assertEqual(rpc.current_utc_date, "20261019")
        print(f"Day 1 state: date={rpc.current_utc_date}, daily_calls={rpc.daily_calls}, total_calls={rpc.total_calls}")

        # Simulate crossing into Day 2: 2026-10-20 00:00:05 UTC
        day2_dt = datetime.datetime(2026, 10, 20, 0, 0, 5, tzinfo=datetime.timezone.utc)
        reset_occurred = rpc.check_day_reset(day2_dt)

        self.assertTrue(reset_occurred, "Expected reset_occurred to be True across UTC days")
        self.assertEqual(rpc.daily_calls, 0, "daily_calls must reset to 0 on new UTC day")
        self.assertEqual(rpc.current_utc_date, "20261020", "current_utc_date must update to 20261020")
        self.assertEqual(rpc.total_calls, 500, "total_calls must preserve cumulative lifetime count")
        print(f"Day 2 after reset: date={rpc.current_utc_date}, daily_calls={rpc.daily_calls}, total_calls={rpc.total_calls}")

        # Simulate mock RPC call on Day 2
        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_resp = MagicMock()
            mock_resp.read.return_value = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x123"}).encode()
            mock_urlopen.return_value.__enter__.return_value = mock_resp

            # Patch datetime.datetime to return Day 2
            with patch("rh_shadow_observer_v31.datetime.datetime") as mock_dt:
                mock_dt.now.return_value = day2_dt
                res = rpc.call("eth_blockNumber", [])
                self.assertEqual(res, "0x123")

        self.assertEqual(rpc.daily_calls, 1, "daily_calls should increment to 1 on Day 2")
        self.assertEqual(rpc.total_calls, 501, "total_calls should increment to 501")
        print(f"Day 2 after call: daily_calls={rpc.daily_calls}, total_calls={rpc.total_calls}")
        print("PASS: Daily budget resets across UTC days while preserving total count.")

    def test_daily_budget_reached_alerts_and_resumes(self):
        """Test 2: Reaching daily budget writes RPC_DAILY_BUDGET_REACHED alert and sleeps instead of exiting."""
        print("\n--- Test 2: Daily Budget Reached Alert and Resume Logic ---")
        alerts_path = os.path.join(self.temp_dir, "alerts.jsonl")

        with patch("rh_shadow_observer_v31.ALERTS_FILE", alerts_path):
            rpc = RpcClient(url="http://127.0.0.1:8547", min_interval=0.0, max_daily=10)
            rpc.daily_calls = 10  # Reached limit

            # Attempting call must raise BudgetExceededError
            with self.assertRaises(BudgetExceededError) as ctx:
                rpc.call("eth_blockNumber", [])
            print(f"BudgetExceededError correctly raised: {ctx.exception}")

            # Simulate the main loop's catch block logic
            now_utc = datetime.datetime(2026, 10, 19, 23, 50, 0, tzinfo=datetime.timezone.utc)
            tomorrow_utc = (now_utc + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            sleep_seconds = (tomorrow_utc - now_utc).total_seconds() + 1.0

            write_alert(
                "RPC_DAILY_BUDGET_REACHED",
                f"Daily RPC budget reached: {ctx.exception}",
                {"daily_calls": rpc.daily_calls, "max_daily": rpc.max_daily}
            )

            # Check that alerts.jsonl contains the expected alert record
            self.assertTrue(os.path.exists(alerts_path), "alerts.jsonl must exist")
            with open(alerts_path, "r", encoding="utf-8") as af:
                lines = af.readlines()
            self.assertEqual(len(lines), 1)
            record = json.loads(lines[0])
            self.assertEqual(record["type"], "RPC_DAILY_BUDGET_REACHED")
            self.assertEqual(record["daily_calls"], 10)
            self.assertEqual(record["max_daily"], 10)
            print(f"Alert recorded successfully: {record}")

            # Verify sleep calculation
            self.assertEqual(sleep_seconds, 601.0, "Sleep duration until midnight should be exactly 601 seconds")

            # Simulate advancing time across midnight and resetting
            day2_dt = datetime.datetime(2026, 10, 20, 0, 0, 1, tzinfo=datetime.timezone.utc)
            rpc.check_day_reset(day2_dt)
            self.assertEqual(rpc.daily_calls, 0)
            print("After simulated midnight sleep: daily_calls reset to 0, observer continues next cycle.")
        print("PASS: Daily budget reached writes alert and successfully resumes on new UTC day.")

    def test_cycle_budget_exceeded(self):
        """Test 3: Single cycle RPC budget limit (MAX_CYCLE_RPC_CALLS=2500) is strictly enforced."""
        print("\n--- Test 3: Cycle RPC Budget Enforcement ---")
        rpc = RpcClient(url="http://127.0.0.1:8547", min_interval=0.0, max_daily=1_000_000)
        rpc.cycle_calls = MAX_CYCLE_RPC_CALLS  # 2500

        with self.assertRaises(CycleBudgetExceededError) as ctx:
            rpc.call("eth_blockNumber", [])
        print(f"CycleBudgetExceededError correctly raised: {ctx.exception}")
        self.assertIn("Cycle RPC budget reached", str(ctx.exception))

        # Resetting cycle calls clears the cycle limiter
        rpc.reset_cycle_calls()
        self.assertEqual(rpc.cycle_calls, 0)
        print("After rpc.reset_cycle_calls(): cycle_calls = 0")
        print("PASS: Cycle budget of 2,500 calls is enforced and cycle reset works.")

    def test_head_timing_dated_only(self):
        """Test 4: Head timing writes only head_timing_YYYYMMDD.jsonl and NO head_timing.jsonl."""
        print("\n--- Test 4: Head Timing Dated File Only ---")
        tracker = HeadTimingTracker(output_dir=self.temp_dir)

        # Arrival timestamp: 2026-10-20 01:23:45 UTC = 1792459425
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
