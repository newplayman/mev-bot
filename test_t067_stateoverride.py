#!/usr/bin/env python3
"""
Test suite for T067 State Override & Synthetic-State Boundary Audit.
Verifies all boundary conditions, invalid inputs, typed provenance,
and dynamic verdict assembly without hardcoded sentences.
"""

import unittest
from pathlib import Path
import os
import sys

# Add project root to path
sys.path.insert(0, os.path.abspath("."))

from tools.chain_census.t067_stateoverride import (
    OfflineEvidenceValidator,
    StateProvenanceType,
    ErrorCode,
    evaluate_dataset_and_assemble_verdict,
    audit_source_call_sites,
    generate_standard_fixtures,
)


class TestT067StateOverride(unittest.TestCase):

    def setUp(self):
        self.repo_root = Path(os.getcwd())
        self.artifacts_root = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")

    def test_source_audit_and_anchor_shas(self):
        """
        1. Enumerate actual eth_call block selectors/EIP1898/stateOverride use and call sites.
        Verify exact SHA, line, and function body.
        Dynamic helper and unresolved modules remain UNKNOWN.
        """
        audit = audit_source_call_sites(self.repo_root, self.artifacts_root)
        self.assertGreater(audit["total_anchors_checked"], 0)
        
        # Verify anchors match expected SHA
        for anchor in audit["verified_anchors"]:
            self.assertTrue(
                anchor["sha_matches"],
                f"Anchor {anchor['anchor_id']} SHA mismatch: expected {anchor['expected_sha256']}, got {anchor['actual_sha256']}"
            )
            self.assertEqual(anchor["status"], "MATCHED")

        # Verify unresolved modules remain UNKNOWN
        unresolved = audit["unresolved_modules"]
        self.assertTrue(any(m["module"] == "crate::window" for m in unresolved))
        for m in unresolved:
            self.assertEqual(m["status"], "UNKNOWN_MODULE_UNRESOLVED")

    def test_wrongblock_detection(self):
        """
        Test wrongblock: non-positive block, mismatched expected block, invalid hex string.
        """
        # Block number <= 0
        rec_zero = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 0,
        }
        res = OfflineEvidenceValidator.validate_record(rec_zero)
        self.assertFalse(res.is_valid)
        self.assertEqual(res.error_code, ErrorCode.WRONG_BLOCK)

        # Block number negative
        rec_neg = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": -5,
        }
        res_neg = OfflineEvidenceValidator.validate_record(rec_neg)
        self.assertFalse(res_neg.is_valid)
        self.assertEqual(res_neg.error_code, ErrorCode.WRONG_BLOCK)

        # Block mismatch against anchor
        rec_mismatch = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 100,
            "expected_anchor_block": 200,
        }
        res_mis = OfflineEvidenceValidator.validate_record(rec_mismatch)
        self.assertFalse(res_mis.is_valid)
        self.assertEqual(res_mis.error_code, ErrorCode.WRONG_BLOCK)

    def test_missinghash_detection(self):
        """
        Test missinghash: missing blockHash, non-hex string, wrong length.
        """
        # Missing hash
        rec_missing = {
            "block_selector": {"requireCanonical": True},
            "block_number": 40000000,
        }
        res = OfflineEvidenceValidator.validate_record(rec_missing)
        self.assertFalse(res.is_valid)
        self.assertEqual(res.error_code, ErrorCode.MISSING_HASH)

        # Invalid length (e.g. 30 chars instead of 66)
        rec_short = {
            "block_selector": {"blockHash": "0x123456", "requireCanonical": True},
            "block_number": 40000000,
        }
        res_short = OfflineEvidenceValidator.validate_record(rec_short)
        self.assertFalse(res_short.is_valid)
        self.assertEqual(res_short.error_code, ErrorCode.MISSING_HASH)

        # Non-hex characters
        rec_nonhex = {
            "block_selector": {"blockHash": "0x" + "z" * 64, "requireCanonical": True},
            "block_number": 40000000,
        }
        res_nonhex = OfflineEvidenceValidator.validate_record(rec_nonhex)
        self.assertFalse(res_nonhex.is_valid)
        self.assertEqual(res_nonhex.error_code, ErrorCode.MISSING_HASH)

    def test_bool_flags_detection(self):
        """
        Test bool flags: requireCanonical missing or false.
        """
        # requireCanonical is False
        rec_false = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": False},
            "block_number": 40000000,
        }
        res = OfflineEvidenceValidator.validate_record(rec_false)
        self.assertFalse(res.is_valid)
        self.assertEqual(res.error_code, ErrorCode.INVALID_BOOL_FLAGS)

        # requireCanonical missing
        rec_absent = {
            "block_selector": {"blockHash": "0x" + "a" * 64},
            "block_number": 40000000,
        }
        res_absent = OfflineEvidenceValidator.validate_record(rec_absent)
        self.assertFalse(res_absent.is_valid)
        self.assertEqual(res_absent.error_code, ErrorCode.INVALID_BOOL_FLAGS)

    def test_override_present_classification(self):
        """
        Test override present: when state_override is provided with valid bytecode,
        it must be strictly classified as INJECTED_STATE_OVERRIDE and NOT REAL_FIXED_BLOCK.
        """
        rec_override = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 40000000,
            "liquidity": 1000000,
            "state_override": {
                "0x0000000000000000000000000000000000004663": {
                    "code": "0x608060405234801561001057600080fd5b50"
                }
            }
        }
        res = OfflineEvidenceValidator.validate_record(rec_override)
        self.assertTrue(res.is_valid)
        self.assertEqual(res.provenance_type, StateProvenanceType.INJECTED_STATE_OVERRIDE)
        self.assertFalse(res.chain_canonical)
        self.assertTrue(res.has_override)

    def test_zero_liquidity_detection(self):
        """
        Test zero liquidity: liquidity == 0 or negative.
        """
        rec_zero_liq = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 40000000,
            "liquidity": 0,
        }
        res = OfflineEvidenceValidator.validate_record(rec_zero_liq)
        self.assertFalse(res.is_valid)
        self.assertEqual(res.error_code, ErrorCode.ZERO_LIQUIDITY)

        rec_neg_liq = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 40000000,
            "liquidity": -100,
        }
        res_neg = OfflineEvidenceValidator.validate_record(rec_neg_liq)
        self.assertFalse(res_neg.is_valid)
        self.assertEqual(res_neg.error_code, ErrorCode.ZERO_LIQUIDITY)

    def test_missing_bytecode_detection(self):
        """
        Test missing bytecode: state_override declared without valid bytecode.
        """
        # Empty dict
        rec_empty_ov = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 40000000,
            "state_override": {},
        }
        res = OfflineEvidenceValidator.validate_record(rec_empty_ov)
        self.assertFalse(res.is_valid)
        self.assertEqual(res.error_code, ErrorCode.MISSING_BYTECODE)

        # Code missing or empty
        rec_missing_code = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 40000000,
            "state_override": {
                "0x0000000000000000000000000000000000004663": {
                    "balance": "0x100"
                }
            },
        }
        res_code = OfflineEvidenceValidator.validate_record(rec_missing_code)
        self.assertFalse(res_code.is_valid)
        self.assertEqual(res_code.error_code, ErrorCode.MISSING_BYTECODE)

    def test_valid_bounded_synthetic_inputs_remain_model_only(self):
        """
        Test valid bounded synthetic inputs remain model-only.
        Local model correctness cannot authenticate historical executed fill.
        """
        rec_synth = {
            "is_synthetic": True,
            "block_number": 40000000,
            "liquidity": 1000000,
        }
        res = OfflineEvidenceValidator.validate_record(rec_synth)
        self.assertTrue(res.is_valid)
        self.assertEqual(res.provenance_type, StateProvenanceType.SYNTHETIC_RESERVES)
        self.assertFalse(res.chain_canonical)
        self.assertTrue(res.is_synthetic_model)
        self.assertTrue(res.cannot_authenticate_historical_fill)

    def test_real_fixed_block_verification(self):
        """
        Test valid EIP-1898 fixed-block with canonical hash is certified REAL_FIXED_BLOCK.
        """
        rec_real = {
            "block_selector": {
                "blockHash": "0x" + "1" * 64,
                "requireCanonical": True,
            },
            "block_number": 40000000,
            "liquidity": 5000000,
            "is_synthetic": False,
        }
        res = OfflineEvidenceValidator.validate_record(rec_real)
        self.assertTrue(res.is_valid)
        self.assertEqual(res.provenance_type, StateProvenanceType.REAL_FIXED_BLOCK)
        self.assertTrue(res.chain_canonical)
        self.assertFalse(res.has_override)

    def test_latest_fallback_classification(self):
        """
        Test selector 'latest' is certified LATEST_FALLBACK.
        """
        rec_latest = {
            "block_selector": "latest",
            "block_number": 40000000,
            "liquidity": 5000000,
        }
        res = OfflineEvidenceValidator.validate_record(rec_latest)
        self.assertTrue(res.is_valid)
        self.assertEqual(res.provenance_type, StateProvenanceType.LATEST_FALLBACK)
        self.assertFalse(res.chain_canonical)

    def test_count_conservation_and_delta(self):
        """
        Test count conservation across standard fixtures.
        total == sum(partitions), delta == 0.
        """
        fixtures = generate_standard_fixtures()
        summary = evaluate_dataset_and_assemble_verdict(fixtures)
        self.assertTrue(summary.is_count_conserved)
        self.assertEqual(summary.delta_conservation, 0)
        self.assertEqual(summary.total_records_processed, len(fixtures))
        self.assertEqual(sum(summary.partition_counts.values()), len(fixtures))

    def test_degenerate_handling(self):
        """
        Partitions with 0 < n < 10 must be explicitly marked DEGENERATE and isolated.
        """
        # Construct dataset where REAL_FIXED_BLOCK has 3 items (< 10)
        dataset = []
        for i in range(3):
            dataset.append({
                "block_selector": {
                    "blockHash": "0x" + "1" * 64,
                    "requireCanonical": True,
                },
                "block_number": 40000000 + i,
                "liquidity": 1000000,
            })
        for i in range(15):
            dataset.append({
                "is_synthetic": True,
                "block_number": 40000000 + i,
                "liquidity": 1000000,
            })
        
        summary = evaluate_dataset_and_assemble_verdict(dataset)
        self.assertIn(StateProvenanceType.REAL_FIXED_BLOCK.value, summary.degenerate_partitions)
        self.assertNotIn(StateProvenanceType.SYNTHETIC_RESERVES.value, summary.degenerate_partitions)

    def test_dynamic_verdict_flippability(self):
        """
        Verify that verdict sentences are dynamically assembled from variables
        and flip cleanly with data, without hardcoded static conclusion sentences.
        """
        # Case A: Only synthetic data
        synth_only = [{"is_synthetic": True, "block_number": 1, "liquidity": 10} for _ in range(15)]
        summary_a = evaluate_dataset_and_assemble_verdict(synth_only)
        self.assertEqual(summary_a.overall_verdict_code, "NON_CANONICAL_OR_MODEL_ONLY_DOMINANT")

        # Case B: Zero real fixed block, only injected overrides
        override_only = [{
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 10,
            "liquidity": 100,
            "state_override": {"0x0000000000000000000000000000000000004663": {"code": "0x1234"}},
        } for _ in range(15)]
        summary_b = evaluate_dataset_and_assemble_verdict(override_only)
        self.assertEqual(summary_b.overall_verdict_code, "NEGATIVE_FINDING_ZERO_REAL_FIXED_BLOCK_ONLY_INJECTED_OR_SYNTHETIC")
        self.assertIn("diff=-15", summary_b.overall_summary)

        # Case C: Pure fixed block evidence
        fixed_only = [{
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 10,
            "liquidity": 100,
        } for _ in range(15)]
        summary_c = evaluate_dataset_and_assemble_verdict(fixed_only)
        self.assertEqual(summary_c.overall_verdict_code, "PURE_FIXED_BLOCK_EVIDENCE")


if __name__ == "__main__":
    unittest.main()
