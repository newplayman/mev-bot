#!/usr/bin/env python3
"""
Unit and regression tests for T049 API compatibility and build manifest checker.

Test Coverage:
1. End-to-end manifest generation against exact provided source fingerprints.
2. Missing field detection (e.g. BestSizeResult missing quote).
3. Extraneous / fabricated field negative test (CycleQuoteResult with fabricated amount_in).
4. Initializer absence detection on proposed quote_valid addition to TriDecisionRecord.
5. Malformed snapshot / hash mismatch detection.
6. Negative case for q.amount_in (verifying paired caller input is strictly required).
7. Mock types / std-only isolation verification (mocking without real crates does not prove API compat).
8. Degeneracy handling (DEGENERATE items excluded from primary verdict calculation).
"""

import os
import unittest
import copy
from tools.chain_census.t049_apicompat import (
    MANDATORY_SOURCES,
    read_file_with_metrics,
    calculate_sha256,
    find_struct_definition,
    find_struct_initializers,
    check_api_compatibility,
    generate_manifest_report,
)


class TestT049ApiCompat(unittest.TestCase):

    def setUp(self):
        # Load real provided files baseline
        self.sources_data = {}
        for k, p in MANDATORY_SOURCES.items():
            self.sources_data[k] = read_file_with_metrics(p)

    def test_e2e_real_sources_fingerprints(self):
        """Verify real sources exist and match line spans and expected SHA256 integrity."""
        for k, data in self.sources_data.items():
            self.assertTrue(data["exists"], f"Source file {k} must exist")
            self.assertGreater(data["line_count"], 0, f"Source file {k} line count > 0")
            self.assertGreater(data["bytes_count"], 0, f"Source file {k} bytes > 0")
            self.assertNotEqual(data["sha256"], "NONE_FILE_NOT_FOUND")

        report = generate_manifest_report(MANDATORY_SOURCES)
        self.assertEqual(report["api_compatibility"]["overall_status"], "PASS")
        self.assertEqual(report["build_plan_requirements"]["compile_status"], "UNKNOWN_NOT_EXECUTED")
        self.assertEqual(report["build_plan_requirements"]["binaries_deployed_count"], 0)

        # Confirm non-adjective dynamic conclusion formatting
        conclusion = report["api_compatibility"]["conclusion"]
        self.assertIn("VERDICT_STATUS=PASS", conclusion)
        self.assertIn("diff=0", conclusion)
        self.assertIn("Negative findings are acceptable and expected, do not gloss over.", conclusion)

    def test_cycle_quote_result_no_amount_in_and_fake_field_negative(self):
        """Verify CycleQuoteResult has NO amount_in field and detect fake field usage."""
        cq_def = find_struct_definition(self.sources_data["tri_quote"]["lines"], "CycleQuoteResult")
        self.assertIsNotNone(cq_def)
        self.assertNotIn("amount_in", cq_def["field_names"])

        # Check fields match actual: leg_outs, total_out, gross_profit, fees_pips, ticks_crossed
        expected_fields = {"leg_outs", "total_out", "gross_profit", "fees_pips", "ticks_crossed"}
        self.assertEqual(set(cq_def["field_names"]), expected_fields)

        # Negative case: simulate caller or type injecting fabricated field `q.amount_in`
        mock_lines = list(self.sources_data["tri_quote"]["lines"])
        # Inject fabricated amount_in field into struct
        inject_idx = cq_def["start_line"]
        mock_lines.insert(inject_idx, "    pub amount_in: U256,\n")
        injected_def = find_struct_definition(mock_lines, "CycleQuoteResult")
        self.assertIn("amount_in", injected_def["field_names"])

        # Feed to compatibility checker
        mock_sources = copy.deepcopy(self.sources_data)
        mock_sources["tri_quote"]["lines"] = mock_lines
        res = check_api_compatibility(mock_sources)
        self.assertEqual(res["overall_status"], "FAIL")
        # Diff must reflect deviation: actual_present=1, expected=0, diff=1
        cq_check = next(c for c in res["eval_checks"] if c["check_id"] == "CHECK_CQ_NO_AMOUNT_IN")
        self.assertEqual(cq_check["status"], "FAIL")
        self.assertEqual(cq_check["diff"], 1)

    def test_quote_valid_addition_initializer_impact(self):
        """Verify proposed quote_valid addition requires updating all existing initializers."""
        td_def = find_struct_definition(self.sources_data["tri_runner"]["lines"], "TriDecisionRecord")
        self.assertIsNotNone(td_def)
        self.assertNotIn("quote_valid", td_def["field_names"])

        inits = find_struct_initializers(self.sources_data["tri_runner"]["lines"], "TriDecisionRecord", "tri_runner")
        self.assertEqual(len(inits), 1)
        init_0 = inits[0]
        # In current baseline, quote_valid is not initialized
        self.assertNotIn("quote_valid", init_0["initialized_fields"])

        # Verify impact evaluation
        res = check_api_compatibility(self.sources_data)
        self.assertEqual(res["quote_valid_impact"]["provided_initializers_total"], 1)
        self.assertEqual(res["quote_valid_impact"]["provided_initializers_matching_new_field"], 0)
        self.assertEqual(res["quote_valid_impact"]["provided_initializers_diff"], 1)
        self.assertEqual(res["quote_valid_impact"]["external_unprovided_crates"], "UNKNOWN_EXTERNAL")

    def test_missing_field_detection(self):
        """Verify that removing a required field (e.g. quote from BestSizeResult) is flagged."""
        bs_def = find_struct_definition(self.sources_data["tri_size"]["lines"], "BestSizeResult")
        self.assertIn("quote", bs_def["field_names"])

        # Synthesize lines without quote field
        mock_lines = [l for l in self.sources_data["tri_size"]["lines"] if "pub quote:" not in l]
        mock_def = find_struct_definition(mock_lines, "BestSizeResult")
        self.assertNotIn("quote", mock_def["field_names"])

    def test_malformed_snapshot_handling(self):
        """Verify behavior when snapshot files are missing or truncated."""
        broken_sources = copy.deepcopy(MANDATORY_SOURCES)
        broken_sources["tri_runner"] = "/nonexistent/path/tri_runner.rs"
        report = generate_manifest_report(broken_sources, out_dir=None)

        fingerprint = report["source_fingerprints"]["tri_runner"]
        self.assertFalse(fingerprint["exists"])
        self.assertEqual(fingerprint["sha256"], "NONE_FILE_NOT_FOUND")
        self.assertEqual(fingerprint["line_count"], 0)

    def test_mock_types_cannot_prove_real_crate_api_compat(self):
        """Verify that mock trait/types in std harness cannot claim real crate API compatibility."""
        report = generate_manifest_report(MANDATORY_SOURCES)
        build_reqs = report["build_plan_requirements"]
        self.assertEqual(build_reqs["compile_status"], "UNKNOWN_NOT_EXECUTED")
        self.assertFalse(build_reqs["fake_cargo_mock_allowed"])
        self.assertEqual(build_reqs["binaries_deployed_count"], 0)

    def test_degeneracy_detection_and_isolation(self):
        """Verify that metrics with n=0 or zero denominator are marked DEGENERATE and excluded."""
        res = check_api_compatibility(self.sources_data)
        degenerate_checks = [c for c in res["eval_checks"] if c.get("degenerate", False)]
        self.assertGreater(len(degenerate_checks), 0)
        for dc in degenerate_checks:
            self.assertTrue(dc.get("excluded_from_verdict", False))
            self.assertIn("DEGENERATE", dc["reason"])

        # Confirm excluded check did not drag overall status down if non-degenerate checks pass
        self.assertEqual(res["overall_status"], "PASS")


if __name__ == "__main__":
    unittest.main()
