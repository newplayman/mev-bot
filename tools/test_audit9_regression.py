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

        # Check INCUMBENT_ARB_BASELINE.json
        for path in [
            ROOT / "reports" / "audit8" / "INCUMBENT_ARB_BASELINE.json",
            ROOT / "reports" / "audit8" / "wp5" / "INCUMBENT_ARB_BASELINE.json",
        ]:
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                extrap = data.get("extrapolation_and_decision_gate", {})
                self.assertIsNone(
                    extrap.get("daily_estimated_net_profit_total_usd"),
                    f"daily_estimated_net_profit_total_usd should be null in {path}",
                )

    def test_02_wp2_no_fallback_4538(self):
        wp2_script = ROOT / "tools" / "wp2_catalog_builder.py"
        self.assertTrue(wp2_script.exists())
        content = wp2_script.read_text(encoding="utf-8")
        self.assertNotIn('"active_pools_in_sample": 4538', content)
        self.assertNotIn('"active_pools_observed": 4538', content)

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
        quotes_path = ROOT / "data" / "observation" / "canonical_quotes.jsonl"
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
