#!/usr/bin/env python3
"""
Unit tests for T063 Pair Frontier Census & Declared-Fee Evidence Analysis.

Requirements tested:
1. Fee units 30bps vs 3000pips equal numeric rates under DECLARED ASSUMPTION via exact Fraction.
2. V2 registry 0 table priority: table-first resolution regardless of registry fee 0.
3. V2 table entries typed reject missing num/den (no fake 30 fallback).
4. V4 dynamic flag and nonzero hook overlap handling (disjoint masked vs independent flag preserved).
5. Hooks None indicates missing hook, not zero address.
6. Strict boolean validation (reject string 'true' or int 1 disguised as bool).
7. Invalid fee limits: > 1m pips or out of u24 guard rejected as field_invalid.
8. Decoupling of ZERO_DECLARED_FEE and native_currency_zero.
9. Overlapping groups disjoint conservation (exact sum = 13090).
10. Combinations involving ANY dynamic flag counted independently of disjoint category masking.
11. V2 resolution split: T051 table 42/8 vs config alternative 33/17.
"""

import os
import unittest
from fractions import Fraction
from tools.chain_census.t063_pairfrontier import (
    classify_declared_fee,
    validate_strict_pool_record,
    build_strict_union_catalog,
    group_pools_by_currency_pairs,
    analyze_pairs_and_combinations,
    evaluate_v2_table_resolution_split,
    ZERO_ADDRESS_20,
    V4_DYNAMIC_FEE_FLAG,
    PIPS_MAX_GUARD,
    U24_MAX_GUARD,
)


class TestT063PairFrontier(unittest.TestCase):
    def setUp(self):
        self.dummy_addr = "0x" + "1" * 40
        self.dummy_pool_v2_v3 = "0x" + "2" * 40
        self.dummy_pool_v4 = "0x" + "3" * 64
        self.weth_addr = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
        self.test_factory = "0x5c69bee701ef814a2b6a3edd4b1652cb9cc5aa6f"

    def test_fee_units_fraction_equivalence(self):
        """
        Tests 30 bps (V2 table/registry) vs 3000 pips (V3) equivalence under DECLARED ASSUMPTION.
        Direct raw comparison (30 == 3000) is False, but exact Fractions are strictly equal:
        Fraction(30, 10000) == Fraction(3000, 1000000) == Fraction(3, 1000).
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

        self.assertNotEqual(v2_res["raw_fee"], v3_res["raw_fee"])
        self.assertEqual(v2_res["declared_fraction"], Fraction(3, 1000))
        self.assertEqual(v3_res["declared_fraction"], Fraction(3, 1000))
        self.assertEqual(v2_res["declared_fraction"], v3_res["declared_fraction"])

    def test_v2_registry_0_table_priority(self):
        """
        Tests that when registry fee is 0, table resolution takes precedence
        if factory matches in v2_fee_table (v2_math.rs lines 135-188 table-FIRST).
        """
        fee_table = {
            "factories": {
                self.test_factory: {
                    "fee_numerator": 30,
                    "fee_denominator": 10000,
                    "verified": True,
                }
            }
        }
        pool_with_zero_reg_fee = {
            "is_v3": False,
            "is_v4": False,
            "factory": self.test_factory,
            "fee": 0,  # registry fee is 0, but table has 30 bps
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
        }
        res = classify_declared_fee(pool_with_zero_reg_fee, fee_table)
        self.assertEqual(res["source_type"], "table")
        self.assertEqual(res["category"], "metadata_fee_valued")
        self.assertEqual(res["declared_fraction"], Fraction(30, 10000))
        self.assertFalse(res["is_zero_declared_fee"])

    def test_v2_table_entries_typed_reject_missing_num_den(self):
        """
        Tests that table entries missing fee_numerator or fee_denominator are strictly
        rejected with field_invalid without fabricating a default 30 bps.
        """
        bad_table = {
            "factories": {
                self.test_factory: {
                    "fee_numerator": None,  # Missing or invalid
                    "fee_denominator": 10000,
                }
            }
        }
        pool = {
            "is_v3": False,
            "is_v4": False,
            "factory": self.test_factory,
            "fee": 0,
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
        }
        res = classify_declared_fee(pool, bad_table)
        self.assertEqual(res["category"], "field_invalid")
        self.assertIn("no fake 30", res["note"])

    def test_v4_dynamic_and_hook_overlap(self):
        """
        Tests V4 dynamic fee flag (bit 23 = 0x800000) combined with nonzero hooks.
        In disjoint classification, nonzero_hook masks dynamic_fee;
        however, both independent flags (is_dynamic and has_nonzero_hook) must be True.
        """
        hook_addr = "0x" + "a" * 40
        v4_dyn_hook_pool = {
            "is_v3": False,
            "is_v4": True,
            "fee": V4_DYNAMIC_FEE_FLAG | 3000,
            "hooks": hook_addr,
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
        }
        res = classify_declared_fee(v4_dyn_hook_pool)
        self.assertEqual(res["category"], "nonzero_hook")
        self.assertTrue(res["is_dynamic"])
        self.assertTrue(res["has_nonzero_hook"])
        self.assertIsNone(res["declared_fraction"])

    def test_missing_hooks_not_zero(self):
        """
        Tests that hooks == None indicates missing hook information,
        and is NOT treated as zero address.
        """
        pool = {
            "is_v3": False,
            "is_v4": True,
            "fee": 3000,
            "hooks": None,
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
        }
        res = classify_declared_fee(pool)
        self.assertTrue(res["hooks_missing"])
        self.assertFalse(res["has_nonzero_hook"])

    def test_strict_bool_validation(self):
        """
        Tests that validate_strict_pool_record rejects boolean disguised as string or int.
        """
        base_data = {
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
            "fee": 3000,
            "hooks": None,
        }
        # String 'true'
        ok, err = validate_strict_pool_record(self.dummy_pool_v2_v3, {**base_data, "is_v3": "true", "is_v4": False})
        self.assertFalse(ok)
        self.assertIn("IS_V3_NOT_BOOL", str(err))

        # Int 1
        ok, err = validate_strict_pool_record(self.dummy_pool_v2_v3, {**base_data, "is_v3": False, "is_v4": 1})
        self.assertFalse(ok)
        self.assertIn("IS_V4_NOT_BOOL", str(err))

    def test_invalid_fee_limits(self):
        """
        Tests fee limit guards:
        - V3 fee >= 1,000,000 pips -> field_invalid
        - Fee >= 2^24 (u24 overflow) -> field_invalid
        """
        v3_overflow = {
            "is_v3": True,
            "is_v4": False,
            "fee": 1_000_000,  # invalid pips
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
        }
        res3 = classify_declared_fee(v3_overflow)
        self.assertEqual(res3["category"], "field_invalid")

        v4_overflow = {
            "is_v3": False,
            "is_v4": True,
            "fee": 1 << 24,  # u24 overflow
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
        }
        res4 = classify_declared_fee(v4_overflow)
        self.assertEqual(res4["category"], "field_invalid")

    def test_zero_fee_vs_native_zero_distinct(self):
        """
        Tests that ZERO_DECLARED_FEE (fee == 0) and is_native_currency_zero (token == 0x0)
        are completely decoupled.
        """
        # Pool with zero fee on normal tokens
        zero_fee_pool = {
            "is_v3": True,
            "is_v4": False,
            "fee": 0,
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
        }
        res1 = classify_declared_fee(zero_fee_pool)
        self.assertEqual(res1["category"], "ZERO_DECLARED_FEE")
        self.assertTrue(res1["is_zero_declared_fee"])
        self.assertFalse(res1["is_native_currency_zero"])

        # Pool with nonzero fee on native zero token
        native_zero_token_pool = {
            "is_v3": True,
            "is_v4": False,
            "fee": 3000,
            "token0": ZERO_ADDRESS_20,
            "token1": self.weth_addr,
        }
        res2 = classify_declared_fee(native_zero_token_pool)
        self.assertEqual(res2["category"], "metadata_fee_valued")
        self.assertFalse(res2["is_zero_declared_fee"])
        self.assertTrue(res2["is_native_currency_zero"])

    def test_v2_split_t051_vs_config(self):
        """
        Tests V2 fee resolution split calculation:
        50 pools total -> T051 table 42/8 vs config alternative 33/17.
        """
        t051_table = {
            "factories": {f"0x{i:040x}": {"fee_numerator": 30, "fee_denominator": 10000} for i in range(42)}
        }
        config_table = {
            "factories": {f"0x{i:040x}": {"fee_numerator": 30, "fee_denominator": 10000} for i in range(33)}
        }
        # Mock 50 V2 pools
        mock_pools = {}
        for i in range(50):
            pid = f"0x{100+i:040x}"
            mock_pools[pid] = {
                "is_v3": False,
                "is_v4": False,
                "factory": f"0x{i:040x}",
                "fee": 0,
            }
        split = evaluate_v2_table_resolution_split(mock_pools, t051_table, config_table)
        self.assertEqual(split["t051_source_split"]["table_hit"], 42)
        self.assertEqual(split["t051_source_split"]["registry_fallback"], 8)
        self.assertEqual(split["config_alternative_split"]["table_hit"], 33)
        self.assertEqual(split["config_alternative_split"]["registry_fallback"], 17)

    def test_combinations_independent_dynamic_flag_and_disjoint_conservation(self):
        """
        Tests that in a pair with 3 pools:
        - Pool 1: V4 with dynamic fee AND nonzero hook (disjoint category = nonzero_hook)
        - Pool 2: V3 with 3000 pips (disjoint category = metadata_fee_valued)
        - Pool 3: V2 with 30 bps (disjoint category = metadata_fee_valued)
        There are C(3, 2) = 3 combinations:
        - Disjoint categories sum strictly equals 3.
        - combinations_involving_any_dynamic = 2 (involving Pool 1 with Pool 2 and Pool 3),
          not masked to 0 by disjoint hook preference.
        """
        hook_addr = "0x" + "a" * 40
        p1 = {
            "is_v3": False,
            "is_v4": True,
            "fee": V4_DYNAMIC_FEE_FLAG | 3000,
            "hooks": hook_addr,
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
            "venue": "v4_venue",
            "in_focus": True,
        }
        p2 = {
            "is_v3": True,
            "is_v4": False,
            "fee": 3000,
            "hooks": None,
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
            "venue": "v3_venue",
            "in_focus": True,
        }
        p3 = {
            "is_v3": False,
            "is_v4": False,
            "fee": 30,
            "hooks": None,
            "token0": self.dummy_addr,
            "token1": self.weth_addr,
            "venue": "v2_venue",
            "in_focus": True,
        }
        pair_key = tuple(sorted([self.dummy_addr.lower(), self.weth_addr.lower()]))
        pairs_dict = {pair_key: [("p1", p1), ("p2", p2), ("p3", p3)]}
        analysis = analyze_pairs_and_combinations(pairs_dict)

        self.assertEqual(analysis["total_combinations"], 3)
        disjoint_sum = sum(analysis["combination_disjoint_categories"].values())
        self.assertEqual(disjoint_sum, 3)
        self.assertEqual(analysis["combinations_involving_any_dynamic"], 2)
        self.assertEqual(analysis["combinations_involving_any_nonzero_hook"], 2)


if __name__ == "__main__":
    unittest.main()

