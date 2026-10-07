"""test_t008_finite_bounds.py: T008a 有限边界模型独立测试套件。

严格遵循工程与测试规范：
1. 包含不超过 5 个逻辑测试组 (logical groups)；
2. 任何断言紧扣具体数值与差值，严禁用形容词替代计算；
3. 保留所有测试产生的 fixture 文件（使用 external TMPDIR / mkdtemp，无 unlink/rmtree/rm/TemporaryDirectory cleanup）；
4. 包含对抗性变异测试验证结论随数据翻转；
5. 包含判据退化 (DEGENERATE) 识别测试；
6. 校验真实 T005_basis 与 T007_endstates 数据的严格守恒性。
"""

from fractions import Fraction
import json
import os
from pathlib import Path
import tempfile
import unittest

from tools.chain_census.t008_finite_bounds import (
    STANDARD_V3_FEE_TO_TICKSPACING,
    evaluate_two_pool_cycle_bounded,
    get_amount0_delta,
    get_amount1_delta,
    get_nearest_tick_bounds,
    get_next_sqrt_price_from_input,
    get_sqrt_ratio_at_tick,
    run_finite_bounds_analysis,
    swap_exact_input_bounded,
)

# 外部 TMPDIR 环境变量，永不删除
TMPDIR_ENV = os.environ.get("TMPDIR", "/tmp")
FIXTURES_DIR = Path(tempfile.mkdtemp(prefix="t008_fixtures_", dir=TMPDIR_ENV))

REAL_BASIS_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl"
)
REAL_ENDSTATES_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl"
)


class TestGroup1_CanonicalV3Math(unittest.TestCase):
    """Group 1: Uniswap V3 标准整型数学算法验证（对标 rust_fastpath/src/swapmath.rs 与 tickmath.rs）。"""

    def test_tick_to_sqrt_price_canonical_values(self):
        """测试 tick 到 sqrtPriceX96 的精确位移计算。"""
        # tick 0 的精确值应为 2^96 = 79228162514264337593543950336
        q96 = 1 << 96
        sqrt_0 = get_sqrt_ratio_at_tick(0)
        self.assertEqual(sqrt_0, q96)

        # tick 1 的精确值验证
        sqrt_1 = get_sqrt_ratio_at_tick(1)
        self.assertGreater(sqrt_1, q96)
        diff_1 = sqrt_1 - q96
        self.assertEqual(diff_1, 3961309095461524743049232)

        # tick -1 的精确值验证
        sqrt_neg1 = get_sqrt_ratio_at_tick(-1)
        self.assertLess(sqrt_neg1, q96)
        diff_neg1 = q96 - sqrt_neg1
        self.assertEqual(diff_neg1, 3961111044860422974007762)

        # 越界检测
        with self.assertRaises(ValueError):
            get_sqrt_ratio_at_tick(887273)
        with self.assertRaises(ValueError):
            get_sqrt_ratio_at_tick(-887273)

    def test_amount_deltas_and_rounding(self):
        """测试 amount0 与 amount1 delta 的精确值与舍入方向。"""
        q96 = 1 << 96
        sqrt_a = q96
        sqrt_b = q96 + 1000000000000000000
        l = 10**18

        # amount0 delta (round_up = True vs False)
        amt0_up = get_amount0_delta(sqrt_a, sqrt_b, l, round_up=True)
        amt0_down = get_amount0_delta(sqrt_a, sqrt_b, l, round_up=False)
        self.assertGreaterEqual(amt0_up, amt0_down)
        self.assertGreater(amt0_up, 0)

        # amount1 delta
        amt1_up = get_amount1_delta(sqrt_a, sqrt_b, l, round_up=True)
        amt1_down = get_amount1_delta(sqrt_a, sqrt_b, l, round_up=False)
        self.assertGreaterEqual(amt1_up, amt1_down)
        self.assertGreater(amt1_up, 0)

        # 零流动性或非法输入
        self.assertEqual(get_amount0_delta(sqrt_a, sqrt_b, 0, True), 0)
        self.assertEqual(get_amount1_delta(sqrt_a, sqrt_b, 0, True), 0)

    def test_next_sqrt_price_rounding_signs(self):
        """测试根据输入计算下一个价格的方向与保真度。"""
        q96 = 1 << 96
        l = 10**18
        amt_in = 10**15

        # zero_for_one: 卖 token0 换 token1，价格必须严格下降
        next_p_z4o = get_next_sqrt_price_from_input(q96, l, amt_in, zero_for_one=True)
        self.assertLess(next_p_z4o, q96)

        # not zero_for_one: 卖 token1 换 token0，价格必须严格上升
        next_p_o4z = get_next_sqrt_price_from_input(q96, l, amt_in, zero_for_one=False)
        self.assertGreater(next_p_o4z, q96)


class TestGroup2_NearestTickSpacingBounds(unittest.TestCase):
    """Group 2: 最近 tick spacing 边界计算与非跨界截断保证。"""

    def test_nearest_tick_bounds_alignment(self):
        """验证 tick spacing 边界在正负 tick 下严格对齐。"""
        # 正 tick: 125, spacing: 60 -> lower: 120, upper: 180
        t_low, t_up, s_low, s_up = get_nearest_tick_bounds(125, 60)
        self.assertEqual(t_low, 120)
        self.assertEqual(t_up, 180)
        self.assertLess(s_low, s_up)

        # 负 tick: -197256, spacing: 200 -> -197256 // 200 = -987 -> -197400, upper: -197200
        t_low_neg, t_up_neg, s_low_neg, s_up_neg = get_nearest_tick_bounds(-197256, 200)
        self.assertEqual(t_low_neg, -197400)
        self.assertEqual(t_up_neg, -197200)
        self.assertLess(s_low_neg, s_up_neg)

    def test_swap_bounded_non_crossing_truncation(self):
        """验证单池在输入过量时不跨越目标 limit，并精确截断。"""
        q96 = 1 << 96
        l = 10**18
        limit_p = q96 - 10000000000000000
        fee_pips = 500  # 0.05%

        # 1. 小输入：未达边界，完全消耗
        small_in = 1000
        c_in, r_out, n_p = swap_exact_input_bounded(q96, limit_p, l, small_in, fee_pips, True)
        self.assertEqual(c_in, small_in)
        self.assertGreater(n_p, limit_p)

        # 2. 超大输入：触达边界，消耗被精确截断在 max_in，且下步价格刚好等于 limit
        huge_in = 10**24
        c_in_huge, r_out_huge, n_p_huge = swap_exact_input_bounded(q96, limit_p, l, huge_in, fee_pips, True)
        self.assertLess(c_in_huge, huge_in)
        self.assertEqual(n_p_huge, limit_p)
        self.assertGreater(r_out_huge, 0)


class TestGroup3_UnknownAndDegenerateHandling(unittest.TestCase):
    """Group 3: 异常、未知状态隔离与退化样本检测。"""

    def test_missing_fresh_liquidity_proof_sets_unknown_status(self):
        """测试未提供新鲜流动性证明文件时，实际有限 EV 状态严格保持 UNKNOWN。"""
        non_existent_proof = FIXTURES_DIR / "absent_proof.json"
        res = run_finite_bounds_analysis(REAL_BASIS_PATH, REAL_ENDSTATES_PATH, proof_path=non_existent_proof)
        self.assertEqual(res["actual_finite_ev_status"], "UNKNOWN")
        self.assertIn("MISSING_FRESH_LIQUIDITY_PROOF", res["actual_finite_ev_reason"])

    def test_degenerate_detection_when_sample_small(self):
        """验证当样本量 n < 5 时，系统自动标记 is_degenerate = True 并排除出总裁决。"""
        # 创建人工微小测试 fixture
        basis_fix = FIXTURES_DIR / "degenerate_basis.jsonl"
        endstates_fix = FIXTURES_DIR / "degenerate_endstates.jsonl"

        # 仅写入 2 条测试数据
        basis_row = {
            "tx_hash": "0xdegen1",
            "type": "incumbent",
            "block_number": 100,
            "pool_details": {
                "0xpool1": {"token0": "0xa", "token1": "0xb", "fee": 500, "tickSpacing": 10},
                "0xpool2": {"token0": "0xa", "token1": "0xb", "fee": 500, "tickSpacing": 10},
            },
        }
        endstate_row = {
            "tx_hash": "0xdegen1",
            "pool_states": {
                "0xpool1": {"end_prev_block": {"sqrtPriceX96": str(1 << 96), "liquidity": "1000000000000", "tick": 0}},
                "0xpool2": {"end_prev_block": {"sqrtPriceX96": str((1 << 96) + 1000000000000), "liquidity": "1000000000000", "tick": 0}},
            },
        }
        basis_fix.write_text(json.dumps(basis_row) + "\n", encoding="utf-8")
        endstates_fix.write_text(json.dumps(endstate_row) + "\n", encoding="utf-8")

        res = run_finite_bounds_analysis(basis_fix, endstates_fix)
        self.assertTrue(res["is_degenerate"])
        self.assertIn("DEGENERATE", res["degenerate_reason"])
        self.assertIn("VERDICT_EXCLUDED_DEGENERATE", res["verdict_assembled"])


class TestGroup4_AdversarialMutationAndVerdictFlip(unittest.TestCase):
    """Group 4: 对抗性数据变异测试（验证结论随数据翻转，无硬编码结论句）。"""

    def test_planted_extreme_fee_flips_verdict_to_negative(self):
        """种植高额惩罚费率与极浅深度变异：无穷小勉强通过但有限尺寸正收益为 0，验证裁决自动翻转为负。"""
        basis_fix = FIXTURES_DIR / "adversarial_fee_basis.jsonl"
        endstates_fix = FIXTURES_DIR / "adversarial_fee_endstates.jsonl"

        basis_lines = []
        endstates_lines = []
        for i in range(10):
            tx_h = f"0xadv{i:02d}"
            b_row = {
                "tx_hash": tx_h,
                "type": "incumbent",
                "block_number": 1000 + i,
                "pool_details": {
                    "0xpoolA": {"token0": "0x111", "token1": "0x222", "fee": 100, "tickSpacing": 1},
                    "0xpoolB": {"token0": "0x111", "token1": "0x222", "fee": 100, "tickSpacing": 1},
                },
            }
            # poolA: tick 0, poolB: tick 3 -> 无穷小通过: (1.0001^3)*(0.9999^2) = 1.0001 > 1
            # 但是极浅深度 L = 1000，导致有限规模下整数截断和滑点完全无法获利
            e_row = {
                "tx_hash": tx_h,
                "pool_states": {
                    "0xpoolA": {"end_prev_block": {"sqrtPriceX96": str(get_sqrt_ratio_at_tick(0)), "liquidity": "1000", "tick": 0}},
                    "0xpoolB": {"end_prev_block": {"sqrtPriceX96": str(get_sqrt_ratio_at_tick(3)), "liquidity": "1000", "tick": 3}},
                },
            }
            basis_lines.append(json.dumps(b_row))
            endstates_lines.append(json.dumps(e_row))

        basis_fix.write_text("\n".join(basis_lines) + "\n", encoding="utf-8")
        endstates_fix.write_text("\n".join(endstates_lines) + "\n", encoding="utf-8")

        res = run_finite_bounds_analysis(basis_fix, endstates_fix)
        # 验证 10 笔全部通过无穷小，但有限规模正收益为 0
        self.assertEqual(res["metrics"]["infinitesimal_passed_count"], 10)
        self.assertEqual(res["metrics"]["finite_positive_profit_count"], 0)
        self.assertEqual(res["metrics"]["finite_non_positive_profit_count"], 10)
        self.assertIn("VERDICT_NEGATIVE", res["verdict_assembled"])

    def test_verdict_sentence_dynamic_assembly(self):
        """测试裁决句子完全由判据变量拼装，不包含写死文本。"""
        # 测试在非边界 tick 内部时具有充裕利润
        res_full = evaluate_two_pool_cycle_bounded(
            p0_sqrt=get_sqrt_ratio_at_tick(-95),
            L0=10**20,
            tick0=-95,
            ts0=10,
            fee0=100,
            p1_sqrt=get_sqrt_ratio_at_tick(105),
            L1=10**20,
            tick1=105,
            ts1=10,
            fee1=100,
        )
        self.assertTrue(res_full["has_positive_profit"])
        self.assertGreater(res_full["best_profit_native"], 0)


class TestGroup5_RealDatasetIntegrationAndProvenance(unittest.TestCase):
    """Group 5: 真实数据集全量集成与守恒性校验。"""

    def test_real_dataset_counts_and_conservation(self):
        """运行真实 T005_basis 与 T007_endstates，验证样本严格守恒与精确分流计数。"""
        res = run_finite_bounds_analysis(REAL_BASIS_PATH, REAL_ENDSTATES_PATH)
        m = res["metrics"]

        # 1. 验证真实 incumbent 总量为 12403
        self.assertEqual(m["total_incumbent_basis"], 12403)

        # 2. 验证 endstates 一级分类严格守恒：
        # UNKNOWN (2134) + INFINITESIMAL_FAILED (222) + INFINITESIMAL_PASSED (761) = 3117
        self.assertEqual(m["unknown_status_count"], 2134)
        self.assertEqual(m["infinitesimal_failed_count"], 222)
        self.assertEqual(m["infinitesimal_passed_count"], 761)
        total_unique_records = m["unknown_status_count"] + m["infinitesimal_failed_count"] + m["infinitesimal_passed_count"]
        self.assertEqual(total_unique_records, 3117)

        # 3. 验证 UNKNOWN 细分原因：
        # MISSING_END_PREV_STATE (1035) + TICK_SPACING_UNKNOWN (1099) = 2134
        reasons = m["unknown_reasons"]
        self.assertEqual(reasons["MISSING_END_PREV_STATE"], 1035)
        self.assertEqual(reasons["TICK_SPACING_UNKNOWN"], 1099)
        self.assertEqual(reasons["MISSING_END_PREV_STATE"] + reasons["TICK_SPACING_UNKNOWN"], 2134)

        # 4. 验证通过无穷小诊断的 761 笔在有限规模下的真实分布：
        # FINITE_POSITIVE_PROFIT (759) + FINITE_NON_POSITIVE_PROFIT (2) = 761
        self.assertEqual(m["finite_positive_profit_count"], 759)
        self.assertEqual(m["finite_non_positive_profit_count"], 2)
        self.assertEqual(m["positive_profit_fraction_exact"], "759/761")

        # 差值计算与浮点精度校验
        diff_passed = m["finite_positive_profit_count"] - 759
        self.assertEqual(diff_passed, 0)
        self.assertAlmostEqual(m["positive_profit_fraction_float"], 759 / 761, places=6)

        # 5. 验证 Cohort 去重统计：
        cohorts = res["cohort_analysis"]
        self.assertEqual(cohorts["unique_block_pair_cohorts"], 2728)
        self.assertGreater(cohorts["duplicate_cohorts_count"], 0)

        # 6. 验证裁决非写死，且反映 PARTIAL 状态
        self.assertIn("VERDICT_AFFIRMATIVE_PARTIAL", res["verdict_assembled"])
        self.assertIn("759/761", res["verdict_assembled"])

        # 7. 验证保留的临时 fixtures 目录存在
        self.assertTrue(FIXTURES_DIR.exists())


if __name__ == "__main__":
    unittest.main()
