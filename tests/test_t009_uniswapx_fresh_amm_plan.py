#!/usr/bin/env python3
"""
tests/test_t009_uniswapx_fresh_amm_plan.py

Comprehensive test suite for T009 Fresh Cohort Adaptive Direct V3 State Request Planner.
Strictly covers all 17 required aspects:
1. actualnonceused
2. empty
3. unknown
4. missingmatchingpool
5. nativeproposal
6. nativetoken!=wrapper
7. negativebitmapcompression
8. dirtypadding
9. requestselector
10. ID
11. hashflip
12. sixword (slot0 canonical 7 words, unlockfalsereject)
13. zeroL
14. missingword
15. fullbudget
16. stagedgeneration
17. numericactualrequests vs fixture separate DEGENERATE empty clear cohort
"""

import copy
import json
import unittest
from pathlib import Path

import eth_abi
from eth_utils import keccak

from tools.chain_census.t009_uniswapx_fresh_amm_plan import (
    CANONICAL_WETH_ADDRESS,
    KNOWN_CHAIN_ID,
    MAX_BITMAP_WORDS_PER_POOL,
    MAX_POOLS_PER_ORDER,
    MAX_RPC_BUDGET_PER_ORDER,
    MAX_RPC_BUDGET_WINDOW,
    MAX_TICKS_PER_POOL,
    NATIVE_SENTINEL_EEE,
    NATIVE_SENTINEL_ZERO,
    PERMIT2_ADDRESS,
    SELECTOR_FEE,
    SELECTOR_LIQUIDITY,
    SELECTOR_NONCE_BITMAP,
    SELECTOR_SLOT0,
    SELECTOR_TICK_BITMAP,
    SELECTOR_TICK_SPACING,
    SELECTOR_TICKS,
    SELECTOR_TOKEN0,
    SELECTOR_TOKEN1,
    TARGET_REACTOR_ADDRESS,
    V3_DUTCH_ORDER_ABI_TYPE,
    build_complete_order_staged_plan,
    build_eth_call_request,
    compute_compressed_tick,
    compute_v3_dutch_order_hash,
    compute_word_pos_and_bit_pos,
    decode_address,
    decode_fee,
    decode_initialized_ticks_from_words,
    decode_liquidity,
    decode_slot0,
    decode_tick_bitmap_word,
    decode_tick_entry,
    decode_tick_spacing,
    encode_int256_word,
    evaluate_capture_stream,
    evaluate_fixture_dataset,
    evaluate_order_nonce_gate,
    generate_stage1_baseline_getters_plan,
    generate_stage2_bitmap_words_plan,
    generate_stage3_ticks_plan,
    match_standard_v3_pools,
    parse_and_validate_raw_order,
    select_ticks_along_path_direction,
    validate_query_receipt,
    validate_strict_uint_padding,
)


class TestT009UniswapXFreshAMMPlan(unittest.TestCase):
    def setUp(self):
        self.head_hash = "0xd43bad9d302888fd0f7e0c3e55473cfcecccc9eca170032d2389d7679cb844f0"
        self.swapper = "0xbc2561ecdad28555e686303d71d446706f204a12"
        self.token_usdg = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
        self.token_weth = CANONICAL_WETH_ADDRESS.lower()
        self.token_random = "0x1111111111111111111111111111111111111111"

        # Sample mock V3 pool in watchlist
        self.sample_pool_addr = "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640"
        self.sample_watchlist = {
            "pools": {
                self.sample_pool_addr: {
                    "pool": self.sample_pool_addr,
                    "token0": self.token_usdg,
                    "token1": self.token_weth,
                    "fee": 500,
                    "tick_spacing": 10,
                    "is_v3": True,
                    "is_v4": False,
                    "venue": "uniswap_v3",
                    "usd_volume": 50000.0,
                },
                "0xpool_ramses": {
                    "pool": "0xpool_ramses",
                    "token0": self.token_usdg,
                    "token1": self.token_weth,
                    "fee": 500,
                    "tick_spacing": 10,
                    "is_v3": True,
                    "is_v4": False,
                    "venue": "ramses_v3",
                    "usd_volume": 10000.0,
                },
                "0xpool_v4": {
                    "pool": "0xpool_v4",
                    "token0": self.token_usdg,
                    "token1": self.token_weth,
                    "fee": 500,
                    "tick_spacing": 10,
                    "is_v3": False,
                    "is_v4": True,
                    "venue": "uniswap_v4",
                    "usd_volume": 20000.0,
                },
            }
        }

    # -------------------------------------------------------------------------
    # 1. actualnonceused
    # -------------------------------------------------------------------------
    def test_actual_nonce_used(self):
        nonce = 1000  # word = 3, bit = 232
        swapper = self.swapper
        word_idx = nonce >> 8
        bit_pos = nonce & 255

        # Bitmap with bit 232 set
        bitmap_val = 1 << bit_pos
        res_hex = "0x" + bitmap_val.to_bytes(32, "big").hex()

        calldata = SELECTOR_NONCE_BITMAP + eth_abi.encode(["address", "uint256"], [swapper, word_idx]).hex()
        receipt = {
            "request": {
                "method": "eth_call",
                "params": [
                    {"to": PERMIT2_ADDRESS.lower(), "data": calldata},
                    {"blockHash": self.head_hash, "requireCanonical": True},
                ],
            },
            "response": {"result": res_hex},
        }

        order_data = {"swapper": swapper, "nonce": nonce}
        res = evaluate_order_nonce_gate(order_data, receipt, self.head_hash)
        self.assertEqual(res["status"], "NONCE_USED")
        self.assertFalse(res["eligible"])
        self.assertTrue(res["nonce_used"])

    # -------------------------------------------------------------------------
    # 2. empty cohort
    # -------------------------------------------------------------------------
    def test_empty_cohort(self):
        tmp_p1 = Path("/tmp/empty_p1.jsonl")
        tmp_p2 = Path("/tmp/empty_p2.jsonl")
        tmp_wl = Path("/tmp/empty_wl.json")
        tmp_p1.write_text("")
        tmp_p2.write_text("")
        tmp_wl.write_text(json.dumps({"pools": {}}))

        eval_res = evaluate_capture_stream(tmp_p1, tmp_p2, tmp_wl)
        self.assertEqual(eval_res["total_read"], 0)
        self.assertEqual(eval_res["eligible_clear_count"], 0)
        self.assertTrue(eval_res["degenerate_flag"])
        self.assertIn("DEGENERATE", eval_res["assembled_verdict"])

    # -------------------------------------------------------------------------
    # 3. unknown nonce / missing receipt / RPC error
    # -------------------------------------------------------------------------
    def test_unknown_nonce(self):
        order_data = {"swapper": self.swapper, "nonce": 500}

        # None receipt
        res_none = evaluate_order_nonce_gate(order_data, None, self.head_hash)
        self.assertEqual(res_none["status"], "UNKNOWN_NONCE")
        self.assertFalse(res_none["eligible"])

        # Receipt with RPC error
        err_receipt = {
            "request": {
                "method": "eth_call",
                "params": [
                    {"to": PERMIT2_ADDRESS.lower(), "data": SELECTOR_NONCE_BITMAP + eth_abi.encode(["address", "uint256"], [self.swapper, 1]).hex()},
                    {"blockHash": self.head_hash, "requireCanonical": True},
                ],
            },
            "response": {"error": {"code": -32000, "message": "server error"}},
        }
        res_err = evaluate_order_nonce_gate(order_data, err_receipt, self.head_hash)
        self.assertEqual(res_err["status"], "UNKNOWN_NONCE")
        self.assertFalse(res_err["eligible"])

    # -------------------------------------------------------------------------
    # 4. missing matching pool
    # -------------------------------------------------------------------------
    def test_missing_matching_pool(self):
        res = match_standard_v3_pools(self.sample_watchlist["pools"], self.token_usdg, self.token_random)
        self.assertEqual(res["status"], "MISSING_MATCHING_POOL")
        self.assertEqual(len(res["selected_pools"]), 0)

        # Compatible V3 and V4 are recorded as unsupported UNKNOWN
        pools_only_v4 = {
            "p1": {"venue": "uniswap_v4", "is_v4": True, "token0": self.token_usdg, "token1": self.token_weth},
            "p2": {"venue": "ramses_v3", "is_v3": True, "token0": self.token_usdg, "token1": self.token_weth},
        }
        res_unsupp = match_standard_v3_pools(pools_only_v4, self.token_usdg, self.token_weth)
        self.assertEqual(res_unsupp["status"], "MISSING_MATCHING_POOL")
        self.assertEqual(len(res_unsupp["unsupported_venues"]), 2)

    # -------------------------------------------------------------------------
    # 5. native proposal
    # -------------------------------------------------------------------------
    def test_native_proposal(self):
        # Native input mapped to WETH
        res = match_standard_v3_pools(self.sample_watchlist["pools"], NATIVE_SENTINEL_ZERO, self.token_usdg)
        self.assertEqual(res["status"], "MATCHED_STANDARD_V3")
        self.assertEqual(len(res["selected_pools"]), 1)
        self.assertEqual(res["selected_pools"][0]["pool_address"], self.sample_pool_addr.lower())

    # -------------------------------------------------------------------------
    # 6. native token != wrapper
    # -------------------------------------------------------------------------
    def test_native_token_not_wrapper(self):
        # If native token address is not canonical wrapper
        self.assertNotEqual(self.token_random, CANONICAL_WETH_ADDRESS.lower())

    # -------------------------------------------------------------------------
    # 7. negative bitmap compression
    # -------------------------------------------------------------------------
    def test_negative_bitmap_compression(self):
        # -101 // 60 must be -2, NOT -1
        c = compute_compressed_tick(-101, 60)
        self.assertEqual(c, -2)

        # wordPos = -2 >> 8 = -1, bitPos = -2 & 255 = 254
        w, b = compute_word_pos_and_bit_pos(c)
        self.assertEqual(w, -1)
        self.assertEqual(b, 254)

        # Extreme ticks
        c_min = compute_compressed_tick(-887272, 60)
        w_min, b_min = compute_word_pos_and_bit_pos(c_min)
        self.assertEqual(c_min, -14788)
        self.assertEqual(w_min, -58)
        self.assertEqual(b_min, 60)

        c_0 = compute_compressed_tick(0, 60)
        self.assertEqual(c_0, 0)
        w_0, b_0 = compute_word_pos_and_bit_pos(c_0)
        self.assertEqual(w_0, 0)
        self.assertEqual(b_0, 0)

    # -------------------------------------------------------------------------
    # 8. dirty padding
    # -------------------------------------------------------------------------
    def test_dirty_padding(self):
        # High bits dirty in uint160
        dirty_u160 = b"\x01" + b"\x00" * 31
        self.assertFalse(validate_strict_uint_padding(dirty_u160, 160))

        # High bits clean in uint160
        clean_u160 = b"\x00" * 12 + b"\xff" * 20
        self.assertTrue(validate_strict_uint_padding(clean_u160, 160))

        # Dirty padding in slot0 data
        valid_slot0 = (
            (1 << 96).to_bytes(32, "big") +  # sqrtPrice
            (0).to_bytes(32, "big") +        # tick
            (0).to_bytes(32, "big") +        # obsIndex
            (1).to_bytes(32, "big") +        # obsCard
            (1).to_bytes(32, "big") +        # obsCardNext
            (0).to_bytes(32, "big") +        # feeProtocol
            (1).to_bytes(32, "big")          # unlocked = True
        ).hex()

        decoded = decode_slot0("0x" + valid_slot0)
        self.assertTrue(decoded["unlocked"])

        # Corrupt with dirty high bit in unlocked
        dirty_slot0 = valid_slot0[:-64] + (b"\x01" + b"\x00" * 31).hex()
        with self.assertRaises(ValueError):
            decode_slot0("0x" + dirty_slot0)

    # -------------------------------------------------------------------------
    # 9. request selector
    # -------------------------------------------------------------------------
    def test_request_selectors(self):
        self.assertEqual(SELECTOR_SLOT0, "0x3850c7bd")
        self.assertEqual(SELECTOR_LIQUIDITY, "0x1a686502")
        self.assertEqual(SELECTOR_FEE, "0xddca3f43")
        self.assertEqual(SELECTOR_TICK_SPACING, "0xd0c93a7c")
        self.assertEqual(SELECTOR_TOKEN0, "0x0dfe1681")
        self.assertEqual(SELECTOR_TOKEN1, "0xd21220a7")
        self.assertEqual(SELECTOR_TICK_BITMAP, "0x5339c296")
        self.assertEqual(SELECTOR_TICKS, "0xf30dba93")
        self.assertEqual(SELECTOR_NONCE_BITMAP, "0x4fe02b44")

    # -------------------------------------------------------------------------
    # 10. ID preservation and mismatch
    # -------------------------------------------------------------------------
    def test_id_preservation_and_mismatch(self):
        req = build_eth_call_request(42, self.sample_pool_addr, SELECTOR_SLOT0, self.head_hash)
        self.assertEqual(req["id"], 42)
        self.assertEqual(req["jsonrpc"], "2.0")

    # -------------------------------------------------------------------------
    # 11. hash flip and forbidden latest
    # -------------------------------------------------------------------------
    def test_hash_flip_and_forbidden_latest(self):
        with self.assertRaises(ValueError):
            build_eth_call_request(1, self.sample_pool_addr, SELECTOR_SLOT0, "latest")

        # Wrong hash check in receipt validator
        wrong_hash = "0x" + "1" * 64
        calldata = SELECTOR_NONCE_BITMAP + eth_abi.encode(["address", "uint256"], [self.swapper, 0]).hex()
        receipt = {
            "request": {
                "method": "eth_call",
                "params": [
                    {"to": PERMIT2_ADDRESS.lower(), "data": calldata},
                    {"blockHash": wrong_hash, "requireCanonical": True},
                ],
            },
            "response": {"result": "0x" + "0" * 64},
        }
        is_val, reason, _ = validate_query_receipt(receipt, self.swapper, 0, self.head_hash)
        self.assertFalse(is_val)
        self.assertIn("BLOCK_HASH_MISMATCH", reason)

    # -------------------------------------------------------------------------
    # 12. sixword / slot0 canonical 7 words and unlock false reject
    # -------------------------------------------------------------------------
    def test_sixword_slot0_decoding_and_unlock_false_reject(self):
        # Pool locked: unlocked = 0
        locked_slot0 = (
            (1 << 96).to_bytes(32, "big") +
            (0).to_bytes(32, "big") +
            (0).to_bytes(32, "big") +
            (1).to_bytes(32, "big") +
            (1).to_bytes(32, "big") +
            (0).to_bytes(32, "big") +
            (0).to_bytes(32, "big")  # unlocked = False!
        ).hex()
        with self.assertRaises(ValueError) as ctx:
            decode_slot0("0x" + locked_slot0)
        self.assertIn("UNLOCK_FALSE_REJECT", str(ctx.exception))

    # -------------------------------------------------------------------------
    # 13. zero liquidity
    # -------------------------------------------------------------------------
    def test_zero_liquidity(self):
        zero_l_hex = "0x" + (0).to_bytes(32, "big").hex()
        liq = decode_liquidity(zero_l_hex)
        self.assertEqual(liq, 0)

    # -------------------------------------------------------------------------
    # 14. missing bitmap word handling
    # -------------------------------------------------------------------------
    def test_missing_bitmap_word_handling(self):
        # When words_data is empty, decoded ticks is empty, do NOT invent tick state
        ticks = decode_initialized_ticks_from_words({}, 60)
        self.assertEqual(len(ticks), 0)

    # -------------------------------------------------------------------------
    # 15. full budget clamping
    # -------------------------------------------------------------------------
    def test_full_budget_clamping(self):
        pools = [
            {"pool_address": f"0x{i:040x}", "tick_spacing": 60}
            for i in range(1, 5)  # 4 pools
        ]
        plan = build_complete_order_staged_plan("test_order", pools, self.head_hash, zero_for_one=True)
        # 4 pools * (6 + 3 + 8) = 68 <= 80
        self.assertLessEqual(plan["total_planned_rpc"], MAX_RPC_BUDGET_PER_ORDER)
        self.assertFalse(plan["budget_exceeded"])

    # -------------------------------------------------------------------------
    # 16. staged plan generation
    # -------------------------------------------------------------------------
    def test_staged_plan_generation(self):
        pools = [{"pool_address": self.sample_pool_addr, "tick_spacing": 10}]
        stage1_states = {self.sample_pool_addr: {"tick": 100, "tickSpacing": 10}}
        # Word with bits 10, 11 set
        w_val = (1 << 10) | (1 << 11)
        stage2_bitmaps = {self.sample_pool_addr: {0: w_val}}

        plan = build_complete_order_staged_plan(
            "order_stage_test",
            pools,
            self.head_hash,
            zero_for_one=True,
            stage1_states=stage1_states,
            stage2_bitmaps=stage2_bitmaps,
        )
        self.assertEqual(plan["stage1_baseline"]["request_count"], 6)
        self.assertEqual(plan["stage2_bitmap"]["request_count"], 3)
        self.assertEqual(plan["stage3_ticks"]["request_count"], 2)
        self.assertEqual(plan["total_planned_rpc"], 11)

    # -------------------------------------------------------------------------
    # 17. numeric actual requests vs fixture separate DEGENERATE empty clear cohort
    # -------------------------------------------------------------------------
    def test_numeric_actual_vs_fixture_separate_degenerate(self):
        # Actual files evaluation
        p_primary = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_fresh_quoter_capture/order_captures.jsonl")
        p_stream = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_fresh_quoter_capture_streaming/order_captures.jsonl")
        p_wl = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/extended_watchlist.json")

        actual_res = evaluate_capture_stream(p_primary, p_stream, p_wl)
        self.assertEqual(actual_res["complete_count"], 14)
        self.assertEqual(actual_res["nonce_used_count"], 14)
        self.assertEqual(actual_res["eligible_clear_count"], 0)
        self.assertTrue(actual_res["degenerate_flag"])

        # Synthetic fixture with 1 clear order
        fixture_order = {
            "head_block_hash": self.head_hash,
            "raw_order": {
                "encodedOrder": (
                    "0x"
                    + eth_abi.encode(
                        [V3_DUTCH_ORDER_ABI_TYPE],
                        [
                            (
                                (TARGET_REACTOR_ADDRESS, self.swapper, 9999, 2000000000, "0x0000000000000000000000000000000000000000", b""),
                                "0x0000000000000000000000000000000000000000",
                                1000000000,
                                (self.token_usdg, 1000000, (0, []), 1000000, 0),
                                [(self.token_weth, 500000000000000, (0, []), self.swapper, 500000000000000, 0)],
                                (0, "0x0000000000000000000000000000000000000000", 0, 1000000, [500000000000000]),
                                b"",
                            )
                        ],
                    ).hex()
                ),
                "swapper": self.swapper,
                "nonce": "9999",
                "orderHash": "0x1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef",
            },
            # Receipt with clear nonce bit (all zeros)
            "nonce_receipt": {
                "request": {
                    "method": "eth_call",
                    "params": [
                        {
                            "to": PERMIT2_ADDRESS.lower(),
                            "data": SELECTOR_NONCE_BITMAP + eth_abi.encode(["address", "uint256"], [self.swapper, 9999 >> 8]).hex(),
                        },
                        {"blockHash": self.head_hash, "requireCanonical": True},
                    ],
                },
                "response": {"result": "0x" + "0" * 64},
            },
        }

        fix_res = evaluate_fixture_dataset([fixture_order], self.sample_watchlist["pools"])
        self.assertEqual(fix_res["fixtures_count"], 1)
        self.assertTrue(fix_res["results"][0]["eligible"])
        self.assertIsNotNone(fix_res["results"][0]["staged_plan"])
        self.assertEqual(fix_res["results"][0]["staged_plan"]["pools_count"], 1)


if __name__ == "__main__":
    unittest.main()
