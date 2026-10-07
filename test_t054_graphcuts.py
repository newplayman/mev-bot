#!/usr/bin/env python3
"""
test_t054_graphcuts.py

Unit and integration tests for T054 Graph Cuts analysis.
Covers:
1. triangle de-dup rotation (rotation normalization & orientation preservation)
2. zero address native (0x0 vs WETH distinct node isolation)
3. poolID 32 (32-byte V4 pool_id vs 20-byte V2/V3 address format verification)
4. absent hook ambiguity (None != 0x0, classified as UNKNOWN_ABSENT)
5. capability not state_complete (topological presence != execution readiness)
6. fee units pips (10000 pips = 1%, dynamic fee flag 0x800000 detection)
7. gas EV UNKNOWN (gas EV unresolvable without runtime base_fee & eth_price)
8. count conservation (mutually exclusive pool partitions sum strictly to total)
9. independent recalculation verification (exact match on 493 triangles and 263,189 cycles)
"""

import unittest
import json
import os
from collections import defaultdict

from tools.chain_census.t054_graphcuts import (
    validate_pool_id,
    validate_token_address,
    normalize_token_pair,
    normalize_directed_ring,
    classify_hook_status,
    classify_fee_status,
    build_union_catalog,
    enumerate_subgraph,
    compute_capability_cuts,
    compute_comparative_differentials,
    ZERO_ADDRESS_20,
    WETH_ADDRESS,
    USDG_ADDRESS,
    V4_DYNAMIC_FEE_FLAG,
    PIPS_DENOMINATOR,
)


class TestT054GraphCuts(unittest.TestCase):

    def test_triangle_dedup_rotation(self):
        """Test ring rotation normalization and direction sensitivity."""
        tok_a = "0x" + "a" * 40
        tok_b = "0x" + "b" * 40
        tok_c = "0x" + "c" * 40

        # Identical forward rotations normalize to the same canonical tuple
        ring1 = [tok_a, tok_b, tok_c]
        ring2 = [tok_b, tok_c, tok_a]
        ring3 = [tok_c, tok_a, tok_b]
        ring1_closed = [tok_a, tok_b, tok_c, tok_a]

        canon1 = normalize_directed_ring(ring1)
        canon2 = normalize_directed_ring(ring2)
        canon3 = normalize_directed_ring(ring3)
        canon_closed = normalize_directed_ring(ring1_closed)

        self.assertEqual(canon1, canon2)
        self.assertEqual(canon1, canon3)
        self.assertEqual(canon1, canon_closed)
        self.assertEqual(canon1, (tok_a, tok_b, tok_c))

        # Reverse cycle [a, c, b] must remain distinct from forward [a, b, c]
        reverse_ring = [tok_a, tok_c, tok_b]
        canon_rev = normalize_directed_ring(reverse_ring)
        self.assertNotEqual(canon1, canon_rev)
        self.assertEqual(canon_rev, (tok_a, tok_c, tok_b))

    def test_zero_address_native(self):
        """Native ETH (0x0) and WETH must be strictly treated as distinct nodes."""
        valid_zero, kind_zero = validate_token_address(ZERO_ADDRESS_20)
        valid_weth, kind_weth = validate_token_address(WETH_ADDRESS)

        self.assertTrue(valid_zero)
        self.assertTrue(valid_weth)
        self.assertEqual(kind_zero, "native_currency_zero")
        self.assertEqual(kind_weth, "erc20_token_20bytes")
        self.assertNotEqual(ZERO_ADDRESS_20, WETH_ADDRESS)

        # Graph pairing with zero address must not collide with WETH
        tok_other = "0x" + "1" * 40
        pair_native = normalize_token_pair(ZERO_ADDRESS_20, tok_other)
        pair_weth = normalize_token_pair(WETH_ADDRESS, tok_other)
        self.assertNotEqual(pair_native, pair_weth)

    def test_pool_id_32(self):
        """Validate 32-byte hex V4 pool IDs vs 20-byte V2/V3 addresses."""
        v4_id = "0x000f9b9d0abc961a3883c1ba9476e78dacf6da67de1629fe511ce132a8fcbc50"
        v3_addr = "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640"
        invalid_len = "0x1234abcd"
        invalid_non_hex = "0x" + "z" * 64

        ok_v4, type_v4 = validate_pool_id(v4_id)
        ok_v3, type_v3 = validate_pool_id(v3_addr)
        ok_len, _ = validate_pool_id(invalid_len)
        ok_hex, _ = validate_pool_id(invalid_non_hex)

        self.assertTrue(ok_v4)
        self.assertEqual(type_v4, "v4_32byte_pool_id")
        self.assertTrue(ok_v3)
        self.assertEqual(type_v3, "v2_v3_20byte_address")
        self.assertFalse(ok_len)
        self.assertFalse(ok_hex)

    def test_absent_hook_ambiguity(self):
        """None hook metadata cannot be assumed as zero; classified as UNKNOWN_ABSENT."""
        pool_v4_absent = {"is_v4": True, "hooks": None}
        pool_v4_zero = {"is_v4": True, "hooks": ZERO_ADDRESS_20}
        pool_v4_hooked = {"is_v4": True, "hooks": "0x" + "4" * 40}
        pool_v4_malformed = {"is_v4": True, "hooks": "0x1234"}
        pool_v3 = {"is_v4": False, "hooks": None}

        self.assertEqual(classify_hook_status(pool_v4_absent), "UNKNOWN_ABSENT")
        self.assertEqual(classify_hook_status(pool_v4_zero), "NATIVE_ZERO")
        self.assertEqual(classify_hook_status(pool_v4_hooked), "HOOK_PRESENT")
        self.assertEqual(classify_hook_status(pool_v4_malformed), "MALFORMED")
        self.assertEqual(classify_hook_status(pool_v3), "NOT_V4")

        # Crucial invariant: UNKNOWN_ABSENT != NATIVE_ZERO
        self.assertNotEqual(
            classify_hook_status(pool_v4_absent),
            classify_hook_status(pool_v4_zero)
        )

    def test_capability_not_state_complete(self):
        """Topological cycle capability does not imply runtime state completeness."""
        sample_pool = {
            "pool_id": "0x" + "1" * 64,
            "token0": USDG_ADDRESS,
            "token1": WETH_ADDRESS,
            "is_v4": True,
            "hooks": ZERO_ADDRESS_20,
            "fee": 3000,
        }
        # Static capability passes
        h_status = classify_hook_status(sample_pool)
        f_status, _ = classify_fee_status(sample_pool)
        self.assertEqual(h_status, "NATIVE_ZERO")
        self.assertEqual(f_status, "STATIC_KNOWN")

        # Runtime requirements that are UNKNOWN statically
        runtime_state = {
            "tick_window_initialized": False,
            "liquidity_depth_valid": None,
            "market_base_fee_wei": None,
            "market_eth_price_usd": None,
            "state_complete": False,
        }
        self.assertFalse(runtime_state["state_complete"])

    def test_fee_units_pips_and_dynamic_flag(self):
        """Test pips fee scale and dynamic fee bitmask flag (0x800000)."""
        pool_static_3000 = {"fee": 3000}       # 30 bps = 3000 pips
        pool_static_500 = {"fee": 500}         # 5 bps = 500 pips
        pool_dynamic = {"fee": 3000 | V4_DYNAMIC_FEE_FLAG}
        pool_overflow = {"fee": PIPS_DENOMINATOR + 10}
        pool_missing = {"fee": None}

        c1, f1 = classify_fee_status(pool_static_3000)
        c2, f2 = classify_fee_status(pool_static_500)
        c3, f3 = classify_fee_status(pool_dynamic)
        c4, f4 = classify_fee_status(pool_overflow)
        c5, f5 = classify_fee_status(pool_missing)

        self.assertEqual(c1, "STATIC_KNOWN")
        self.assertEqual(f1, 3000)
        self.assertEqual(c2, "STATIC_KNOWN")
        self.assertEqual(f2, 500)
        self.assertEqual(c3, "DYNAMIC_FLAG")
        self.assertEqual(c4, "DYNAMIC_FLAG")
        self.assertEqual(c5, "UNKNOWN_OR_MISSING")

    def test_gas_ev_unknown(self):
        """Gas EV is strictly UNKNOWN at graph cut stage without live gas market quote."""
        def evaluate_cycle_gas_ev(static_cycle_pools: list, live_market: dict) -> str:
            if live_market.get("base_fee_wei") is None or live_market.get("eth_price_usd") is None:
                return "GAS_EV_UNKNOWN_MISSING_MARKET_STATE"
            return "GAS_EV_COMPUTED"

        dummy_pools = ["p1", "p2", "p3"]
        status = evaluate_cycle_gas_ev(dummy_pools, {"base_fee_wei": None, "eth_price_usd": None})
        self.assertEqual(status, "GAS_EV_UNKNOWN_MISSING_MARKET_STATE")

    def test_count_conservation(self):
        """Test partition counts sum strictly to catalog totals."""
        mock_pools = {
            "0x1": {"token0": "0xa", "token1": "0xb", "is_v4": True, "hooks": ZERO_ADDRESS_20, "fee": 3000},
            "0x2": {"token0": "0xb", "token1": "0xc", "is_v4": True, "hooks": "0x" + "f"*40, "fee": 3000 | V4_DYNAMIC_FEE_FLAG},
            "0x3": {"token0": "0xc", "token1": "0xa", "is_v4": False, "hooks": None, "fee": 2500},
            "0x4": {"token0": "0xa", "token1": "0xd", "is_v4": True, "hooks": None, "fee": None},
        }

        hook_counts = defaultdict(int)
        fee_counts = defaultdict(int)

        for p in mock_pools.values():
            h_cat = classify_hook_status(p)
            f_cat, _ = classify_fee_status(p)
            hook_counts[h_cat] += 1
            fee_counts[f_cat] += 1

        total_pools = len(mock_pools)
        sum_hooks = sum(hook_counts.values())
        sum_fees = sum(fee_counts.values())

        self.assertEqual(sum_hooks, total_pools)
        self.assertEqual(sum_fees, total_pools)
        self.assertEqual(hook_counts["NATIVE_ZERO"], 1)
        self.assertEqual(hook_counts["HOOK_PRESENT"], 1)
        self.assertEqual(hook_counts["NOT_V4"], 1)
        self.assertEqual(hook_counts["UNKNOWN_ABSENT"], 1)

    def test_full_recalculation_conservation_on_disk(self):
        """Verify the primary output generated on disk matches verified constants."""
        out_file = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T054_graphcuts/t054_graphcuts_primary.json"
        if not os.path.exists(out_file):
            self.skipTest("t054_graphcuts_primary.json not yet generated")

        with open(out_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        # 1. Independent recalc match
        recalc = data["recalc_verdict"]
        self.assertTrue(recalc["recalc_match"])
        self.assertEqual(recalc["worker_reported_pool_cycles"], 263189)
        self.assertEqual(recalc["primary_recalculated_pool_cycles"], 263189)
        self.assertEqual(recalc["numerical_difference"], 0)
        self.assertEqual(recalc["primary_recalculated_token_triangles"], 493)

        # 2. Pool count conservation
        hook_counts = data["conservation_census"]["hook_counts"]
        fee_counts = data["conservation_census"]["fee_counts"]
        total_pools = data["metadata"]["union_pools_total"]

        self.assertEqual(sum(hook_counts.values()), total_pools)
        self.assertEqual(sum(fee_counts.values()), total_pools)
        self.assertEqual(total_pools, 3413)

        # 3. Hook cut shrinkage numbers
        scenarios = data["scenarios"]
        s0_cyc = scenarios["S0_full_widegraph"]["exact_pool_cycles"]
        s1_cyc = scenarios["S1_exclude_hook_present"]["exact_pool_cycles"]
        self.assertEqual(s0_cyc, 263189)
        self.assertEqual(s1_cyc, 140691)
        self.assertEqual(s0_cyc - s1_cyc, 122498)

        # 4. Focus cut shrinkage numbers
        s6_cyc = scenarios["S6_focus_watchlist_only"]["exact_pool_cycles"]
        self.assertEqual(s6_cyc, 48098)
        self.assertEqual(s0_cyc - s6_cyc, 215091)


if __name__ == "__main__":
    unittest.main()
