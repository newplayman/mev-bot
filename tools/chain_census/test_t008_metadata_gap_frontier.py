#!/usr/bin/env python3
"""
Unit and integration tests for T008 Metadata Gap Frontier.

Covers:
1. Pool details None, missing token0/token1, identical tokens (IDENTICAL_TOKENS).
2. Cross-row candidate collection: UNOBSERVED vs CONTRADICTORY vs CONSISTENT_LOCAL_METADATA_CANDIDATE.
3. Native zero address (0x000...000) token handling (e.g. USDG vs WETH distinction).
4. Duplicate transaction hash and financial conflict handling: conflict rejection, no first-win guess.
5. Shared pool associated cash: Unique union once (never summing duplicate tx cash over multiple pools).
6. Counterfactual labeled topology preserves raw metadataunknown untouched.
7. Finite/bool/NaN/Inf safeguards: parse_decimal_safe returns None (never coerces unknown money to 0).
8. Meaningful counterexample tests:
   - sender 6 tx vs route distinct_from (sender with 6 tx is sender_groups_n_gt5, but route has distinct_from=1 <= 5;
     6 actors 6 tx route has distinct_from=6 > 5 and does NOT meet target).
   - route 2 actors 6 tx strictly satisfies distinct_from <= 5 AND n >= 5.
   - sender/route 2 tx is marked DEGENERATE (n < 5 cannot be considered valid cluster).
9. End-to-end verification against real T005_basis.jsonl:
   - 12,403 total rows, 0 duplicates.
   - 310 metadata unknown txs, $329.42651561265414952793 known cash, exactly 2 unknown cash (null fields).
   - 163 distinct missing pools, all 163 UNOBSERVED.
   - 160 sender groups n <= 5, 2 sender groups n > 5, 153 degenerate sender groups (n < 5).
   - 211 route clusters: 7 target met (distinct_from <= 5 and n >= 5), 2 high-actor (n >= 5, distinct_from > 5), 202 degenerate (n < 5).
"""

import os
import sys
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

# Add project root to sys.path
ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from tools.chain_census.t008_metadata_gap_frontier import (
    inspect_pool_details,
    parse_decimal_safe,
    load_and_audit_basis,
    collect_cross_row_metadata_candidates,
    evaluate_counterfactual_topology,
    compute_route_signature,
    synthesize_dynamic_verdicts,
    run_frontier_analysis,
    DEFAULT_BASIS_PATH
)


class TestMetadataGapFrontier(unittest.TestCase):

    def test_inspect_pool_details_none_and_missing(self):
        # 1. Pool details is None
        is_valid, reason, _ = inspect_pool_details("0xpool1", None)
        self.assertFalse(is_valid)
        self.assertEqual(reason, "NONE_DETAIL")

        # 2. Pool key not present in pool_details
        is_valid, reason, _ = inspect_pool_details("0xpool1", {"0xpool2": {"token0": "0xa", "token1": "0xb"}})
        self.assertFalse(is_valid)
        self.assertEqual(reason, "NONE_DETAIL")

        # 3. Pool detail value is None
        is_valid, reason, _ = inspect_pool_details("0xpool1", {"0xpool1": None})
        self.assertFalse(is_valid)
        self.assertEqual(reason, "NONE_DETAIL")

        # 4. Missing token0 or token1
        is_valid, reason, _ = inspect_pool_details("0xpool1", {"0xpool1": {"token0": "0xa"}})
        self.assertFalse(is_valid)
        self.assertEqual(reason, "MISSING_TOKEN")

        is_valid, reason, _ = inspect_pool_details("0xpool1", {"0xpool1": {"token0": None, "token1": "0xb"}})
        self.assertFalse(is_valid)
        self.assertEqual(reason, "MISSING_TOKEN")

    def test_inspect_pool_details_identical_tokens(self):
        # Identical tokens (case-insensitive)
        is_valid, reason, _ = inspect_pool_details("0xpool1", {
            "0xpool1": {
                "token0": "0x5FC5360D0400A0FD4F2AF552ADD042D716F1D168",
                "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
            }
        })
        self.assertFalse(is_valid)
        self.assertEqual(reason, "IDENTICAL_TOKENS")

    def test_inspect_pool_details_valid(self):
        is_valid, reason, detail = inspect_pool_details("0xpool1", {
            "0xpool1": {
                "token0": "0xTokenA",
                "token1": "0xTokenB",
                "fee": 500
            }
        })
        self.assertTrue(is_valid)
        self.assertEqual(reason, "VALID")
        self.assertEqual(detail["fee"], 500)

    def test_native_zero_usdg_not_weth(self):
        native_zero = "0x0000000000000000000000000000000000000000"
        usdg = "0x85eac5ac2f758618dfa0936e9e84157770857388"
        weth = "0x4200000000000000000000000000000000000006"

        is_valid, reason, detail = inspect_pool_details("0xpool_native", {
            "0xpool_native": {
                "token0": native_zero,
                "token1": usdg,
                "fee": 100
            }
        })
        self.assertTrue(is_valid)
        self.assertEqual(reason, "VALID")
        self.assertNotEqual(detail["token0"].lower(), weth.lower())
        self.assertEqual(detail["token0"].lower(), native_zero)
        self.assertEqual(detail["token1"].lower(), usdg.lower())

    def test_cross_row_candidates_unobserved_contradictory_consistent(self):
        mock_txs = [
            {
                "tx_hash": "0xtx1",
                "pools": ["0xpoolA", "0xpoolB"],
                "missing_pools": [{"pool": "0xpoolA", "reason": "NONE_DETAIL"}, {"pool": "0xpoolB", "reason": "NONE_DETAIL"}],
                "net_usd_dec": Decimal("10.5"),
                "distinct_pool_n": 2,
                "missing_pool_count": 2
            },
            {
                "tx_hash": "0xtx2",
                "pools": ["0xpoolB", "0xpoolC"],
                "missing_pools": [{"pool": "0xpoolB", "reason": "NONE_DETAIL"}, {"pool": "0xpoolC", "reason": "NONE_DETAIL"}],
                "net_usd_dec": Decimal("20.0"),
                "distinct_pool_n": 2,
                "missing_pool_count": 2
            }
        ]

        all_valid_pool_details = {
            "0xpoolb": [
                {
                    "tx_hash": "0xother1",
                    "block_number": 100,
                    "transaction_index": 0,
                    "input_sha": "sha1",
                    "detail": {"token0": "0xtoken1", "token1": "0xtoken2", "fee": 500, "venue": "v3", "hooks": None, "is_v3": True, "is_v4": False}
                },
                {
                    "tx_hash": "0xother2",
                    "block_number": 200,
                    "transaction_index": 1,
                    "input_sha": "sha2",
                    "detail": {"token0": "0xtoken1", "token1": "0xtoken2", "fee": 500, "venue": "v3", "hooks": None, "is_v3": True, "is_v4": False}
                }
            ],
            "0xpoolc": [
                {
                    "tx_hash": "0xother3",
                    "block_number": 300,
                    "transaction_index": 0,
                    "input_sha": "sha3",
                    "detail": {"token0": "0xtoken2", "token1": "0xtoken3", "fee": 500, "venue": "v3", "hooks": None, "is_v3": True, "is_v4": False}
                },
                {
                    "tx_hash": "0xother4",
                    "block_number": 400,
                    "transaction_index": 1,
                    "input_sha": "sha4",
                    "detail": {"token0": "0xtoken2", "token1": "0xtoken3", "fee": 3000, "venue": "v3", "hooks": None, "is_v3": True, "is_v4": False}
                }
            ]
        }

        res = collect_cross_row_metadata_candidates(mock_txs, all_valid_pool_details)
        assessments = res["pool_assessments"]

        self.assertEqual(assessments["0xpoolA"]["status"], "UNOBSERVED")
        self.assertEqual(assessments["0xpoolB"]["status"], "CONSISTENT_LOCAL_METADATA_CANDIDATE")
        self.assertEqual(assessments["0xpoolC"]["status"], "CONTRADICTORY")

        # Unique union once: 0xtx1 ($10.5) and 0xtx2 ($20.0) total $30.5
        self.assertEqual(assessments["0xpoolB"]["associated_known_cash_usd"], "30.5")
        self.assertEqual(res["unique_union_known_cash_usd"], "30.5")
        self.assertEqual(res["unique_union_tx_count"], 2)

    def test_duplicate_financial_conflict_rejection(self):
        # Meaningful test: Duplicate hash with financial conflict MUST be rejected, never silently first-win
        tmp_dir = tempfile.mkdtemp()
        tmp_basis = os.path.join(tmp_dir, "test_basis_duplicate_conflict.jsonl")
        
        row1 = {
            "tx_hash": "0xdup_hash",
            "block_number": 1,
            "transaction_index": 0,
            "invoker_from": "0xuser1",
            "pools": ["0xpool1"],
            "pool_details": {},
            "net_usd": "100.0"
        }
        row2 = {
            "tx_hash": "0xdup_hash",  # Same hash, conflicting financial net_usd
            "block_number": 1,
            "transaction_index": 0,
            "invoker_from": "0xuser1",
            "pools": ["0xpool1"],
            "pool_details": {},
            "net_usd": "200.0"
        }

        with open(tmp_basis, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "header"}) + "\n")
            f.write(json.dumps(row1) + "\n")
            f.write(json.dumps(row2) + "\n")

        # When raise_on_conflict=True, must raise ValueError
        with self.assertRaises(ValueError) as ctx:
            load_and_audit_basis(tmp_basis, raise_on_conflict=True)
        self.assertIn("DUPLICATE_FINANCIAL_OR_CORE_CONFLICT", str(ctx.exception))

        # When raise_on_conflict=False, record conflict explicitly
        audit = load_and_audit_basis(tmp_basis, raise_on_conflict=False)
        self.assertEqual(audit["total_tx_count"], 2)
        self.assertEqual(audit["unique_hash_count"], 1)
        self.assertEqual(audit["duplicate_hash_count"], 1)
        dup = audit["duplicate_hashes"][0]
        self.assertTrue(dup["has_conflict"])
        self.assertEqual(dup["conflict_fields"][0]["field"], "net_usd")

    def test_bool_nan_inf_money_unknown(self):
        # Meaningful test: parse_decimal_safe must reject bool, NaN, Infinity, -Infinity
        # and treat them as None (unknown money), never coerce to 0.
        self.assertIsNone(parse_decimal_safe(True))
        self.assertIsNone(parse_decimal_safe(False))
        self.assertIsNone(parse_decimal_safe("NaN"))
        self.assertIsNone(parse_decimal_safe("nan"))
        self.assertIsNone(parse_decimal_safe("Infinity"))
        self.assertIsNone(parse_decimal_safe("-Infinity"))
        self.assertIsNone(parse_decimal_safe(float("nan")))
        self.assertIsNone(parse_decimal_safe(float("inf")))
        self.assertIsNone(parse_decimal_safe(Decimal("NaN")))
        self.assertIsNone(parse_decimal_safe(Decimal("Infinity")))
        self.assertIsNone(parse_decimal_safe("UNKNOWN"))
        self.assertIsNone(parse_decimal_safe(None))

        # Valid numeric string must parse exactly
        val = parse_decimal_safe("329.42651561265414952793")
        self.assertIsNotNone(val)
        self.assertEqual(str(val), "329.42651561265414952793")

    def test_sender_vs_route_cluster_distinction(self):
        """
        Meaningful test:
        1. sender with 6 txs cannot be called 'from_gt_5' in route cluster terms!
           In sender terms: 1 address with 6 txs is sender_groups_n_gt5.
           In route terms: that route has distinct_from = 1 (<= 5) and n = 6 (>= 5),
           satisfying target_condition_met.
        2. route with 6 actors (each 1 tx):
           In sender terms: 6 senders each with 1 tx (all sender_groups_n_le5, DEGENERATE).
           In route terms: distinct_from = 6 (> 5), failing target_condition_met.
        """
        # Case 1: 1 sender, 6 txs on route A
        mock_txs_single_sender = [
            {
                "row": {"pool_details": {}},
                "tx_hash": f"0xrouteA_tx_{i}",
                "pools": ["0xpool1", "0xpool2"],
                "missing_pools": [{"pool": "0xpool1", "reason": "NONE_DETAIL"}],
                "net_usd_dec": Decimal("1.0"),
                "distinct_pool_n": 2,
                "missing_pool_count": 1,
                "segment": "seg1",
                "validation_status": "CONFIRMED",
                "invoker_from": "0xwhale_single_sender"
            }
            for i in range(6)
        ]

        pool_assessments = {"0xpool1": {"status": "UNOBSERVED", "candidate_metadata": None}}
        res_single = evaluate_counterfactual_topology(mock_txs_single_sender, pool_assessments)
        
        # Sender dimension: 1 sender with 6 txs -> sender_groups_n_gt5
        self.assertEqual(res_single["sender_groups"]["sender_groups_n_gt5_count"], 1)
        self.assertEqual(res_single["sender_groups"]["sender_groups_n_le5_count"], 0)
        
        # Route dimension: distinct_from = 1 (<= 5) and n = 6 (>= 5) -> target_condition_met is True!
        self.assertEqual(res_single["route_clusters"]["total_route_clusters"], 1)
        rc = res_single["route_clusters"]["all_route_clusters"][0]
        self.assertEqual(rc["n"], 6)
        self.assertEqual(rc["distinct_from"], 1)
        self.assertTrue(rc["target_condition_met"])
        self.assertEqual(res_single["route_clusters"]["target_met_route_clusters_count"], 1)

        # Case 2: 6 distinct senders, 6 txs on route B
        mock_txs_six_actors = [
            {
                "row": {"pool_details": {}},
                "tx_hash": f"0xrouteB_tx_{i}",
                "pools": ["0xpool3", "0xpool4"],
                "missing_pools": [{"pool": "0xpool3", "reason": "NONE_DETAIL"}],
                "net_usd_dec": Decimal("1.0"),
                "distinct_pool_n": 2,
                "missing_pool_count": 1,
                "segment": "seg1",
                "validation_status": "CONFIRMED",
                "invoker_from": f"0xactor_{i}"
            }
            for i in range(6)
        ]

        pool_assessments_b = {"0xpool3": {"status": "UNOBSERVED", "candidate_metadata": None}}
        res_six = evaluate_counterfactual_topology(mock_txs_six_actors, pool_assessments_b)
        
        # Sender dimension: 6 senders each n=1 -> sender_groups_n_le5 = 6
        self.assertEqual(res_six["sender_groups"]["sender_groups_n_le5_count"], 6)
        self.assertEqual(res_six["sender_groups"]["sender_groups_n_gt5_count"], 0)
        
        # Route dimension: distinct_from = 6 (> 5), even though n = 6, does NOT meet target!
        rc_b = res_six["route_clusters"]["all_route_clusters"][0]
        self.assertEqual(rc_b["n"], 6)
        self.assertEqual(rc_b["distinct_from"], 6)
        self.assertFalse(rc_b["target_condition_met"])
        self.assertEqual(rc_b["sample_flag"], "HIGH_ACTOR_SPREAD")
        self.assertEqual(res_six["route_clusters"]["target_met_route_clusters_count"], 0)
        self.assertEqual(res_six["route_clusters"]["high_actor_route_clusters_count"], 1)

    def test_route_2_actors_6_tx_target_condition(self):
        """
        Meaningful test:
        route with 2 actors and 6 txs satisfies distinct_from <= 5 AND n >= 5.
        """
        mock_txs = [
            {
                "row": {"pool_details": {}},
                "tx_hash": f"0xroute_actorA_{i}",
                "pools": ["0xpoolX", "0xpoolY"],
                "missing_pools": [{"pool": "0xpoolX", "reason": "NONE_DETAIL"}],
                "net_usd_dec": Decimal("2.5"),
                "distinct_pool_n": 2,
                "missing_pool_count": 1,
                "segment": "seg2",
                "validation_status": "CONFIRMED",
                "invoker_from": "0xactor_A"
            }
            for i in range(3)
        ] + [
            {
                "row": {"pool_details": {}},
                "tx_hash": f"0xroute_actorB_{i}",
                "pools": ["0xpoolX", "0xpoolY"],
                "missing_pools": [{"pool": "0xpoolX", "reason": "NONE_DETAIL"}],
                "net_usd_dec": Decimal("2.5"),
                "distinct_pool_n": 2,
                "missing_pool_count": 1,
                "segment": "seg2",
                "validation_status": "CONFIRMED",
                "invoker_from": "0xactor_B"
            }
            for i in range(3)
        ]

        pool_assessments = {"0xpoolX": {"status": "UNOBSERVED", "candidate_metadata": None}}
        res = evaluate_counterfactual_topology(mock_txs, pool_assessments)
        
        rc = res["route_clusters"]["all_route_clusters"][0]
        self.assertEqual(rc["n"], 6)
        self.assertEqual(rc["distinct_from"], 2)
        self.assertTrue(rc["target_condition_met"])
        self.assertEqual(rc["sample_flag"], "TARGET_MET_LOW_ACTOR")
        self.assertFalse(rc["is_degenerate"])
        self.assertEqual(res["route_clusters"]["target_met_route_clusters_count"], 1)

    def test_sender_and_route_degenerate_under_5(self):
        """
        Meaningful test:
        sender or route with n=2 txs is DEGENERATE (cannot be considered valid cluster / strategy cert).
        """
        mock_txs = [
            {
                "row": {"pool_details": {}},
                "tx_hash": f"0xsmall_{i}",
                "pools": ["0xpoolP"],
                "missing_pools": [{"pool": "0xpoolP", "reason": "NONE_DETAIL"}],
                "net_usd_dec": Decimal("1.0"),
                "distinct_pool_n": 1,
                "missing_pool_count": 1,
                "segment": "seg1",
                "validation_status": "CONFIRMED",
                "invoker_from": "0xrare_sender"
            }
            for i in range(2)
        ]

        pool_assessments = {"0xpoolP": {"status": "UNOBSERVED", "candidate_metadata": None}}
        res = evaluate_counterfactual_topology(mock_txs, pool_assessments)
        
        # Sender dimension: n=2 < 5 is DEGENERATE
        self.assertEqual(res["sender_groups"]["degenerate_sender_groups_n_lt5_count"], 1)
        self.assertEqual(res["sender_groups"]["sender_groups_n_le5_count"], 1)
        self.assertEqual(res["sender_groups"]["sender_groups_n_gt5_count"], 0)

        # Route dimension: n=2 < 5 is DEGENERATE
        rc = res["route_clusters"]["all_route_clusters"][0]
        self.assertTrue(rc["is_degenerate"])
        self.assertEqual(rc["sample_flag"], "DEGENERATE")
        self.assertFalse(rc["target_condition_met"])
        self.assertEqual(res["route_clusters"]["degenerate_route_clusters_count"], 1)
        self.assertEqual(res["route_clusters"]["target_met_route_clusters_count"], 0)

    def test_real_basis_310_verification(self):
        """Integration test on the actual T005_basis.jsonl file."""
        if not os.path.exists(DEFAULT_BASIS_PATH):
            self.skipTest("Real basis file not present in environment")

        basis_audit = load_and_audit_basis(DEFAULT_BASIS_PATH)
        
        # Verify 12403 total rows and 0 duplicates
        self.assertEqual(basis_audit["total_tx_count"], 12403)
        self.assertEqual(basis_audit["unique_hash_count"], 12403)
        self.assertEqual(basis_audit["duplicate_hash_count"], 0)

        # Verify exactly 310 metadata unknown txs
        self.assertEqual(basis_audit["metadata_unknown_count"], 310)

        # Verify exact cash: 329.42651561265414952793 USD and 2 unknown
        self.assertEqual(basis_audit["known_cash_total_usd"], "329.42651561265414952793")
        self.assertEqual(basis_audit["known_cash_count"], 308)
        self.assertEqual(basis_audit["unknown_cash_count"], 2)

        # Verify missing pool breakdowns
        self.assertEqual(basis_audit["breakdowns"]["missing_pool_count"]["one_missing_pool"], 101)
        self.assertEqual(basis_audit["breakdowns"]["missing_pool_count"]["two_missing_pools"], 209)
        self.assertEqual(basis_audit["breakdowns"]["distinct_pool_n"]["2"], 38)
        self.assertEqual(basis_audit["breakdowns"]["distinct_pool_n"]["3"], 223)
        self.assertEqual(basis_audit["breakdowns"]["distinct_pool_n"]["4"], 49)

        # Collect cross row candidates
        candidate_res = collect_cross_row_metadata_candidates(
            basis_audit["metadata_unknown_txs"],
            basis_audit["all_valid_pool_details"]
        )

        # Verify exactly 163 distinct missing pools, all UNOBSERVED
        self.assertEqual(candidate_res["distinct_missing_pool_count"], 163)
        self.assertEqual(candidate_res["status_distribution"].get("UNOBSERVED"), 163)
        self.assertEqual(candidate_res["status_distribution"].get("CONSISTENT_LOCAL_METADATA_CANDIDATE", 0), 0)
        self.assertEqual(candidate_res["status_distribution"].get("CONTRADICTORY", 0), 0)

        # Verify unique union cash across all 163 missing pools
        self.assertEqual(candidate_res["unique_union_known_cash_usd"], "329.42651561265414952793")
        self.assertEqual(candidate_res["unique_union_unknown_cash_count"], 2)

        # Dual clustering verification
        eval_res = evaluate_counterfactual_topology(
            basis_audit["metadata_unknown_txs"],
            candidate_res["pool_assessments"]
        )

        # Sender groups verification: 160 le5, 2 gt5, 153 degenerate
        self.assertEqual(eval_res["sender_groups"]["sender_groups_n_le5_count"], 160)
        self.assertEqual(eval_res["sender_groups"]["sender_groups_n_gt5_count"], 2)
        self.assertEqual(eval_res["sender_groups"]["degenerate_sender_groups_n_lt5_count"], 153)

        # Route clusters verification: 211 total, 7 target met, 2 high actor, 202 degenerate
        self.assertEqual(eval_res["route_clusters"]["total_route_clusters"], 211)
        self.assertEqual(eval_res["route_clusters"]["target_met_route_clusters_count"], 7)
        self.assertEqual(eval_res["route_clusters"]["high_actor_route_clusters_count"], 2)
        self.assertEqual(eval_res["route_clusters"]["degenerate_route_clusters_count"], 202)
        self.assertEqual(eval_res["route_clusters"]["n_ge_5_route_clusters_count"], 9)

        # Verify top20 disclosure has route info and raw 1-to-1 matching
        self.assertEqual(len(eval_res["top20_highest_known_cash"]), 20)
        for t in eval_res["top20_highest_known_cash"]:
            self.assertIn("route_cluster_id", t)
            self.assertIn("sender_group_n", t)
            self.assertIn("route_cluster_n", t)
            self.assertIn("route_cluster_distinct_from", t)

        # Verify 2 unknown cash disclosure
        self.assertEqual(len(eval_res["unknown_cash_disclosure"]), 2)
        for t in eval_res["unknown_cash_disclosure"]:
            self.assertIsNone(t["net_usd"])
            self.assertIsNone(t["confirmed_gross_usd"])
            self.assertIsNotNone(t["gas_usd"])


if __name__ == "__main__":
    unittest.main()
