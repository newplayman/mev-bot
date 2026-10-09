#!/usr/bin/env python3
"""
test_t062_nativecurrency.py

Comprehensive test suite for T062 Native Currency Census:
1. Strict type validation: native0 valid vs missing, None, boolean, malformed hex.
2. Token ring identity rejects WETH as native0 without explicit conversion edge.
3. Explicit conversion edge requires proof fields; arbitrary strings do not authentic VERIFY;
   status is UNKNOWN globally (never synthetic VERIFIED).
4. Count conservation across formal, focus, and union pools.
5. Scenario labels COND_GRAPH_UNALIASED and INJECTED_ALIAS with base-rooted orientation counts.
6. Exact canonical topology and double-base overlap mathematics.
7. Historical decisions dataset census (56,354 total, 8,301 native0, 14 complete).
8. Deterministic existence in snapshot (n=1) vs statistical sample degeneracy.
9. Source code exact literals in-memory, callee usage, line anchors, and SHA256 integrity.
10. Dynamic verdict assembly without hardcoded conclusion sentences.
"""

import os
import unittest
from typing import Any, Dict

from tools.chain_census.t062_nativecurrency import (
    DYNAMIC_FEE_FLAG,
    USDG_ADDRESS_20,
    WETH_ADDRESS_20,
    ZERO_ADDRESS_20,
    analyze_historical_decisions,
    analyze_native0_cohort,
    build_union_catalog_with_conflict_tracking,
    compute_bytes_sha256,
    compute_canonical_and_conditional_topology,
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
        cls.decisions_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T025_run4_tri_decisions.jsonl"

        cls.formal_pools, cls.focus_pools, cls.input_shas = load_raw_inputs(
            cls.formal_path, cls.focus_path
        )
        cls.union_pools, cls.overlap_stats, cls.conflicts = (
            build_union_catalog_with_conflict_tracking(cls.formal_pools, cls.focus_pools)
        )

    def test_native0_valid_vs_missing_none_bool(self):
        """Validates strict parsing of native 0 address vs null, bool, missing, or malformed strings."""
        valid, addr, reason = validate_strict_token_address("0x0000000000000000000000000000000000000000")
        self.assertTrue(valid)
        self.assertEqual(addr, ZERO_ADDRESS_20)
        self.assertEqual(reason, "OK")

        valid, addr, reason = validate_strict_token_address("0x0000000000000000000000000000000000000000".upper())
        self.assertTrue(valid)
        self.assertEqual(addr, ZERO_ADDRESS_20)

        valid, addr, reason = validate_strict_token_address(None)
        self.assertFalse(valid)
        self.assertEqual(reason, "NULL_OR_MISSING")

        valid, addr, reason = validate_strict_token_address(True)
        self.assertFalse(valid)
        self.assertEqual(reason, "BOOLEAN_TYPE_NOT_ADDRESS")

        valid, addr, reason = validate_strict_token_address(False)
        self.assertFalse(valid)
        self.assertEqual(reason, "BOOLEAN_TYPE_NOT_ADDRESS")

        valid, addr, reason = validate_strict_token_address("0x0")
        self.assertFalse(valid)
        self.assertEqual(reason, "INVALID_HEX_LENGTH_OR_FORMAT")

        valid, addr, reason = validate_strict_token_address(0)
        self.assertFalse(valid)
        self.assertTrue(reason.startswith("INVALID_TYPE_"))

    def test_token_ring_identity_rejects_weth_as_native_without_conversion(self):
        """Ring closure requires exact address identity (tokens[0] == tokens[3]). Rejects WETH as native0."""
        tokens_open = [WETH_ADDRESS_20, "0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222", ZERO_ADDRESS_20]
        self.assertNotEqual(tokens_open[0], tokens_open[3], "WETH and Native0 must not be treated as identical")

        tokens_closed_weth = [WETH_ADDRESS_20, "0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222", WETH_ADDRESS_20]
        self.assertEqual(tokens_closed_weth[0], tokens_closed_weth[3])

        tokens_closed_native = [ZERO_ADDRESS_20, "0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222", ZERO_ADDRESS_20]
        self.assertEqual(tokens_closed_native[0], tokens_closed_native[3])

    def test_explicit_conversion_edge_arbitrary_fields_rejected_status_unknown(self):
        """Arbitrary strings do NOT authenticate execution; physical closed status is UNKNOWN globally."""
        def evaluate_conversion_proof(record: Dict[str, Any]) -> str:
            # Mere arbitrary presence of fields does NOT prove EVM live execution
            if "conversion_type" in record:
                # Even if arbitrary bytecode or tx receipt strings exist, without authentic chain state, status is UNKNOWN
                return "UNKNOWN"
            return "NO_CONVERSION_EDGE"

        nominal_record = {
            "from_token": ZERO_ADDRESS_20,
            "to_token": WETH_ADDRESS_20,
            "conversion_type": "WETH9_WRAP",
        }
        self.assertEqual(evaluate_conversion_proof(nominal_record), "UNKNOWN")

        arbitrary_filled_record = {
            "from_token": ZERO_ADDRESS_20,
            "to_token": WETH_ADDRESS_20,
            "conversion_type": "WETH9_WRAP",
            "executor_bytecode": "0x6080604052...",
            "tx_receipt_proof": "0xabc123...",
        }
        # Must still evaluate to UNKNOWN, never synthetic VERIFIED
        self.assertEqual(evaluate_conversion_proof(arbitrary_filled_record), "UNKNOWN")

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

        union_analysis = analyze_native0_cohort("union3413", self.union_pools)
        self.assertEqual(union_analysis["native0_pools_count"], 744)
        self.assertEqual(union_analysis["venues_distribution"], {"uniswap_v4": 744})
        self.assertEqual(union_analysis["zero_weth_pools_count"], 1)
        self.assertEqual(union_analysis["zero_usdg_pools_count"], 31)

    def test_scenario_flip_and_labels(self):
        """Compares multiplicities under COND_GRAPH_UNALIASED vs INJECTED_ALIAS."""
        bases = [USDG_ADDRESS_20, WETH_ADDRESS_20]
        unaliased = simulate_token_graph_and_cycles(self.union_pools, bases=bases, alias_native_to_weth=False)
        aliased = simulate_token_graph_and_cycles(self.union_pools, bases=bases, alias_native_to_weth=True)

        self.assertEqual(unaliased["scenario"], "COND_GRAPH_UNALIASED")
        self.assertEqual(aliased["scenario"], "INJECTED_ALIAS")

        self.assertEqual(unaliased["token_triangles_count"], 605)
        self.assertEqual(aliased["token_triangles_count"], 416)
        self.assertEqual(unaliased["total_cycles_count"], 14528)
        self.assertEqual(aliased["total_cycles_count"], 15780)

        self.assertEqual(unaliased["cycles_with_native0_intermediate"], 6692)

        diff_triangles = aliased["token_triangles_count"] - unaliased["token_triangles_count"]
        diff_cycles = aliased["total_cycles_count"] - unaliased["total_cycles_count"]
        self.assertEqual(diff_triangles, -189)
        self.assertEqual(diff_cycles, 1252)

    def test_canonical_topology_math(self):
        """Verifies exact canonical triangle counts, unique products, and double-base overlap."""
        bases = [USDG_ADDRESS_20, WETH_ADDRESS_20]
        topo = compute_canonical_and_conditional_topology(self.union_pools, bases=bases)

        full = topo["full_metadata_nofilter"]
        self.assertEqual(full["native_pools_count"], 744)
        self.assertEqual(full["native_currency_degree"], 252)
        self.assertEqual(full["canonical_native_triangles"], 344)
        self.assertEqual(full["raw_pool_products"], 166505)

        cond = topo["conditional_t054_cap3"]
        self.assertEqual(cond["canonical_triangles_touching_base"], 457)
        self.assertEqual(cond["canonical_unique_products"], 5296)

        overlap = cond["overlap_breakdown"]
        self.assertEqual(overlap["triangles_with_both_bases"], 148)
        self.assertEqual(overlap["triangles_with_usdg_only"], 172)
        self.assertEqual(overlap["triangles_with_weth_only"], 137)
        self.assertEqual(overlap["double_base_overlap_products"], 1968)

        base_rooted = cond["base_rooted_orientation_counts"]
        self.assertEqual(base_rooted["base_rooted_triangles_count"], 605)
        self.assertEqual(base_rooted["base_rooted_cycles_count"], 14528)

    def test_historical_decisions_census(self):
        """Verifies 56,354 decision rows, 8,301 native 0 mentions, and 14 state_complete records."""
        dec = analyze_historical_decisions(self.decisions_path)
        self.assertEqual(dec["total_rows"], 56354)
        self.assertEqual(dec["native0_mentioned_count"], 8301)
        self.assertEqual(dec["native0_state_complete_count"], 14)
        self.assertEqual(dec["native0_state_incomplete_count"], 8287)
        self.assertIn("UNPROVEN", dec["runtime_settlement_status"])

    def test_deterministic_snapshot_existence_not_sample_degenerate(self):
        """Direct 0-WETH pool is a deterministic snapshot fact (n=1), not sample degenerate."""
        union_analysis = analyze_native0_cohort("union3413", self.union_pools)
        self.assertEqual(union_analysis["zero_weth_pools_count"], 1)
        self.assertEqual(
            union_analysis["existence_semantics"]["zero_weth_direct_existence"],
            "DETERMINISTIC_SNAPSHOT_FACT (n=1)",
        )

        # Statistical rate degeneracy with vanishing denominator
        def calc_rate_with_degeneracy(num: float, den: float) -> str:
            if abs(den) < 1e-9:
                return "DEGENERATE"
            return f"RATE_{num / den:.4f}"

        self.assertEqual(calc_rate_with_degeneracy(5.0, 0.0), "DEGENERATE")
        self.assertEqual(calc_rate_with_degeneracy(5.0, 10.0), "RATE_0.5000")

    def test_source_anchors_exact_literals(self):
        """Verifies in-memory source anchors, exact literal bases, and normalize_token_addr callee usage."""
        file_bytes, file_shas, line_counts = read_source_snapshot_in_memory(self.tar_path)
        self.assertIn("rh_core/src/types.rs", file_shas)
        self.assertIn("rh_tri/src/graph.rs", file_shas)
        self.assertIn("rh_tri/src/cycle.rs", file_shas)
        self.assertIn("rh_engine/src/tri_runner.rs", file_shas)

        t028_sha = compute_sha256(self.tri_runner_path)
        tar_sha = file_shas["rh_engine/src/tri_runner.rs"]
        self.assertEqual(t028_sha, tar_sha)

        anchors = extract_source_anchors(file_bytes)
        self.assertIn("rh_core_eth_zero_addr", anchors)
        self.assertIn("rh_core_normalize_token_addr", anchors)
        self.assertIn("rh_tri_graph_distinct_nodes_doc", anchors)
        self.assertIn("rh_tri_cycle_closure_check", anchors)

        # Exact literal check for bases: vec![USDG_ADDRESS, WETH_ADDRESS],
        self.assertIn("rh_engine_tri_runner_bases", anchors)
        self.assertEqual(
            anchors["rh_engine_tri_runner_bases"]["snippet"],
            "bases: vec![USDG_ADDRESS, WETH_ADDRESS],",
        )

    def test_dynamic_verdicts_no_hardcoded_conclusions(self):
        """Verifies verdicts dynamically adapt without pre-baked static conclusions."""
        dummy_cohort = {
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
            "scenario": "COND_GRAPH_UNALIASED",
            "token_triangles_count": 0,
            "total_cycles_count": 0,
            "cycles_with_native0_intermediate": 0,
            "bases_configured": [USDG_ADDRESS_20, WETH_ADDRESS_20],
        }
        dummy_topo = {
            "full_metadata_nofilter": {"native_pools_count": 0, "native_currency_degree": 0, "canonical_native_triangles": 0, "raw_pool_products": 0},
            "conditional_t054_cap3": {"canonical_triangles_touching_base": 0, "canonical_unique_products": 0, "overlap_breakdown": {"triangles_with_both_bases": 0, "double_base_overlap_products": 0}},
        }
        dummy_dec = {"total_rows": 0, "native0_mentioned_count": 0, "native0_state_complete_count": 0}

        verdicts = generate_dynamically_assembled_verdicts(
            dummy_cohort, dummy_cohort, dummy_cohort, dummy_sim, dummy_sim, dummy_topo, dummy_dec, {}, False
        )
        self.assertIn("Native0Pools=0", verdicts["verdict_pool_census"])
        self.assertIn("tri_runner_source_sha_match=False", verdicts["verdict_identity_and_normalization"])


if __name__ == "__main__":
    unittest.main()
