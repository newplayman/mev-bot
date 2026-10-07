#!/usr/bin/env python3
"""test_t005_state_breakdown.py

Pure unit tests for tools/tri3/t005_state_breakdown.py.
Covers:
- Count conservation across exception families.
- Unknown reason handling preserving total count conservation.
- Incomplete state net unknown (never assumed 0).
- Degeneracy handling on empty/small rows.
- Negative fixtures and validation failures (no arbitrary scoring thresholds).
"""

from __future__ import annotations

import json
import math
import os
import tempfile
import unittest

from tools.tri3.t005_state_breakdown import (
    analyze_state_breakdown,
    classify_reason,
    render_markdown_report,
)


class TestStateBreakdown(unittest.TestCase):
    def test_classify_reason_coverage(self):
        self.assertEqual(
            classify_reason("MISSING_POOL_STATE: 0x1234"),
            "missing_pool",
        )
        self.assertEqual(
            classify_reason("MISSING_LOCAL_MARKET_REFERENCE"),
            "local_market_ref",
        )
        self.assertEqual(
            classify_reason("LOCAL_STATE_NOT_INITIALIZED: TICKSPACING_CALL_FAILED: historical state abc not available"),
            "tickspacing_historical",
        )
        self.assertEqual(
            classify_reason("LOCAL_STATE_NOT_INITIALIZED: V4_SLOT0_EXTSLOAD_FAILED: historical state abc not available"),
            "v4_slot0_historical",
        )
        self.assertEqual(
            classify_reason("LOCAL_STATE_NOT_INITIALIZED: TICKS_CALL_FAILED: historical state abc not available"),
            "ticks_historical",
        )
        self.assertEqual(
            classify_reason("LOCAL_STATE_NOT_INITIALIZED: TICK_BITMAP_CALL_FAILED: historical state abc not available"),
            "tick_bitmap_historical",
        )
        self.assertEqual(
            classify_reason("LOCAL_STATE_NOT_INITIALIZED: V4_TICKS_EXTSLOAD_FAILED: historical state abc not available"),
            "v4_ticks_historical",
        )
        self.assertEqual(
            classify_reason("LOCAL_STATE_NOT_INITIALIZED: V4_TICK_BITMAP_EXTSLOAD_FAILED: historical state abc not available"),
            "v4_tick_bitmap_historical",
        )
        self.assertEqual(
            classify_reason("LOCAL_STATE_NOT_INITIALIZED: TICKS_CALL_FAILED: [0x123] layer stale missing trie node"),
            "ticks_layer_stale",
        )
        self.assertEqual(
            classify_reason("LOCAL_STATE_NOT_INITIALIZED: SLOT0_CALL_FAILED: MULTICALL_SUBCALL_FAILED"),
            "slot0_subcall",
        )
        self.assertEqual(
            classify_reason("SOME_COMPLETELY_NEW_ERROR_FAMILY"),
            "unknown_reasons",
        )

    def test_count_conservation(self):
        summary = {
            "decisions_provenance": {"sha256_prefix": "dummy_sha"},
            "decisions_metrics": {
                "total_lines_read": 1000,
                "state_complete_true_count": 200,
                "state_complete_false_count": 800,
                "state_complete_unknown_count": 0,
                "state_incomplete_reasons": {
                    "MISSING_LOCAL_MARKET_REFERENCE": 100,
                    "MISSING_POOL_STATE: 0xaaa": 200,
                    "MISSING_POOL_STATE: 0xbbb": 50,
                    "LOCAL_STATE_NOT_INITIALIZED: TICKSPACING_CALL_FAILED: historical state": 250,
                    "LOCAL_STATE_NOT_INITIALIZED: V4_SLOT0_EXTSLOAD_FAILED: historical state": 150,
                    "LOCAL_STATE_NOT_INITIALIZED: SLOT0_CALL_FAILED: MULTICALL_SUBCALL_FAILED": 50,
                },
            },
        }
        res = analyze_state_breakdown(summary)
        ef = res["exception_families"]
        self.assertTrue(ef["is_conserved"])
        self.assertEqual(ef["conservation_delta"], 0)
        self.assertEqual(ef["sum"], 800)
        self.assertEqual(res["verdict"]["status"], "VALID")
        self.assertFalse(res["verdict"]["is_degenerate"])

    def test_unknown_reason_preserves_all(self):
        summary = {
            "decisions_provenance": {"sha256_prefix": "dummy_sha"},
            "decisions_metrics": {
                "total_lines_read": 500,
                "state_complete_true_count": 100,
                "state_complete_false_count": 400,
                "state_complete_unknown_count": 0,
                "state_incomplete_reasons": {
                    "UNKNOWN_ERROR_CODE_999": 150,
                    "SOME_ARBITRARY_FAILURE": 250,
                },
            },
        }
        res = analyze_state_breakdown(summary)
        ef = res["exception_families"]
        self.assertEqual(ef["counts"]["unknown_reasons"], 400)
        self.assertEqual(ef["sum"], 400)
        self.assertTrue(ef["is_conserved"])
        self.assertEqual(ef["conservation_delta"], 0)
        self.assertEqual(res["verdict"]["status"], "VALID")

    def test_missing_net_unknown(self):
        summary = {
            "decisions_provenance": {"sha256_prefix": "dummy_sha"},
            "decisions_metrics": {
                "total_lines_read": 100,
                "state_complete_true_count": 10,
                "state_complete_false_count": 90,
                "state_complete_unknown_count": 0,
                "state_incomplete_reasons": {
                    "MISSING_LOCAL_MARKET_REFERENCE": 90,
                },
            },
        }
        res = analyze_state_breakdown(summary)
        limitation = res["opportunity_attribution_limitation"]
        self.assertIn("unknown", limitation["missing_state_net_valuation"].lower())
        self.assertIn("never 0", limitation["missing_state_net_valuation"].lower())

    def test_degenerate_zero_rows(self):
        summary = {
            "decisions_provenance": {"sha256_prefix": "dummy_sha"},
            "decisions_metrics": {
                "total_lines_read": 0,
                "state_complete_true_count": 0,
                "state_complete_false_count": 0,
                "state_complete_unknown_count": 0,
                "state_incomplete_reasons": {},
            },
        }
        res = analyze_state_breakdown(summary)
        self.assertTrue(res["verdict"]["is_degenerate"])
        self.assertEqual(res["verdict"]["status"], "DEGENERATE")
        self.assertTrue(math.isnan(res["row_metrics"]["complete_rate"]))

    def test_degenerate_small_sample(self):
        summary = {
            "decisions_provenance": {"sha256_prefix": "dummy_sha"},
            "decisions_metrics": {
                "total_lines_read": 5,
                "state_complete_true_count": 1,
                "state_complete_false_count": 4,
                "state_complete_unknown_count": 0,
                "state_incomplete_reasons": {
                    "MISSING_LOCAL_MARKET_REFERENCE": 4,
                },
            },
        }
        res = analyze_state_breakdown(summary)
        self.assertTrue(res["verdict"]["is_degenerate"])
        self.assertEqual(res["verdict"]["status"], "DEGENERATE")
        self.assertIn("SAMPLE_TOO_SMALL", res["verdict"]["detail"])

    def test_negative_fixtures_and_recalc_mismatch(self):
        # 100% incomplete is acceptable and valid
        summary = {
            "decisions_provenance": {"sha256_prefix": "sha_111"},
            "decisions_metrics": {
                "total_lines_read": 100,
                "state_complete_true_count": 0,
                "state_complete_false_count": 100,
                "state_complete_unknown_count": 0,
                "state_incomplete_reasons": {
                    "LOCAL_STATE_NOT_INITIALIZED: TICKSPACING_CALL_FAILED: historical state": 100,
                },
            },
        }
        recalc_mismatch = {
            "sha256": "sha_mismatch",
            "counts": {
                "rows": 99,
                "incomplete": 99,
                "historical": 99,
                "complete": 0,
                "positive": 0,
                "negative": 0,
            },
        }
        res = analyze_state_breakdown(summary, recalc_mismatch)
        # Recalc mismatch flags INVALID
        self.assertEqual(res["verdict"]["status"], "INVALID")
        self.assertFalse(res["recalc_comparison"]["sha_match"])
        self.assertEqual(res["recalc_comparison"]["rows_comparison"]["delta"], 1)

    def test_real_census_summary_if_present(self):
        real_summary_path = (
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004"
            "/mev-bot-artifacts/ops/t2/census/T005_forward_latest/summary.json"
        )
        real_recalc_path = (
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004"
            "/mev-bot-artifacts/ops/t2/census/T005_forward_primary_recalc.json"
        )
        if not os.path.exists(real_summary_path):
            self.skipTest("Real summary file not found on disk")

        with open(real_summary_path, "r", encoding="utf-8") as f:
            s_data = json.load(f)
        r_data = None
        if os.path.exists(real_recalc_path):
            with open(real_recalc_path, "r", encoding="utf-8") as f:
                r_data = json.load(f)

        res = analyze_state_breakdown(s_data, r_data)
        self.assertEqual(res["verdict"]["status"], "VALID")
        self.assertFalse(res["verdict"]["is_degenerate"])
        self.assertEqual(res["row_metrics"]["total_rows"], 191109)
        self.assertEqual(res["row_metrics"]["complete_count"], 8430)
        self.assertEqual(res["row_metrics"]["incomplete_count"], 182679)
        self.assertEqual(res["exception_families"]["sum"], 182679)
        self.assertTrue(res["exception_families"]["is_conserved"])
        self.assertEqual(res["exception_families"]["conservation_delta"], 0)
        self.assertEqual(res["rollups"]["historical_state_unavailable"], 152175)
        self.assertEqual(res["rollups"]["ticks_layer_stale"], 725)
        self.assertEqual(res["rollups"]["historical_plus_stale_cause_unverified"], 152900)

        # Check recalc comparison deltas
        rc = res["recalc_comparison"]
        self.assertTrue(rc["sha_match"])
        self.assertEqual(rc["rows_comparison"]["delta"], 0)
        self.assertEqual(rc["incomplete_comparison"]["delta"], 0)
        self.assertEqual(rc["historical_comparison"]["delta"], 0)
        self.assertEqual(rc["complete_comparison"]["delta"], 0)
        self.assertEqual(rc["positive_count"], 5)
        self.assertAlmostEqual(rc["max_positive_net_usd"], 0.090344, places=6)

        # Ensure markdown report renders cleanly
        report_md = render_markdown_report(res)
        self.assertIn("191109", report_md)
        self.assertIn("152175", report_md)


if __name__ == "__main__":
    unittest.main()
