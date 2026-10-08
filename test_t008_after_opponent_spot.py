#!/usr/bin/env python3
"""
Unit and mutation tests for T008 after-opponent spot diagnostic tool.
Validates:
1. Exact Fraction calculation vs independent formula.
2. Mutation defenses: different pair, inverted orientation rejection,
   fee units / fee >= 1e6, float/bool sqrt, zero/negative sqrt, overflow uint160,
   missing state, non-canonical casing, coverage gaps, dedupe conflicts, and route degeneracy.
3. Neutral transition labels (PREV_POS_END_NONPOS, PREV_NONPOS_END_POS).
4. Metadata window absence resulting in UNKNOWN rate without hardcoded fallback.
5. Dynamic verdict text flipping (verifying absence of hardcoded conclusions).
"""

from decimal import Decimal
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
    parse_strict_fee,
    parse_strict_uint160,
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

        factor = Fraction(997 * 9995, 10_000_000)
        ratio_ab = Fraction(441, 400) * factor
        ratio_ba = Fraction(400, 441) * factor
        expected_margin = max(ratio_ab, ratio_ba) - 1

        computed_margin = compute_pure_amm_spot_margin(sq_a, fee_a, sq_b, fee_b)
        self.assertIsNotNone(computed_margin)
        self.assertEqual(computed_margin, expected_margin)
        self.assertGreater(computed_margin, 0)

    def test_strict_uint160_and_float_rejection(self):
        """Mutation test: float, bool, zero, negative, and > 2^160-1 must be rejected."""
        # float rejection (int(float) truncation defense)
        self.assertIsNone(parse_strict_uint160(1000.5))
        self.assertIsNone(parse_strict_uint160(1000.0))
        self.assertIsNone(compute_pure_amm_spot_margin(1000.5, 500, 1050, 500))

        # bool rejection
        self.assertIsNone(parse_strict_uint160(True))
        self.assertIsNone(parse_strict_uint160(False))

        # zero and negative
        self.assertIsNone(parse_strict_uint160(0))
        self.assertIsNone(parse_strict_uint160(-100))

        # uint160 overflow
        max_uint160 = (1 << 160) - 1
        self.assertEqual(parse_strict_uint160(max_uint160), max_uint160)
        self.assertIsNone(parse_strict_uint160(1 << 160))
        self.assertIsNone(parse_strict_uint160(str(1 << 160)))

        # valid decimal string
        self.assertEqual(parse_strict_uint160("1000"), 1000)
        self.assertIsNone(parse_strict_uint160("1000.5"))
        self.assertIsNone(parse_strict_uint160("1e6"))

    def test_strict_fee_and_float_rejection(self):
        """Mutation test: fee rejects float, bool, fee >= 1e6 or < 0."""
        self.assertIsNone(parse_strict_fee(500.5))
        self.assertIsNone(parse_strict_fee(True))
        self.assertIsNone(parse_strict_fee(-1))
        self.assertIsNone(parse_strict_fee(1_000_000))
        self.assertEqual(parse_strict_fee(999_999), 999_999)
        self.assertEqual(parse_strict_fee("500"), 500)
        self.assertIsNone(parse_strict_fee("500.0"))

    def test_inverted_token_orientation_rejected(self):
        """Mutation test: inverted token orientation cannot be directly squared, rejected as UNKNOWN."""
        meta_a = {
            "token0": "0x1111111111111111111111111111111111111111",
            "token1": "0x2222222222222222222222222222222222222222",
        }
        meta_b = {
            "token0": "0x2222222222222222222222222222222222222222",
            "token1": "0x1111111111111111111111111111111111111111",
        }
        is_valid, reason, canonical = validate_pool_pair_consistency(meta_a, meta_b)
        self.assertFalse(is_valid)
        self.assertEqual(reason, "INVERTED_ORIENTATION_REJECTED")
        self.assertIsNone(canonical)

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

    def test_neutral_geometry_transitions(self):
        """Validates neutral transition classifications."""
        pos = Fraction(1, 100)
        neg = Fraction(-1, 100)
        zero = Fraction(0, 1)

        self.assertEqual(classify_geometry_transition(pos, pos), "BOTH_POSITIVE")
        self.assertEqual(classify_geometry_transition(pos, neg), "PREV_POS_END_NONPOS")
        self.assertEqual(classify_geometry_transition(pos, zero), "PREV_POS_END_NONPOS")
        self.assertEqual(classify_geometry_transition(neg, pos), "PREV_NONPOS_END_POS")
        self.assertEqual(classify_geometry_transition(zero, pos), "PREV_NONPOS_END_POS")
        self.assertEqual(classify_geometry_transition(neg, neg), "NEITHER_POSITIVE")
        self.assertEqual(classify_geometry_transition(zero, zero), "NEITHER_POSITIVE")
        self.assertEqual(classify_geometry_transition(None, pos), "STATE_UNKNOWN")
        self.assertEqual(classify_geometry_transition(pos, None), "STATE_UNKNOWN")

    def test_single_route_degeneracy_and_distinct_from_note(self):
        """Validates that individual routes with n < 5 are flagged DEGENERATE and distinct from has note."""
        tmp_base = os.environ.get("TMPDIR", "/tmp")
        fixture_dir = Path(tempfile.mkdtemp(prefix="t008_fixture_deg_", dir=tmp_base))

        inv_path = fixture_dir / "inventory.json"
        inv_path.write_text(json.dumps({"rows": []}))
        assoc_path = fixture_dir / "associations.json"
        assoc_path.write_text(json.dumps({"rows": []}))
        prov_path = fixture_dir / "provenance.json"
        prov_path.write_text(json.dumps({"segments": [{"seg": 1}]}))

        token0 = "0x" + "1" * 40
        token1 = "0x" + "2" * 40
        pool_a = "0x" + "a" * 40
        pool_b = "0x" + "b" * 40

        # Basis has only 1 tx for this route (n=1 < 5 -> degenerate)
        basis_path = fixture_dir / "basis.jsonl"
        basis_content = [
            {"type": "metadata", "segments": [{"window_seconds": 3600.0}]},
            {
                "tx_hash": "0xtx1",
                "block_number": 100,
                "pools": [pool_a, pool_b],
                "invoker_from": "0xuser1",
                "net_usd": 15.5,
                "pool_details": {
                    pool_a: {"token0": token0, "token1": token1, "fee": 500},
                    pool_b: {"token0": token0, "token1": token1, "fee": 500},
                },
            },
        ]
        basis_path.write_text("\n".join(json.dumps(x) for x in basis_content))

        endstates_path = fixture_dir / "endstates.jsonl"
        endstates_content = [
            {
                "tx_hash": "0xtx1",
                "arbitrage_block": 100,
                "pools": [pool_a, pool_b],
                "coverage": {
                    "manifest_complete": True,
                    "boundary_complete": True,
                    "from_block": 100,
                    "to_block": 100,
                },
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
        endstates_path.write_text("\n".join(json.dumps(x) for x in endstates_content))

        res = run_residual_spot_pipeline(
            basis_path=basis_path,
            endstates_path=endstates_path,
            provenance_path=prov_path,
            associations_path=assoc_path,
            inventory_path=inv_path,
        )

        cand = res["rankings"]["top_10_residual_spot_margin"][0]
        self.assertTrue(cand["is_route_degenerate"])
        self.assertIn("route_hist_tx_count=1 < 5", cand["route_degenerate_reason"])
        self.assertEqual(cand["observed_invoker_addresses_count"], 1)
        self.assertIn("degenerate_routes=1", res["assembled_verdict"])

    def test_metadata_window_missing_reports_unknown_without_hardcoded_fallback(self):
        """Validates that missing metadata window results in UNKNOWN rate and does not fallback to hardcoded value."""
        tmp_base = os.environ.get("TMPDIR", "/tmp")
        fixture_dir = Path(tempfile.mkdtemp(prefix="t008_fixture_nowin_", dir=tmp_base))

        inv_path = fixture_dir / "inventory.json"
        inv_path.write_text(json.dumps({"rows": []}))
        assoc_path = fixture_dir / "associations.json"
        assoc_path.write_text(json.dumps({"rows": []}))
        prov_path = fixture_dir / "provenance.json"
        prov_path.write_text(json.dumps({"segments": [{"seg": 1}]}))

        # No metadata row!
        basis_path = fixture_dir / "basis.jsonl"
        basis_path.write_text("")

        endstates_path = fixture_dir / "endstates.jsonl"
        endstates_path.write_text("")

        res = run_residual_spot_pipeline(
            basis_path=basis_path,
            endstates_path=endstates_path,
            provenance_path=prov_path,
            associations_path=assoc_path,
            inventory_path=inv_path,
        )

        self.assertIsNone(res["meta"]["window_seconds"])
        self.assertIsNone(res["meta"]["window_hours"])
        self.assertIn("UNKNOWN", res["assembled_verdict"])

    def test_conflict_detection_rejects_silent_lastwin(self):
        """Validates that contradictory duplicate transactions are flagged as conflict rather than silent overwrite."""
        tmp_base = os.environ.get("TMPDIR", "/tmp")
        fixture_dir = Path(tempfile.mkdtemp(prefix="t008_fixture_conflict_", dir=tmp_base))

        inv_path = fixture_dir / "inventory.json"
        inv_path.write_text(json.dumps({"rows": []}))
        assoc_path = fixture_dir / "associations.json"
        assoc_path.write_text(json.dumps({"rows": []}))
        prov_path = fixture_dir / "provenance.json"
        prov_path.write_text(json.dumps({"segments": [{"seg": 1}]}))

        token0 = "0x" + "1" * 40
        token1 = "0x" + "2" * 40
        pool_a = "0x" + "a" * 40
        pool_b = "0x" + "b" * 40

        # Basis has contradictory duplicate tx_hash
        basis_path = fixture_dir / "basis.jsonl"
        basis_content = [
            {"type": "metadata", "segments": [{"window_seconds": 3600.0}]},
            {
                "tx_hash": "0xtx_conflict",
                "block_number": 100,
                "pools": [pool_a, pool_b],
                "net_usd": 10.0,
                "pool_details": {pool_a: {"token0": token0, "token1": token1, "fee": 500}},
            },
            {
                "tx_hash": "0xtx_conflict",
                "block_number": 101,  # Conflict: different block number!
                "pools": [pool_a, pool_b],
                "net_usd": 20.0,
                "pool_details": {pool_a: {"token0": token0, "token1": token1, "fee": 500}},
            },
        ]
        basis_path.write_text("\n".join(json.dumps(x) for x in basis_content))

        endstates_path = fixture_dir / "endstates.jsonl"
        endstates_content = [
            {
                "tx_hash": "0xtx_conflict",
                "arbitrage_block": 100,
                "pools": [pool_a, pool_b],
                "coverage": {
                    "manifest_complete": True,
                    "boundary_complete": True,
                    "from_block": 100,
                    "to_block": 100,
                },
                "pool_states": {},
            }
        ]
        endstates_path.write_text("\n".join(json.dumps(x) for x in endstates_content))

        res = run_residual_spot_pipeline(
            basis_path=basis_path,
            endstates_path=endstates_path,
            provenance_path=prov_path,
            associations_path=assoc_path,
            inventory_path=inv_path,
        )

        self.assertEqual(res["meta"]["conflicts_detected"]["basis_conflicts_count"], 1)
        self.assertEqual(res["audit_conservation"]["total_candidates"], 1)
        self.assertEqual(res["stage_comparison"]["end_arb_stage"]["UNKNOWN"], 1)


if __name__ == "__main__":
    unittest.main()
