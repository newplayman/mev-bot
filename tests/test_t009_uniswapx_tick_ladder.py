#!/usr/bin/env python3
"""
tests/test_t009_uniswapx_tick_ladder.py

T009 UniswapX Multi-Tick Ladder 完整单元测试与集成测试套件。
涵盖：
1. 数学模块 SHA256 与精度属性测试；
2. 静态 RPC 计划生成器与 EIP-1898 规范校验；
3. EVM ABI 解码与严格 padding 校验；
4. Multi-Tick 跨步、流动性更新符号、边界与覆盖性定理；
5. 判据动态拼装与 DEGENERATE 退化检测；
6. 真实快照（primary_fresh_tick_snapshot.json）回测执行。
"""
from __future__ import annotations

import copy
import json
import os
import unittest

from tools.chain_census.t009_uniswapx_tick_ladder import (
    EXPECTED_SWAPMATH_SHA256,
    EXPECTED_TICKMATH_SHA256,
    PoolState,
    QuoteResult,
    Slot0State,
    TickInfo,
    decode_slot0,
    decode_tick_info,
    evaluate_order_against_pool_quote,
    execute_v3_multi_tick_exact_input_quote,
    find_next_initialized_tick_in_bitmap,
    parse_snapshot_to_pools,
    validate_strict_bool_padding,
    verify_math_source_shas,
)
from tools.chain_census.t009_uniswapx_tick_ladder_rpc_plan import (
    SEL_SLOT0,
    SEL_TICK_BITMAP,
    SEL_TICKS,
    build_eth_call_request,
    compute_compressed_tick,
    compute_word_pos_and_bit_pos,
    decode_initialized_ticks_from_words,
    encode_int256_word,
    generate_baseline_getters_plan,
    generate_bitmap_words_plan,
    generate_ticks_plan,
    select_closest_ticks,
)
from tools.shadow.amm_math.swapmath import compute_swap_step, get_amount0_delta, get_amount1_delta
from tools.shadow.amm_math.tickmath import (
    MAX_SQRT_RATIO,
    MAX_TICK,
    MIN_SQRT_RATIO,
    MIN_TICK,
    Q96,
    get_sqrt_ratio_at_tick,
    get_tick_at_sqrt_ratio,
)


class TestT009MathAndIntegrity(unittest.TestCase):
    def test_math_sources_sha256(self):
        sha_res = verify_math_source_shas(".")
        self.assertTrue(sha_res["swapmath_sha256_match"], f"swapmath sha mismatch: {sha_res}")
        self.assertTrue(sha_res["tickmath_sha256_match"], f"tickmath sha mismatch: {sha_res}")
        self.assertTrue(sha_res["all_math_sha256_verified"])

    def test_tick_math_constants_and_roundtrip(self):
        self.assertEqual(get_sqrt_ratio_at_tick(0), Q96)
        self.assertEqual(get_sqrt_ratio_at_tick(MIN_TICK), MIN_SQRT_RATIO)
        self.assertLessEqual(get_sqrt_ratio_at_tick(MAX_TICK), MAX_SQRT_RATIO)

        # 抽样测试 tick 与 sqrt_ratio 双向一致性
        for t in [-50000, -297261, -67193, -1, 0, 1, 67193, 297261]:
            sqrt_p = get_sqrt_ratio_at_tick(t)
            recovered = get_tick_at_sqrt_ratio(sqrt_p)
            self.assertEqual(recovered, t, f"Tick roundtrip failed for tick={t}")

    def test_strict_bool_padding(self):
        valid_false = b"\x00" * 32
        valid_true = b"\x00" * 31 + b"\x01"
        invalid_val = b"\x00" * 31 + b"\x02"
        corrupted_padding = b"\x01" + b"\x00" * 31

        self.assertTrue(validate_strict_bool_padding(valid_false))
        self.assertTrue(validate_strict_bool_padding(valid_true))
        self.assertFalse(validate_strict_bool_padding(invalid_val))
        self.assertFalse(validate_strict_bool_padding(corrupted_padding))


class TestT009RPCPlanGenerator(unittest.TestCase):
    def test_encode_int256_negative_and_positive(self):
        # -1 编码为全 FF
        enc_neg1 = encode_int256_word(-1)
        self.assertEqual(enc_neg1, "f" * 64)
        # -6 编码
        enc_neg6 = encode_int256_word(-6)
        self.assertTrue(enc_neg6.startswith("ffffffff"))
        self.assertTrue(enc_neg6.endswith("fa"))
        # 100 编码
        enc_pos100 = encode_int256_word(100)
        self.assertEqual(enc_pos100, "0" * 62 + "64")

    def test_compressed_tick_floor_division(self):
        # 负数必须严格 floor 除法，不能截断（truncate）
        # -300 // 200 == -2
        self.assertEqual(compute_compressed_tick(-300, 200), -2)
        # -297261 // 200 == -1487
        self.assertEqual(compute_compressed_tick(-297261, 200), -1487)
        # 300 // 200 == 1
        self.assertEqual(compute_compressed_tick(300, 200), 1)

    def test_bitmap_3words_generation(self):
        # compressed = -1487 -> wordPos = -1487 >> 8 = -6
        compressed = compute_compressed_tick(-297261, 200)
        word_pos, bit_pos = compute_word_pos_and_bit_pos(compressed)
        self.assertEqual(word_pos, -6)
        self.assertEqual(bit_pos, 49)

        block_tag = {"blockHash": "0x" + "a" * 64}
        reqs, words = generate_bitmap_words_plan("0x4b0c312ffbb068f6a0bea128759e35d94b94d0e1", -297261, 200, block_tag)
        self.assertEqual(words, [-7, -6, -5])
        self.assertEqual(len(reqs), 3)
        for r in reqs:
            self.assertEqual(r["params"][1], block_tag)
            self.assertTrue(r["params"][0]["data"].startswith(SEL_TICK_BITMAP))

    def test_closest_ticks_selection(self):
        all_ticks = [-300, -200, -100, 0, 100, 200, 300, 400]
        down, up = select_closest_ticks(all_ticks, current_tick=50, max_down=3, max_up=3)
        # down: <= 50, 取最大（最近）的 3 个: [0, -100, -200]
        self.assertEqual(down, [0, -100, -200])
        # up: > 50, 取最小（最近）的 3 个: [100, 200, 300]
        self.assertEqual(up, [100, 200, 300])


class TestT009ABIDecoding(unittest.TestCase):
    def test_decode_slot0_canonical_7words(self):
        # 构造标准的 7-word slot0
        w0 = (1000).to_bytes(32, "big")  # sqrtPrice
        w1 = ((-500) & ((1 << 256) - 1)).to_bytes(32, "big")  # tick
        w2 = (1).to_bytes(32, "big")  # obsIndex
        w3 = (2).to_bytes(32, "big")  # obsCard
        w4 = (3).to_bytes(32, "big")  # obsCardNext
        w5 = (0).to_bytes(32, "big")  # feeProtocol
        w6 = (b"\x00" * 31) + b"\x01"  # unlocked = True (严格 padding)

        raw_hex = "0x" + (w0 + w1 + w2 + w3 + w4 + w5 + w6).hex()
        slot0 = decode_slot0(raw_hex)
        self.assertTrue(slot0.is_canonical_v3_7words)
        self.assertEqual(slot0.protocol_variant, "CANONICAL_V3")
        self.assertEqual(slot0.sqrt_price_x96, 1000)
        self.assertEqual(slot0.tick, -500)
        self.assertTrue(slot0.unlocked)

    def test_decode_slot0_corrupt_padding_raises(self):
        w0 = (1000).to_bytes(32, "big")
        w1 = ((-500) & ((1 << 256) - 1)).to_bytes(32, "big")
        w2 = (1).to_bytes(32, "big")
        w3 = (2).to_bytes(32, "big")
        w4 = (3).to_bytes(32, "big")
        w5 = (0).to_bytes(32, "big")
        w6 = (b"\x01" * 31) + b"\x01"  # 损坏的 padding
        raw_hex = "0x" + (w0 + w1 + w2 + w3 + w4 + w5 + w6).hex()
        with self.assertRaises(ValueError):
            decode_slot0(raw_hex)

    def test_decode_slot0_sixword_alternative(self):
        words = [(i + 1).to_bytes(32, "big") for i in range(6)]
        raw_hex = "0x" + b"".join(words).hex()
        slot0 = decode_slot0(raw_hex)
        self.assertFalse(slot0.is_canonical_v3_7words)
        self.assertEqual(slot0.protocol_variant, "SIX_WORD_ALTERNATIVE")
        self.assertIsNone(slot0.unlocked)


class TestT009TickLadderExecution(unittest.TestCase):
    def setUp(self):
        # 构造测试池环境：tickSpacing = 10, fee = 3000
        # tick 范围在 0 附近
        self.slot0 = Slot0State(
            sqrt_price_x96=Q96,
            tick=0,
            observation_index=1,
            observation_cardinality=1,
            observation_cardinality_next=1,
            fee_protocol=0,
            unlocked=True,
            num_words=7,
            is_canonical_v3_7words=True,
            protocol_variant="CANONICAL_V3",
        )
        self.pool = PoolState(
            address="0x" + "1" * 40,
            token0="0x" + "2" * 40,
            token1="0x" + "3" * 40,
            fee=3000,
            tick_spacing=10,
            liquidity=100_000_000_000,
            slot0=self.slot0,
            bitmap_words={
                # word 0: 覆盖 compressed [0, 255] (raw [0, 2550])
                # bit 1 (raw 10) 置 1, bit 5 (raw 50) 置 1
                0: (1 << 1) | (1 << 5),
                # word -1: 覆盖 compressed [-256, -1] (raw [-2560, -10])
                # bit 255 (raw -10) 置 1
                -1: (1 << 255),
            },
            ticks={
                10: TickInfo(10, 10_000_000, 10_000_000, 0, 0, 0, 0, 0, True, 8),
                50: TickInfo(50, 15_000_000, 15_000_000, 0, 0, 0, 0, 0, True, 8),
                -10: TickInfo(-10, 20_000_000, -20_000_000, 0, 0, 0, 0, 0, True, 8),
            },
        )

    def test_fee_exceeding_1e6_is_invalid(self):
        pool_bad_fee = copy.deepcopy(self.pool)
        pool_bad_fee.fee = 1_000_000
        res = execute_v3_multi_tick_exact_input_quote(pool_bad_fee, amount_in=1000, zero_for_one=True)
        self.assertEqual(res.status, "INVALID_PREREQ")
        self.assertIn("INVALID_FEE_PMAX", res.unknown_partial_reason)

    def test_token_alias_is_invalid(self):
        pool_bad_tokens = copy.deepcopy(self.pool)
        pool_bad_tokens.token1 = pool_bad_tokens.token0
        res = execute_v3_multi_tick_exact_input_quote(pool_bad_tokens, amount_in=1000, zero_for_one=True)
        self.assertEqual(res.status, "INVALID_PREREQ")
        self.assertEqual(res.unknown_partial_reason, "IDENTICAL_TOKENS_ALIAS")

    def test_crossing_tick_zero_for_one_subtracts_liquidity_net(self):
        # zeroForOne: 价格向下，tick 减小
        # 从 tick 0 开始，向下会穿过 tick -10
        # tick -10 的 net 为 -20,000,000
        # 根据规则：L_new = L - liquidityNet = L - (-20_000_000) = L + 20_000_000
        res = execute_v3_multi_tick_exact_input_quote(
            self.pool,
            amount_in=100_000_000,  # 足够大以穿过 tick -10
            zero_for_one=True,
        )
        # 检查是否跨过了 -10
        if -10 in res.ticks_crossed:
            trace = [t for t in res.step_traces if t.tick_crossed == -10][0]
            # 验证 L_new = L_before - net
            expected_after = trace.liquidity_before - (-20_000_000)
            self.assertEqual(trace.liquidity_after, expected_after)

    def test_crossing_tick_one_for_zero_adds_liquidity_net(self):
        # oneForZero: 价格向上，tick 增大
        # 从 tick 0 开始，向上会穿过 tick 10
        # tick 10 的 net 为 10,000,000
        # 根据规则：L_new = L + liquidityNet = L + 10_000_000
        res = execute_v3_multi_tick_exact_input_quote(
            self.pool,
            amount_in=100_000_000,
            zero_for_one=False,
        )
        if 10 in res.ticks_crossed:
            trace = [t for t in res.step_traces if t.tick_crossed == 10][0]
            expected_after = trace.liquidity_before + 10_000_000
            self.assertEqual(trace.liquidity_after, expected_after)

    def test_phantom_tick_liquidity_gross_zero_aborts(self):
        # 将 tick 10 的 gross 设为 0
        pool_phantom = copy.deepcopy(self.pool)
        pool_phantom.ticks[10].liquidity_gross = 0
        res = execute_v3_multi_tick_exact_input_quote(
            pool_phantom,
            amount_in=100_000_000,
            zero_for_one=False,
        )
        self.assertEqual(res.status, "INVALID_PREREQ")
        self.assertIn("INVALID_PHANTOM_TICK", res.unknown_partial_reason)

    def test_missing_bitmap_coverage_yields_unknown_partial(self):
        # 移除 word -1 的 bitmap 覆盖
        pool_missing_bmp = copy.deepcopy(self.pool)
        del pool_missing_bmp.bitmap_words[-1]
        res = execute_v3_multi_tick_exact_input_quote(
            pool_missing_bmp,
            amount_in=100_000_000,
            zero_for_one=True,
        )
        self.assertEqual(res.status, "UNKNOWN_PARTIAL")
        self.assertIn("BITMAP_WORD_COVERAGE_MISSING", res.unknown_partial_reason)
        # 绝不能谎报 remaining == 0
        self.assertGreater(res.amount_in_remaining, 0)
        self.assertFalse(res.allfullinput_consumed_proof)

    def test_verdict_dynamic_and_degenerate(self):
        # 正常充足判定
        mock_quote = QuoteResult(
            status="COMPLETED",
            zero_for_one=True,
            amount_in_total=1000,
            amount_in_used=1000,
            amount_in_remaining=0,
            total_amount_out=1500,
            total_fee_amount=3,
            start_sqrt_price=Q96,
            final_sqrt_price=Q96 - 100,
            start_tick=0,
            final_tick=-1,
            final_liquidity=10000,
            steps_count=1,
            ticks_crossed=[],
            step_traces=[],
            allfullinput_consumed_proof=True,
        )
        eval_res = evaluate_order_against_pool_quote("0xhash1", mock_quote, min_required_amount=1200)
        self.assertEqual(eval_res["verdict_status"], "SUFFICIENT")
        self.assertEqual(eval_res["remainder"], 300)
        self.assertFalse(eval_res["is_degenerate"])

        # 正常不足判定
        eval_res2 = evaluate_order_against_pool_quote("0xhash1", mock_quote, min_required_amount=1600)
        self.assertEqual(eval_res2["verdict_status"], "DEFICIT")
        self.assertEqual(eval_res2["remainder"], -100)

        # 退化判定（req_amt <= 0）
        eval_degen = evaluate_order_against_pool_quote("0xhash1", mock_quote, min_required_amount=0)
        self.assertEqual(eval_degen["verdict_status"], "DEGENERATE")
        self.assertTrue(eval_degen["is_degenerate"])
        self.assertIn("DEGENERATE", eval_degen["verdict_detail"])


class TestT009LiveSnapshotIntegration(unittest.TestCase):
    def test_parse_and_evaluate_snapshot(self):
        snap_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxtickladder/primary_fresh_tick_snapshot.json"
        meta_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxtickladder/primary_fresh_tick_snapshot_metadata.json"
        if not os.path.exists(snap_path) or not os.path.exists(meta_path):
            self.skipTest("Snapshot files not found")

        pools = parse_snapshot_to_pools(snap_path, meta_path)
        self.assertGreater(len(pools), 0)

        # 检查池子 0x4b0c312ffbb068f6a0bea128759e35d94b94d0e1
        p_addr = "0x4b0c312ffbb068f6a0bea128759e35d94b94d0e1"
        self.assertIn(p_addr, pools)
        p = pools[p_addr]
        self.assertTrue(p.slot0.is_canonical_v3_7words)
        self.assertEqual(len(p.bitmap_words), 3)
        self.assertEqual(len(p.ticks), 6)

        # 检查 6-word alternative protocol 池子 0x3986840e83e64c113b4ebeeed6b3223528e06ed9
        p6_addr = "0x3986840e83e64c113b4ebeeed6b3223528e06ed9"
        self.assertIn(p6_addr, pools)
        p6 = pools[p6_addr]
        self.assertFalse(p6.slot0.is_canonical_v3_7words)
        self.assertEqual(p6.slot0.protocol_variant, "SIX_WORD_ALTERNATIVE")
        self.assertIsNone(p6.slot0.unlocked)


if __name__ == "__main__":
    unittest.main()
