#!/usr/bin/env python3
"""
Unit and regression tests for T046 Raw Quote Provenance Census & Offline Strict Validator.
Validates:
1. Exact source input SHA256 integrity and file existence.
2. Canonical decimal strings: rejection of Unicode digits, leading zeros, -0, trailing newlines, floats.
3. Token addresses and shape: rejection of [None, None] string coercion, exact 20-byte hex requirement, 4 tokens 3 pools shape.
4. Quote validity separation from arithmetic:
   - quote_valid=true requires positive input/output.
   - quote_valid=false explicit unquoted cannot be VALID_QUOTE.
   - Missing quote_valid remains UNKNOWN even if math matches.
5. Binary/source association: forged/valid binary SHA fields remain strictly UNKNOWN_UNATTESTED absent independent protocol.
6. Sequential chain validation:
   - Absent per-leg inputs status is UNKNOWN_ABSENT_INPUTS.
   - Valid chain: input0 == best_in and next_in == prev_out.
   - Broken chain: catches mismatch at input0 or intermediate legs.
7. Gross signed decimal math conservation & discrepancy detection.
8. State complete never substitutes quote validity.
9. Dynamic verdict generation & mutability test (ensures no hardcoded conclusion strings).
10. Criterion degeneration detection (marks small sample n < 10 as DEGENERATE and excludes from main verdict).
11. Full census execution on real 56,354 dataset with count conservation & ZERO_LEGS_QUOTE_VALIDITY_UNKNOWN partition.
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


VALID_ADDR_0 = "0x1111111111111111111111111111111111111111"
VALID_ADDR_1 = "0x2222222222222222222222222222222222222222"
VALID_ADDR_2 = "0x3333333333333333333333333333333333333333"
VALID_POOL_0 = "0x4444444444444444444444444444444444444444"
VALID_POOL_1 = "0x5555555555555555555555555555555555555555"
VALID_POOL_2 = "0x6666666666666666666666666666666666666666"


def make_valid_base_row() -> dict:
    return {
        "quote_valid": True,
        "best_in": "1000",
        "legs_out": ["1050", "1100", "1200"],
        "gross_raw": "200",
        "cycle": {
            "tokens": [VALID_ADDR_0, VALID_ADDR_1, VALID_ADDR_2, VALID_ADDR_0],
            "pools": [VALID_POOL_0, VALID_POOL_1, VALID_POOL_2],
            "zero_for_one": [True, False, True],
        },
    }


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

    def test_02_canonical_strings_rejections(self) -> None:
        """Enforce ASCII canonical decimal strings: reject Unicode digits, leading zeros, -0, trailing newlines."""
        base = make_valid_base_row()

        # 1. Unicode digits (e.g. full-width digits '１０００')
        row_unicode = {**base, "best_in": "１０００"}
        res_unicode = QuoteProvenanceValidator.validate_row(row_unicode)
        self.assertFalse(res_unicode.input_format_valid)
        self.assertTrue(any(i.code == "MALFORMED_DECIMAL_INPUT" for i in res_unicode.issues))

        # 2. Leading zeros ('01000' or '00')
        row_leading_zero = {**base, "best_in": "01000"}
        res_lz = QuoteProvenanceValidator.validate_row(row_leading_zero)
        self.assertFalse(res_lz.input_format_valid)

        row_double_zero = {**base, "best_in": "00"}
        res_dz = QuoteProvenanceValidator.validate_row(row_double_zero)
        self.assertFalse(res_dz.input_format_valid)

        # 3. Negative zero in signed decimal ('-0')
        row_neg_zero = {**base, "gross_raw": "-0"}
        res_nz = QuoteProvenanceValidator.validate_row(row_neg_zero)
        self.assertFalse(res_nz.is_structurally_valid)
        self.assertTrue(any(i.code == "MALFORMED_GROSS_RAW" for i in res_nz.issues))

        # 4. Trailing newline ('1000\n')
        row_newline = {**base, "best_in": "1000\n"}
        res_nl = QuoteProvenanceValidator.validate_row(row_newline)
        self.assertFalse(res_nl.input_format_valid)

        # 5. Non-string types (float, int)
        row_float = {**base, "best_in": 1000.0}
        res_fl = QuoteProvenanceValidator.validate_row(row_float)
        self.assertFalse(res_fl.input_format_valid)

    def test_03_token_addresses_and_shape_validation(self) -> None:
        """Validate 20-byte hex token addresses, prevent [None, None] string coercion, enforce shape."""
        base = make_valid_base_row()

        # 1. tokens with [None, None] must NOT be falsely closed via str coercion
        row_none_tokens = {
            **base,
            "cycle": {
                "tokens": [None, None],
                "pools": [VALID_POOL_0, VALID_POOL_1, VALID_POOL_2],
            },
        }
        res_none = QuoteProvenanceValidator.validate_row(row_none_tokens)
        self.assertFalse(res_none.closed_route_valid)
        self.assertTrue(any(i.code in ("INVALID_TOKEN_LIST_SHAPE", "INVALID_TOKEN_ADDRESS") for i in res_none.issues))

        # 2. 4 tokens with invalid hex address (too short or invalid chars)
        row_bad_hex = {
            **base,
            "cycle": {
                "tokens": [VALID_ADDR_0, "0x1234", VALID_ADDR_2, VALID_ADDR_0],
                "pools": [VALID_POOL_0, VALID_POOL_1, VALID_POOL_2],
            },
        }
        res_bad_hex = QuoteProvenanceValidator.validate_row(row_bad_hex)
        self.assertFalse(res_bad_hex.closed_route_valid)
        self.assertTrue(any(i.code == "INVALID_TOKEN_ADDRESS" for i in res_bad_hex.issues))

        # 3. Unclosed route: tokens[0] != tokens[3]
        row_unclosed = {
            **base,
            "cycle": {
                "tokens": [VALID_ADDR_0, VALID_ADDR_1, VALID_ADDR_2, VALID_ADDR_1],
                "pools": [VALID_POOL_0, VALID_POOL_1, VALID_POOL_2],
            },
        }
        res_unclosed = QuoteProvenanceValidator.validate_row(row_unclosed)
        self.assertFalse(res_unclosed.closed_route_valid)
        self.assertTrue(any(i.code == "UNCLOSED_ROUTE" for i in res_unclosed.issues))

        # 4. Correct shape and case-insensitive 20-byte hex matches
        upper_addr_0 = VALID_ADDR_0.upper().replace("0X", "0x")
        row_valid_case = {
            **base,
            "cycle": {
                "tokens": [VALID_ADDR_0, VALID_ADDR_1, VALID_ADDR_2, upper_addr_0],
                "pools": [VALID_POOL_0, VALID_POOL_1, VALID_POOL_2],
            },
        }
        res_valid_case = QuoteProvenanceValidator.validate_row(row_valid_case)
        self.assertTrue(res_valid_case.closed_route_valid)

    def test_04_quote_validity_semantics(self) -> None:
        """Separate quote validity from arithmetic facts; enforce positive amounts for quote_valid=true."""
        base = make_valid_base_row()

        # 1. quote_valid=true with positive amounts -> VALID_QUOTE
        res_true = QuoteProvenanceValidator.validate_row(base)
        self.assertEqual(res_true.quote_valid_field_status, "PRESENT_TRUE")
        self.assertEqual(res_true.quote_validity, "VALID_QUOTE")

        # 2. quote_valid=true but best_in is "0" -> INVALID_QUOTE
        row_zero_in = {**base, "best_in": "0", "legs_out": ["1050", "1100", "1200"]}
        res_zero_in = QuoteProvenanceValidator.validate_row(row_zero_in)
        self.assertEqual(res_zero_in.quote_validity, "INVALID_QUOTE")
        self.assertTrue(any(i.code == "QUOTE_VALID_REQUIRES_POSITIVE_AMOUNTS" for i in res_zero_in.issues))

        # 3. quote_valid=false explicit unquoted -> EXPLICIT_UNQUOTED, never VALID_QUOTE
        row_false = {**base, "quote_valid": False}
        res_false = QuoteProvenanceValidator.validate_row(row_false)
        self.assertEqual(res_false.quote_valid_field_status, "PRESENT_FALSE")
        self.assertEqual(res_false.quote_validity, "EXPLICIT_UNQUOTED")

        # 4. Missing quote_valid -> UNKNOWN_VALIDITY even if math matches perfectly
        row_missing = dict(base)
        del row_missing["quote_valid"]
        res_missing = QuoteProvenanceValidator.validate_row(row_missing)
        self.assertEqual(res_missing.quote_valid_field_status, "UNKNOWN_HISTORICAL_MISSING")
        self.assertEqual(res_missing.quote_validity, "UNKNOWN_VALIDITY")
        self.assertTrue(res_missing.math_consistent)  # Arithmetic fact is True, but validity remains UNKNOWN

    def test_05_binary_association_strictly_unknown_unattested(self) -> None:
        """Verify binary/source association remains UNKNOWN_UNATTESTED even with forged or valid-looking hashes."""
        base = make_valid_base_row()

        # 1. Absent binary fields
        res_none = QuoteProvenanceValidator.validate_row(base)
        self.assertEqual(res_none.binary_source_association, "UNKNOWN_UNATTESTED")

        # 2. Forged binary hash string
        row_forged = {**base, "binary_hash": "0xdeadbeef", "git_commit": "abcdef123456"}
        res_forged = QuoteProvenanceValidator.validate_row(row_forged)
        self.assertEqual(res_forged.binary_source_association, "UNKNOWN_UNATTESTED")

        # 3. Valid-format 64-char hex SHA string
        valid_sha = "14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6"
        row_sha = {**base, "source_sha": valid_sha}
        res_sha = QuoteProvenanceValidator.validate_row(row_sha)
        self.assertEqual(res_sha.binary_source_association, "UNKNOWN_UNATTESTED")

    def test_06_sequential_chain_validation(self) -> None:
        """Verify per-leg inputs sequential continuity and chain break detection."""
        base = make_valid_base_row()

        # 1. Absent per-leg inputs -> UNKNOWN_ABSENT_INPUTS
        res_absent = QuoteProvenanceValidator.validate_row(base)
        self.assertEqual(res_absent.legs_sequential_status, "UNKNOWN_ABSENT_INPUTS")

        # 2. Present and valid sequential chain:
        # best_in="1000", legs_out=["1050", "1100", "1200"]
        # legs_in should be ["1000", "1050", "1100"]
        row_valid_chain = {
            **base,
            "legs_in": ["1000", "1050", "1100"],
        }
        res_valid_chain = QuoteProvenanceValidator.validate_row(row_valid_chain)
        self.assertEqual(res_valid_chain.legs_sequential_status, "VALID_CHAIN")
        self.assertTrue(res_valid_chain.is_structurally_valid)

        # 3. Chain break at input0 (legs_in[0] != best_in)
        row_break_0 = {
            **base,
            "legs_in": ["999", "1050", "1100"],
        }
        res_break_0 = QuoteProvenanceValidator.validate_row(row_break_0)
        self.assertEqual(res_break_0.legs_sequential_status, "CHAIN_BROKEN")
        self.assertFalse(res_break_0.is_structurally_valid)
        self.assertTrue(any(i.code == "CHAIN_BREAK_INPUT0_MISMATCH" for i in res_break_0.issues))

        # 4. Chain break at intermediate leg 1 (legs_in[1] != legs_out[0])
        row_break_1 = {
            **base,
            "legs_in": ["1000", "1049", "1100"],
        }
        res_break_1 = QuoteProvenanceValidator.validate_row(row_break_1)
        self.assertEqual(res_break_1.legs_sequential_status, "CHAIN_BROKEN")
        self.assertTrue(any(i.code == "CHAIN_BREAK_INTERMEDIATE_LEG1_MISMATCH" for i in res_break_1.issues))

        # 5. Non-canonical or non-positive leg_in
        row_zero_leg_in = {
            **base,
            "legs_in": ["1000", "0", "1100"],
        }
        res_zero_li = QuoteProvenanceValidator.validate_row(row_zero_leg_in)
        self.assertEqual(res_zero_li.legs_sequential_status, "CHAIN_BROKEN")
        self.assertTrue(any(i.code == "MALFORMED_LEG_IN_DECIMAL" for i in res_zero_li.issues))

    def test_07_gross_math_conservation_and_signed_decimal(self) -> None:
        """Test gross_raw == final_out - initial_in strict verification."""
        base = make_valid_base_row()

        # 1. Matching positive gross: 1200 - 1000 = 200
        res_match = QuoteProvenanceValidator.validate_row(base)
        self.assertTrue(res_match.math_consistent)
        self.assertEqual(res_match.computed_gross_diff, 0)

        # 2. Matching negative gross: 900 - 1000 = -100
        row_neg = {**base, "legs_out": ["1050", "1100", "900"], "gross_raw": "-100"}
        res_neg = QuoteProvenanceValidator.validate_row(row_neg)
        self.assertTrue(res_neg.math_consistent)
        self.assertEqual(res_neg.computed_gross_diff, 0)

        # 3. Discrepancy: expected 1200 - 1000 = 200, observed -1
        row_mismatch = {**base, "gross_raw": "-1"}
        res_mismatch = QuoteProvenanceValidator.validate_row(row_mismatch)
        self.assertFalse(res_mismatch.math_consistent)
        self.assertEqual(res_mismatch.expected_gross, 200)
        self.assertEqual(res_mismatch.observed_gross, -1)
        self.assertEqual(res_mismatch.computed_gross_diff, 201)
        self.assertTrue(any(i.code == "GROSS_MATH_MISMATCH" for i in res_mismatch.issues))

    def test_08_state_complete_never_substitutes_quote_validity(self) -> None:
        """Verify that state_complete == true cannot substitute quote validity."""
        row_zero_legs_sc = {
            "state_complete": True,
            "best_in": "15000000",
            "legs_out": ["0", "0", "0"],
            "gross_raw": "-1",
            "cycle": {
                "tokens": [VALID_ADDR_0, VALID_ADDR_1, VALID_ADDR_2, VALID_ADDR_0],
                "pools": [VALID_POOL_0, VALID_POOL_1, VALID_POOL_2],
            },
        }
        res = QuoteProvenanceValidator.validate_row(row_zero_legs_sc)
        self.assertFalse(res.math_consistent)
        self.assertEqual(res.quote_valid_field_status, "UNKNOWN_HISTORICAL_MISSING")
        self.assertEqual(res.quote_validity, "UNKNOWN_VALIDITY")

    def test_09_dynamic_verdict_flipping_no_hardcoding(self) -> None:
        """Verify dynamic verdict assembly flips based on input metrics without static hardcoding."""
        anchors = build_source_anchors()

        # Case A: Mismatch exists (Negative finding)
        records_a = [
            PartitionCountRecord("STATE_INCOMPLETE_UNQUOTED", 50, 50.0, "desc", False),
            PartitionCountRecord("ZERO_LEGS_QUOTE_VALIDITY_UNKNOWN", 10, 10.0, "desc", False),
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
            PartitionCountRecord("ZERO_LEGS_QUOTE_VALIDITY_UNKNOWN", 0, 0.0, "desc", False),
            PartitionCountRecord("STATE_COMPLETE_MATH_MISMATCH_ARITHMETIC_DESYNC", 0, 0.0, "desc", False),
            PartitionCountRecord("STATE_COMPLETE_MATH_MATCHED_CONSISTENT", 50, 50.0, "desc", False),
        ]
        verdict_b = synthesize_verdicts(
            records_b,
            100,
            anchors,
            {"total_rows": 100, "sum_partitions": 100, "conservation_delta": 0, "is_conserved": True},
        )
        self.assertEqual(verdict_b["overall_verdict_code"], "FINDING_POSITIVE_ARITHMETIC_MATCH")
        self.assertIn("ALL_ACTIVE_QUOTES_MATCHED (count=50)", verdict_b["overall_summary"])

    def test_10_degeneration_detection_and_exclusion(self) -> None:
        """Verify partitions with n < 10 are marked DEGENERATE and reported."""
        records = [
            PartitionCountRecord("STATE_INCOMPLETE_UNQUOTED", 55210, 97.97, "desc", False),
            PartitionCountRecord("ZERO_LEGS_QUOTE_VALIDITY_UNKNOWN", 16, 0.03, "desc", False),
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

    def test_11_full_census_execution_and_count_conservation(self) -> None:
        """Run full census on 56,354 rows, verifying conservation and ZERO_LEGS_QUOTE_VALIDITY_UNKNOWN."""
        summary = run_census(base_dir=DEFAULT_BASE_DIR, out_dir=DEFAULT_OUT_DIR)
        metrics = summary["metrics"]
        self.assertEqual(metrics["total_rows"], 56354)
        self.assertEqual(metrics["sum_partitions"], 56354)
        self.assertEqual(metrics["conservation_delta"], 0)
        self.assertTrue(metrics["is_conserved"])
        self.assertEqual(metrics["total_math_mismatches_under_sc"], 1143)

        counts_by_key = {p["key"]: p["count"] for p in summary["partitions"]}
        self.assertEqual(counts_by_key["STATE_INCOMPLETE_UNQUOTED"], 55210)
        self.assertEqual(counts_by_key["ZERO_LEGS_QUOTE_VALIDITY_UNKNOWN"], 16)
        self.assertEqual(counts_by_key["STATE_COMPLETE_MATH_MISMATCH_ARITHMETIC_DESYNC"], 1127)
        self.assertEqual(counts_by_key["STATE_COMPLETE_MATH_MATCHED_CONSISTENT"], 1)

        # Artifacts exist on disk
        self.assertTrue((DEFAULT_OUT_DIR / "census_summary.json").exists())
        self.assertTrue((DEFAULT_OUT_DIR / "T046_CENSUS_REPORT.md").exists())


if __name__ == "__main__":
    unittest.main()


def test_declared_valid_quote_cannot_override_failed_invariants():
    base = make_valid_base_row()
    for update in ({"gross_raw": "199"}, {"legs_in": ["1000", "1049", "1100"]}):
        row = {**base, **update}
        result = QuoteProvenanceValidator.validate_row(row)
        assert result.quote_validity == "INVALID_QUOTE"
        assert not result.is_structurally_valid
