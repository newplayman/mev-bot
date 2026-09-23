#!/usr/bin/env python3
"""
Audit 9 Regression Tests for Robinhood MEV Research Scaffold.
Strictly validates:
1. WP5 has no fixed 28.50 hardcoded value.
2. WP2 has no fallback 4538 active pools count.
3. WP4 narrative in markdown matches JSON (N=26 samples, median lag 10 blocks).
4. DECISION_GATE.json verdict is INSUFFICIENT_EVIDENCE.
5. data/observation/canonical_quotes.jsonl has exactly 18 fields per row.
"""

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

class TestAudit9Regression(unittest.TestCase):
    def test_01_wp5_no_fixed_28_50(self):
        wp5_script = ROOT / "tools" / "wp5_generate_incumbent_report.py"
        self.assertTrue(wp5_script.exists())
        content = wp5_script.read_text(encoding="utf-8")
        self.assertNotIn("daily_net_profit_total_usd = 28.50", content)
        self.assertNotIn("daily_net_profit_total_usd = 28.5", content)

        def verify_extrap_null(doc):
            extrap = (
                doc.get("extrapolation_24h_horvitz_thompson")
                or doc.get("extrapolation_and_decision_gate")
            )
            self.assertIsNotNone(extrap, "Extrapolation section must exist")
            self.assertIn("daily_estimated_net_profit_total_usd", extrap)
            self.assertIsNone(
                extrap.get("daily_estimated_net_profit_total_usd"),
                "daily_estimated_net_profit_total_usd should be null",
            )
            if "daily_estimated_arb_events" in extrap:
                self.assertIsNone(
                    extrap.get("daily_estimated_arb_events"),
                    "daily_estimated_arb_events should be null",
                )

        # Check INCUMBENT_ARB_BASELINE.json in both locations
        checked = 0
        for path in [
            ROOT / "reports" / "audit8" / "INCUMBENT_ARB_BASELINE.json",
            ROOT / "reports" / "audit8" / "wp5" / "INCUMBENT_ARB_BASELINE.json",
        ]:
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                verify_extrap_null(data)
                checked += 1
        self.assertGreater(checked, 0, "At least one INCUMBENT_ARB_BASELINE.json must exist")

        # Mutation test: verify test detects when non-null is present
        mutated = {
            "extrapolation_24h_horvitz_thompson": {
                "daily_estimated_net_profit_total_usd": 28.50,
            }
        }
        with self.assertRaises(AssertionError):
            verify_extrap_null(mutated)

    def test_02_wp2_no_fallback_4538(self):
        import sys
        sys.path.insert(0, str(ROOT / "tools"))
        from wp2_catalog_builder import build_census_and_sanity_check, generate_wp2_markdown

        # Verify source code eliminates hardcoded 4538
        wp2_script = ROOT / "tools" / "wp2_catalog_builder.py"
        self.assertTrue(wp2_script.exists())
        content = wp2_script.read_text(encoding="utf-8")
        self.assertNotIn("4538", content, "wp2_catalog_builder.py must not contain 4538")
        self.assertNotIn(">= 4538", content)
        self.assertNotIn('"active_pools_in_sample": 4538', content)
        self.assertNotIn('"active_pools_observed": 4538', content)

        # (a) When census data is absent, output status is CENSUS_DATA_UNAVAILABLE or INCOMPLETE
        activity_census, sanity_check = build_census_and_sanity_check(None)
        self.assertIsNone(activity_census)
        self.assertIn(sanity_check.get("status"), ["CENSUS_DATA_UNAVAILABLE", "INCOMPLETE"])
        self.assertIsNone(sanity_check.get("active_pools_observed"))
        self.assertIsNone(sanity_check.get("census_data"))

        # Inspect generated markdown when census data is absent
        md_absent = generate_wp2_markdown(
            head_block=43600000,
            rpc_request_count=10,
            rpc_http_429_count=0,
            v4_pools_count=100,
            v4_plain_count=80,
            v4_hooked_count=20,
            v4_dynamic_count=5,
            v3_total_pools=50,
            ramses_pools_count=10,
            activity_census=None,
        )
        self.assertTrue(
            "CENSUS_DATA_UNAVAILABLE" in md_absent or "INCOMPLETE" in md_absent,
            "Markdown report must reflect CENSUS_DATA_UNAVAILABLE or INCOMPLETE when census is absent",
        )
        self.assertNotIn("4538", md_absent, "4538 must not appear when census data is absent")

        # (b) The string "4538" does not appear as a fallback count or pass threshold
        for report_path in [
            ROOT / "reports" / "audit8" / "WP2_DENOMINATOR_REPORT.md",
        ]:
            if report_path.exists():
                md_text = report_path.read_text(encoding="utf-8")
                self.assertNotIn(">= 4538", md_text)
                self.assertNotIn("≥4,538", md_text)

        for json_path in [
            ROOT / "reports" / "audit8" / "COVERAGE_DENOMINATOR.json",
        ]:
            if json_path.exists():
                json_data = json.loads(json_path.read_text(encoding="utf-8"))
                sanity = json_data.get("sanity_check", {})
                self.assertNotIn("active_pools_threshold", sanity)
                self.assertNotIn("active_pools_passed", sanity)

    def test_03_wp4_narrative_matches_json(self):
        json_path = ROOT / "reports" / "audit8" / "FEED_ANALYSIS.json"
        self.assertTrue(json_path.exists())
        feed_data = json.loads(json_path.read_text(encoding="utf-8"))
        lag_data = feed_data["rpc_head_lag_vs_feed"]
        self.assertEqual(lag_data["n_samples"], 26)
        self.assertEqual(lag_data["median_blocks"], 10)

        # Verify reports mention 26 and 10
        for report_path in [
            ROOT / "reports" / "audit8" / "WP4_FEED_ANALYSIS_REPORT.md",
            ROOT / "reports" / "audit8" / "wp4" / "REPORT.md",
        ]:
            if report_path.exists():
                md_text = report_path.read_text(encoding="utf-8")
                self.assertIn("26", md_text)
                self.assertIn("10", md_text)

    def test_04_decision_gate_verdict(self):
        gate_path = ROOT / "DECISION_GATE.json"
        self.assertTrue(gate_path.exists())
        gate_data = json.loads(gate_path.read_text(encoding="utf-8"))
        self.assertEqual(gate_data.get("verdict"), "INSUFFICIENT_EVIDENCE")

    def test_05_canonical_quotes_18_fields(self):
        # Reads authentic real slice fixture per Audit 13 Section 2 (R13-1)
        fixture_path = ROOT / "tests" / "fixtures" / "real_slices" / "canonical_quotes_head.jsonl"
        raw_path = ROOT / "data" / "observation" / "canonical_quotes.jsonl"
        quotes_path = fixture_path if fixture_path.exists() else raw_path
        self.assertTrue(quotes_path.exists(), f"{quotes_path} does not exist")

        expected_fields = {
            "run_id",
            "state_id",
            "block_hash",
            "route_id",
            "direction",
            "amount_in_raw",
            "amount_out_raw",
            "swap_fee_included",
            "extra_cost_raw",
            "gross_edge_raw",
            "net_edge_raw",
            "quote_status",
            "exclusion_reason",
            "loaded_tick_range",
            "received_at",
            "validated_at",
            "computed_at",
            "source_manifest_hash",
        }
        self.assertEqual(len(expected_fields), 18)

        count = 0
        with open(quotes_path, "r", encoding="utf-8") as f:
            for line_no, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                fields = set(row.keys())
                self.assertEqual(
                    len(fields),
                    18,
                    f"Line {line_no} has {len(fields)} fields instead of 18",
                )
                self.assertEqual(
                    fields,
                    expected_fields,
                    f"Line {line_no} fields mismatch: {fields ^ expected_fields}",
                )
                count += 1
        self.assertGreater(count, 0, "canonical_quotes.jsonl must contain quotes")

if __name__ == "__main__":
    unittest.main()
