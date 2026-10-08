#!/usr/bin/env python3
"""
tests/test_t009_actual_tick_coverage.py

Comprehensive test suite for T010 Actual Tick Coverage Accounting.
Conforms strictly to:
- No network/RPC/SSH/browser calls.
- In-memory / fixture-based verification.
- Covers actual 4 pools, negative tick signed words, wrong direction queries,
  nearest-not-first anomalies, missing ABI/revert UNKNOWNs, word boundary truncation,
  exact boundary floor semantics, and DEGENERATE isolation.
"""

import os
import sys
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.chain_census.t009_actual_tick_coverage import (
    RpcDecoder,
    evaluate_single_pool_coverage,
    generate_synthetic_fixtures,
    run_actual_and_synthetic_census,
    sha256_of_file,
    to_signed256,
    compute_selector,
    SEL_SLOT0,
    SEL_LIQUIDITY,
    SEL_FEE,
    SEL_TICK_SPACING,
    SEL_TOKEN0,
    SEL_TOKEN1,
    SEL_TICK_BITMAP,
    SEL_TICKS
)


class TestActualTickCoverage(unittest.TestCase):
    def setUp(self):
        self.actual_captures_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepaired_runtime/order_captures.jsonl")
        self.independent_check_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_nodepaired_prefix_independent_check.json")
        self.single_interval_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_nodepaired_prefix_single_interval_diagnostic.json")
        self.marginal_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_nodepaired_prefix_marginal_diagnostic.json")
        self.out_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_actualtickcoverage")

    def test_canonical_selectors(self):
        """Verifies that all 8 function selectors match canonical Uniswap V3 signatures."""
        self.assertEqual(compute_selector("slot0()"), SEL_SLOT0)
        self.assertEqual(compute_selector("liquidity()"), SEL_LIQUIDITY)
        self.assertEqual(compute_selector("fee()"), SEL_FEE)
        self.assertEqual(compute_selector("tickSpacing()"), SEL_TICK_SPACING)
        self.assertEqual(compute_selector("token0()"), SEL_TOKEN0)
        self.assertEqual(compute_selector("token1()"), SEL_TOKEN1)
        self.assertEqual(compute_selector("tickBitmap(int16)"), SEL_TICK_BITMAP)
        self.assertEqual(compute_selector("ticks(int24)"), SEL_TICKS)

    def test_actual_4pool_ledger_evaluation(self):
        """Tests the actual 4 AMM pools from T009 paired captures."""
        if not self.actual_captures_path.exists():
            self.skipTest(f"Missing actual capture file: {self.actual_captures_path}")

        report = run_actual_and_synthetic_census(
            order_captures_file=self.actual_captures_path,
            independent_check_file=self.independent_check_path,
            single_interval_file=self.single_interval_path,
            marginal_file=self.marginal_path,
            out_dir=self.out_dir
        )

        stats = report["statistics"]
        self.assertEqual(stats["valid_actual_pools"], 4)
        self.assertEqual(stats["covered_pools_count"], 1)
        self.assertEqual(stats["missing_net_pools_count"], 3)
        self.assertEqual(stats["wrong_direction_pools_count"], 3)
        self.assertEqual(stats["coverage_rate_pct"], "25.00%")

        # Pool 1 (0xbd5cd...)
        p1 = [p for p in report["actual_ledger"] if "0xbd5cd" in p["pool_address"]][0]
        self.assertFalse(p1["zero_for_one"]) # UPWARD
        self.assertEqual(p1["current_tick"], 109792)
        self.assertEqual(p1["nearest_direction_tick"], 109800)
        self.assertFalse(p1["first_step_executable"])
        self.assertTrue(p1["wrong_direction_queries"])

        # Pool 2 (0x34f73...)
        p2 = [p for p in report["actual_ledger"] if "0x34f73" in p["pool_address"]][0]
        self.assertFalse(p2["zero_for_one"]) # UPWARD
        self.assertEqual(p2["current_tick"], 108566)
        self.assertEqual(p2["nearest_direction_tick"], 108600)
        self.assertFalse(p2["first_step_executable"])
        self.assertTrue(p2["wrong_direction_queries"])

        # Pool 3 (0x0652d...)
        p3 = [p for p in report["actual_ledger"] if "0x0652d" in p["pool_address"]][0]
        self.assertTrue(p3["zero_for_one"]) # DOWNWARD
        self.assertEqual(p3["current_tick"], -286025)
        self.assertEqual(p3["nearest_direction_tick"], -287460)
        self.assertTrue(p3["first_step_executable"])
        self.assertEqual(p3["available_liquidity_net"], 218281961743545)
        self.assertTrue(p3["nearest_not_first"])

        # Pool 4 (0x46534...)
        p4 = [p for p in report["actual_ledger"] if "0x46534" in p["pool_address"]][0]
        self.assertTrue(p4["zero_for_one"]) # DOWNWARD
        self.assertEqual(p4["current_tick"], -286123)
        self.assertIsNone(p4["nearest_direction_tick"]) # Truncated
        self.assertTrue(p4["is_truncated"])
        self.assertFalse(p4["first_step_executable"])

    def test_negative_tick_signed_word(self):
        """Verifies correct two's complement decoding for negative ticks and negative word positions."""
        fixtures = generate_synthetic_fixtures()
        fix = [f for f in fixtures if f["fixture_id"] == "syn_negative_tick_signed"][0]
        res = evaluate_single_pool_coverage(fix)

        self.assertFalse(res["degenerate"])
        self.assertTrue(res["zero_for_one"]) # DOWNWARD
        self.assertEqual(res["current_tick"], -150025)
        self.assertEqual(res["nearest_direction_tick"], -153000)
        self.assertTrue(res["first_step_executable"])
        self.assertEqual(res["available_liquidity_net"], -5000)

    def test_wrong_direction_queries_detection(self):
        """Verifies detection when queries are sent in the opposite direction of the swap."""
        fixtures = generate_synthetic_fixtures()
        fix = [f for f in fixtures if f["fixture_id"] == "syn_first8_wrong_direction"][0]
        res = evaluate_single_pool_coverage(fix)

        self.assertFalse(res["degenerate"])
        self.assertFalse(res["zero_for_one"]) # UPWARD
        self.assertTrue(res["wrong_direction_queries"])
        self.assertTrue(res["missing_req"])
        self.assertFalse(res["first_step_executable"])
        self.assertIn("QUERIES_SORTED_WRONG_DIRECTION", res["qualification"])

    def test_nearest_not_first_detection(self):
        """Verifies detection when nearest tick is captured, but not prioritized as first in batch."""
        fixtures = generate_synthetic_fixtures()
        fix = [f for f in fixtures if f["fixture_id"] == "syn_nearest_not_first"][0]
        res = evaluate_single_pool_coverage(fix)

        self.assertFalse(res["degenerate"])
        self.assertTrue(res["has_nearest_getter"])
        self.assertTrue(res["nearest_not_first"])
        self.assertTrue(res["first_step_executable"])
        self.assertEqual(res["available_liquidity_net"], -200)

    def test_missing_abi_revert_unknown(self):
        """Verifies that an empty/reverted response triggers UNKNOWN and is isolated as DEGENERATE."""
        fixtures = generate_synthetic_fixtures()
        fix = [f for f in fixtures if f["fixture_id"] == "syn_missing_abi_revert"][0]
        res = evaluate_single_pool_coverage(fix)

        self.assertTrue(res["degenerate"])
        self.assertEqual(res["status"], "UNKNOWN_BASIC_STATE_DECODE_FAILED")

    def test_token_mismatch_unknown(self):
        """Verifies that an unresolvable input token triggers UNKNOWN_TOKEN_MISMATCH."""
        fixtures = generate_synthetic_fixtures()
        fix = [f for f in fixtures if f["fixture_id"] == "syn_hash_token_mismatch"][0]
        res = evaluate_single_pool_coverage(fix)

        self.assertTrue(res["degenerate"])
        self.assertEqual(res["status"], "UNKNOWN_TOKEN_MISMATCH")

    def test_word_boundary_truncation(self):
        """Verifies that a nearest tick beyond the captured bitmap window is flagged as truncated."""
        fixtures = generate_synthetic_fixtures()
        fix = [f for f in fixtures if f["fixture_id"] == "syn_word_boundary_truncated"][0]
        res = evaluate_single_pool_coverage(fix)

        self.assertFalse(res["degenerate"])
        self.assertTrue(res["is_truncated"])
        self.assertIsNone(res["nearest_direction_tick"])
        self.assertFalse(res["first_step_executable"])
        self.assertIn("BITMAP_WORD_TRUNCATED_OUT_OF_BOUNDS", res["qualification"])

    def test_degenerate_empty_bitmap(self):
        """Verifies that a pool with zero initialized ticks across all words is flagged as DEGENERATE."""
        fixtures = generate_synthetic_fixtures()
        fix = [f for f in fixtures if f["fixture_id"] == "syn_degenerate_empty_bitmap"][0]
        res = evaluate_single_pool_coverage(fix)

        self.assertTrue(res["degenerate"])
        self.assertEqual(res["status"], "DEGENERATE_NO_INITIALIZED_TICKS")

    def test_boundary_floor_exact_tick(self):
        """Verifies boundary condition: initialized tick at exact current tick."""
        # When zeroForOne == True (DOWNWARD): current tick itself if initialized is crossable downwards
        # tickSpacing = 10, current_tick = 500
        # compressed = 50. word = 0, bit = 50
        pool_down = {
            "pool_address": "0x8888888888888888888888888888888888888888",
            "order_hash": "0xbbbb000100000000000000000000000000000000000000000000000000000001",
            "input_token": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "slot0_raw": "0x" + (10**30).to_bytes(32, "big").hex() + (500).to_bytes(32, "big").hex() + "00"*160,
            "tickSpacing_raw": hex(10),
            "token0_raw": "0x000000000000000000000000aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "token1_raw": "0x000000000000000000000000bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "liquidity_raw": hex(10**18),
            "fee_raw": hex(500),
            "bitmap_raw": {0: hex(1 << 50)}, # bit 50 is tick 500
            "ticks_raw": {500: "0x" + (100).to_bytes(32, "big").hex() + (50).to_bytes(32, "big").hex() + "00"*160 + (1).to_bytes(32, "big").hex()}
        }
        res_down = evaluate_single_pool_coverage(pool_down)
        self.assertEqual(res_down["nearest_direction_tick"], 500)
        self.assertTrue(res_down["first_step_executable"])

        # When zeroForOne == False (UPWARD): next tick must be strictly > current_tick
        # With bit 50 (tick 500), for UPWARD direction, nearest must be > 500
        # Since only bit 50 exists, UPWARD direction should be TRUNCATED (no ticks > 500)
        pool_up = dict(pool_down)
        pool_up["input_token"] = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb" # token1 -> UPWARD
        res_up = evaluate_single_pool_coverage(pool_up)
        self.assertIsNone(res_up["nearest_direction_tick"])
        self.assertTrue(res_up["is_truncated"])


if __name__ == "__main__":
    unittest.main()
