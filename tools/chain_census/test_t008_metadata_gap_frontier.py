#!/usr/bin/env python3
"""
Unit and integration tests for T008 Metadata Gap Frontier.

Covers:
1. Pool details None, missing token0/token1, identical tokens (IDENTICAL_TOKENS).
2. Cross-row candidate collection: UNOBSERVED vs CONTRADICTORY vs CONSISTENT_LOCAL_METADATA_CANDIDATE.
3. Native zero address (0x000...000) token handling (e.g. USDG vs WETH distinction).
4. Duplicate transaction hash and financial conflict handling.
5. Shared pool associated cash: Unique union once (never summing duplicate tx cash over multiple pools).
6. Counterfactual labeled topology preserves raw metadataunknown untouched.
7. Finite/bool safeguards, Decimal string outputs, n < 5 DEGENERATE cluster flagging.
8. End-to-end verification against real T005_basis.jsonl (310 txs, $329.42651561265414952793, 2 unknown).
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
        # Native zero address (0x0000000000000000000000000000000000000000) distinction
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
        # Setup mock txs with missing pools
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

        # Valid details pool database across all rows
        # 0xpoolA: Unobserved (not in all_valid_pool_details)
        # 0xpoolB: Consistent candidate (2 valid records with matching token0/1/fee)
        # 0xpoolC: Contradictory (2 records with different fees)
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

        # Test Shared Pool Associated Cash Unique Union
        # 0xpoolB is shared between 0xtx1 ($10.5) and 0xtx2 ($20.0). Pool cash = $30.5
        self.assertEqual(assessments["0xpoolB"]["associated_known_cash_usd"], "30.5")
        
        # When checking total cash across all missing pools:
        # 0xtx1 has 0xpoolA & 0xpoolB ($10.5)
        # 0xtx2 has 0xpoolB & 0xpoolC ($20.0)
        # Unique union total must strictly equal $30.5, NEVER $10.5 + $30.5 + $20.0 ($61.0)!
        self.assertEqual(res["unique_union_known_cash_usd"], "30.5")
        self.assertEqual(res["unique_union_tx_count"], 2)

    def test_duplicate_financial_conflict(self):
        # Test detection of duplicate transaction hashes in input basis
        tmp_dir = tempfile.mkdtemp()
        tmp_basis = os.path.join(tmp_dir, "test_basis_duplicate.jsonl")
        
        row1 = {
            "tx_hash": "0xdup_hash",
            "block_number": 1,
            "transaction_index": 0,
            "pools": ["0xpool1"],
            "pool_details": {},
            "net_usd": "100.0"
        }
        row2 = {
            "tx_hash": "0xdup_hash",  # Duplicate hash
            "block_number": 2,
            "transaction_index": 1,
            "pools": ["0xpool1"],
            "pool_details": {},
            "net_usd": "150.0"
        }

        with open(tmp_basis, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "header"}) + "\n")
            f.write(json.dumps(row1) + "\n")
            f.write(json.dumps(row2) + "\n")

        audit = load_and_audit_basis(tmp_basis)
        self.assertEqual(audit["total_tx_count"], 2)
        self.assertEqual(audit["unique_hash_count"], 1)
        self.assertEqual(audit["duplicate_hash_count"], 1)
        self.assertEqual(audit["duplicate_hashes"][0][1], "0xdup_hash")

    def test_counterfactual_labeled_raw_unknown_untouched(self):
        # Ensures counterfactual evaluation retains raw_graph_category as metadataunknown
        mock_txs = [
            {
                "row": {"pool_details": {}},
                "tx_hash": "0xtx_closeable",
                "pools": ["0xpoolA", "0xpoolB"],
                "missing_pools": [{"pool": "0xpoolA", "reason": "NONE_DETAIL"}, {"pool": "0xpoolB", "reason": "NONE_DETAIL"}],
                "net_usd_dec": Decimal("50.0"),
                "distinct_pool_n": 2,
                "missing_pool_count": 2,
                "segment": "seg1",
                "validation_status": "CONFIRMED",
                "invoker_from": "0xuser1"
            }
        ]

        pool_assessments = {
            "0xpoolA": {
                "status": "CONSISTENT_LOCAL_METADATA_CANDIDATE",
                "candidate_metadata": {"token0": "0xt0", "token1": "0xt1"}
            },
            "0xpoolB": {
                "status": "CONSISTENT_LOCAL_METADATA_CANDIDATE",
                "candidate_metadata": {"token0": "0xt0", "token1": "0xt1"}
            }
        }

        eval_res = evaluate_counterfactual_topology(mock_txs, pool_assessments)
        classified = eval_res["classified_transactions"][0]

        # Raw graph must be strictly metadataunknown
        self.assertEqual(classified["raw_graph_category"], "metadataunknown")
        # Counterfactual graph can be closed to 2parallel
        self.assertEqual(classified["counterfactual_graph_category"], "2parallel")
        self.assertTrue(classified["can_close_counterfactual"])

    def test_finite_bool_decimal_guard_and_degen(self):
        # Test Decimal parsing guard
        self.assertIsNone(parse_decimal_safe(None))
        self.assertIsNone(parse_decimal_safe("UNKNOWN"))
        self.assertIsNone(parse_decimal_safe("invalid_number"))
        self.assertEqual(parse_decimal_safe("123.4567890123456789"), Decimal("123.4567890123456789"))

        # Test cluster degeneracy when n < 5
        mock_txs = [
            {
                "row": {"pool_details": {}},
                "tx_hash": f"0xtx_{i}",
                "pools": ["0xpoolA"],
                "missing_pools": [{"pool": "0xpoolA", "reason": "NONE_DETAIL"}],
                "net_usd_dec": Decimal("1.0"),
                "distinct_pool_n": 1,
                "missing_pool_count": 1,
                "segment": "seg1",
                "validation_status": "CONFIRMED",
                "invoker_from": "0xrare_user"  # only 2 txs (< 5)
            }
            for i in range(2)
        ] + [
            {
                "row": {"pool_details": {}},
                "tx_hash": f"0xtx_bulk_{i}",
                "pools": ["0xpoolA"],
                "missing_pools": [{"pool": "0xpoolA", "reason": "NONE_DETAIL"}],
                "net_usd_dec": Decimal("1.0"),
                "distinct_pool_n": 1,
                "missing_pool_count": 1,
                "segment": "seg1",
                "validation_status": "CONFIRMED",
                "invoker_from": "0xfrequent_user"  # 6 txs (>= 5)
            }
            for i in range(6)
        ]

        pool_assessments = {
            "0xpoolA": {"status": "UNOBSERVED", "candidate_metadata": None}
        }

        eval_res = evaluate_counterfactual_topology(mock_txs, pool_assessments)
        clusters = eval_res["clusters"]
        
        self.assertEqual(clusters["degenerate_clusters_n_under_5"], 1)
        self.assertEqual(clusters["from_gt_5_clusters_count"], 1)
        self.assertEqual(clusters["clusters_summary_gt_5"][0]["invoker_from"], "0xfrequent_user")
        self.assertEqual(clusters["clusters_summary_gt_5"][0]["tx_count"], 6)
        self.assertFalse(clusters["clusters_summary_gt_5"][0]["is_degenerate"])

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


if __name__ == "__main__":
    unittest.main()
