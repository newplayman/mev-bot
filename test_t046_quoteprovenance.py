#!/usr/bin/env python3
"""
Unit and regression tests for T046 Raw Quote Provenance Census & Offline Strict Validator.
Validates:
1. Exact source input SHA256 integrity and file existence.
2. Strict quote validation: mandatory quote_valid exact bool, malformed bool/float/null/decimal handling.
3. Historical missing fields status (strictly UNKNOWN, not INVALID or zero profit).
4. Same currency closed route validation (tokens[0] == tokens[-1]).
5. Gross signed decimal conservation (gross_raw == final_out - initial_in).
6. State_complete never substitutes quote validity.
7. Binary/source association UNKNOWN absent explicit evidence.
8. Dynamic verdict generation & mutability test (ensures no hardcoded conclusion strings).
9. Criterion degeneration detection (marks small sample n < 10 as DEGENERATE and excludes from main verdict).
10. Count conservation on real 56,354 dataset.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from tools.chain_census.t046_quoteprovenance import (
    DEFAULT_BASE_DIR,
    DEFAULT_OUT_DIR,
    EXPECTED_SOURCE_SHAS,
    PartitionCountRecord,
    QuoteProvenanceValidator,
    QuoteValidationResult,
    SourceAnchorInventory,
    build_source_anchors,
    compute_sha256,
    partition_census,
    run_census,
    synthesize_verdicts,
)


class TestT046QuoteProvenance(unittest.TestCase):
    def test_01_source_sha256_integrity(self) -> None:
        """Verify all 6 required source files match exact expected SHA256 hashes."""
        for name, expected_sha in EXPECTED_SOURCE_SHAS.items():
            if name == "T025_run4_tri_decisions.jsonl":
                path = DEFAULT_BASE_DIR / name
            elif name == "tri_runner.rs":
                path = DEFAULT_BASE_DIR / "T028_engine_source" / name
            elif name in ("tri_size.rs", "tri_quote.rs"):
                path = DEFAULT_BASE_DIR / "T042_quote_source" / name
            elif name in ("quote_types.rs", "two_leg.rs"):
                path = DEFAULT_BASE_DIR / "T043_size_source" / name
            else:
                path = DEFAULT_BASE_DIR / name

            self.assertTrue(path.exists(), f"Source file {path} must exist on disk")
            actual_sha = compute_sha256(path)
            self.assertEqual(
                actual_sha,
                expected_sha,
                f"SHA256 mismatch for {name}: expected {expected_sha}, got {actual_sha}",
            )

    def test_02_quote_valid_mandatory_exact_bool(self) -> None:
        """Test explicit quote_valid exact bool requirement and malformed variants."""
        # 1. Missing quote_valid -> UNKNOWN_HISTORICAL_MISSING
        row_missing = {
            "best_in": "1000",
            "legs_out": ["1050", "1100", "1200"],
            "gross_raw": "200",
            "cycle": {"tokens": ["0xAAA", "0xBBB", "0xCCC", "0xAAA"]},
        }
        res_missing = QuoteProvenanceValidator.validate_row(row_missing)
        self.assertEqual(res_missing.quote_valid_field_status, "UNKNOWN_HISTORICAL_MISSING")

        # 2. Present true bool
        row_true = {**row_missing, "quote_valid": True}
        res_true = QuoteProvenanceValidator.validate_row(row_true)
        self.assertEqual(res_true.quote_valid_field_status, "PRESENT_TRUE")
        self.assertTrue(res_true.is_structurally_valid)

        # 3. Present false bool
        row_false = {**row_missing, "quote_valid": False}
        res_false = QuoteProvenanceValidator.validate_row(row_false)
        self.assertEqual(res_false.quote_valid_field_status, "PRESENT_FALSE")
        self.assertTrue(res_false.is_structurally_valid)

        # 4. Malformed bool string ("true" instead of True)
        row_str_bool = {**row_missing, "quote_valid": "true"}
        res_str = QuoteProvenanceValidator.validate_row(row_str_bool)
        self.assertEqual(res_str.quote_valid_field_status, "MALFORMED")
        self.assertFalse(res_str.is_structurally_valid)
        self.assertTrue(any(i.code == "MALFORMED_BOOL" for i in res_str.issues))

        # 5. Malformed integer 1 instead of True
        row_int_bool = {**row_missing, "quote_valid": 1}
        # Note: in Python isinstance(True, int) is True, but type(1) is int not bool
        # validate_row checks isinstance(v, bool), which for 1 is False!
        res_int = QuoteProvenanceValidator.validate_row(row_int_bool)
        self.assertEqual(res_int.quote_valid_field_status, "MALFORMED")

        # 6. Malformed null / None for quote_valid when present
        row_null = {**row_missing, "quote_valid": None}
        res_null = QuoteProvenanceValidator.validate_row(row_null)
        self.assertEqual(res_null.quote_valid_field_status, "MALFORMED")

    def test_03_malformed_inputs_outputs_decimals(self) -> None:
        """Test non-canonical strings: floats, negative inputs, scientific notation, malformed legs."""
        base_row = {
            "quote_valid": True,
            "best_in": "1000",
            "legs_out": ["1050", "1100", "1200"],
            "gross_raw": "200",
            "cycle": {"tokens": ["0xAAA", "0xBBB", "0xCCC", "0xAAA"]},
        }

        # 1. Float as input
        row_float_in = {**base_row, "best_in": 1000.5}
        res = QuoteProvenanceValidator.validate_row(row_float_in)
        self.assertFalse(res.input_format_valid)
        self.assertTrue(any(i.code == "MALFORMED_DECIMAL_INPUT" for i in res.issues))

        # 2. Scientific notation string
        row_sci_in = {**base_row, "best_in": "1e18"}
        res = QuoteProvenanceValidator.validate_row(row_sci_in)
        self.assertFalse(res.input_format_valid)

        # 3. Negative input (must be strictly positive or 0)
        row_neg_in = {**base_row, "best_in": "-1000"}
        res = QuoteProvenanceValidator.validate_row(row_neg_in)
        self.assertFalse(res.input_format_valid)

        # 4. Null best_in
        row_null_in = {**base_row, "best_in": None}
        res = QuoteProvenanceValidator.validate_row(row_null_in)
        self.assertFalse(res.input_format_valid)

        # 5. Malformed leg output (float string)
        row_float_leg = {**base_row, "legs_out": ["1050", "1100.5", "1200"]}
        res = QuoteProvenanceValidator.validate_row(row_float_leg)
        self.assertFalse(res.output_format_valid)
        self.assertTrue(any(i.code == "MALFORMED_DECIMAL_OUTPUT" for i in res.issues))

        # 6. Malformed legs count (only 2 legs)
        row_short_legs = {**base_row, "legs_out": ["1050", "1200"]}
        res = QuoteProvenanceValidator.validate_row(row_short_legs)
        self.assertFalse(res.output_format_valid)
        self.assertTrue(any(i.code == "MALFORMED_LEGS_STRUCTURE" for i in res.issues))

    def test_04_closed_route_and_broken_intermediate_legs(self) -> None:
        """Test closed loop validation (tokens[0] == tokens[-1]) and intermediate zero output."""
        base_row = {
            "quote_valid": True,
            "best_in": "1000",
            "legs_out": ["1050", "1100", "1200"],
            "gross_raw": "200",
            "cycle": {"tokens": ["0xAAA", "0xBBB", "0xCCC", "0xAAA"]},
        }

        # 1. Open route (different tokens at endpoints)
        row_unclosed = {
            **base_row,
            "cycle": {"tokens": ["0xAAA", "0xBBB", "0xCCC", "0xDDD"]},
        }
        res_unclosed = QuoteProvenanceValidator.validate_row(row_unclosed)
        self.assertFalse(res_unclosed.closed_route_valid)
        self.assertTrue(any(i.code == "UNCLOSED_ROUTE" for i in res_unclosed.issues))

        # 2. Case-insensitive token match passes
        row_case = {
            **base_row,
            "cycle": {"tokens": ["0xAaA", "0xBBB", "0xCCC", "0xaAa"]},
        }
        res_case = QuoteProvenanceValidator.validate_row(row_case)
        self.assertTrue(res_case.closed_route_valid)

        # 3. Broken intermediate leg: leg 1 is 0 while leg 0 and 2 are positive
        row_broken = {
            **base_row,
            "legs_out": ["1050", "0", "1200"],
        }
        res_broken = QuoteProvenanceValidator.validate_row(row_broken)
        self.assertFalse(res_broken.legs_sequential_valid)
        self.assertTrue(any(i.code == "BROKEN_INTERMEDIATE_LEGS" for i in res_broken.issues))

    def test_05_gross_math_conservation_and_signed_decimal(self) -> None:
        """Test gross_raw == final_out - initial_in strict verification."""
        # 1. Matching positive gross: 1200 - 1000 = 200
        row_match = {
            "best_in": "1000",
            "legs_out": ["1050", "1100", "1200"],
            "gross_raw": "200",
            "cycle": {"tokens": ["0xAAA", "0xBBB", "0xCCC", "0xAAA"]},
        }
        res_match = QuoteProvenanceValidator.validate_row(row_match)
        self.assertTrue(res_match.math_consistent)
        self.assertEqual(res_match.computed_gross_diff, 0)

        # 2. Matching negative gross: 900 - 1000 = -100
        row_neg_match = {
            "best_in": "1000",
            "legs_out": ["1050", "1100", "900"],
            "gross_raw": "-100",
            "cycle": {"tokens": ["0xAAA", "0xBBB", "0xCCC", "0xAAA"]},
        }
        res_neg = QuoteProvenanceValidator.validate_row(row_neg_match)
        self.assertTrue(res_neg.math_consistent)
        self.assertEqual(res_neg.computed_gross_diff, 0)

        # 3. Mismatched gross: expected 1200 - 1000 = 200, but gross_raw is -1 (desync)
        row_mismatch = {
            "best_in": "1000",
            "legs_out": ["1050", "1100", "1200"],
            "gross_raw": "-1",
            "cycle": {"tokens": ["0xAAA", "0xBBB", "0xCCC", "0xAAA"]},
        }
        res_mismatch = QuoteProvenanceValidator.validate_row(row_mismatch)
        self.assertFalse(res_mismatch.math_consistent)
        self.assertEqual(res_mismatch.expected_gross, 200)
        self.assertEqual(res_mismatch.observed_gross, -1)
        self.assertEqual(res_mismatch.computed_gross_diff, 201)
        self.assertTrue(any(i.code == "GROSS_MATH_MISMATCH" for i in res_mismatch.issues))

    def test_06_state_complete_never_substitutes_quote_validity(self) -> None:
        """Verify that state_complete == true with missing quote produces non-conforming evaluation."""
        # Row 13956 in dataset has state_complete=True but legs_out=[0,0,0], gross_raw=-1
        row_zero_legs_sc = {
            "state_complete": True,
            "best_in": "15000000",
            "legs_out": ["0", "0", "0"],
            "gross_raw": "-1",
            "cycle": {"tokens": ["0xAAA", "0xBBB", "0xCCC", "0xAAA"]},
        }
        res = QuoteProvenanceValidator.validate_row(row_zero_legs_sc)
        # Even though state_complete is True, gross math fails (-1 != 0 - 15000000)
        self.assertFalse(res.math_consistent)
        self.assertEqual(res.quote_valid_field_status, "UNKNOWN_HISTORICAL_MISSING")

    def test_07_binary_source_association_unknown_absent_evidence(self) -> None:
        """Verify that absent explicit binary hash / git commit, association is strictly UNKNOWN."""
        row_no_evidence = {
            "best_in": "1000",
            "legs_out": ["1050", "1100", "1200"],
            "gross_raw": "200",
            "cycle": {"tokens": ["0xAAA", "0xBBB", "0xCCC", "0xAAA"]},
        }
        res1 = QuoteProvenanceValidator.validate_row(row_no_evidence)
        self.assertEqual(res1.binary_source_association, "UNKNOWN_ABSENT_EVIDENCE")

        row_with_evidence = {**row_no_evidence, "binary_hash": "0x123abc"}
        res2 = QuoteProvenanceValidator.validate_row(row_with_evidence)
        self.assertEqual(res2.binary_source_association, "EXPLICIT_EVIDENCED")

    def test_08_dynamic_verdict_flipping_no_hardcoding(self) -> None:
        """
        Verify that synthesized conclusions flip when input partition metrics change,
        proving that conclusions are not hardcoded static strings.
        """
        anchors = build_source_anchors()

        # Case A: Mismatch exists (Negative finding)
        records_a = [
            PartitionCountRecord("STATE_INCOMPLETE_UNQUOTED", 50, 50.0, "desc", False),
            PartitionCountRecord("STATE_COMPLETE_QUOTE_NONE_ZERO_LEGS", 10, 10.0, "desc", False),
            PartitionCountRecord("STATE_COMPLETE_MATH_MISMATCH_ARITHMETIC_DESYNC", 30, 30.0, "desc", False),
            PartitionCountRecord("STATE_COMPLETE_MATH_MATCHED_CONSISTENT", 10, 10.0, "desc", False),
        ]
        verdict_a = synthesize_verdicts(
            records_a,
            100,
            anchors,
            {"total_rows": 100, "sum_partitions": 100, "conservation_delta": 0, "is_conserved": True},
        )
        self.assertEqual(verdict_a["overall_verdict_code"], "FINDING_NEGATIVE_ARITHMETIC_DESYNC_PRESENT")
        self.assertIn("MATH_MISMATCH_COUNT=30", verdict_a["overall_summary"])

        # Case B: All active quotes matched (Positive finding)
        records_b = [
            PartitionCountRecord("STATE_INCOMPLETE_UNQUOTED", 50, 50.0, "desc", False),
            PartitionCountRecord("STATE_COMPLETE_QUOTE_NONE_ZERO_LEGS", 10, 10.0, "desc", False),
            PartitionCountRecord("STATE_COMPLETE_MATH_MISMATCH_ARITHMETIC_DESYNC", 0, 0.0, "desc", False),
            PartitionCountRecord("STATE_COMPLETE_MATH_MATCHED_CONSISTENT", 40, 40.0, "desc", False),
        ]
        verdict_b = synthesize_verdicts(
            records_b,
            100,
            anchors,
            {"total_rows": 100, "sum_partitions": 100, "conservation_delta": 0, "is_conserved": True},
        )
        self.assertEqual(verdict_b["overall_verdict_code"], "FINDING_POSITIVE_ARITHMETIC_MATCH")
        self.assertIn("ALL_ACTIVE_QUOTES_MATCHED (count=40)", verdict_b["overall_summary"])

    def test_09_degeneration_detection_and_exclusion(self) -> None:
        """
        Verify that partitions with small sample size n < MIN_SAMPLE_THRESHOLD (10)
        are explicitly marked DEGENERATE.
        """
        records = [
            PartitionCountRecord("STATE_INCOMPLETE_UNQUOTED", 55210, 97.97, "desc", False),
            PartitionCountRecord("STATE_COMPLETE_QUOTE_NONE_ZERO_LEGS", 16, 0.03, "desc", False),
            PartitionCountRecord("STATE_COMPLETE_MATH_MISMATCH_ARITHMETIC_DESYNC", 1127, 2.0, "desc", False),
            PartitionCountRecord("STATE_COMPLETE_MATH_MATCHED_CONSISTENT", 1, 0.0018, "desc", True, "SAMPLE_SIZE_BELOW_MIN_THRESHOLD: n=1 < 10"),
        ]
        anchors = build_source_anchors()
        verdicts = synthesize_verdicts(
            records,
            56354,
            anchors,
            {"total_rows": 56354, "sum_partitions": 56354, "conservation_delta": 0, "is_conserved": True},
        )
        self.assertIn("STATE_COMPLETE_MATH_MATCHED_CONSISTENT", verdicts["degenerated_partitions"])
        self.assertIn("DEGENERATE_EXCLUDED=True", verdicts["overall_summary"])

    def test_10_full_census_execution_and_count_conservation(self) -> None:
        """Run full census on 56,354 rows, verifying count conservation and artifact generation."""
        summary = run_census(base_dir=DEFAULT_BASE_DIR, out_dir=DEFAULT_OUT_DIR)
        metrics = summary["metrics"]
        self.assertEqual(metrics["total_rows"], 56354)
        self.assertEqual(metrics["sum_partitions"], 56354)
        self.assertEqual(metrics["conservation_delta"], 0)
        self.assertTrue(metrics["is_conserved"])

        # Check partition counts exact conservation
        counts_by_key = {p["key"]: p["count"] for p in summary["partitions"]}
        self.assertEqual(counts_by_key["STATE_INCOMPLETE_UNQUOTED"], 55210)
        self.assertEqual(counts_by_key["STATE_COMPLETE_QUOTE_NONE_ZERO_LEGS"], 16)
        self.assertEqual(counts_by_key["STATE_COMPLETE_MATH_MISMATCH_ARITHMETIC_DESYNC"], 1127)
        self.assertEqual(counts_by_key["STATE_COMPLETE_MATH_MATCHED_CONSISTENT"], 1)

        # Artifacts exist
        self.assertTrue((DEFAULT_OUT_DIR / "census_summary.json").exists())
        self.assertTrue((DEFAULT_OUT_DIR / "T046_CENSUS_REPORT.md").exists())


if __name__ == "__main__":
    unittest.main()
