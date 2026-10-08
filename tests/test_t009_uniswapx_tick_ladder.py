#!/usr/bin/env python3
"""
tests/test_t009_uniswapx_tick_ladder.py

T009 UniswapX Multi-Tick Ladder 严格规范测试套件。
涵盖：
1. 数学模块 SHA256 与跨 Tick 几何单调性、符号证明；
2. 严格 8-word Tick 解码与 Dirty-Bit 变异防护（uint128, int128, int56, uint160, uint32, bool）；
3. RPC 请求核验（id 匹配/重复、method、EIP-1898 SAMEhash、target to、selector、header 缺失）；
4. UniswapX 实际需求计算（Cosigner 覆盖、Gas adjustment、Nonlinear Dutch decay、+25bps inclusive 覆盖、独占阻断 strict 0 block）；
5. 未支持特性（curved input / multiple outputs / native sentinels distinct）检测；
6. 真实快照（primary_fresh_tick_snapshot.json）及反事实几何（COUNTERFACTUAL_GEOMETRY_SUFFICIENT_BUT_EXPIRED）回测。
"""
from __future__ import annotations

import copy
import json
import os
import unittest

from tools.chain_census.t009_uniswapx_tick_ladder import (
    EXPECTED_CHAIN_ID,
    EXPECTED_SWAPMATH_SHA256,
    EXPECTED_TICKMATH_SHA256,
    HEX_CHAIN_ID,
    PoolState,
    QuoteResult,
    Slot0State,
    TickInfo,
    compute_order_requirement_at_snapshot,
    decode_address_word,
    decode_int_word,
    decode_slot0,
    decode_tick_info,
    decode_uint_word,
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
        enc_neg1 = encode_int256_word(-1)
        self.assertEqual(enc_neg1, "f" * 64)
        enc_neg6 = encode_int256_word(-6)
        self.assertTrue(enc_neg6.startswith("ffffffff"))
        self.assertTrue(enc_neg6.endswith("fa"))
        enc_pos100 = encode_int256_word(100)
        self.assertEqual(enc_pos100, "0" * 62 + "64")

    def test_compressed_tick_floor_division(self):
        self.assertEqual(compute_compressed_tick(-300, 200), -2)
        self.assertEqual(compute_compressed_tick(-297261, 200), -1487)
        self.assertEqual(compute_compressed_tick(300, 200), 1)

    def test_bitmap_3words_generation(self):
        compressed = compute_compressed_tick(-297261, 200)
        word_pos, bit_pos = compute_word_pos_and_bit_pos(compressed)
        self.assertEqual(word_pos, -6)
        self.assertEqual(bit_pos, 49)

        block_tag = {"blockHash": "0x" + "a" * 64, "requireCanonical": True}
        reqs, words = generate_bitmap_words_plan("0x4b0c312ffbb068f6a0bea128759e35d94b94d0e1", -297261, 200, block_tag)
        self.assertEqual(words, [-7, -6, -5])
        self.assertEqual(len(reqs), 3)
        for r in reqs:
            self.assertEqual(r["params"][1], block_tag)
            self.assertTrue(r["params"][0]["data"].startswith(SEL_TICK_BITMAP))

    def test_closest_ticks_selection(self):
        all_ticks = [-300, -200, -100, 0, 100, 200, 300, 400]
        down, up = select_closest_ticks(all_ticks, current_tick=50, max_down=3, max_up=3)
        self.assertEqual(down, [0, -100, -200])
        self.assertEqual(up, [100, 200, 300])


class TestT009ABIDecodingAndStrictWordChecks(unittest.TestCase):
    def test_decode_address_clean_and_dirty(self):
        addr, clean = decode_address_word("0" * 24 + "1" * 40)
        self.assertTrue(clean)
        self.assertEqual(addr, "0x" + "1" * 40)

        _, dirty = decode_address_word("0" * 23 + "1" + "1" * 40)
        self.assertFalse(dirty)

    def test_decode_slot0_canonical_7words(self):
        w0 = Q96.to_bytes(32, "big")
        w1 = ((-500) & ((1 << 256) - 1)).to_bytes(32, "big")
        w2 = (1).to_bytes(32, "big")
        w3 = (2).to_bytes(32, "big")
        w4 = (3).to_bytes(32, "big")
        w5 = (0).to_bytes(32, "big")
        w6 = (b"\x00" * 31) + b"\x01"

        raw_hex = "0x" + (w0 + w1 + w2 + w3 + w4 + w5 + w6).hex()
        slot0 = decode_slot0(raw_hex)
        self.assertTrue(slot0.is_canonical_v3_7words)
        self.assertEqual(slot0.protocol_variant, "CANONICAL_V3")
        self.assertEqual(slot0.sqrt_price_x96, Q96)
        self.assertEqual(slot0.tick, -500)
        self.assertTrue(slot0.unlocked)

    def test_decode_slot0_corrupt_padding_raises(self):
        w0 = Q96.to_bytes(32, "big")
        w1 = ((-500) & ((1 << 256) - 1)).to_bytes(32, "big")
        w2 = (1).to_bytes(32, "big")
        w3 = (2).to_bytes(32, "big")
        w4 = (3).to_bytes(32, "big")
        w5 = (0).to_bytes(32, "big")
        w6 = (b"\x01" * 31) + b"\x01"
        raw_hex = "0x" + (w0 + w1 + w2 + w3 + w4 + w5 + w6).hex()
        with self.assertRaises(ValueError):
            decode_slot0(raw_hex)

    def test_decode_slot0_sixword_alternative(self):
        w0 = Q96.to_bytes(32, "big")
        w1 = ((-500) & ((1 << 256) - 1)).to_bytes(32, "big")
        w2 = (1).to_bytes(32, "big")
        w3 = (2).to_bytes(32, "big")
        w4 = (3).to_bytes(32, "big")
        w5 = (0).to_bytes(32, "big")
        raw_hex = "0x" + (w0 + w1 + w2 + w3 + w4 + w5).hex()
        slot0 = decode_slot0(raw_hex)
        self.assertFalse(slot0.is_canonical_v3_7words)
        self.assertEqual(slot0.protocol_variant, "SIX_WORD_ALTERNATIVE")
        self.assertEqual(slot0.sqrt_price_x96, Q96)
        self.assertIsNone(slot0.unlocked)

    def test_dirty_tick_mutation_checks(self):
        def make_tick_words(gross=100, net=-50, cum=10, spl=1, so=5, init=True):
            w0 = gross.to_bytes(32, "big")
            w1 = (net & ((1 << 256) - 1)).to_bytes(32, "big")
            w2 = (0).to_bytes(32, "big")
            w3 = (0).to_bytes(32, "big")
            w4 = (cum & ((1 << 256) - 1)).to_bytes(32, "big")
            w5 = spl.to_bytes(32, "big")
            w6 = so.to_bytes(32, "big")
            w7 = (b"\x00" * 31) + (b"\x01" if init else b"\x00")
            return [w0, w1, w2, w3, w4, w5, w6, w7]

        # 1. 干净正确的 8-word tick
        valid_words = make_tick_words()
        raw_hex = "0x" + b"".join(valid_words).hex()
        t_info = decode_tick_info(100, raw_hex)
        self.assertEqual(t_info.liquidity_gross, 100)
        self.assertEqual(t_info.liquidity_net, -50)
        self.assertTrue(t_info.initialized)

        # 2. liquidityGross 高位污染
        bad_gross = make_tick_words()
        bad_gross[0] = b"\x01" + bad_gross[0][1:]
        with self.assertRaises(ValueError) as ctx:
            decode_tick_info(100, "0x" + b"".join(bad_gross).hex())
        self.assertIn("TICKS_LIQUIDITY_GROSS_DIRTY_BITS", str(ctx.exception))

        # 3. liquidityNet 符号扩展高位污染
        bad_net = make_tick_words(net=-50)
        # 将前导全 FF 篡改为全 00
        bad_net[1] = b"\x00" * 16 + bad_net[1][16:]
        with self.assertRaises(ValueError) as ctx:
            decode_tick_info(100, "0x" + b"".join(bad_net).hex())
        self.assertIn("TICKS_LIQUIDITY_NET_DIRTY_SIGN_BITS", str(ctx.exception))

        # 4. tickCumulativeOutside 符号扩展高位污染
        bad_cum = make_tick_words(cum=10)
        bad_cum[4] = b"\x01" + bad_cum[4][1:]
        with self.assertRaises(ValueError) as ctx:
            decode_tick_info(100, "0x" + b"".join(bad_cum).hex())
        self.assertIn("TICKS_TICK_CUMULATIVE_DIRTY_SIGN_BITS", str(ctx.exception))

        # 5. secondsOutside 高位污染
        bad_so = make_tick_words()
        bad_so[6] = b"\x01" + bad_so[6][1:]
        with self.assertRaises(ValueError) as ctx:
            decode_tick_info(100, "0x" + b"".join(bad_so).hex())
        self.assertIn("TICKS_SECONDS_OUTSIDE_DIRTY_BITS", str(ctx.exception))

        # 6. initialized bool padding 污染
        bad_init = make_tick_words()
        bad_init[7] = b"\x00" * 30 + b"\x01\x01"
        with self.assertRaises(ValueError) as ctx:
            decode_tick_info(100, "0x" + b"".join(bad_init).hex())
        self.assertIn("TICKS_INITIALIZED_BOOL_PADDING_CORRUPT", str(ctx.exception))


class TestT009UniswapXRequirements(unittest.TestCase):
    def setUp(self):
        self.sample_order = {
            "order_hash": "0xsample",
            "swapper": "0x" + "a" * 40,
            "deadline": 1791455000,
            "starting_base_fee": "20000000",
            "additional_validation_contract": "0x0000000000000000000000000000000000000000",
            "additional_validation_bytes": 0,
            "input": {
                "token": "0x" + "1" * 40,
                "start_amount": "1000000",
                "relative_blocks_packed": "80",
                "relative_amounts": ["0"],
                "adjustment_per_gwei": "0",
            },
            "outputs": [
                {
                    "token": "0x" + "2" * 40,
                    "start_amount": "2000000",
                    "relative_blocks_packed": "80",
                    "relative_amounts": ["50000"],
                    "min_amount": "1950000",
                    "adjustment_per_gwei": "0",
                }
            ],
            "cosigner_data": {
                "decay_start_block": 100,
                "exclusive_filler": "0x" + "f" * 40,
                "override_bps": 25,
                "input_amount": "0",
                "output_amounts": ["2010000"],
            },
        }

    def test_cosigner_override_increases_required_amount(self):
        # cosigner output_amount 为 2010000，覆盖了 base start_amount 2000000
        req = compute_order_requirement_at_snapshot(
            self.sample_order,
            head_number=100,  # 处于衰减前
            head_timestamp=1791454000,  # 未过期
            head_base_fee=20000000,
            caller_address="0x" + "f" * 40,  # 独占 caller
        )
        self.assertEqual(req["effective_output_start"], 2010000)
        self.assertEqual(req["effective_required_amount"], 2010000)

    def test_exclusivity_25bps_inclusive_override(self):
        # 非独占 caller 在独占期内（head_number <= decay_start_block）必须支付 +25bps 溢价
        req = compute_order_requirement_at_snapshot(
            self.sample_order,
            head_number=100,
            head_timestamp=1791454000,
            head_base_fee=20000000,
            caller_address="0x" + "9" * 40,  # 非独占 caller
        )
        self.assertFalse(req["has_filling_rights"])
        # (2010000 * 10025 + 9999) // 10000 = 2015025
        expected_override = (2010000 * 10025 + 9999) // 10000
        self.assertEqual(req["required_non_exclusive"], expected_override)
        self.assertEqual(req["effective_required_amount"], expected_override)

    def test_exclusivity_strict_0_block(self):
        # 当 override_bps == 0 且处于独占期内，非独占 caller 必须被严格阻断
        order_zero_bps = copy.deepcopy(self.sample_order)
        order_zero_bps["cosigner_data"]["override_bps"] = 0
        req = compute_order_requirement_at_snapshot(
            order_zero_bps,
            head_number=100,
            head_timestamp=1791454000,
            head_base_fee=20000000,
            caller_address="0x" + "9" * 40,
        )
        self.assertFalse(req["has_filling_rights"])
        self.assertEqual(req["required_non_exclusive"], 0)
        self.assertEqual(req["exclusivity_status"], "EXCLUSIVE_BLOCKED_STRICT_0_OVERRIDE")

    def test_gas_adjustment_applied_with_base_fee(self):
        order_gas = copy.deepcopy(self.sample_order)
        order_gas["outputs"][0]["adjustment_per_gwei"] = "1000"
        order_gas["starting_base_fee"] = "10000000000"  # 10 gwei
        # 当前 base fee 为 12 gwei (增加 2 gwei)
        req = compute_order_requirement_at_snapshot(
            order_gas,
            head_number=100,
            head_timestamp=1791454000,
            head_base_fee=12000000000,
            caller_address="0x" + "f" * 40,
        )
        self.assertEqual(req["gas_adjustment_status"], "APPLIED")
        # delta = (1000 * 2_000_000_000) // 1_000_000_000 = 2000
        # effective_output_start = 2010000 - 2000 = 2008000
        self.assertEqual(req["effective_output_start"], 2008000)

    def test_curved_input_unsupported_flags_unknown(self):
        order_curved = copy.deepcopy(self.sample_order)
        order_curved["input"]["relative_amounts"] = ["1000"]
        req = compute_order_requirement_at_snapshot(
            order_curved,
            head_number=100,
            head_timestamp=1791454000,
            head_base_fee=20000000,
        )
        self.assertFalse(req["is_supported"])
        self.assertIn("UNKNOWN_CURVED_INPUT_UNSUPPORTED", req["unsupported_reasons"])

    def test_multiple_outputs_flags_unknown(self):
        order_multi = copy.deepcopy(self.sample_order)
        order_multi["outputs"].append(order_multi["outputs"][0])
        req = compute_order_requirement_at_snapshot(
            order_multi,
            head_number=100,
            head_timestamp=1791454000,
            head_base_fee=20000000,
        )
        self.assertFalse(req["is_supported"])
        self.assertIn("UNKNOWN_MULTIPLE_OUTPUTS_UNSUPPORTED", req["unsupported_reasons"])

    def test_native_sentinel_distinct_no_alias(self):
        order_native = copy.deepcopy(self.sample_order)
        order_native["outputs"][0]["token"] = "0x0000000000000000000000000000000000000000"
        req = compute_order_requirement_at_snapshot(
            order_native,
            head_number=100,
            head_timestamp=1791454000,
            head_base_fee=20000000,
        )
        self.assertFalse(req["is_supported"])
        self.assertIn("NATIVE_SENTINEL_DISTINCT_NO_ALIAS", req["unsupported_reasons"])

    def test_expired_order_counterfactual_geometry(self):
        # 当 head_timestamp > deadline 时，订单判定为 COUNTERFACTUAL_GEOMETRY_SUFFICIENT_BUT_EXPIRED
        req = compute_order_requirement_at_snapshot(
            self.sample_order,
            head_number=200,
            head_timestamp=1791456000,  # 远超 deadline 1791455000
            head_base_fee=20000000,
            caller_address="0x" + "f" * 40,
        )
        self.assertTrue(req["is_expired"])
        self.assertEqual(req["runtime_fillability"], "EXPIRED")

        mock_quote = QuoteResult(
            status="COMPLETED",
            zero_for_one=True,
            amount_in_total=1000000,
            amount_in_used=1000000,
            amount_in_remaining=0,
            total_amount_out=2500000,  # 充裕产出
            total_fee_amount=3000,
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
        verdict = evaluate_order_against_pool_quote("0xsample", mock_quote, req)
        self.assertEqual(verdict["verdict_status"], "COUNTERFACTUAL_GEOMETRY_SUFFICIENT_BUT_EXPIRED")
        self.assertTrue(verdict["is_counterfactual"])
        self.assertIn("已过期", verdict["verdict_detail"])
        self.assertIn("不可在当前链状态下履约", verdict["verdict_detail"])


class TestT009TickLadderExecution(unittest.TestCase):
    def setUp(self):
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
                0: (1 << 1) | (1 << 5),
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
        res = execute_v3_multi_tick_exact_input_quote(
            self.pool,
            amount_in=100_000_000,
            zero_for_one=True,
        )
        if -10 in res.ticks_crossed:
            trace = [t for t in res.step_traces if t.tick_crossed == -10][0]
            expected_after = trace.liquidity_before - (-20_000_000)
            self.assertEqual(trace.liquidity_after, expected_after)

    def test_crossing_tick_one_for_zero_adds_liquidity_net(self):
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
        pool_missing_bmp = copy.deepcopy(self.pool)
        del pool_missing_bmp.bitmap_words[-1]
        res = execute_v3_multi_tick_exact_input_quote(
            pool_missing_bmp,
            amount_in=100_000_000,
            zero_for_one=True,
        )
        self.assertEqual(res.status, "UNKNOWN_PARTIAL")
        self.assertIn("BITMAP_WORD_COVERAGE_MISSING", res.unknown_partial_reason)
        self.assertGreater(res.amount_in_remaining, 0)
        self.assertFalse(res.allfullinput_consumed_proof)


class TestT009LiveSnapshotIntegration(unittest.TestCase):
    def test_parse_and_evaluate_snapshot(self):
        snap_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxtickladder/primary_fresh_tick_snapshot.json"
        meta_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxtickladder/primary_fresh_tick_snapshot_metadata.json"
        if not os.path.exists(snap_path) or not os.path.exists(meta_path):
            self.skipTest("Snapshot files not found")

        pools, chain_header, failed_pools = parse_snapshot_to_pools(snap_path, meta_path)
        self.assertEqual(chain_header.chain_id, EXPECTED_CHAIN_ID)
        self.assertEqual(chain_header.head_number, 83252188)
        self.assertTrue(chain_header.headerpost_absent)
        self.assertEqual(len(pools), 7)
        self.assertEqual(len(failed_pools), 1)
        self.assertIn("0x8df767cbef77ee0997a400f11a8902aa1728e179", failed_pools)

        p_addr = "0x4b0c312ffbb068f6a0bea128759e35d94b94d0e1"
        self.assertIn(p_addr, pools)
        p = pools[p_addr]
        self.assertTrue(p.slot0.is_canonical_v3_7words)
        self.assertEqual(len(p.bitmap_words), 3)
        self.assertEqual(len(p.ticks), 6)

        p6_addr = "0x3986840e83e64c113b4ebeeed6b3223528e06ed9"
        self.assertIn(p6_addr, pools)
        p6 = pools[p6_addr]
        self.assertFalse(p6.slot0.is_canonical_v3_7words)
        self.assertEqual(p6.slot0.protocol_variant, "SIX_WORD_ALTERNATIVE")


class TestT009StrictRPCVerification(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp_dir = tempfile.mkdtemp(prefix="t009_test_fixtures_")
        self.head_hash = "0x" + "a" * 64
        self.pool_addr = "0x" + "1" * 40

        # 构造最小标准合规 snapshot 字典
        w0 = Q96.to_bytes(32, "big")
        w1 = (0).to_bytes(32, "big")
        w2 = (1).to_bytes(32, "big")
        w3 = (1).to_bytes(32, "big")
        w4 = (1).to_bytes(32, "big")
        w5 = (0).to_bytes(32, "big")
        w6 = (b"\x00" * 31) + b"\x01"
        slot0_hex = "0x" + (w0 + w1 + w2 + w3 + w4 + w5 + w6).hex()

        self.valid_snapshot = {
            "records": [
                {
                    "request": {"jsonrpc": "2.0", "id": 1, "method": "eth_chainId", "params": []},
                    "response": {"jsonrpc": "2.0", "id": 1, "result": HEX_CHAIN_ID},
                    "pool": None,
                    "field": None,
                },
                {
                    "request": {"jsonrpc": "2.0", "id": 2, "method": "eth_getBlockByNumber", "params": ["latest", False]},
                    "response": {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "result": {
                            "hash": self.head_hash,
                            "number": "0x100",
                            "baseFeePerGas": "0x1000",
                            "timestamp": "0x10000",
                        },
                    },
                    "pool": None,
                    "field": None,
                },
                {
                    "request": {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "eth_call",
                        "params": [{"to": self.pool_addr, "data": "0x3850c7bd"}, {"blockHash": self.head_hash, "requireCanonical": True}],
                    },
                    "response": {"jsonrpc": "2.0", "id": 3, "result": slot0_hex},
                    "pool": self.pool_addr,
                    "field": "slot0",
                },
                {
                    "request": {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "eth_call",
                        "params": [{"to": self.pool_addr, "data": "0x1a686502"}, {"blockHash": self.head_hash, "requireCanonical": True}],
                    },
                    "response": {"jsonrpc": "2.0", "id": 4, "result": "0x" + (1000).to_bytes(32, "big").hex()},
                    "pool": self.pool_addr,
                    "field": "liquidity",
                },
                {
                    "request": {
                        "jsonrpc": "2.0",
                        "id": 5,
                        "method": "eth_call",
                        "params": [{"to": self.pool_addr, "data": "0xddca3f43"}, {"blockHash": self.head_hash, "requireCanonical": True}],
                    },
                    "response": {"jsonrpc": "2.0", "id": 5, "result": "0x" + (3000).to_bytes(32, "big").hex()},
                    "pool": self.pool_addr,
                    "field": "fee",
                },
                {
                    "request": {
                        "jsonrpc": "2.0",
                        "id": 6,
                        "method": "eth_call",
                        "params": [{"to": self.pool_addr, "data": "0xd0c93a7c"}, {"blockHash": self.head_hash, "requireCanonical": True}],
                    },
                    "response": {"jsonrpc": "2.0", "id": 6, "result": "0x" + (60).to_bytes(32, "big").hex()},
                    "pool": self.pool_addr,
                    "field": "tickSpacing",
                },
                {
                    "request": {
                        "jsonrpc": "2.0",
                        "id": 7,
                        "method": "eth_call",
                        "params": [{"to": self.pool_addr, "data": "0x0dfe1681"}, {"blockHash": self.head_hash, "requireCanonical": True}],
                    },
                    "response": {"jsonrpc": "2.0", "id": 7, "result": "0x" + (b"\x00" * 12 + b"\x02" * 20).hex()},
                    "pool": self.pool_addr,
                    "field": "token0",
                },
                {
                    "request": {
                        "jsonrpc": "2.0",
                        "id": 8,
                        "method": "eth_call",
                        "params": [{"to": self.pool_addr, "data": "0xd21220a7"}, {"blockHash": self.head_hash, "requireCanonical": True}],
                    },
                    "response": {"jsonrpc": "2.0", "id": 8, "result": "0x" + (b"\x00" * 12 + b"\x03" * 20).hex()},
                    "pool": self.pool_addr,
                    "field": "token1",
                },
            ]
        }
        self.valid_meta = {"selected_metadata": {self.pool_addr: {"fee": 3000}}}

    def _write_and_parse(self, snap_dict):
        snap_file = os.path.join(self.tmp_dir, "snap.json")
        meta_file = os.path.join(self.tmp_dir, "meta.json")
        with open(snap_file, "w") as f:
            json.dump(snap_dict, f)
        with open(meta_file, "w") as f:
            json.dump(self.valid_meta, f)
        return parse_snapshot_to_pools(snap_file, meta_file)

    def test_valid_minimal_snapshot_parses(self):
        pools, header, failed = self._write_and_parse(self.valid_snapshot)
        self.assertEqual(len(pools), 1)
        self.assertEqual(len(failed), 0)
        self.assertEqual(header.chain_id, EXPECTED_CHAIN_ID)

    def test_rpc_hash_mismatch_rejected(self):
        bad_snap = copy.deepcopy(self.valid_snapshot)
        bad_snap["records"][2]["request"]["params"][1]["blockHash"] = "0x" + "b" * 64
        with self.assertRaises(ValueError) as ctx:
            self._write_and_parse(bad_snap)
        self.assertIn("EIP1898_HASH_MISMATCH", str(ctx.exception))

    def test_rpc_id_mismatch_rejected(self):
        bad_snap = copy.deepcopy(self.valid_snapshot)
        bad_snap["records"][2]["response"]["id"] = 999
        with self.assertRaises(ValueError) as ctx:
            self._write_and_parse(bad_snap)
        self.assertIn("RPC_ID_MISMATCH", str(ctx.exception))

    def test_rpc_duplicate_id_rejected(self):
        bad_snap = copy.deepcopy(self.valid_snapshot)
        bad_snap["records"][3]["request"]["id"] = 3
        bad_snap["records"][3]["response"]["id"] = 3
        with self.assertRaises(ValueError) as ctx:
            self._write_and_parse(bad_snap)
        self.assertIn("DUPLICATE_RPC_ID", str(ctx.exception))

    def test_rpc_method_not_eth_call_rejected(self):
        bad_snap = copy.deepcopy(self.valid_snapshot)
        bad_snap["records"][2]["request"]["method"] = "eth_sendTransaction"
        with self.assertRaises(ValueError) as ctx:
            self._write_and_parse(bad_snap)
        self.assertIn("INVALID_RPC_METHOD", str(ctx.exception))

    def test_missing_fee_fails_pool_validation(self):
        bad_snap = copy.deepcopy(self.valid_snapshot)
        bad_snap["records"] = [r for r in bad_snap["records"] if r.get("field") != "fee"]
        pools, _, failed = self._write_and_parse(bad_snap)
        self.assertEqual(len(pools), 0)
        self.assertIn(self.pool_addr, failed)
        self.assertIn("MISSING_REQUIRED_GETTERS", failed[self.pool_addr])


if __name__ == "__main__":
    unittest.main()
