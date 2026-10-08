#!/usr/bin/env python3
"""
Unit tests for T063 Pair Frontier Census & Declared-Fee Evidence Analysis.

Requirements tested:
1. Fee units 30bps vs 3000pips equal numeric rates under DECLARED ASSUMPTION
2. Dynamic flag UNKNOWN
3. Fee zero / nonzero hooks unknown fee outcome
4. Bool invalid (reject string/int disguised as bool)
5. Overlapping groups disjoint conservation
6. Native zero vs WETH distinct
7. Duplicate conflicts retained unknown
8. Actual counts independently calculated
"""

import os
import unittest
from tools.chain_census.t063_pairfrontier import (
    classify_declared_fee,
    validate_strict_pool_record,
    build_strict_union_catalog,
    group_pools_by_currency_pairs,
    analyze_pairs_and_combinations,
    ZERO_ADDRESS_20,
    V4_DYNAMIC_FEE_FLAG,
    load_raw_inputs,
)


class TestT063PairFrontier(unittest.TestCase):
    def setUp(self):
        self.dummy_addr = "0x" + "1" * 40
        self.dummy_pool_v2_v3 = "0x" + "2" * 40
        self.dummy_pool_v4 = "0x" + "3" * 64
        self.weth_addr = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"

    def test_fee_units_equivalence_under_declared_assumption(self):
        """
        Tests 30 bps (V2 registry) vs 3000 pips (V3) equivalence under DECLARED ASSUMPTION.
        Direct raw comparison (30 == 3000) is False, but normalized rates (0.003 == 0.003) are True.
        """
        v2_pool = {
            "is_v3": False,
            "is_v4": False,
            "fee": 30,  # 30 bps
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
        }
        v3_pool = {
            "is_v3": True,
            "is_v4": False,
            "fee": 3000,  # 3000 pips
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
        }

        v2_res = classify_declared_fee(v2_pool)
        v3_res = classify_declared_fee(v3_pool)

        # Raw values are distinct
        self.assertNotEqual(v2_res["raw_fee"], v3_res["raw_fee"])
        # Declared rates under DECLARED ASSUMPTION are equal
        self.assertAlmostEqual(v2_res["declared_rate"], 0.003, places=6)
        self.assertAlmostEqual(v3_res["declared_rate"], 0.003, places=6)
        self.assertEqual(v2_res["declared_rate"], v3_res["declared_rate"])

    def test_v4_dynamic_flag_handling(self):
        """
        Tests that V4 dynamic fee flag (bit 23 = 0x800000) produces dynamic_fee category
        and declared_rate is None (unknown/dynamic at runtime).
        """
        v4_dyn_pool = {
            "is_v3": False,
            "is_v4": True,
            "fee": V4_DYNAMIC_FEE_FLAG | 3000,
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
        }
        res = classify_declared_fee(v4_dyn_pool)
        self.assertEqual(res["category"], "dynamic_fee")
        self.assertTrue(res["is_dynamic"])
        self.assertIsNone(res["declared_rate"])

    def test_fee_zero_and_nonzero_hooks(self):
        """
        Tests that fee == 0 with nonzero hooks results in nonzero_hook category
        and unknown fee outcome (declared_rate is None).
        """
        hook_addr = "0x" + "a" * 40
        v4_hook_zero_pool = {
            "is_v3": False,
            "is_v4": True,
            "fee": 0,
            "hooks": hook_addr,
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
        }
        res = classify_declared_fee(v4_hook_zero_pool)
        self.assertEqual(res["category"], "nonzero_hook")
        self.assertTrue(res["has_nonzero_hook"])
        self.assertIsNone(res["declared_rate"])

    def test_bool_invalid_detection(self):
        """
        Tests strict rejection when is_v3 or is_v4 are not strict bool
        (e.g., string 'true' or integer 1).
        """
        bad_str_bool = {
            "is_v3": "true",  # string
            "is_v4": False,
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
        }
        valid, err = validate_strict_pool_record(self.dummy_pool_v2_v3, bad_str_bool)
        self.assertFalse(valid)
        self.assertIn("IS_V3_NOT_BOOL", err)

        bad_int_bool = {
            "is_v3": False,
            "is_v4": 1,  # int
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
        }
        valid2, err2 = validate_strict_pool_record(self.dummy_pool_v4, bad_int_bool)
        self.assertFalse(valid2)
        self.assertIn("IS_V4_NOT_BOOL", err2)

    def test_overlapping_groups_disjoint_conservation(self):
        """
        Tests mathematical disjoint conservation in synthetic groups:
        |A u B| = |A| + |B| - |A n B|
        and combination-level disjoint segmentation.
        """
        p1 = {"token0": self.dummy_addr, "token1": self.weth_addr, "is_v3": True, "is_v4": False, "fee": 3000, "venue": "v3_a"}
        p2 = {"token0": self.dummy_addr, "token1": self.weth_addr, "is_v3": True, "is_v4": False, "fee": 500, "venue": "v3_b"}
        p3 = {"token0": self.dummy_addr, "token1": self.weth_addr, "is_v3": False, "is_v4": False, "fee": 30, "venue": "v2_a"}

        formal = {"p1": p1, "p2": p2}
        focus = {"p2": p2, "p3": p3}

        union, stats, conflicts = build_strict_union_catalog(formal, focus)
        self.assertEqual(stats["formal_count"], 2)
        self.assertEqual(stats["focus_count"], 2)
        self.assertEqual(stats["intersection"], 1)
        self.assertEqual(stats["union_total"], 3)
        self.assertEqual(len(conflicts), 0)

        pairs = group_pools_by_currency_pairs(union)
        analysis = analyze_pairs_and_combinations(pairs)
        self.assertEqual(analysis["total_pairs"], 1)
        self.assertEqual(analysis["total_combinations"], 3)  # C(3, 2) = 3

        # Disjoint combination focus conservation
        comb_foc = analysis["combination_focus_status"]
        sum_foc = comb_foc.get("both_inside_focus", 0) + comb_foc.get("one_pool_outside_focus", 0) + comb_foc.get("both_outside_focus", 0)
        self.assertEqual(sum_foc, 3)

    def test_native_zero_vs_weth_distinct(self):
        """
        Tests that native zero address 0x00...00 is classified with is_native_zero_token=True,
        while WETH / standard ERC20 is classified with is_native_zero_token=False.
        """
        native_zero_pool = {
            "is_v3": False,
            "is_v4": True,
            "fee": 3000,
            "token0": ZERO_ADDRESS_20,
            "token1": self.weth_addr,
        }
        erc20_pool = {
            "is_v3": False,
            "is_v4": True,
            "fee": 3000,
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
        }
        res_native = classify_declared_fee(native_zero_pool)
        res_erc20 = classify_declared_fee(erc20_pool)

        self.assertTrue(res_native["is_native_zero_token"])
        self.assertFalse(res_erc20["is_native_zero_token"])

    def test_duplicate_conflicts_retained_unknown(self):
        """
        Tests that duplicate records with mismatched field values are flagged
        as conflicts and fail strict validation with TYPED_CONFLICT_UNKNOWN.
        """
        formal = {
            "p1": {"token0": self.dummy_addr, "token1": self.weth_addr, "fee": 3000, "is_v3": True, "is_v4": False}
        }
        focus = {
            "p1": {"token0": self.dummy_addr, "token1": self.weth_addr, "fee": 500, "is_v3": True, "is_v4": False}  # fee conflict
        }
        union, stats, conflicts = build_strict_union_catalog(formal, focus)
        self.assertEqual(len(conflicts), 1)
        self.assertTrue(union["p1"]["has_conflict"])

        valid, err = validate_strict_pool_record(self.dummy_pool_v2_v3, union["p1"])
        self.assertFalse(valid)
        self.assertEqual(err, "TYPED_CONFLICT_UNKNOWN")

    def test_actual_census_counts(self):
        """
        Independently loads the actual evidence datasets and verifies macro counts:
        Formal = 3023, Focus = 1080, Union = 3413, Currency Pairs = 947, Combinations = 13090.
        """
        formal_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl"
        focus_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"

        if not os.path.exists(formal_path) or not os.path.exists(focus_path):
            self.skipTest("Raw evidence paths not available in environment")

        formal_pools, focus_pools, _ = load_raw_inputs(formal_path, focus_path)
        self.assertEqual(len(formal_pools), 3023)
        self.assertEqual(len(focus_pools), 1080)

        union_pools, stats, conflicts = build_strict_union_catalog(formal_pools, focus_pools)
        self.assertEqual(stats["union_total"], 3413)
        self.assertEqual(stats["intersection"], 690)
        self.assertEqual(len(conflicts), 0)

        pairs = group_pools_by_currency_pairs(union_pools)
        self.assertEqual(len(pairs), 947)

        analysis = analyze_pairs_and_combinations(pairs)
        self.assertEqual(analysis["total_combinations"], 13090)
        self.assertEqual(analysis["venue_relation"]["same_venue"], 9264)
        self.assertEqual(analysis["venue_relation"]["different_venue"], 3826)


if __name__ == "__main__":
    unittest.main()
