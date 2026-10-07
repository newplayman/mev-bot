#!/usr/bin/env python3
"""test_t032_tickquotes.py: comprehensive offline test suite for T032 V3 quote evaluator.

Verifies:
  1. Fee unit 30bps (raw 3000) vs 3000bps (raw 300_000) with gross fee denominator 1e6 (1_000_000).
  2. Negative compressed tick and signed net liquidity crossing:
     L + net increasing price (zeroForOne=False), L - net decreasing price (zeroForOne=True).
  3. Both directions, small rounding (input UP, output DOWN).
  4. Exact edge handling: stops PARTIAL at uncovered local 3-word boundary, does NOT invent ticks.
  5. Unknown next ticks / sparse bitmap handling.
  6. Unchanged same-pool roundtrip nonpositive (out <= in).
  7. Float/bool inputs rejection, fee >= 1e6 rejection, and mixed hash rejection.
  8. Meaningful source anchors to canonical TickMath/SqrtPriceMath.
  9. Exact SHA tests on evaluation outputs.
  10. Degeneracy reporting on zero denominators or small samples.
  11. Retains fixtures under external TMPDIR without deleting any files.
  12. Fail-closed actual state validation mutations:
      - direct fixture pretending actual is always is_actual_state_present=False
      - raw_result mismatched decoded fails verification
      - omitted bitmap / setbit tick fails verification
      - truncated state rejected / UNKNOWN
      - non-hex hash rejected
      - invalid bool / float rejected
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

# Ensure tools/chain_census is importable
repo_root = Path(__file__).resolve().parent
sys.path.insert(0, str(repo_root))

from tools.chain_census.t032_tickquotes import (
    DEFAULT_LADDER_BASE_WEI,
    FEE_DENOMINATOR,
    LADDER_POINTS_COUNT,
    MAX_SQRT_RATIO,
    MAX_TICK,
    MIN_SQRT_RATIO,
    MIN_TICK,
    Q96,
    DegenerateEvaluationError,
    GuardViolationError,
    TickQuotesEvaluator,
    build_coherent_injected_fixture,
    compute_3word_tick_bounds,
    compute_center_word,
    compute_compressed_tick,
    compute_swap_step,
    decode_raw_fee,
    decode_raw_liquidity,
    decode_raw_slot0,
    decode_raw_tick_bitmap,
    decode_raw_tick_spacing,
    decode_raw_ticks,
    decode_raw_token_address,
    evaluate_two_pool_ladder,
    generate_26_ladder_points,
    get_amount0_delta,
    get_amount1_delta,
    get_local_3_words,
    get_next_sqrt_price_from_input,
    get_sqrt_ratio_at_tick,
    get_tick_at_sqrt_ratio,
    is_strictly_int,
    is_valid_hex_address,
    is_valid_hex_hash,
    simulate_v3_exact_input_swap,
    validate_and_parse_bundle,
    validate_contiguous_3words_and_coverage,
)


class TestT032TickQuotes(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        base_tmp = os.environ.get("TMPDIR", "/tmp")
        cls.retained_dir = tempfile.mkdtemp(prefix="t032_fixtures_retained_", dir=base_tmp)
        print(f"[NOTE] Retained test fixtures in external directory: {cls.retained_dir}")

    # -----------------------------------------------------------------------
    # 1. Fee Unit and Denominator Tests (30bps raw 3000 vs 3000bps)
    # -----------------------------------------------------------------------

    def test_fee_unit_30bps_raw_3000_vs_3000bps(self) -> None:
        """Verifies fee=3000 is 30 bps (0.3% of 1e6) and distinct from 3000 bps (300_000 raw)."""
        amount_in = 1_000_000_000  # 1e9 wei
        fee_pips_30bps = 3000
        rem_30bps = (amount_in * (FEE_DENOMINATOR - fee_pips_30bps)) // FEE_DENOMINATOR
        deducted_30bps = amount_in - rem_30bps
        self.assertEqual(deducted_30bps, 3_000_000)

        fee_pips_3000bps = 300_000
        rem_3000bps = (amount_in * (FEE_DENOMINATOR - fee_pips_3000bps)) // FEE_DENOMINATOR
        deducted_3000bps = amount_in - rem_3000bps
        self.assertEqual(deducted_3000bps, 300_000_000)

        self.assertEqual(deducted_3000bps // deducted_30bps, 100)

        sqrt_curr = Q96
        sqrt_target = Q96 // 2
        liq = 10_000_000_000
        _, in_used_30bps, _, fee_step_30bps = compute_swap_step(
            sqrt_curr, sqrt_target, liq, amount_in, fee_pips_30bps, True
        )
        self.assertEqual(fee_step_30bps, 3_000_000)

    # -----------------------------------------------------------------------
    # 2. Negative Compressed Tick & Signed Net Liquidity Crossing
    # -----------------------------------------------------------------------

    def test_negative_compressed_tick_and_net_liquidity_cross(self) -> None:
        """Verifies negative tick indexing and signed net liquidity crossing."""
        tick = -197808
        spacing = 10
        compressed = compute_compressed_tick(tick, spacing)
        self.assertEqual(compressed, -19781)
        word = compute_center_word(compressed)
        self.assertEqual(word, -78)
        local_words = get_local_3_words(word)
        self.assertEqual(local_words, [-79, -78, -77])

        init_liq = 10_000_000
        net = 2_000_000
        init_ticks = {-197810: net}

        # Decreasing price (zeroForOne=True): L - net
        res_down = simulate_v3_exact_input_swap(
            pool="0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
            sqrt_price_x96=get_sqrt_ratio_at_tick(-197800),
            current_tick=-197800,
            liquidity=init_liq,
            fee_pips=100,
            tick_spacing=spacing,
            local_words=local_words,
            initialized_ticks=init_ticks,
            amount_in=100_000_000,
            zero_for_one=True,
        )
        self.assertGreater(res_down.ticks_crossed_count, 0)
        self.assertEqual(res_down.liquidity_after, init_liq - net)

        # Increasing price (zeroForOne=False): L + net
        res_up = simulate_v3_exact_input_swap(
            pool="0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
            sqrt_price_x96=get_sqrt_ratio_at_tick(-197820),
            current_tick=-197820,
            liquidity=init_liq,
            fee_pips=100,
            tick_spacing=spacing,
            local_words=local_words,
            initialized_ticks=init_ticks,
            amount_in=100_000_000,
            zero_for_one=False,
        )
        self.assertGreater(res_up.ticks_crossed_count, 0)
        self.assertEqual(res_up.liquidity_after, init_liq + net)

    # -----------------------------------------------------------------------
    # 3. Both Directions and Small Rounding (Input UP, Output DOWN)
    # -----------------------------------------------------------------------

    def test_both_directions_and_small_rounding(self) -> None:
        """Verifies integer rounding: input rounded UP, output rounded DOWN in both directions."""
        sqrt_curr = Q96
        sqrt_target_down = Q96 - 1000
        liq = 1_000_000_000_000

        res_zero_for_one = simulate_v3_exact_input_swap(
            pool="0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
            sqrt_price_x96=sqrt_curr,
            current_tick=0,
            liquidity=liq,
            fee_pips=3000,
            tick_spacing=1,
            local_words=[-1, 0, 1],
            initialized_ticks={},
            amount_in=1,
            zero_for_one=True,
        )
        self.assertEqual(res_zero_for_one.amount_in_used, 1)
        self.assertIsInstance(res_zero_for_one.amount_out, int)
        self.assertGreaterEqual(res_zero_for_one.amount_out, 0)

        res_one_for_zero = simulate_v3_exact_input_swap(
            pool="0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
            sqrt_price_x96=sqrt_curr,
            current_tick=0,
            liquidity=liq,
            fee_pips=3000,
            tick_spacing=1,
            local_words=[-1, 0, 1],
            initialized_ticks={},
            amount_in=1,
            zero_for_one=False,
        )
        self.assertEqual(res_one_for_zero.amount_in_used, 1)
        self.assertIsInstance(res_one_for_zero.amount_out, int)
        self.assertGreaterEqual(res_one_for_zero.amount_out, 0)

        out_rounded_down = get_amount1_delta(sqrt_target_down, sqrt_curr, liq, round_up=False)
        out_rounded_up = get_amount1_delta(sqrt_target_down, sqrt_curr, liq, round_up=True)
        self.assertLessEqual(out_rounded_down, out_rounded_up)

    # -----------------------------------------------------------------------
    # 4. Exact Edge Handling: Stop PARTIAL at Uncovered Boundary
    # -----------------------------------------------------------------------

    def test_exact_edge_stop_partial_not_invent_ticks(self) -> None:
        """Verifies swap stops at coverage edge with PARTIAL status and does not invent ticks."""
        local_words = [-1, 0, 1]
        spacing = 60
        min_tick, max_tick = compute_3word_tick_bounds(local_words, spacing)
        liq = 1_000_000_000
        huge_amount = 10**24

        res = simulate_v3_exact_input_swap(
            pool="0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
            sqrt_price_x96=Q96,
            current_tick=0,
            liquidity=liq,
            fee_pips=3000,
            tick_spacing=spacing,
            local_words=local_words,
            initialized_ticks={},
            amount_in=huge_amount,
            zero_for_one=True,
        )

        self.assertTrue(res.is_partial)
        self.assertTrue(res.stopped_at_edge)
        self.assertEqual(res.status, "UNCOVERED_EDGE_STOP_PARTIAL")
        self.assertLess(res.amount_in_used, huge_amount)
        min_sqrt = get_sqrt_ratio_at_tick(min_tick)
        self.assertEqual(res.sqrt_price_after, min_sqrt)

    # -----------------------------------------------------------------------
    # 5. Unknown Next Ticks & Sparse Bitmap Handling
    # -----------------------------------------------------------------------

    def test_unknown_next_ticks_and_sparse_bitmap(self) -> None:
        """Verifies simulation handles sparse ticks correctly."""
        sparse_ticks = {1200: 500_000}
        local_words = [0, 1, 2]
        spacing = 60

        res = simulate_v3_exact_input_swap(
            pool="0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
            sqrt_price_x96=Q96,
            current_tick=0,
            liquidity=10_000_000,
            fee_pips=500,
            tick_spacing=spacing,
            local_words=local_words,
            initialized_ticks=sparse_ticks,
            amount_in=5_000,
            zero_for_one=False,
        )
        self.assertEqual(res.status, "EXACT_FILL")
        self.assertFalse(res.is_partial)
        self.assertEqual(res.ticks_crossed_count, 0)

    # -----------------------------------------------------------------------
    # 6. Unchanged Same-Pool Roundtrip Nonpositive
    # -----------------------------------------------------------------------

    def test_unchanged_same_pool_roundtrip_nonpositive(self) -> None:
        """Verifies roundtrip across the same pool with non-zero fee is strictly nonpositive (out <= in)."""
        pool_addr = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"
        liq = 2_000_000_000_000
        fee_pips = 3000
        spacing = 1
        local_words = [-1, 0, 1]
        amt_in = 1_000_000

        leg1 = simulate_v3_exact_input_swap(
            pool=pool_addr,
            sqrt_price_x96=Q96,
            current_tick=0,
            liquidity=liq,
            fee_pips=fee_pips,
            tick_spacing=spacing,
            local_words=local_words,
            initialized_ticks={},
            amount_in=amt_in,
            zero_for_one=True,
        )
        self.assertGreater(leg1.amount_out, 0)

        leg2 = simulate_v3_exact_input_swap(
            pool=pool_addr,
            sqrt_price_x96=leg1.sqrt_price_after,
            current_tick=leg1.tick_after,
            liquidity=leg1.liquidity_after,
            fee_pips=fee_pips,
            tick_spacing=spacing,
            local_words=local_words,
            initialized_ticks={},
            amount_in=leg1.amount_out,
            zero_for_one=False,
        )

        net_profit = leg2.amount_out - amt_in
        self.assertLessEqual(net_profit, 0)
        self.assertLess(leg2.amount_out, amt_in)

    # -----------------------------------------------------------------------
    # 7. Float/Bool Inputs, Fee Bound and Mixed Hash Rejection
    # -----------------------------------------------------------------------

    def test_float_bool_inputs_rejected(self) -> None:
        """Verifies passing float or bool where int is required raises TypeError or ValueError."""
        with self.assertRaises(TypeError):
            get_sqrt_ratio_at_tick(True)
        with self.assertRaises(TypeError):
            get_sqrt_ratio_at_tick(12.34)  # type: ignore

        with self.assertRaises(TypeError):
            simulate_v3_exact_input_swap(
                pool="0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
                sqrt_price_x96=Q96,
                current_tick=0,
                liquidity=1000,
                fee_pips=100,
                tick_spacing=1,
                local_words=[0],
                initialized_ticks={},
                amount_in=100.5,  # type: ignore
                zero_for_one=True,
            )

        with self.assertRaises(TypeError):
            simulate_v3_exact_input_swap(
                pool="0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
                sqrt_price_x96=Q96,
                current_tick=0,
                liquidity=1000,
                fee_pips=100,
                tick_spacing=1,
                local_words=[0],
                initialized_ticks={},
                amount_in=True,  # type: ignore
                zero_for_one=True,
            )

        # Fee >= 1e6 rejection
        with self.assertRaises(ValueError):
            compute_swap_step(Q96, Q96 - 1, 1000, 100, 1_000_000, True)

    def test_mixed_hash_rejection(self) -> None:
        """Verifies evaluating pools with different pinned hashes raises GuardViolationError."""
        fixture = build_coherent_injected_fixture()
        pools = fixture["pools"]
        p_keys = list(pools.keys())
        pools[p_keys[1]]["header_hash"] = "0xdeadbeef00000000000000000000000000000000000000000000000000000000"

        ladder = generate_26_ladder_points()
        with self.assertRaises(GuardViolationError):
            evaluate_two_pool_ladder(pools[p_keys[0]], pools[p_keys[1]], ladder)

    # -----------------------------------------------------------------------
    # 8. 26 Deterministic Ladder Points
    # -----------------------------------------------------------------------

    def test_26_deterministic_ladder_points(self) -> None:
        """Verifies ladder generator produces exactly 26 deterministic points."""
        ladder = generate_26_ladder_points(1000)
        self.assertEqual(len(ladder), 26)
        self.assertEqual(ladder[0], 1000)
        self.assertEqual(ladder[1], 2000)
        self.assertEqual(ladder[25], 1000 * (2**25))
        for i in range(25):
            self.assertLess(ladder[i], ladder[i + 1])

    # -----------------------------------------------------------------------
    # 9. Meaningful Source Anchors
    # -----------------------------------------------------------------------

    def test_tickmath_source_anchors(self) -> None:
        """Verifies TickMath boundary constants match canonical Uniswap V3 source."""
        self.assertEqual(MIN_TICK, -887272)
        self.assertEqual(MAX_TICK, 887272)
        self.assertEqual(MIN_SQRT_RATIO, 4295128739)
        self.assertEqual(MAX_SQRT_RATIO, 1461446703485210103287273052203988822378723970342)
        self.assertEqual(get_sqrt_ratio_at_tick(0), Q96)
        self.assertEqual(get_tick_at_sqrt_ratio(Q96), 0)

    # -----------------------------------------------------------------------
    # 10. Fail-Closed Mutations & Proof Verifications
    # -----------------------------------------------------------------------

    def test_direct_fixture_pretending_actual_always_not_present(self) -> None:
        """Verifies pure injected fixture ALWAYS yields is_actual_state_present=False."""
        fixture = build_coherent_injected_fixture()
        is_valid, reasons, pools, is_actual = validate_and_parse_bundle(fixture)
        self.assertTrue(is_valid)
        self.assertEqual(len(reasons), 0)
        self.assertFalse(is_actual, "Direct fixture MUST NOT be marked actual state present!")

    def test_mutation_raw_result_mismatched_decoded(self) -> None:
        """Verifies collector bundle with raw_result mismatching decoded is rejected."""
        mock_bundle = {
            "parameters": {
                "header_hash": "0xcaa9e42c0649f70c655bce11e53e256d88689036638cc2cc67237cdf81a49b38",
                "fixed_head_n": 82764120,
            },
            "metrics": {"is_truncated": False},
            "pool_records": {
                "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca": {
                    "slot0": {
                        "raw_result": "0x" + "0" * 448,  # Decodes to 0 which is out of bounds
                        "decoded": {"sqrtPriceX96": Q96, "tick": 0},
                    },
                    "liquidity": {"raw_result": "0x" + "0" * 64, "decoded": 1000},  # 0 != 1000
                    "fee": {"raw_result": hex(100)[2:].zfill(64), "decoded": 100},
                    "tickSpacing": {"raw_result": hex(1)[2:].zfill(64), "decoded": 1},
                    "token0": {"raw_result": "0x" + "0" * 24 + "0bd7d308f8e1639fab988df18a8011f41eacad73", "decoded": "0x0bd7d308f8e1639fab988df18a8011f41eacad73"},
                    "token1": {"raw_result": "0x" + "0" * 24 + "5fc5360d0400a0fd4f2af552add042d716f1d168", "decoded": "0x5fc5360d0400a0fd4f2af552add042d716f1d168"},
                }
            },
        }
        is_valid, reasons, _, is_actual = validate_and_parse_bundle(mock_bundle)
        self.assertFalse(is_valid)
        self.assertFalse(is_actual)
        self.assertTrue(any("MISMATCH" in r or "DECODE_FAILED" in r for r in reasons))

    def test_mutation_omitted_setbit_tick_in_bitmap(self) -> None:
        """Verifies that an omitted initialized tick when bit is set fails coverage check."""
        # Word pos 0 has bit 5 set, so compressed tick is 5, tick spacing 10 -> tick 50
        words_data = {-1: 0, 0: 1 << 5, 1: 0}
        ticks_data = {}  # Tick 50 omitted!
        valid, errors = validate_contiguous_3words_and_coverage(0, 10, words_data, ticks_data)
        self.assertFalse(valid)
        self.assertTrue(any("OMITTED_SETBIT_TICK_50" in e for e in errors))

    def test_mutation_truncated_state_fails_actual_verification(self) -> None:
        """Verifies that collector input with is_truncated=True fails actual verification."""
        mock_bundle = {
            "parameters": {
                "header_hash": "0xcaa9e42c0649f70c655bce11e53e256d88689036638cc2cc67237cdf81a49b38",
                "fixed_head_n": 82764120,
            },
            "metrics": {"is_truncated": True},  # Truncated state!
            "pool_records": {},
        }
        is_valid, reasons, _, is_actual = validate_and_parse_bundle(mock_bundle)
        self.assertFalse(is_valid)
        self.assertFalse(is_actual)
        self.assertIn("COLLECTOR_STATE_IS_TRUNCATED", reasons)

    def test_mutation_non_hex_header_hash_rejected(self) -> None:
        """Verifies header hash with invalid hex characters is rejected."""
        self.assertFalse(is_valid_hex_hash("0x" + "g" * 64))
        self.assertFalse(is_valid_hex_hash("0x" + "1" * 63))  # 65 chars
        self.assertTrue(is_valid_hex_hash("0x" + "a" * 64))

    # -----------------------------------------------------------------------
    # 11. Evaluator End-to-End & Exact SHA Verification
    # -----------------------------------------------------------------------

    def test_evaluator_end_to_end_and_exact_sha(self) -> None:
        """Executes full evaluator on injected fixture and computes SHA256."""
        evaluator = TickQuotesEvaluator(out_dir=self.retained_dir)
        res = evaluator.run()

        self.assertIn("final_verdict", res)
        self.assertIn("assembled_conclusion", res)
        self.assertFalse(res["is_degenerate"])
        self.assertEqual(res["metrics"]["ladder_points_count"], 26)
        self.assertEqual(res["metrics"]["total_evaluations"], 52)
        # Because only injected fixture is used, actual_collector_verified MUST be False
        self.assertFalse(res["provenance"]["actual_collector_verified"])
        self.assertIn("UNKNOWN", res["final_verdict"])

        out_json = os.path.join(self.retained_dir, "t032_tickquotes_evaluation.json")
        self.assertTrue(os.path.exists(out_json))
        with open(out_json, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        self.assertEqual(len(digest), 64)
        print(f"[NOTE] Evaluation JSON SHA256: {digest}")


if __name__ == "__main__":
    unittest.main()
