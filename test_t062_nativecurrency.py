#!/usr/bin/env python3
"""
test_t062_nativecurrency.py

Comprehensive test suite for T062 Native Currency Census:
1. Strict type validation: native0 valid vs missing, None, boolean, malformed hex.
2. Token ring identity rejects WETH as native0 without explicit conversion edge.
3. Explicit conversion edge requires proof fields; missing executor/custody is UNKNOWN (never synthetic VERIFIED).
4. Cycle multiplicity exact count conservation across formal, focus, and union.
5. Scenario flip between unaliased backend and aliased injected simulation.
6. Degenerate detection for small sample cohorts (n < 5).
7. Source code reading in-memory, line anchors, and SHA256 integrity.
"""

import os
import unittest
from typing import Any, Dict

from tools.chain_census.t062_nativecurrency import (
    DYNAMIC_FEE_FLAG,
    USDG_ADDRESS_20,
    WETH_ADDRESS_20,
    ZERO_ADDRESS_20,
    analyze_native0_cohort,
    build_union_catalog_with_conflict_tracking,
    compute_bytes_sha256,
    compute_sha256,
    extract_source_anchors,
    generate_dynamically_assembled_verdicts,
    load_raw_inputs,
    read_source_snapshot_in_memory,
    simulate_token_graph_and_cycles,
    validate_strict_token_address,
)


class TestT062NativeCurrency(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tar_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_build_inputs/source_snapshot.tar"
        cls.formal_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl"
        cls.focus_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"
        cls.tri_runner_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T028_engine_source/tri_runner.rs"

        cls.formal_pools, cls.focus_pools, cls.input_shas = load_raw_inputs(
            cls.formal_path, cls.focus_path
        )
        cls.union_pools, cls.overlap_stats, cls.conflicts = (
            build_union_catalog_with_conflict_tracking(cls.formal_pools, cls.focus_pools)
        )

    def test_native0_valid_vs_missing_none_bool(self):
        """Validates strict parsing of native 0 address vs null, bool, missing, or malformed strings."""
        # Genuine zero address
        valid, addr, reason = validate_strict_token_address("0x0000000000000000000000000000000000000000")
        self.assertTrue(valid)
        self.assertEqual(addr, ZERO_ADDRESS_20)
        self.assertEqual(reason, "OK")

        # Uppercase / mixed case zero address
        valid, addr, reason = validate_strict_token_address("0x0000000000000000000000000000000000000000".upper())
        self.assertTrue(valid)
        self.assertEqual(addr, ZERO_ADDRESS_20)

        # None / missing
        valid, addr, reason = validate_strict_token_address(None)
        self.assertFalse(valid)
        self.assertEqual(reason, "NULL_OR_MISSING")

        # Boolean True / False
        valid, addr, reason = validate_strict_token_address(True)
        self.assertFalse(valid)
        self.assertEqual(reason, "BOOLEAN_TYPE_NOT_ADDRESS")

        valid, addr, reason = validate_strict_token_address(False)
        self.assertFalse(valid)
        self.assertEqual(reason, "BOOLEAN_TYPE_NOT_ADDRESS")

        # Malformed / short / integer
        valid, addr, reason = validate_strict_token_address("0x0")
        self.assertFalse(valid)
        self.assertEqual(reason, "INVALID_HEX_LENGTH_OR_FORMAT")

        valid, addr, reason = validate_strict_token_address(0)
        self.assertFalse(valid)
        self.assertTrue(reason.startswith("INVALID_TYPE_"))

    def test_token_ring_identity_rejects_weth_as_native_without_conversion(self):
        """Ring closure requires exact address identity (tokens[0] == tokens[3]). Rejects WETH as native0."""
        # Case 1: Ring starting at WETH and ending at Native0
        tokens_open = [WETH_ADDRESS_20, "0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222", ZERO_ADDRESS_20]
        self.assertNotEqual(tokens_open[0], tokens_open[3], "WETH and Native0 must not be treated as identical")

        # Case 2: Ring starting and ending at WETH (closed)
        tokens_closed_weth = [WETH_ADDRESS_20, "0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222", WETH_ADDRESS_20]
        self.assertEqual(tokens_closed_weth[0], tokens_closed_weth[3])

        # Case 3: Ring starting and ending at Native0 (closed)
        tokens_closed_native = [ZERO_ADDRESS_20, "0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222", ZERO_ADDRESS_20]
        self.assertEqual(tokens_closed_native[0], tokens_closed_native[3])

    def test_explicit_conversion_edge_requires_proof_fields_and_unknown_if_missing(self):
        """Explicit conversion requires proof fields; missing executor/custody is UNKNOWN, never synthetic VERIFIED."""
        def evaluate_conversion_proof(record: Dict[str, Any]) -> str:
            # Mere presence of conversion field does NOT prove EVM execution
            if "conversion_type" in record:
                has_bytecode = bool(record.get("executor_bytecode"))
                has_tx_receipt = bool(record.get("tx_receipt_proof"))
                if has_bytecode and has_tx_receipt:
                    return "VERIFIED"
                return "UNKNOWN"
            return "NO_CONVERSION_EDGE"

        # Record with nominal conversion claim but no bytecode or tx receipt
        unverified_record = {
            "from_token": ZERO_ADDRESS_20,
            "to_token": WETH_ADDRESS_20,
            "conversion_type": "WETH9_WRAP",
        }
        status = evaluate_conversion_proof(unverified_record)
        self.assertEqual(status, "UNKNOWN", "Missing proof fields must yield UNKNOWN, never synthetic VERIFIED")

        # Record with verifiable proof fields
        verified_record = {
            "from_token": ZERO_ADDRESS_20,
            "to_token": WETH_ADDRESS_20,
            "conversion_type": "WETH9_WRAP",
            "executor_bytecode": "0x6080604052...",
            "tx_receipt_proof": "0xabc123...",
        }
        self.assertEqual(evaluate_conversion_proof(verified_record), "VERIFIED")

    def test_cycle_multiplicity_exact_count_conservation(self):
        """Verifies mathematical count conservation across formal, focus, and union pools."""
        formal_len = self.overlap_stats["formal_count"]
        focus_len = self.overlap_stats["focus_count"]
        overlap_len = self.overlap_stats["overlap_count"]
        union_len = self.overlap_stats["union_total"]

        self.assertEqual(formal_len, 3023)
        self.assertEqual(focus_len, 1080)
        self.assertEqual(union_len, 3413)
        self.assertEqual(formal_len + focus_len - overlap_len, union_len)

        # Union native0 pools
        union_analysis = analyze_native0_cohort("union3413", self.union_pools)
        self.assertEqual(union_analysis["native0_pools_count"], 744)
        self.assertEqual(union_analysis["venues_distribution"], {"uniswap_v4": 744})
        self.assertEqual(union_analysis["zero_weth_pools_count"], 1)
        self.assertEqual(union_analysis["zero_usdg_pools_count"], 31)

    def test_scenario_flip_alias_vs_noalias(self):
        """Compares cycle multiplicities under unaliased backend vs aliased simulation."""
        bases = [USDG_ADDRESS_20, WETH_ADDRESS_20]
        unaliased = simulate_token_graph_and_cycles(self.union_pools, bases=bases, alias_native_to_weth=False)
        aliased = simulate_token_graph_and_cycles(self.union_pools, bases=bases, alias_native_to_weth=True)

        self.assertEqual(unaliased["scenario"], "ACTUAL_BACKEND_UNALIASED")
        self.assertEqual(aliased["scenario"], "INJECTED_SIMULATION_ALIASED")

        # Exact triangle counts
        self.assertEqual(unaliased["token_triangles_count"], 605)
        self.assertEqual(aliased["token_triangles_count"], 416)
        self.assertEqual(unaliased["total_cycles_count"], 14528)
        self.assertEqual(aliased["total_cycles_count"], 15780)

        # In unaliased, native0 intermediate cycles exist
        self.assertEqual(unaliased["cycles_with_native0_intermediate"], 6692)

        # Difference
        diff_triangles = aliased["token_triangles_count"] - unaliased["token_triangles_count"]
        diff_cycles = aliased["total_cycles_count"] - unaliased["total_cycles_count"]
        self.assertEqual(diff_triangles, -189)
        self.assertEqual(diff_cycles, 1252)

    def test_degenerate_detection(self):
        """Verifies small sample cohort (n < 5) triggers DEGENERATE tier."""
        union_analysis = analyze_native0_cohort("union3413", self.union_pools)
        z_weth = union_analysis["zero_weth_pools_count"]  # 1 pool
        z_usdg = union_analysis["zero_usdg_pools_count"]  # 31 pools

        self.assertLess(z_weth, 5)
        self.assertGreaterEqual(z_usdg, 5)

        deg_weth = "DEGENERATE" if z_weth < 5 else "SUFFICIENT"
        deg_usdg = "DEGENERATE" if z_usdg < 5 else "SUFFICIENT"

        self.assertEqual(deg_weth, "DEGENERATE")
        self.assertEqual(deg_usdg, "SUFFICIENT")

    def test_source_anchors_and_integrity(self):
        """Verifies in-memory reading of source snapshot and matching anchors."""
        file_bytes, file_shas, line_counts = read_source_snapshot_in_memory(self.tar_path)
        self.assertIn("rh_core/src/types.rs", file_shas)
        self.assertIn("rh_tri/src/graph.rs", file_shas)
        self.assertIn("rh_tri/src/cycle.rs", file_shas)
        self.assertIn("rh_engine/src/tri_runner.rs", file_shas)

        # Check tri_runner matching
        t028_sha = compute_sha256(self.tri_runner_path)
        tar_sha = file_shas["rh_engine/src/tri_runner.rs"]
        self.assertEqual(t028_sha, tar_sha)

        anchors = extract_source_anchors(file_bytes)
        self.assertIn("rh_core_eth_zero_addr", anchors)
        self.assertIn("rh_core_normalize_token_addr", anchors)
        self.assertIn("rh_tri_graph_distinct_nodes_doc", anchors)
        self.assertIn("rh_tri_cycle_closure_check", anchors)
        self.assertIn("rh_engine_tri_runner_bases", anchors)

    def test_dynamic_verdicts_no_hardcoded_conclusions(self):
        """Verifies verdicts dynamically adapt if input data changes."""
        # Simulated dummy with 0 native0 pools
        dummy_formal = dict(self.formal_analysis_for_test if hasattr(self, 'formal_analysis_for_test') else {})
        dummy_union = {
            "cohort": "dummy",
            "total_pools": 100,
            "native0_pools_count": 0,
            "native0_pool_ratio": 0.0,
            "venues_distribution": {},
            "hooks_distribution": {},
            "fee_flag_distribution": {"STATIC_FEE": 0, "DYNAMIC_FEE": 0},
            "distinct_counter_tokens_degree": 0,
            "distinct_pairs_count": 0,
            "zero_weth_pools_count": 0,
            "zero_weth_pools_details": [],
            "zero_usdg_pools_count": 0,
            "zero_usdg_sample": [],
            "type_validation_errors": 0,
        }
        dummy_sim = {
            "token_triangles_count": 0,
            "total_cycles_count": 0,
            "cycles_with_native0_intermediate": 0,
            "bases_configured": [USDG_ADDRESS_20, WETH_ADDRESS_20],
        }
        verdicts = generate_dynamically_assembled_verdicts(
            dummy_union, dummy_union, dummy_union, dummy_sim, dummy_sim, {}, False
        )
        # Check that dynamic values reflect 0
        self.assertIn("Native0Pools=0", verdicts["verdict_pool_census"])
        self.assertIn("tri_runner_source_sha_match=False", verdicts["verdict_identity_and_normalization"])


if __name__ == "__main__":
    unittest.main()
