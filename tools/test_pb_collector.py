#!/usr/bin/env python3
"""
Offline unit tests for P-B Market Data Collector (tools/pb_collector.py).
Zero-network execution using mock objects and offline fixture slices.
"""

import hashlib
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tools.pb_collector import PBCollector, RateLimiter

ROOT = Path(__file__).resolve().parent.parent


class TestPBCollector(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="test_pb_collector_")
        self.addCleanup(shutil.rmtree, self.temp_dir, ignore_errors=True)

        self.config_path = Path(self.temp_dir) / "test_config.toml"
        config_content = f"""
project = "RH_NONATOMIC_RADAR_TEST"
mode = "READONLY_RESEARCH"

[safety]
trading_enabled = false
signing_enabled = false
broadcast_enabled = false
max_requests_per_second = 1.0
hyperliquid_max_rps = 10.0
lighter_max_rps = 10.0
bridge_max_rps = 10.0

[sources]
shared_exports_dir = "{self.temp_dir}/shared_exports"

[sampling]
interval_seconds = 1.0
bridge_interval_seconds = 10.0
raw_storage_dir = "{self.temp_dir}/data/raw"
gaps_file = "{self.temp_dir}/data/gaps.jsonl"
min_disk_free_gb = 1.0
"""
        with open(self.config_path, "w", encoding="utf-8") as f:
            f.write(config_content)

        self.collector = PBCollector(self.config_path)

    def test_rate_limiter_pacing(self):
        limiter = RateLimiter(max_rps=20.0)  # min interval 0.05s
        t0 = time.monotonic()
        limiter.wait()
        limiter.wait()
        elapsed = time.monotonic() - t0
        self.assertGreaterEqual(elapsed, 0.04)

    def test_backoff_logic(self):
        source = "test_src"
        self.assertNotIn(source, self.collector.backoff_state)
        with patch("time.sleep") as mock_sleep:
            self.collector._apply_backoff(source)
            self.assertEqual(self.collector.backoff_state[source], 10.0)
            self.collector._apply_backoff(source)
            self.assertEqual(self.collector.backoff_state[source], 20.0)
            self.collector._apply_backoff(source)
            self.assertEqual(self.collector.backoff_state[source], 40.0)
            self.collector._reset_backoff(source)
            self.assertNotIn(source, self.collector.backoff_state)

    def test_record_gap_structure(self):
        self.collector.record_gap(
            source="lighter",
            target="orderBookDetails",
            error_type="RATE_LIMIT_429",
            details={"status": 429},
        )
        self.assertTrue(self.collector.gaps_file.exists())
        with open(self.collector.gaps_file, "r", encoding="utf-8") as f:
            lines = [json.loads(line) for line in f if line.strip()]
        self.assertEqual(len(lines), 1)
        gap = lines[0]
        self.assertEqual(gap["source"], "lighter")
        self.assertEqual(gap["target"], "orderBookDetails")
        self.assertEqual(gap["error_type"], "RATE_LIMIT_429")
        self.assertIn("timestamp", gap)

    def test_write_raw_record_with_hash(self):
        raw_text = '{"status": "ok", "value": 12345}'
        expected_sha = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        filepath = self.collector.write_raw_record(
            source="hyperliquid",
            endpoint="https://api.hyperliquid.xyz/info",
            status_code=200,
            latency_ms=45.2,
            raw_text=raw_text,
            parsed_data={"status": "ok", "value": 12345},
        )
        self.assertTrue(filepath.exists())
        with open(filepath, "r", encoding="utf-8") as f:
            rec = json.loads(f.readline().strip())
        self.assertEqual(rec["source"], "hyperliquid")
        self.assertEqual(rec["sha256"], expected_sha)
        self.assertEqual(rec["status_code"], 200)
        self.assertAlmostEqual(rec["latency_ms"], 45.2)

    def test_disk_space_guard(self):
        # When disk free is smaller than threshold, collector should halt
        self.collector.min_disk_free_gb = 999999.0
        with patch.object(self.collector, "fetch_hyperliquid", return_value=None):
            summary = self.collector.collect_cycle()
        self.assertEqual(summary["status"], "HALTED_LOW_DISK")
        self.assertFalse(self.collector.running)

    def test_matched_pairs_parsing(self):
        # Offline fixture slice for Hyperliquid and Lighter
        hl_fixture = [
            {
                "universe": [
                    {"name": "xyz:AAPL", "szDecimals": 3},
                    {"name": "xyz:TSLA", "szDecimals": 3},
                ]
            },
            [
                {
                    "markPx": "337.50",
                    "oraclePx": "337.00",
                    "funding": "0.00005",
                },
                {
                    "markPx": "380.00",
                    "oraclePx": "379.50",
                    "funding": "0.00006",
                },
            ],
        ]

        li_fixture = {
            "order_book": {
                "order_book_details": [
                    {
                        "symbol": "AAPL",
                        "status": "active",
                        "mark_price": "337.60",
                        "index_price": "337.00",
                        "base_interest_rate": "0.0032",
                    },
                    {
                        "symbol": "TSLA",
                        "status": "active",
                        "mark_price": "379.80",
                        "index_price": "379.50",
                        "base_interest_rate": "0.0032",
                    },
                ]
            },
            "funding_rates": {},
        }

        with patch.object(self.collector, "fetch_hyperliquid", return_value=hl_fixture), \
             patch.object(self.collector, "fetch_lighter", return_value=li_fixture), \
             patch.object(self.collector, "read_pa_shared_exports", return_value=None), \
             patch.object(self.collector, "fetch_yahoo_quotes", return_value={"AAPL": {"regularMarketPrice": 337.1}}), \
             patch.object(self.collector, "fetch_bridge_quotes", return_value=None):

            summary = self.collector.collect_cycle()

        matched = summary.get("matched_pairs", [])
        self.assertEqual(len(matched), 2)

        aapl = next(p for p in matched if p["symbol"] == "AAPL")
        self.assertEqual(aapl["hl_mark"], 337.50)
        self.assertEqual(aapl["hl_index"], 337.00)
        self.assertAlmostEqual(aapl["hl_basis"], 0.50)
        self.assertEqual(aapl["li_mark"], 337.60)
        self.assertEqual(aapl["li_index"], 337.00)
        self.assertAlmostEqual(aapl["li_basis"], 0.60)
        self.assertAlmostEqual(aapl["mark_spread"], -0.10)
        # Missing market_id must NOT fallback to base_interest_rate (audit F4); returns None + UNKNOWN_MISSING_MARKET_ID
        self.assertIsNone(aapl["li_funding"])
        self.assertIsNone(aapl["funding_spread"])
        self.assertEqual(aapl["funding_comparison_status"], "UNKNOWN")
        self.assertEqual(aapl["funding_join_status"], "UNKNOWN_MISSING_MARKET_ID")

    def test_funding_response_change_changes_pairing_result(self):
        hl_fixture = [
            {"universe": [{"name": "xyz:AAPL", "szDecimals": 3}]},
            [{"markPx": "337.50", "oraclePx": "337.00", "funding": "0.00005"}],
        ]

        li_base_ob = {
            "order_book_details": [
                {
                    "symbol": "AAPL",
                    "market_id": 113,
                    "status": "active",
                    "mark_price": "337.60",
                    "index_price": "337.00",
                    "base_interest_rate": "0.0032",
                }
            ]
        }

        # Run A: funding rate is 0.000100
        li_fixture_a = {
            "order_book": li_base_ob,
            "funding_rates": {
                "funding_rates": [
                    {"market_id": 113, "exchange": "lighter", "symbol": "AAPL", "rate": 0.000100}
                ]
            },
        }

        # Run B: funding rate changes to 0.000450
        li_fixture_b = {
            "order_book": li_base_ob,
            "funding_rates": {
                "funding_rates": [
                    {"market_id": 113, "exchange": "lighter", "symbol": "AAPL", "rate": 0.000450}
                ]
            },
        }

        with patch.object(self.collector, "fetch_hyperliquid", return_value=hl_fixture), \
             patch.object(self.collector, "fetch_lighter", return_value=li_fixture_a), \
             patch.object(self.collector, "read_pa_shared_exports", return_value=None), \
             patch.object(self.collector, "fetch_yahoo_quotes", return_value={}), \
             patch.object(self.collector, "fetch_bridge_quotes", return_value=None):
            summary_a = self.collector.collect_cycle()

        with patch.object(self.collector, "fetch_hyperliquid", return_value=hl_fixture), \
             patch.object(self.collector, "fetch_lighter", return_value=li_fixture_b), \
             patch.object(self.collector, "read_pa_shared_exports", return_value=None), \
             patch.object(self.collector, "fetch_yahoo_quotes", return_value={}), \
             patch.object(self.collector, "fetch_bridge_quotes", return_value=None):
            summary_b = self.collector.collect_cycle()

        pair_a = summary_a["matched_pairs"][0]
        pair_b = summary_b["matched_pairs"][0]

        self.assertEqual(pair_a["li_funding"], 0.000100)
        self.assertEqual(pair_b["li_funding"], 0.000450)
        self.assertAlmostEqual(pair_a["funding_spread"], 0.00005 - 0.000100)
        self.assertAlmostEqual(pair_b["funding_spread"], 0.00005 - 0.000450)
        self.assertNotEqual(pair_a["funding_spread"], pair_b["funding_spread"])
        self.assertEqual(pair_a["funding_join_status"], "JOINED_OK")
        self.assertEqual(pair_b["funding_join_status"], "JOINED_OK")

    def test_missing_funding_returns_unknown_and_null(self):
        hl_fixture = [
            {"universe": [{"name": "xyz:AAPL", "szDecimals": 3}]},
            [{"markPx": "337.50", "oraclePx": "337.00", "funding": "0.00005"}],
        ]

        li_fixture_missing = {
            "order_book": {
                "order_book_details": [
                    {
                        "symbol": "AAPL",
                        "market_id": 113,
                        "status": "active",
                        "mark_price": "337.60",
                        "index_price": "337.00",
                        "base_interest_rate": "0.0032",
                    }
                ]
            },
            "funding_rates": {"funding_rates": []},  # Empty funding rates
        }

        with patch.object(self.collector, "fetch_hyperliquid", return_value=hl_fixture), \
             patch.object(self.collector, "fetch_lighter", return_value=li_fixture_missing), \
             patch.object(self.collector, "read_pa_shared_exports", return_value=None), \
             patch.object(self.collector, "fetch_yahoo_quotes", return_value={}), \
             patch.object(self.collector, "fetch_bridge_quotes", return_value=None):
            summary = self.collector.collect_cycle()

        pair = summary["matched_pairs"][0]
        # Missing funding must retain null/None and NOT default to 0.0 or base_interest_rate
        self.assertIsNone(pair["li_funding"])
        self.assertIsNone(pair["funding_spread"])
        self.assertEqual(pair["funding_comparison_status"], "UNKNOWN")
        self.assertEqual(pair["funding_join_status"], "UNKNOWN_MISSING_FUNDING")

    def test_reject_same_name_different_contract(self):
        # Order book has market_id 113 for AAPL, but funding rates has market_id 999 for AAPL
        li_item = {
            "symbol": "AAPL",
            "market_id": 113,
            "status": "active",
            "base_interest_rate": "0.0032",
        }
        funding_rates_raw = {
            "funding_rates": [
                {"market_id": 999, "exchange": "lighter", "symbol": "AAPL", "rate": 0.000032}
            ]
        }

        rate, match, status = self.collector.join_lighter_funding(li_item, funding_rates_raw)
        self.assertIsNone(rate)
        self.assertIsNone(match)
        self.assertEqual(status, "UNKNOWN_NO_MATCH")

    def test_bid_ask_separation_and_distinct_timestamps(self):
        hl_fixture = [
            {"universe": [{"name": "xyz:AAPL", "szDecimals": 3}]},
            [
                {
                    "markPx": "337.50",
                    "oraclePx": "337.00",
                    "funding": "0.00005",
                    "impactPxs": ["337.45", "337.55"],
                }
            ],
        ]

        li_fixture = {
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

        with patch.object(self.collector, "fetch_hyperliquid", return_value=hl_fixture), \
             patch.object(self.collector, "fetch_lighter", return_value=li_fixture), \
             patch.object(self.collector, "read_pa_shared_exports", return_value=None), \
             patch.object(self.collector, "fetch_yahoo_quotes", return_value={}), \
             patch.object(self.collector, "fetch_bridge_quotes", return_value=None):
            summary = self.collector.collect_cycle()

        pair = summary["matched_pairs"][0]
        # Hyperliquid executable bid/ask from impactPxs separated from markPx
        self.assertEqual(pair["hl_mark"], 337.50)
        self.assertEqual(pair["hl_bid"], 337.45)
        self.assertEqual(pair["hl_ask"], 337.55)

        # Lighter mark separated, bid/ask is None (null)
        self.assertEqual(pair["li_mark"], 337.60)
        self.assertIsNone(pair["li_bid"])
        self.assertIsNone(pair["li_ask"])

        # Separate timestamps and sources recorded
        self.assertIn("hl_timestamp", pair)
        self.assertIn("li_timestamp", pair)
        self.assertEqual(pair["hl_source"], "hyperliquid")
        self.assertEqual(pair["li_source"], "lighter")
        self.assertEqual(pair["li_market_id"], 113)


if __name__ == "__main__":
    unittest.main()
