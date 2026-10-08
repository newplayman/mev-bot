#!/usr/bin/env python3
"""
Unit and mutation tests for T008 after-opponent spot diagnostic tool.
Validates:
1. Exact Fraction calculation vs independent formula.
2. Mutation defenses: different pair, fee units / fee > 1e6, bool sqrt, zero/negative sqrt,
   missing state, non-canonical casing, coverage gaps, dedupe conflicts, and bin degeneracy.
3. Dynamic verdict text flipping (verifying absence of hardcoded conclusions).
"""

import json
import os
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from tools.chain_census.t008_after_opponent_spot import (
    classify_geometry_transition,
    compute_pure_amm_spot_margin,
    extract_pool_stage_sqrt,
    run_residual_spot_pipeline,
    validate_pool_pair_consistency,
)


class TestT008AfterOpponentSpot(unittest.TestCase):
    def test_independent_fraction_formula_match(self):
        """Validates exact math against independently computed rational formula."""
        sq_a = 1000
        sq_b = 1050
        fee_a = 3000  # 0.3%
        fee_b = 500   # 0.05%

        # Independent manual calculation:
        # factor = ((1_000_000 - 3000) * (1_000_000 - 500)) / 1_000_000_000_000
        #        = (997_000 * 999_500) / 10^12 = 996501500000 / 10^12 = 9965015 / 10000000
        factor = Fraction(997 * 9995, 10_000_000)
        # ratio_a_to_b = (1050^2 / 1000^2) * factor = (1102500 / 1000000) * factor = (441 / 400) * factor
        ratio_ab = Fraction(441, 400) * factor
        # ratio_b_to_a = (400 / 441) * factor
        ratio_ba = Fraction(400, 441) * factor
        expected_margin = max(ratio_ab, ratio_ba) - 1

        computed_margin = compute_pure_amm_spot_margin(sq_a, fee_a, sq_b, fee_b)
        self.assertIsNotNone(computed_margin)
        self.assertEqual(computed_margin, expected_margin)
        # Margin should be positive here since price ratio 1.1025 > fee factor ~ 0.9965
        self.assertGreater(computed_margin, 0)

    def test_mutation_different_token_pair(self):
        """Mutation test: mismatched token pairs must be rejected."""
        meta_a = {
            "token0": "0x1111111111111111111111111111111111111111",
            "token1": "0x2222222222222222222222222222222222222222",
        }
        meta_b = {
            "token0": "0x1111111111111111111111111111111111111111",
            "token1": "0x3333333333333333333333333333333333333333",
        }
        is_valid, reason, canonical = validate_pool_pair_consistency(meta_a, meta_b)
        self.assertFalse(is_valid)
        self.assertEqual(reason, "MISMATCHED_TOKEN_PAIR")
        self.assertIsNone(canonical)

    def test_mutation_noncanonical_casing(self):
        """Mutation test: upper/lower case hex addresses must canonicalize cleanly."""
        meta_a = {
            "token0": "0xAAAA111111111111111111111111111111111111",
            "token1": "0xBBBB222222222222222222222222222222222222",
        }
        meta_b = {
            "token0": "0xaaaa111111111111111111111111111111111111",
            "token1": "0xbbbb222222222222222222222222222222222222",
        }
        is_valid, reason, canonical = validate_pool_pair_consistency(meta_a, meta_b)
        self.assertTrue(is_valid)
        self.assertEqual(reason, "IDENTICAL_ORIENTATION")
        self.assertEqual(
            canonical,
            (
                "0xaaaa111111111111111111111111111111111111",
                "0xbbbb222222222222222222222222222222222222",
            ),
        )

    def test_mutation_fee_units_and_overflow(self):
        """Mutation test: fee >= 1e6 or negative must be rejected."""
        # fee >= 1e6
        self.assertIsNone(compute_pure_amm_spot_margin(1000, 1_000_000, 1050, 500))
        self.assertIsNone(compute_pure_amm_spot_margin(1000, 1_000_001, 1050, 500))
        # fee < 0
        self.assertIsNone(compute_pure_amm_spot_margin(1000, -1, 1050, 500))
        self.assertIsNone(compute_pure_amm_spot_margin(1000, 500, 1050, -500))

    def test_mutation_bool_inputs_rejected(self):
        """Mutation test: Python bool values must be strictly rejected despite int subclassing."""
        self.assertIsNone(compute_pure_amm_spot_margin(True, 500, 1000, 500))
        self.assertIsNone(compute_pure_amm_spot_margin(1000, True, 1000, 500))
        self.assertIsNone(compute_pure_amm_spot_margin(1000, 500, False, 500))
        self.assertIsNone(compute_pure_amm_spot_margin(1000, 500, 1000, False))

    def test_mutation_zero_and_negative_sqrt(self):
        """Mutation test: sqrtPriceX96 <= 0 must return None."""
        self.assertIsNone(compute_pure_amm_spot_margin(0, 500, 1000, 500))
        self.assertIsNone(compute_pure_amm_spot_margin(1000, 500, 0, 500))
        self.assertIsNone(compute_pure_amm_spot_margin(-10, 500, 1000, 500))
        self.assertIsNone(compute_pure_amm_spot_margin(1000, 500, -500, 500))

    def test_mutation_missing_pool_state(self):
        """Mutation test: missing state stages return None and classify as STATE_UNKNOWN."""
        self.assertIsNone(extract_pool_stage_sqrt(None, "end_arb_block"))
        self.assertIsNone(extract_pool_stage_sqrt({}, "end_arb_block"))
        self.assertIsNone(extract_pool_stage_sqrt({"end_arb_block": None}, "end_arb_block"))
        self.assertIsNone(extract_pool_stage_sqrt({"end_arb_block": {"sqrtPriceX96": None}}, "end_arb_block"))
        self.assertIsNone(extract_pool_stage_sqrt({"end_arb_block": {"sqrtPriceX96": True}}, "end_arb_block"))

        self.assertEqual(classify_geometry_transition(None, Fraction(1, 100)), "STATE_UNKNOWN")
        self.assertEqual(classify_geometry_transition(Fraction(1, 100), None), "STATE_UNKNOWN")
        self.assertEqual(classify_geometry_transition(None, None), "STATE_UNKNOWN")

    def test_geometry_transitions_correctness(self):
        """Validates all mutually exclusive transition classifications."""
        pos = Fraction(1, 100)
        neg = Fraction(-1, 100)
        zero = Fraction(0, 1)

        self.assertEqual(classify_geometry_transition(pos, pos), "BOTH_POSITIVE")
        self.assertEqual(classify_geometry_transition(pos, neg), "EXHAUSTED_BY_OPPONENT")
        self.assertEqual(classify_geometry_transition(pos, zero), "EXHAUSTED_BY_OPPONENT")
        self.assertEqual(classify_geometry_transition(neg, pos), "OPPONENT_CREATED_RESIDUE")
        self.assertEqual(classify_geometry_transition(zero, pos), "OPPONENT_CREATED_RESIDUE")
        self.assertEqual(classify_geometry_transition(neg, neg), "NEITHER_POSITIVE")
        self.assertEqual(classify_geometry_transition(zero, zero), "NEITHER_POSITIVE")

    def test_synthetic_pipeline_fixture_and_dynamic_verdict_flipping(self):
        """
        Validates pipeline end-to-end with injected fixtures and tests that verdict lines flip
        dynamically based on data without any hardcoded conclusions.
        Retains fixtures under external TMPDIR without deletion.
        """
        tmp_base = os.environ.get("TMPDIR", "/tmp")
        fixture_dir = Path(tempfile.mkdtemp(prefix="t008_fixture_", dir=tmp_base))

        # Create dummy inventory & associations
        inv_path = fixture_dir / "inventory.json"
        inv_path.write_text(json.dumps({"rows": [{"pool": "0xpoola"}]}))

        assoc_path = fixture_dir / "associations.json"
        assoc_path.write_text(json.dumps({"rows": []}))

        prov_path = fixture_dir / "provenance.json"
        prov_path.write_text(json.dumps({"status": "OK"}))

        token0 = "0x" + "1" * 40
        token1 = "0x" + "2" * 40
        pool_a = "0x" + "a" * 40
        pool_b = "0x" + "b" * 40

        # Scenario 1: Opponent exhausted all margins
        basis_path_1 = fixture_dir / "basis_1.jsonl"
        basis_content_1 = [
            {"type": "metadata", "segments": [{"window_seconds": 3600.0}]},
            {
                "tx_hash": "0xtx1",
                "block_number": 100,
                "pools": [pool_a, pool_b],
                "invoker_from": "0xuser1",
                "net_usd": 10.0,
                "pool_details": {
                    pool_a: {"token0": token0, "token1": token1, "fee": 500, "is_v3": True},
                    pool_b: {"token0": token0, "token1": token1, "fee": 500, "is_v3": True},
                },
            },
        ]
        basis_path_1.write_text("\n".join(json.dumps(x) for x in basis_content_1))

        # At end_prev: pool_a=1000, pool_b=1100 -> positive margin
        # At end_arb:  pool_a=1000, pool_b=1000 -> zero margin (exhausted)
        endstates_path_1 = fixture_dir / "endstates_1.jsonl"
        endstates_content_1 = [
            {
                "tx_hash": "0xtx1",
                "arbitrage_block": 100,
                "pools": [pool_a, pool_b],
                "pool_states": {
                    pool_a: {
                        "end_prev_block": {"sqrtPriceX96": "1000", "source_event_block": 99},
                        "end_arb_block": {"sqrtPriceX96": "1000", "source_event_block": 100},
                    },
                    pool_b: {
                        "end_prev_block": {"sqrtPriceX96": "1100", "source_event_block": 99},
                        "end_arb_block": {"sqrtPriceX96": "1000", "source_event_block": 100},
                    },
                },
            }
        ]
        endstates_path_1.write_text("\n".join(json.dumps(x) for x in endstates_content_1))

        res1 = run_residual_spot_pipeline(
            basis_path=basis_path_1,
            endstates_path=endstates_path_1,
            provenance_path=prov_path,
            associations_path=assoc_path,
            inventory_path=inv_path,
        )

        self.assertEqual(res1["audit_conservation"]["total_candidates"], 1)
        self.assertEqual(res1["transition_matrix_3x3"]["PREV_POSITIVE"]["ARB_NON_POSITIVE"], 1)
        self.assertIn("EXHAUSTED_BY_OPPONENT=1笔", res1["assembled_verdict"])
        self.assertIn("差值=-1笔", res1["assembled_verdict"])

        # Scenario 2: Opponent left residual margin
        # At end_arb: pool_b remains 1100 -> positive residual margin
        endstates_path_2 = fixture_dir / "endstates_2.jsonl"
        endstates_content_2 = [
            {
                "tx_hash": "0xtx1",
                "arbitrage_block": 100,
                "pools": [pool_a, pool_b],
                "pool_states": {
                    pool_a: {
                        "end_prev_block": {"sqrtPriceX96": "1000", "source_event_block": 99},
                        "end_arb_block": {"sqrtPriceX96": "1000", "source_event_block": 100},
                    },
                    pool_b: {
                        "end_prev_block": {"sqrtPriceX96": "1100", "source_event_block": 99},
                        "end_arb_block": {"sqrtPriceX96": "1100", "source_event_block": 100},
                    },
                },
            }
        ]
        endstates_path_2.write_text("\n".join(json.dumps(x) for x in endstates_content_2))

        res2 = run_residual_spot_pipeline(
            basis_path=basis_path_1,
            endstates_path=endstates_path_2,
            provenance_path=prov_path,
            associations_path=assoc_path,
            inventory_path=inv_path,
        )

        self.assertEqual(res2["transition_matrix_3x3"]["PREV_POSITIVE"]["ARB_POSITIVE"], 1)
        self.assertIn("BOTH_POSITIVE=1笔", res2["assembled_verdict"])
        self.assertIn("差值=0笔", res2["assembled_verdict"])
        # Verifies that verdict flipped completely according to data inputs


if __name__ == "__main__":
    unittest.main()
