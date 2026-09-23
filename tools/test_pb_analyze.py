#!/usr/bin/env python3
"""
Offline unit tests for P-B Market Data Analyzer (tools/pb_analyze.py).
Zero-network execution testing distribution math, session classification, and decision tree logic.
"""

import datetime
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tools.pb_analyze import (
    PBAnalyzer,
    classify_market_session,
    compute_distribution_stats,
    compute_quantiles,
    ASSUMED_HL_TAKER_FEE,
    ASSUMED_LIGHTER_TAKER_FEE,
    ASSUMED_ANNUAL_BORROWING_RATE,
)


class TestPBAnalyze(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_pb_analyze_")
        self.addCleanup(shutil.rmtree, self.temp_dir, ignore_errors=True)
        self.data_dir = Path(self.temp_dir) / "data" / "raw"
        self.snapshots_dir = self.data_dir / "matched_snapshots" / "2026-09-24"
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)

    def test_compute_distribution_stats(self):
        # Empty
        res_empty = compute_distribution_stats([])
        self.assertEqual(res_empty["status"], "DEGENERATE_EMPTY")
        self.assertIsNone(res_empty["mean"])

        # Small sample n < 5
        res_small = compute_distribution_stats([1.0, 2.0, 3.0])
        self.assertEqual(res_small["status"], "DEGENERATE_SMALL_N")
        self.assertEqual(res_small["n"], 3)
        self.assertAlmostEqual(res_small["mean"], 2.0)

        # Valid sample n >= 5
        vals = [10.0, 20.0, 30.0, 40.0, 50.0]
        res_valid = compute_distribution_stats(vals)
        self.assertEqual(res_valid["status"], "VALID")
        self.assertEqual(res_valid["n"], 5)
        self.assertAlmostEqual(res_valid["mean"], 30.0)
        self.assertAlmostEqual(res_valid["min"], 10.0)
        self.assertAlmostEqual(res_valid["max"], 50.0)
        self.assertAlmostEqual(res_valid["p50"], 30.0)

    def test_session_classification(self):
        # Wednesday 2026-09-23 14:30:00 UTC (10:30:00 EDT) -> RTH_REGULAR
        dt_rth = datetime.datetime(2026, 9, 23, 14, 30, tzinfo=datetime.timezone.utc)
        self.assertEqual(classify_market_session(dt_rth), "RTH_REGULAR")

        # Wednesday 2026-09-23 11:00:00 UTC (07:00:00 EDT) -> EXT_EXTENDED
        dt_ext = datetime.datetime(2026, 9, 23, 11, 0, tzinfo=datetime.timezone.utc)
        self.assertEqual(classify_market_session(dt_ext), "EXT_EXTENDED")

        # Saturday 2026-09-26 15:00:00 UTC -> WEEKEND
        dt_wkd = datetime.datetime(2026, 9, 26, 15, 0, tzinfo=datetime.timezone.utc)
        self.assertEqual(classify_market_session(dt_wkd), "WEEKEND")

    def test_fee_assumptions_constants(self):
        self.assertAlmostEqual(ASSUMED_HL_TAKER_FEE, 0.00035)
        self.assertAlmostEqual(ASSUMED_LIGHTER_TAKER_FEE, 0.00020)
        self.assertAlmostEqual(ASSUMED_ANNUAL_BORROWING_RATE, 0.05)

    def test_decision_engine_insufficient_evidence_when_span_less_than_7_days(self):
        # Create 10 snapshots spaced by 1 hour (span = 9 hours = 0.375 days < 7.0 days)
        snap_file = self.snapshots_dir / "snapshots.jsonl"
        base_time = datetime.datetime(2026, 9, 20, 0, 0, tzinfo=datetime.timezone.utc)
        with open(snap_file, "w", encoding="utf-8") as f:
            for i in range(10):
                ts = (base_time + datetime.timedelta(hours=i)).isoformat()
                snap = {
                    "timestamp": ts,
                    "matched_pairs": [
                        {
                            "symbol": "AAPL",
                            "hl_mark": 330.0,
                            "hl_index": 330.0,
                            "hl_funding": 0.001,
                            "hl_basis": 0.0,
                            "li_mark": 330.0,
                            "li_index": 330.0,
                            "li_funding": 0.0001,
                            "li_basis": 0.0,
                            "funding_spread": 0.0009,
                            "mark_spread": 0.0,
                        }
                    ],
                }
                f.write(json.dumps(snap) + "\n")

        analyzer = PBAnalyzer(data_dir=self.data_dir, min_days=7.0)
        report = analyzer.analyze()

        self.assertEqual(report["decision"], "INSUFFICIENT_EVIDENCE")
        self.assertIn("less than required 7.0 days", report["decision_reason"])
        self.assertLess(report["metadata"]["observed_span_days"], 7.0)

    def test_decision_engine_candidate_for_paper_trading(self):
        # Create snapshots spanning 8 days with high spread (> 8% net)
        snap_file = self.snapshots_dir / "snapshots.jsonl"
        base_time = datetime.datetime(2026, 9, 1, 0, 0, tzinfo=datetime.timezone.utc)
        # Funding spread: 0.00005 per hour => 0.00005 * 24 * 365 = 43.8% gross yield!
        with open(snap_file, "w", encoding="utf-8") as f:
            for day in range(9):
                ts = (base_time + datetime.timedelta(days=day)).isoformat()
                snap = {
                    "timestamp": ts,
                    "matched_pairs": [
                        {
                            "symbol": "TSLA",
                            "hl_mark": 380.0,
                            "hl_index": 380.0,
                            "hl_funding": 0.00006,
                            "hl_basis": 0.0,
                            "li_mark": 380.0,
                            "li_index": 380.0,
                            "li_funding": 0.00001,
                            "li_basis": 0.0,
                            "funding_spread": 0.00005,
                            "mark_spread": 0.0,
                        }
                    ],
                }
                f.write(json.dumps(snap) + "\n")

        analyzer = PBAnalyzer(data_dir=self.data_dir, min_days=7.0)
        report = analyzer.analyze()

        self.assertEqual(report["decision"], "CANDIDATE_FOR_PAPER_TRADING")
        self.assertGreater(report["metadata"]["observed_span_days"], 7.0)
        self.assertIn("exceeding the 8.00% hurdle rate", report["decision_reason"])

    def test_decision_engine_no_edge_in_observed_scope(self):
        # Create snapshots spanning 8 days with near-zero spread
        snap_file = self.snapshots_dir / "snapshots.jsonl"
        base_time = datetime.datetime(2026, 9, 1, 0, 0, tzinfo=datetime.timezone.utc)
        with open(snap_file, "w", encoding="utf-8") as f:
            for day in range(9):
                ts = (base_time + datetime.timedelta(days=day)).isoformat()
                snap = {
                    "timestamp": ts,
                    "matched_pairs": [
                        {
                            "symbol": "MSFT",
                            "hl_mark": 500.0,
                            "hl_index": 500.0,
                            "hl_funding": 0.000001,
                            "hl_basis": 0.0,
                            "li_mark": 500.0,
                            "li_index": 500.0,
                            "li_funding": 0.000001,
                            "li_basis": 0.0,
                            "funding_spread": 0.0,
                            "mark_spread": 0.0,
                        }
                    ],
                }
                f.write(json.dumps(snap) + "\n")

        analyzer = PBAnalyzer(data_dir=self.data_dir, min_days=7.0)
        report = analyzer.analyze()

        self.assertEqual(report["decision"], "NO_EDGE_IN_OBSERVED_SCOPE")
        self.assertGreater(report["metadata"]["observed_span_days"], 7.0)
        self.assertIn("failing to clear the 8.00% hurdle rate", report["decision_reason"])


if __name__ == "__main__":
    unittest.main()
