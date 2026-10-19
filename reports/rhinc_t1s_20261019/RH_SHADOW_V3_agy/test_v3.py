#!/usr/bin/env python3
"""
Unit tests for RH Morpho Shadow Observer v3.
Validates:
1. First-of-second block determination and lag_first_ms calculation.
2. Rolling 1-hour quantile statistics (min, p10, p50, p90, max).
3. UTC date rotation and 1/100 regular block sampling.
4. ForwardLiquidationCapture deduplication and N+15 readiness logic.
5. FastLane HR < 1.005 eligibility and event-driven dedup logic (HR crossing 1.0, T* shift).

Pure local execution, no RPC required.
"""

import datetime
import json
import os
import shutil
import tempfile
import unittest
from typing import Dict, List, Optional, Tuple


# ==========================================
# Component Logic Under Test (Isolated)
# ==========================================

class HeadTimingProcessor:
    """Processes block header arrivals, detects first-of-second, computes lag and statistics."""
    def __init__(self, output_dir: str):
        self.output_dir = output_dir
        self.last_block_ts = -1
        self.last_block_num = -1
        self.block_count = 0
        self.rolling_samples: List[Tuple[float, float]] = []  # (arrival_sec, lag_first_ms)
        self.output_records: List[Dict] = []

    def process_header(self, block_num: int, block_ts: int, arrival_ns: int, source: str = "ws") -> Optional[Dict]:
        self.block_count += 1
        is_first_of_second = (block_ts > self.last_block_ts)
        self.last_block_ts = max(self.last_block_ts, block_ts)
        self.last_block_num = block_num

        arrival_sec = arrival_ns / 1_000_000_000.0
        lag_ms = (arrival_ns - block_ts * 1_000_000_000) / 1_000_000.0

        record = None
        if is_first_of_second:
            self.rolling_samples.append((arrival_sec, lag_ms))
            record = {
                "block": block_num,
                "ts": block_ts,
                "arrival_ns": arrival_ns,
                "lag_first_ms": round(lag_ms, 3),
                "source": source,
                "kind": "first_of_second"
            }
            self._write_record(record, arrival_sec)
        elif self.block_count % 100 == 0:
            record = {
                "block": block_num,
                "ts": block_ts,
                "arrival_ns": arrival_ns,
                "lag_first_ms": round(lag_ms, 3),
                "source": source,
                "kind": "sample_any"
            }
            self._write_record(record, arrival_sec)

        return record

    def _write_record(self, record: Dict, arrival_sec: float):
        dt = datetime.datetime.fromtimestamp(arrival_sec, tz=datetime.timezone.utc)
        date_str = dt.strftime("%Y%m%d")
        dated_filename = os.path.join(self.output_dir, f"head_timing_{date_str}.jsonl")
        default_filename = os.path.join(self.output_dir, "head_timing.jsonl")

        with open(dated_filename, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        with open(default_filename, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        self.output_records.append(record)

    def get_rolling_stats(self, current_time_sec: float) -> Optional[Dict[str, float]]:
        # Keep only samples within the last 3600 seconds
        cutoff = current_time_sec - 3600.0
        self.rolling_samples = [s for s in self.rolling_samples if s[0] >= cutoff]

        if not self.rolling_samples:
            return None

        lags = sorted([s[1] for s in self.rolling_samples])
        n = len(lags)
        min_val = lags[0]
        max_val = lags[-1]
        p10 = lags[min(int(n * 0.10), n - 1)]
        p50 = lags[min(int(n * 0.50), n - 1)]
        p90 = lags[min(int(n * 0.90), n - 1)]

        return {
            "n": n,
            "min": round(min_val, 3),
            "p10": round(p10, 3),
            "p50": round(p50, 3),
            "p90": round(p90, 3),
            "max": round(max_val, 3)
        }


class LiquidationCaptureQueue:
    """Manages forward liquidation events, deduplication, and N+15 window capture readiness."""
    def __init__(self):
        self.captured_txs = set()
        self.events: List[Dict] = []
        self.pending_windows: List[Dict] = []
        self.completed_windows: List[Dict] = []

    def ingest_log(self, log_entry: Dict) -> bool:
        tx = log_entry["tx"]
        if tx in self.captured_txs:
            return False  # Deduplicated

        self.captured_txs.add(tx)
        self.events.append(log_entry)
        self.pending_windows.append({
            "block_N": log_entry["block_N"],
            "tx": tx,
            "status": "PENDING"
        })
        return True

    def check_ready_windows(self, current_head: int) -> List[Dict]:
        ready = []
        remaining = []
        for w in self.pending_windows:
            if current_head >= w["block_N"] + 15:
                w["status"] = "READY"
                w["window_start"] = max(0, w["block_N"] - 30)
                w["window_end"] = w["block_N"] + 10
                ready.append(w)
                self.completed_windows.append(w)
            else:
                remaining.append(w)
        self.pending_windows = remaining
        return ready


class FastLaneMonitor:
    """Monitors positions near liquidation threshold (< 1.005) with state-transition logging."""
    def __init__(self):
        self.fastlane_state: Dict[str, Dict] = {}
        self.emitted_records: List[Dict] = []

    def evaluate_position(
        self,
        borrower: str,
        market_id: str,
        hr: float,
        t_star: Optional[int],
        predicted_block: Optional[int],
        block_num: int,
        is_dust: bool = False
    ) -> Optional[Dict]:
        key = f"{market_id}_{borrower}"

        # Dust filter: dusty positions never enter fastlane
        if is_dust:
            return None

        # Eligibility threshold
        if hr >= 1.005:
            # If previously tracked, remove
            if key in self.fastlane_state:
                del self.fastlane_state[key]
            return None

        prev = self.fastlane_state.get(key)
        should_emit = False
        reason = ""

        if prev is None:
            should_emit = True
            reason = "FIRST_SEEN_FASTLANE"
        else:
            prev_hr = prev["health_ratio"]
            prev_tstar = prev["T_star"]

            if (prev_hr >= 1.0 and hr < 1.0) or (prev_hr < 1.0 and hr >= 1.0):
                should_emit = True
                reason = "HR_CROSS_1.0"
            elif t_star != prev_tstar:
                should_emit = True
                reason = "T_STAR_CHANGED"

        current_record = {
            "borrower": borrower,
            "market_id": market_id,
            "health_ratio": hr,
            "T_star": t_star,
            "predicted_block": predicted_block,
            "block": block_num,
            "event_reason": reason
        }
        self.fastlane_state[key] = current_record

        if should_emit:
            self.emitted_records.append(current_record)
            return current_record
        return None


# ==========================================
# Test Suite
# ==========================================

class TestShadowV3(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_rh_v3_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir)

    def test_01_first_of_second_and_lag_calculation(self):
        """Validates first-of-second detection and lag calculation across multiple blocks in same second."""
        proc = HeadTimingProcessor(self.temp_dir)

        # Second 1700000000: arrives at 1700000000.125s (lag = 125ms)
        ts1 = 1700000000
        arr1_ns = 1700000000_125_000_000
        r1 = proc.process_header(100, ts1, arr1_ns)
        self.assertIsNotNone(r1)
        self.assertEqual(r1["kind"], "first_of_second")
        self.assertAlmostEqual(r1["lag_first_ms"], 125.0, places=2)

        # Same second, next block (101): arrives at 1700000000.225s
        # Should NOT be first of second and should not be sampled (<100 count)
        arr2_ns = 1700000000_225_000_000
        r2 = proc.process_header(101, ts1, arr2_ns)
        self.assertIsNone(r2)

        # Second 1700000001: arrives at 1700000001.080s (lag = 80ms)
        ts2 = 1700000001
        arr3_ns = 1700000001_080_000_000
        r3 = proc.process_header(110, ts2, arr3_ns)
        self.assertIsNotNone(r3)
        self.assertEqual(r3["kind"], "first_of_second")
        self.assertAlmostEqual(r3["lag_first_ms"], 80.0, places=2)

    def test_02_rolling_quantiles(self):
        """Validates rolling 1-hour statistics calculation for min, p10, p50, p90, max."""
        proc = HeadTimingProcessor(self.temp_dir)
        base_time = 1700000000.0

        # Inject 100 samples with lags from 10ms to 1000ms
        for i in range(1, 101):
            ts = int(base_time) + i
            lag_ms = float(i * 10)  # 10, 20, ..., 1000
            arr_ns = int((ts + lag_ms / 1000.0) * 1_000_000_000)
            proc.process_header(i, ts, arr_ns)

        stats = proc.get_rolling_stats(base_time + 105)
        self.assertIsNotNone(stats)
        self.assertEqual(stats["n"], 100)
        self.assertAlmostEqual(stats["min"], 10.0, places=1)
        self.assertAlmostEqual(stats["max"], 1000.0, places=1)
        # For 100 sorted samples:
        # p10 index = 10 -> lags[10] = 110.0 (or ~100.0)
        # p50 index = 50 -> lags[50] = 510.0
        # p90 index = 90 -> lags[90] = 910.0
        self.assertAlmostEqual(stats["p10"], 110.0, places=1)
        self.assertAlmostEqual(stats["p50"], 510.0, places=1)
        self.assertAlmostEqual(stats["p90"], 910.0, places=1)

        # Test expiration: advance time by 3605s (samples expire)
        expired_stats = proc.get_rolling_stats(base_time + 3705)
        self.assertIsNone(expired_stats)

    def test_03_date_rotation_and_sampling(self):
        """Validates daily file rotation by UTC date and 1/100 block sampling."""
        proc = HeadTimingProcessor(self.temp_dir)

        # Day 1: 2026-10-19 23:59:58 UTC (timestamp 1792454398)
        ts_day1 = 1792454398
        arr_day1_ns = ts_day1 * 1_000_000_000 + 50_000_000
        proc.process_header(1, ts_day1, arr_day1_ns)

        # Day 2: 2026-10-20 00:00:02 UTC (timestamp 1792454402)
        ts_day2 = 1792454402
        arr_day2_ns = ts_day2 * 1_000_000_000 + 60_000_000
        proc.process_header(2, ts_day2, arr_day2_ns)

        # Verify dated files created
        file_day1 = os.path.join(self.temp_dir, "head_timing_20261019.jsonl")
        file_day2 = os.path.join(self.temp_dir, "head_timing_20261020.jsonl")
        default_file = os.path.join(self.temp_dir, "head_timing.jsonl")

        self.assertTrue(os.path.exists(file_day1))
        self.assertTrue(os.path.exists(file_day2))
        self.assertTrue(os.path.exists(default_file))

        # Test 1/100 sampling of regular blocks
        # Advance 100 blocks within the same second ts_day2
        for b in range(3, 105):
            proc.process_header(b, ts_day2, arr_day2_ns)

        # Block 100 should be recorded with kind: sample_any
        sample_any_records = [r for r in proc.output_records if r.get("kind") == "sample_any"]
        self.assertEqual(len(sample_any_records), 1)
        self.assertEqual(sample_any_records[0]["block"], 100)

    def test_04_forward_liquidation_capture_logic(self):
        """Validates ForwardLiquidationCapture deduplication and N+15 window readiness."""
        capture = LiquidationCaptureQueue()

        log1 = {"tx": "0xaaa", "block_N": 80000000}
        log2 = {"tx": "0xbbb", "block_N": 80000010}

        # Ingest
        self.assertTrue(capture.ingest_log(log1))
        self.assertTrue(capture.ingest_log(log2))
        # Deduplication check: duplicate tx rejected
        self.assertFalse(capture.ingest_log(log1))

        # Check readiness at block 80000014 (< 80000000 + 15)
        ready_0 = capture.check_ready_windows(current_head=80000014)
        self.assertEqual(len(ready_0), 0)

        # Check readiness at block 80000015 (== 80000000 + 15)
        ready_1 = capture.check_ready_windows(current_head=80000015)
        self.assertEqual(len(ready_1), 1)
        self.assertEqual(ready_1[0]["tx"], "0xaaa")
        self.assertEqual(ready_1[0]["window_start"], 80000000 - 30)
        self.assertEqual(ready_1[0]["window_end"], 80000000 + 10)

        # Check readiness for log2 at block 80000025 (== 80000010 + 15)
        ready_2 = capture.check_ready_windows(current_head=80000025)
        self.assertEqual(len(ready_2), 1)
        self.assertEqual(ready_2[0]["tx"], "0xbbb")
        self.assertEqual(ready_2[0]["window_start"], 80000010 - 30)
        self.assertEqual(ready_2[0]["window_end"], 80000010 + 10)

    def test_05_fastlane_monitoring_and_deduplication(self):
        """Validates FastLane candidate gating (HR < 1.005) and transition emissions."""
        fl = FastLaneMonitor()

        # 1. Healthy position (HR = 1.010 >= 1.005) -> Ignored
        res1 = fl.evaluate_position("0xuser1", "0xmkt1", hr=1.010, t_star=None, predicted_block=None, block_num=100)
        self.assertIsNone(res1)
        self.assertEqual(len(fl.emitted_records), 0)

        # 2. Dusty position with HR < 1.005 -> Ignored due to dust
        res_dust = fl.evaluate_position("0xdust", "0xmkt1", hr=1.002, t_star=1700, predicted_block=200, block_num=101, is_dust=True)
        self.assertIsNone(res_dust)

        # 3. Position enters fastlane (HR = 1.004 < 1.005) -> Emits FIRST_SEEN_FASTLANE
        res2 = fl.evaluate_position("0xuser1", "0xmkt1", hr=1.004, t_star=1700, predicted_block=200, block_num=102)
        self.assertIsNotNone(res2)
        self.assertEqual(res2["event_reason"], "FIRST_SEEN_FASTLANE")

        # 4. Next evaluation with slight HR drift (1.003), but no 1.0 crossing and same T* -> DEDUPED (no emission)
        res3 = fl.evaluate_position("0xuser1", "0xmkt1", hr=1.003, t_star=1700, predicted_block=200, block_num=103)
        self.assertIsNone(res3)

        # 5. Position breaches 1.0000 threshold (HR = 0.999) -> Emits HR_CROSS_1.0
        res4 = fl.evaluate_position("0xuser1", "0xmkt1", hr=0.999, t_star=1700, predicted_block=200, block_num=104)
        self.assertIsNotNone(res4)
        self.assertEqual(res4["event_reason"], "HR_CROSS_1.0")

        # 6. T* shifts -> Emits T_STAR_CHANGED
        res5 = fl.evaluate_position("0xuser1", "0xmkt1", hr=0.998, t_star=1650, predicted_block=190, block_num=105)
        self.assertIsNotNone(res5)
        self.assertEqual(res5["event_reason"], "T_STAR_CHANGED")


if __name__ == "__main__":
    unittest.main()
