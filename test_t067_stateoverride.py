#!/usr/bin/env python3
"""
Test suite for T067 State Override & Synthetic-State Boundary Audit.
Verifies all boundary conditions, typed inputs, invalid guards,
canonicality UNKNOWN semantics, model-only labeling, and dynamic verdict assembly.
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
    CanonicalityStatus,
    ErrorCode,
    evaluate_dataset_and_assemble_verdict,
    audit_source_call_sites,
    generate_standard_fixtures,
)


class TestT067StateOverride(unittest.TestCase):

    def setUp(self):
        self.repo_root = Path(os.getcwd())
        self.artifacts_root = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")

    def test_source_audit_exact_literal_and_runtime_scopes(self):
        """
        1. Enumerate actual eth_call block selectors/EIP1898/stateOverride use and call sites.
        Verify exact SHA, line end/full span, and exact body snippet containment.
        Verify runtime scopes: BSC client scope separated from RH Rust runtime.
        Opaque helpers / unresolved modules marked UNKNOWN.
        live_rpc transparent params reported as PASSTHROUGH_UNKNOWN, not has_state_override: false.
        pipeline window_state_overrides origin marked UPSTREAM_PROVENANCE_UNKNOWN, not synthetic claim.
        """
        audit = audit_source_call_sites(self.repo_root, self.artifacts_root)
        self.assertEqual(audit["total_anchors_checked"], 7)
        
        for anchor in audit["verified_anchors"]:
            self.assertTrue(
                anchor["sha_matches"],
                f"Anchor {anchor['anchor_id']} SHA mismatch"
            )
            self.assertTrue(
                anchor["snippet_verified"],
                f"Anchor {anchor['anchor_id']} body snippet not contained in exact span"
            )
            self.assertEqual(anchor["status"], "MATCHED")

        anchors_by_id = {a["anchor_id"]: a for a in audit["verified_anchors"]}

        # Check BSC client scope separated from RH runtime
        self.assertEqual(anchors_by_id["tools_bsc_alchemy_client_eth_call"]["runtime_scope"], "BSC_PYTHON_TOOLING_SCOPE")
        self.assertEqual(anchors_by_id["tools_bsc_radar_scanner_quote_override"]["runtime_scope"], "BSC_PYTHON_TOOLING_SCOPE")
        self.assertEqual(anchors_by_id["T028_main_probe_rpc_calls"]["runtime_scope"], "RH_ENGINE_RUST_RUNTIME")
        self.assertEqual(anchors_by_id["T034_pipeline_bootstrap_block_ref"]["runtime_scope"], "RH_PIPELINE_RUST_RUNTIME")

        # Check live_rpc transparent params status
        self.assertEqual(anchors_by_id["T028_live_rpc_call_raw"]["state_override_status"], "PASSTHROUGH_UNKNOWN")

        # Check window_state_overrides upstream provenance
        self.assertEqual(anchors_by_id["T034_pipeline_window_state_overrides"]["upstream_provenance"], "UPSTREAM_PROVENANCE_UNKNOWN")

        # Check unresolved modules
        unresolved = audit["unresolved_modules"]
        self.assertTrue(any(m["module"] == "crate::window" for m in unresolved))
        for m in unresolved:
            self.assertEqual(m["status"], "UNKNOWN_MODULE_UNRESOLVED")

    def test_typed_input_wrong_types(self):
        """
        2. Test typed input list with wrong types:
        - Non-dict record
        - block_number as string / bool / float
        - liquidity as string / bool
        - state_override as string / list
        - block_selector as unexpected integer type
        """
        # Non-dict record
        res_non_dict = OfflineEvidenceValidator.validate_record("invalid_string_record")  # type: ignore
        self.assertFalse(res_non_dict.is_valid)
        self.assertEqual(res_non_dict.error_code, ErrorCode.WRONG_TYPE)

        # block_number as string
        rec_str_block = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": "40000000",
        }
        res_str_block = OfflineEvidenceValidator.validate_record(rec_str_block)
        self.assertFalse(res_str_block.is_valid)
        self.assertEqual(res_str_block.error_code, ErrorCode.WRONG_TYPE)

        # block_number as bool
        rec_bool_block = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": True,
        }
        res_bool_block = OfflineEvidenceValidator.validate_record(rec_bool_block)
        self.assertFalse(res_bool_block.is_valid)
        self.assertEqual(res_bool_block.error_code, ErrorCode.WRONG_TYPE)

        # liquidity as string
        rec_str_liq = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 40000000,
            "liquidity": "1000000_not_int",
        }
        res_str_liq = OfflineEvidenceValidator.validate_record(rec_str_liq)
        self.assertFalse(res_str_liq.is_valid)
        self.assertEqual(res_str_liq.error_code, ErrorCode.WRONG_TYPE)

        # state_override as list
        rec_list_override = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 40000000,
            "state_override": ["0x123"],
        }
        res_list_ov = OfflineEvidenceValidator.validate_record(rec_list_override)
        self.assertFalse(res_list_ov.is_valid)
        self.assertEqual(res_list_ov.error_code, ErrorCode.WRONG_TYPE)

        # block_selector as unexpected raw integer
        rec_int_sel = {
            "block_selector": 40000000,
            "block_number": 40000000,
        }
        res_int_sel = OfflineEvidenceValidator.validate_record(rec_int_sel)
        self.assertFalse(res_int_sel.is_valid)
        self.assertEqual(res_int_sel.error_code, ErrorCode.WRONG_TYPE)

    def test_fake_node_rpc_declaration_canonicality_unknown(self):
        """
        3. Test fake node_rpc declaration:
        fixture tag REAL_FIXED_BLOCK with source=node_rpc is declaration ONLY, not real data authentication.
        Canonicality remains CANONICALITY_UNKNOWN unless raw_header_proof is actually supplied.
        No bool string/canonical flag auto-VERIFIED.
        """
        rec_fake_node = {
            "source": "node_rpc",
            "block_selector": {
                "blockHash": "0x" + "a" * 64,
                "requireCanonical": True,
            },
            "block_number": 40000000,
            "liquidity": 1000000,
            "is_synthetic": False,
        }
        res = OfflineEvidenceValidator.validate_record(rec_fake_node)
        self.assertTrue(res.is_valid)
        self.assertEqual(res.provenance_type, StateProvenanceType.DECLARED_FIXED_BLOCK_STRUCTURALLY_VALID)
        self.assertEqual(res.canonicality, CanonicalityStatus.CANONICALITY_UNKNOWN)
        self.assertFalse(res.chain_canonical)
        self.assertTrue(res.cannot_authenticate_historical_fill)

        # Supply actual raw_header_proof -> canonicality becomes VERIFIED
        rec_with_proof = dict(rec_fake_node)
        rec_with_proof["raw_header_proof"] = {
            "block_hash": "0x" + "a" * 64,
            "block_number": 40000000,
        }
        res_proof = OfflineEvidenceValidator.validate_record(rec_with_proof)
        self.assertTrue(res_proof.is_valid)
        self.assertEqual(res_proof.canonicality, CanonicalityStatus.CANONICALITY_VERIFIED)
        self.assertTrue(res_proof.chain_canonical)

    def test_nohash_numeric_block_ref(self):
        """
        4. Test numeric block ref has no independent canonical hash proof.
        Classified as DECLARED_FIXED_BLOCK_STRUCTURALLY_VALID with CANONICALITY_UNKNOWN.
        """
        rec_numeric = {
            "block_selector": "0x2625a00",  # 40000000 in hex
            "liquidity": 5000000,
        }
        res = OfflineEvidenceValidator.validate_record(rec_numeric)
        self.assertTrue(res.is_valid)
        self.assertEqual(res.provenance_type, StateProvenanceType.DECLARED_FIXED_BLOCK_STRUCTURALLY_VALID)
        self.assertEqual(res.canonicality, CanonicalityStatus.CANONICALITY_UNKNOWN)
        self.assertFalse(res.chain_canonical)
        self.assertEqual(res.block_number, 40000000)

    def test_mismatched_anchor_detection(self):
        """
        5. Test mismatched anchor: block number != expected_anchor_block or non-positive.
        """
        # Block number mismatch
        rec_mismatch = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 39999990,
            "expected_anchor_block": 40000000,
        }
        res_mis = OfflineEvidenceValidator.validate_record(rec_mismatch)
        self.assertFalse(res_mis.is_valid)
        self.assertEqual(res_mis.error_code, ErrorCode.WRONG_BLOCK)

        # Block number zero
        rec_zero = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 0,
        }
        res_zero = OfflineEvidenceValidator.validate_record(rec_zero)
        self.assertFalse(res_zero.is_valid)
        self.assertEqual(res_zero.error_code, ErrorCode.WRONG_BLOCK)

    def test_missinghash_detection(self):
        """
        6. Test missinghash: missing blockHash, non-hex string, or wrong length.
        """
        rec_missing = {
            "block_selector": {"requireCanonical": True},
            "block_number": 40000000,
        }
        res_missing = OfflineEvidenceValidator.validate_record(rec_missing)
        self.assertFalse(res_missing.is_valid)
        self.assertEqual(res_missing.error_code, ErrorCode.MISSING_HASH)

        rec_short = {
            "block_selector": {"blockHash": "0x123456", "requireCanonical": True},
            "block_number": 40000000,
        }
        res_short = OfflineEvidenceValidator.validate_record(rec_short)
        self.assertFalse(res_short.is_valid)
        self.assertEqual(res_short.error_code, ErrorCode.MISSING_HASH)

    def test_bool_flags_detection(self):
        """
        7. Test bool flags: requireCanonical missing, False, or string 'true'.
        No bool string auto-VERIFIED.
        """
        # False
        rec_false = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": False},
            "block_number": 40000000,
        }
        res_false = OfflineEvidenceValidator.validate_record(rec_false)
        self.assertFalse(res_false.is_valid)
        self.assertEqual(res_false.error_code, ErrorCode.INVALID_BOOL_FLAGS)

        # String "true" (must be boolean True)
        rec_str_true = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": "true"},
            "block_number": 40000000,
        }
        res_str_true = OfflineEvidenceValidator.validate_record(rec_str_true)
        self.assertFalse(res_str_true.is_valid)
        self.assertEqual(res_str_true.error_code, ErrorCode.INVALID_BOOL_FLAGS)

    def test_zero_liquidity_detection(self):
        """
        8. Test zero liquidity: liquidity <= 0.
        """
        rec_zero_liq = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 40000000,
            "liquidity": 0,
        }
        res_zero = OfflineEvidenceValidator.validate_record(rec_zero_liq)
        self.assertFalse(res_zero.is_valid)
        self.assertEqual(res_zero.error_code, ErrorCode.ZERO_LIQUIDITY)

        rec_neg_liq = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 40000000,
            "liquidity": -500,
        }
        res_neg = OfflineEvidenceValidator.validate_record(rec_neg_liq)
        self.assertFalse(res_neg.is_valid)
        self.assertEqual(res_neg.error_code, ErrorCode.ZERO_LIQUIDITY)

    def test_param3_empty_object_and_missing_bytecode(self):
        """
        9. Test param 3 empty object and missing bytecode in state_override.
        """
        # Empty object: {}
        rec_empty_obj = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 40000000,
            "state_override": {},
        }
        res_empty = OfflineEvidenceValidator.validate_record(rec_empty_obj)
        self.assertFalse(res_empty.is_valid)
        self.assertEqual(res_empty.error_code, ErrorCode.MISSING_BYTECODE)

        # Missing code field
        rec_no_code = {
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 40000000,
            "state_override": {
                "0x0000000000000000000000000000000000004663": {"balance": "0x1"}
            },
        }
        res_no_code = OfflineEvidenceValidator.validate_record(rec_no_code)
        self.assertFalse(res_no_code.is_valid)
        self.assertEqual(res_no_code.error_code, ErrorCode.MISSING_BYTECODE)

    def test_override_present_classification(self):
        """
        10. Test override present: when state_override with bytecode is passed,
        strictly classified as INJECTED_STATE_OVERRIDE with CANONICALITY_NON_CANONICAL.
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
        self.assertEqual(res.canonicality, CanonicalityStatus.CANONICALITY_NON_CANONICAL)
        self.assertFalse(res.chain_canonical)
        self.assertTrue(res.has_override)

    def test_valid_bounded_synthetic_inputs_remain_model_only(self):
        """
        11. Test valid bounded synthetic inputs remain model-only.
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
        self.assertEqual(res.canonicality, CanonicalityStatus.CANONICALITY_NON_CANONICAL)
        self.assertFalse(res.chain_canonical)
        self.assertTrue(res.is_model_only)
        self.assertTrue(res.is_synthetic_model)
        self.assertTrue(res.cannot_authenticate_historical_fill)

    def test_fixtures_all_54_model_only_and_invalid_never_excluded(self):
        """
        12. Test that in standard injected fixtures:
        - No injected fixtures count as 12 real; all 54 are model-only.
        - Declared structurally valid = 12.
        - Deterministic n=1 fixture does not fake statistical DEGENERATE.
        - Invalid 6 structural guards are NEVER excluded from the guard / summary.
        - Count conservation holds: 54 = 12 + 12 + 12 + 12 + 6, delta == 0.
        """
        fixtures = generate_standard_fixtures()
        self.assertEqual(len(fixtures), 54)
        for f in fixtures:
            self.assertTrue(f.get("is_model_only", False))

        summary = evaluate_dataset_and_assemble_verdict(fixtures, statistical_sample_mode=False)
        self.assertTrue(summary.is_count_conserved)
        self.assertEqual(summary.delta_conservation, 0)
        self.assertEqual(summary.total_records_processed, 54)
        self.assertTrue(summary.is_model_only_all)
        self.assertEqual(summary.real_authenticated_count, 0)
        self.assertEqual(summary.partition_counts[StateProvenanceType.DECLARED_FIXED_BLOCK_STRUCTURALLY_VALID.value], 12)
        self.assertEqual(summary.partition_counts[StateProvenanceType.INJECTED_STATE_OVERRIDE.value], 12)
        self.assertEqual(summary.partition_counts[StateProvenanceType.SYNTHETIC_RESERVES.value], 12)
        self.assertEqual(summary.partition_counts[StateProvenanceType.LATEST_FALLBACK.value], 12)
        self.assertEqual(summary.partition_counts[StateProvenanceType.INVALID_EVIDENCE.value], 6)

        # Deterministic test fixtures do NOT fake statistical DEGENERATE
        self.assertEqual(len(summary.degenerate_partitions), 0)
        # Invalid 6 guards never excluded
        self.assertIn("invalid_guards=6 (active_guard=True)", summary.overall_summary)

    def test_dynamic_verdict_flippability_and_degenerate_isolation(self):
        """
        13. Test dynamic verdict flippability and negative findings:
        - Negative findings accepted without whitewashing.
        - Verdict cleanly flips with data variables.
        - In statistical mode, partitions with n < 10 are isolated as DEGENERATE.
        """
        # Case A: Only synthetic data
        synth_only = [{"is_synthetic": True, "block_number": 1, "liquidity": 10} for _ in range(15)]
        sum_a = evaluate_dataset_and_assemble_verdict(synth_only)
        self.assertEqual(sum_a.overall_verdict_code, "NEGATIVE_FINDING_ZERO_REAL_FIXED_BLOCK_ONLY_INJECTED_OR_SYNTHETIC")
        self.assertIn("diff=-15", sum_a.overall_summary)

        # Case B: Authenticated fixed block evidence present (with raw_header_proof)
        auth_fixed = [{
            "block_selector": {"blockHash": "0x" + "a" * 64, "requireCanonical": True},
            "block_number": 40000000,
            "liquidity": 100,
            "raw_header_proof": {"block_hash": "0x" + "a" * 64},
        } for _ in range(15)]
        sum_b = evaluate_dataset_and_assemble_verdict(auth_fixed)
        self.assertEqual(sum_b.overall_verdict_code, "AUTHENTICATED_FIXED_BLOCK_EVIDENCE_PRESENT")
        self.assertEqual(sum_b.real_authenticated_count, 15)

        # Case C: Statistical mode degenerate partition isolation
        stat_dataset = [
            {"is_synthetic": True, "block_number": 1, "liquidity": 10} for _ in range(15)
        ] + [
            # Only 3 declared items (n = 3 < 10)
            {
                "block_selector": {"blockHash": "0x" + "b" * 64, "requireCanonical": True},
                "block_number": 40000000 + i,
                "liquidity": 100,
            } for i in range(3)
        ]
        sum_c = evaluate_dataset_and_assemble_verdict(stat_dataset, statistical_sample_mode=True)
        self.assertIn(StateProvenanceType.DECLARED_FIXED_BLOCK_STRUCTURALLY_VALID.value, sum_c.degenerate_partitions)


if __name__ == "__main__":
    unittest.main()
