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
    normalize_funding_interval,
    compare_funding_rates,
    evaluate_ex_ante_policy_sequential,
    rebuild_pairs_from_raw,
    ASSUMED_HL_TAKER_FEE,
    ASSUMED_LIGHTER_TAKER_FEE,
    ASSUMED_ANNUAL_BORROWING_RATE,
    ASSUMED_HOLDING_DAYS,
    ASSUMED_TOTAL_CAPITAL_DENOMINATOR,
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

    def test_interval_normalization_different_periods(self):
        # 8-hour rate of 0.0008 vs 1-hour rate of 0.0001 -> both normalize to 0.0001 per hour
        res = compare_funding_rates(0.0008, 8.0, 0.0001, 1.0, target_interval_hours=1.0)
        self.assertEqual(res["status"], "VALID")
        self.assertAlmostEqual(res["normalized_rate_a"], 0.0001)
        self.assertAlmostEqual(res["normalized_rate_b"], 0.0001)
        self.assertAlmostEqual(res["spread"], 0.0)

        # Unknown interval must refuse conversion and state reason
        res_unknown = compare_funding_rates(0.0001, "UNKNOWN", 0.0001, 1.0)
        self.assertEqual(res_unknown["status"], "UNKNOWN")
        self.assertIsNone(res_unknown["spread"])
        self.assertIn("无法折算，原因是", res_unknown["reason"])

        # Missing rate must return UNKNOWN
        res_null = compare_funding_rates(None, 1.0, 0.0001, 1.0)
        self.assertEqual(res_null["status"], "UNKNOWN")
        self.assertIsNone(res_null["spread"])

    def test_late_quotes_cannot_backfill_past_decisions(self):
        # Record 1 at T=10:00, Record 2 arrives late with quote timestamp > decision time or out of order
        t1 = "2026-09-20T10:00:00+00:00"
        t2 = "2026-09-20T11:00:00+00:00"
        t_late = "2026-09-20T09:00:00+00:00"  # Out-of-order past timestamp after t2
        t_future_quote = "2026-09-20T12:30:00+00:00"  # Quote arriving later than decision time t2

        records = [
            {"timestamp": t1, "funding_spread": 0.0001},
            {"timestamp": t2, "funding_spread": 0.0001, "li_timestamp": t_future_quote},
            {"timestamp": t_late, "funding_spread": 0.0005},
            {"timestamp": "2026-09-20T13:00:00+00:00", "funding_spread": 0.0001},
            {"timestamp": "2026-09-20T14:00:00+00:00", "funding_spread": 0.0001},
            {"timestamp": "2026-09-20T15:00:00+00:00", "funding_spread": 0.0001},
            {"timestamp": "2026-09-20T16:00:00+00:00", "funding_spread": 0.0001},
        ]

        eval_res = evaluate_ex_ante_policy_sequential(records)
        self.assertEqual(eval_res["status"], "VALID")
        self.assertEqual(eval_res["late_quotes_detected"], 2)
        self.assertEqual(eval_res["valid_n"], 5)

        statuses = [h["status"] for h in eval_res["decision_history"]]
        self.assertEqual(statuses[1], "LATE_QUOTE_REJECTED_CANNOT_BACKFILL")
        self.assertEqual(statuses[2], "LATE_QUOTE_REJECTED_CANNOT_BACKFILL")

    def test_missing_funding_returns_unknown_and_degeneration(self):
        snap_file = self.snapshots_dir / "snapshots.jsonl"
        base_time = datetime.datetime(2026, 9, 1, 0, 0, tzinfo=datetime.timezone.utc)
        with open(snap_file, "w", encoding="utf-8") as f:
            for day in range(9):
                ts = (base_time + datetime.timedelta(days=day)).isoformat()
                snap = {
                    "timestamp": ts,
                    "matched_pairs": [
                        {
                            "symbol": "AAPL",
                            "hl_mark": 330.0,
                            "hl_index": 330.0,
                            "hl_funding": 0.00005,
                            "hl_basis": 0.0,
                            "li_mark": 330.0,
                            "li_index": 330.0,
                            "li_funding": None,
                            "li_basis": 0.0,
                            "funding_spread": None,
                            "funding_comparison_status": "UNKNOWN",
                            "mark_spread": 0.0,
                        }
                    ],
                }
                f.write(json.dumps(snap) + "\n")

        analyzer = PBAnalyzer(data_dir=self.data_dir, min_days=7.0)
        report = analyzer.analyze()

        self.assertEqual(report["decision"], "INSUFFICIENT_EVIDENCE")
        aapl_info = report["symbols"]["AAPL"]
        self.assertTrue(aapl_info["is_degenerate"])
        self.assertIn("MISSING_OR_UNKNOWN_FUNDING_DATA", aapl_info["degeneration_reason"])
        self.assertEqual(aapl_info["sequential_ex_ante_model"]["status"], "UNKNOWN")

    def test_capital_denominator_and_unverified_semantics(self):
        self.assertAlmostEqual(ASSUMED_TOTAL_CAPITAL_DENOMINATOR, 2.20)
        self.assertAlmostEqual(ASSUMED_HOLDING_DAYS, 7.0)

        # Near-zero denominator must trigger DEGENERATE
        degen = evaluate_ex_ante_policy_sequential([{"funding_spread": 0.0001}], capital_denominator=0.0)
        self.assertEqual(degen["status"], "DEGENERATE_DENOMINATOR_NEAR_ZERO")

    def test_rebuild_pairs_from_raw_on_sample(self):
        # Test offline reconstruction on tracked fixture slice
        raw_sample_dir = Path(__file__).parent / "fixtures" / "pb_raw_sample"
        self.assertTrue(raw_sample_dir.exists(), f"Fixture directory not found: {raw_sample_dir}")

        res = rebuild_pairs_from_raw(raw_sample_dir, max_skew_seconds=120.0)
        self.assertEqual(len(res), 2)
        self.assertEqual(res.paired_count, 2)
        self.assertEqual(res.dropped_count, 2)
        self.assertEqual(res.dropped_reasons.get("UNMATCHED_NO_COUNTERPART"), 2)
        self.assertEqual(res.funding_join_status_distribution.get("JOINED_OK"), 24)

        # Full analysis on rebuilt snapshots
        analyzer = PBAnalyzer(from_raw_dir=raw_sample_dir, max_skew_seconds=120.0)
        report = analyzer.analyze()
        self.assertEqual(report["decision"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(report["metadata"]["total_snapshots"], 2)
        self.assertEqual(report["paired_count"], 2)
        self.assertEqual(report["dropped_count"], 2)
        self.assertEqual(report["funding_join_status_distribution"].get("JOINED_OK"), 24)
        # Degenerate due to small sample size n=2 < 5
        self.assertTrue(report["symbols"]["AAPL"]["is_degenerate"])
        self.assertIn("SAMPLE_COUNT_TOO_SMALL_N<5", report["symbols"]["AAPL"]["degeneration_reason"])

    def test_time_skew_exceeded_dropped_and_counted(self):
        # 1. On tracked fixture slice with strict max_skew=5.0s (skew is ~10.16s, so must be dropped)
        raw_sample_dir = Path(__file__).parent / "fixtures" / "pb_raw_sample"
        self.assertTrue(raw_sample_dir.exists(), f"Fixture directory not found: {raw_sample_dir}")
        res_strict = rebuild_pairs_from_raw(raw_sample_dir, max_skew_seconds=5.0)
        self.assertEqual(res_strict.paired_count, 0)
        self.assertEqual(res_strict.dropped_reasons.get("TIME_SKEW_EXCEEDED"), 2)
        self.assertEqual(res_strict.dropped_reasons.get("UNMATCHED_NO_COUNTERPART"), 2)
        self.assertEqual(res_strict.dropped_count, 4)

        # 2. Minimal synthetic raw directory with 1 HL and 1 LI with 300s skew (> 120s limit)
        skew_dir = Path(self.temp_dir) / "skew_raw"
        hl_dir = skew_dir / "hyperliquid" / "2026-09-24"
        li_dir = skew_dir / "lighter" / "2026-09-24"
        hl_dir.mkdir(parents=True, exist_ok=True)
        li_dir.mkdir(parents=True, exist_ok=True)

        hl_rec = {
            "timestamp": "2026-09-24T10:00:00.000000+00:00",
            "source": "hyperliquid",
            "status_code": 200,
            "data": [{"universe": [{"name": "xyz:AAPL"}]}, [{"markPx": "337.50", "oraclePx": "337.00", "funding": "0.00005"}]],
        }
        li_rec = {
            "timestamp": "2026-09-24T10:05:00.000000+00:00",  # 300s skew
            "source": "lighter",
            "status_code": 200,
            "data": {
                "order_book": {"order_book_details": [{"symbol": "AAPL", "market_id": 113, "status": "active", "mark_price": "337.60", "index_price": "337.00"}]},
                "funding_rates": {"funding_rates": [{"market_id": 113, "exchange": "lighter", "symbol": "AAPL", "rate": 0.000032}]},
            },
        }

        with open(hl_dir / "sample.jsonl", "w", encoding="utf-8") as f:
            f.write(json.dumps(hl_rec) + "\n")
        with open(li_dir / "sample.jsonl", "w", encoding="utf-8") as f:
            f.write(json.dumps(li_rec) + "\n")

        res_skew = rebuild_pairs_from_raw(skew_dir, max_skew_seconds=120.0)
        self.assertEqual(res_skew.paired_count, 0)
        self.assertEqual(res_skew.dropped_reasons.get("TIME_SKEW_EXCEEDED"), 1)
        self.assertEqual(res_skew.dropped_count, 1)

    def test_binance_exchange_not_matched_for_lighter(self):
        # Exchange binance with same symbol must NOT match Lighter venue
        from tools.pb_pairing import join_lighter_funding
        li_item = {"symbol": "AAPL", "market_id": 113}

        # Case A: Only Binance record exists in funding rates
        fr_binance_only = {
            "funding_rates": [
                {"market_id": 113, "exchange": "binance", "symbol": "AAPL", "rate": 0.000999}
            ]
        }
        rate, match, status = join_lighter_funding(li_item, fr_binance_only)
        self.assertIsNone(rate)
        self.assertIsNone(match)
        self.assertEqual(status, "UNKNOWN_NO_MATCH")

        # Case B: Both Binance and Lighter records exist; Lighter must match its own
        fr_both = {
            "funding_rates": [
                {"market_id": 113, "exchange": "binance", "symbol": "AAPL", "rate": 0.000999},
                {"market_id": 113, "exchange": "lighter", "symbol": "AAPL", "rate": 0.000032},
            ]
        }
        rate, match, status = join_lighter_funding(li_item, fr_both)
        self.assertEqual(rate, 0.000032)
        self.assertIsNotNone(match)
        self.assertEqual(match["exchange"], "lighter")
        self.assertEqual(status, "JOINED_OK")

    def test_missing_market_id_returns_unknown_no_base_interest_rate_fallback(self):
        # Missing market_id must return None + UNKNOWN_MISSING_MARKET_ID without fallback to base_interest_rate
        from tools.pb_pairing import join_lighter_funding
        li_item = {
            "symbol": "AAPL",
            "market_id": None,
            "base_interest_rate": "0.0032",
        }
        rate, match, status = join_lighter_funding(li_item, {"funding_rates": []})
        self.assertIsNone(rate)
        self.assertIsNone(match)
        self.assertEqual(status, "UNKNOWN_MISSING_MARKET_ID")

    def test_missing_mark_price_yields_none_spread_and_distinct_exec_spread(self):
        # Missing mark price or zero mark price yields None for spread and basis
        from tools.pb_pairing import build_matched_pairs_from_payloads

        hl_payload = [
            {"universe": [{"name": "xyz:AAPL"}]},
            [
                {
                    "markPx": None,  # Missing mark price
                    "oraclePx": "337.00",
                    "funding": "0.00005",
                    "impactPxs": ["337.40", "337.60"],
                }
            ],
        ]
        li_payload = {
            "order_book": {
                "order_book_details": [
                    {
                        "symbol": "AAPL",
                        "market_id": 113,
                        "status": "active",
                        "mark_price": "337.60",
                        "index_price": "337.00",
                    }
                ]
            },
            "funding_rates": {
                "funding_rates": [
                    {"market_id": 113, "exchange": "lighter", "symbol": "AAPL", "rate": 0.000032}
                ]
            },
        }

        pairs = build_matched_pairs_from_payloads(
            hl_payload,
            li_payload,
            hl_timestamp="2026-09-24T00:00:00+00:00",
            li_timestamp="2026-09-24T00:00:10+00:00",
            symbols=["AAPL"],
        )
        self.assertEqual(len(pairs), 1)
        p = pairs[0]

        self.assertIsNone(p["hl_mark"])
        self.assertIsNone(p["mark_spread"])
        self.assertIsNone(p["hl_basis"])
        self.assertAlmostEqual(p["li_basis"], 0.60)
        self.assertAlmostEqual(p["hl_bid_ask_spread"], 0.20)
        self.assertIsNone(p["exec_bid_ask_spread"])

        # Also verify markPx = "0.0" is treated as missing / degenerate
        hl_payload_zero = [
            {"universe": [{"name": "xyz:AAPL"}]},
            [
                {
                    "markPx": "0.0",
                    "oraclePx": "337.00",
                    "funding": "0.00005",
                }
            ],
        ]
        pairs_zero = build_matched_pairs_from_payloads(
            hl_payload_zero,
            li_payload,
            hl_timestamp="2026-09-24T00:00:00+00:00",
            li_timestamp="2026-09-24T00:00:10+00:00",
            symbols=["AAPL"],
        )
        self.assertIsNone(pairs_zero[0]["hl_mark"])
        self.assertIsNone(pairs_zero[0]["mark_spread"])

    def test_changing_funding_rate_changes_rebuilt_pairs_result(self):
        # Altering rate in raw funding rates alters li_funding and funding_spread in rebuild
        from tools.pb_pairing import build_matched_pairs_from_payloads

        hl_payload = [
            {"universe": [{"name": "xyz:AAPL"}]},
            [{"markPx": "337.50", "oraclePx": "337.00", "funding": "0.000050"}],
        ]

        li_base_ob = {
            "order_book_details": [
                {
                    "symbol": "AAPL",
                    "market_id": 113,
                    "status": "active",
                    "mark_price": "337.60",
                    "index_price": "337.00",
                }
            ]
        }

        li_payload_1 = {
            "order_book": li_base_ob,
            "funding_rates": {
                "funding_rates": [
                    {"market_id": 113, "exchange": "lighter", "symbol": "AAPL", "rate": 0.000010}
                ]
            },
        }

        li_payload_2 = {
            "order_book": li_base_ob,
            "funding_rates": {
                "funding_rates": [
                    {"market_id": 113, "exchange": "lighter", "symbol": "AAPL", "rate": 0.000080}
                ]
            },
        }

        pairs_1 = build_matched_pairs_from_payloads(hl_payload, li_payload_1, "2026-09-24T00:00:00", "2026-09-24T00:00:10", symbols=["AAPL"])
        pairs_2 = build_matched_pairs_from_payloads(hl_payload, li_payload_2, "2026-09-24T00:00:00", "2026-09-24T00:00:10", symbols=["AAPL"])

        self.assertEqual(pairs_1[0]["li_funding"], 0.000010)
        self.assertEqual(pairs_2[0]["li_funding"], 0.000080)
        self.assertAlmostEqual(pairs_1[0]["funding_spread"], 0.000050 - 0.000010)
        self.assertAlmostEqual(pairs_2[0]["funding_spread"], 0.000050 - 0.000080)
        self.assertNotEqual(pairs_1[0]["funding_spread"], pairs_2[0]["funding_spread"])


if __name__ == "__main__":
    unittest.main()
