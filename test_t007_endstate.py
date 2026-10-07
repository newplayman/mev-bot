"""test_t007_endstate.py: 竞争者套利交易跨块微分即期价差状态诊断与时序拆分测试集。

遵循第一性原理与测试纪律：
1. 包含不超过 5 个逻辑测试组 (logical groups)；
2. 任何断言紧扣具体数值与差值，严禁用形容词替代计算；
3. 保留所有测试产生的 fixture 文件（使用 external TMPDIR / mkdtemp，无 unlink/rmtree/rm/TemporaryDirectory cleanup）；
4. 强制校验真实 T005_basis.jsonl (3117 笔严格双腿 V3 / 类别守恒)；
5. 植变异测试 (planted mutation) 验证判决结论随数据翻转，无硬编码死结论。
"""

import json
import math
import os
import tempfile
import unittest
from pathlib import Path
from typing import Dict, Any

from tools.chain_census.t007_endstate import (
    CandidateArbitrage,
    EndstateRow,
    InfinitesimalSpreadResult,
    PoolStateSnapshot,
    TimingClass,
    TWO_POW_96,
    TWO_POW_192,
    compute_canonical_price,
    compute_infinitesimal_spread,
    evaluate_single_stage,
    evaluate_tx_timing,
    get_canonical_pair,
    load_and_filter_t005_basis,
    load_endstates_file,
    run_endstate_pipeline,
)

REAL_BASIS_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl"
)

# 确保在外部 TMPDIR 创建保留目录，永不删除
TMPDIR_ENV = os.environ.get("TMPDIR", "/tmp")
FIXTURE_DIR = Path(tempfile.mkdtemp(prefix="t007_fixtures_", dir=TMPDIR_ENV))


class TestGroup1_OrientationAndPrecision(unittest.TestCase):
    """Group 1: 代币方向规范化 (Canonical Orientation) 与大数精度。"""

    def test_canonical_pair_ordering(self):
        """验证代币地址字典序正规化。"""
        t_a = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
        t_b = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
        c0, c1 = get_canonical_pair(t_a, t_b)
        self.assertEqual(c0, "0x0bd7d308f8e1639fab988df18a8011f41eacad73")
        self.assertEqual(c1, "0x5fc5360d0400a0fd4f2af552add042d716f1d168")

        # 反向调用应得到相同结果
        c0_rev, c1_rev = get_canonical_pair(t_b, t_a)
        self.assertEqual(c0_rev, c0)
        self.assertEqual(c1_rev, c1)

    def test_price_computation_aligned_vs_inverted(self):
        """验证池子代币对正向与反向时的即期价格倒数关系。"""
        c0 = "0xaaaa"
        c1 = "0xbbbb"

        # 构造 sqrtPriceX96 对应价格 4.0
        # sqrt(4.0) = 2.0 -> sqrtPriceX96 = 2 * 2^96
        sqrt_p = 2 * TWO_POW_96

        # 正向: pool.token0 == c0, pool.token1 == c1
        p_aligned, err = compute_canonical_price(sqrt_p, c0, c1, c0, c1)
        self.assertIsNone(err)
        self.assertIsNotNone(p_aligned)
        diff_aligned = abs(p_aligned - 4.0)
        self.assertLess(diff_aligned, 1e-12)

        # 反向: pool.token0 == c1, pool.token1 == c0
        p_inverted, err_inv = compute_canonical_price(sqrt_p, c1, c0, c0, c1)
        self.assertIsNone(err_inv)
        self.assertIsNotNone(p_inverted)
        diff_inverted = abs(p_inverted - 0.25)
        self.assertLess(diff_inverted, 1e-12)

    def test_null_and_invalid_sqrt_price(self):
        """验证空值、0 或负数的 sqrtPriceX96 处理。"""
        c0 = "0xaaaa"
        c1 = "0xbbbb"

        p_null, err_null = compute_canonical_price(None, c0, c1, c0, c1)
        self.assertIsNone(p_null)
        self.assertEqual(err_null, "SQRT_PRICE_IS_NULL")

        p_zero, err_zero = compute_canonical_price(0, c0, c1, c0, c1)
        self.assertIsNone(p_zero)
        self.assertEqual(err_zero, "SQRT_PRICE_NON_POSITIVE")

        p_neg, err_neg = compute_canonical_price(-100, c0, c1, c0, c1)
        self.assertIsNone(p_neg)
        self.assertEqual(err_neg, "SQRT_PRICE_NON_POSITIVE")


class TestGroup2_FeeUnitsAndMultiplierThresholds(unittest.TestCase):
    """Group 2: 手续费单位换算与微分价差循环乘数阈值。"""

    def test_spread_multiplier_above_and_below_one(self):
        """严格测试 cycle multiplier 处于 1.0 上下边界时的布尔判定。"""
        # 费率分别为 500 (0.05%) 和 3000 (0.3%)
        # retention = (1 - 0.0005) * (1 - 0.003) = 0.9995 * 0.997 = 0.9965015
        fee0 = 500
        fee1 = 3000
        combined_retention = (1.0 - 500 / 1e6) * (1.0 - 3000 / 1e6)

        # 临界价差价格比: 1.0 / combined_retention = 1.00351078...
        critical_ratio = 1.0 / combined_retention

        # 情况 A: 价格比稍低于临界门槛 (0.99999 * critical_ratio)
        p_low = 100.0
        p_high_sub = p_low * critical_ratio * 0.99999
        res_sub = compute_infinitesimal_spread(p_low, fee0, p_high_sub, fee1)
        self.assertFalse(res_sub.passed)
        self.assertLess(res_sub.cycle_multiplier, 1.0)
        self.assertFalse(res_sub.degenerate)

        # 情况 B: 价格比稍高于临界门槛 (1.00001 * critical_ratio)
        p_high_sup = p_low * critical_ratio * 1.00001
        res_sup = compute_infinitesimal_spread(p_low, fee0, p_high_sup, fee1)
        self.assertTrue(res_sup.passed)
        self.assertGreater(res_sup.cycle_multiplier, 1.0)
        self.assertFalse(res_sup.degenerate)

    def test_zero_low_price_degeneracy(self):
        """测试分母低价接近 0 时的退化处理。"""
        res_zero = compute_infinitesimal_spread(100.0, 500, 1e-15, 3000)
        self.assertTrue(res_zero.degenerate)
        self.assertFalse(res_zero.passed)
        self.assertEqual(res_zero.degenerate_reason, "LOW_PRICE_NEAR_ZERO")

    def test_invalid_fee_handling(self):
        """测试手续费超过 100% 或为负数的情况。"""
        res_fee_overflow = compute_infinitesimal_spread(100.0, 1_000_001, 105.0, 500)
        self.assertTrue(res_fee_overflow.degenerate)
        self.assertEqual(res_fee_overflow.degenerate_reason, "FEE_EXCEEDS_100_PERCENT")

        res_neg = compute_infinitesimal_spread(100.0, -1, 105.0, 500)
        self.assertTrue(res_neg.degenerate)
        self.assertEqual(res_neg.degenerate_reason, "FEE_INVALID")


class TestGroup3_StaleStateCarryForwardAndGaps(unittest.TestCase):
    """Group 3: 陈旧状态沿用 (Carry-forward) 与覆盖缺口判定。"""

    def setUp(self):
        self.cand = CandidateArbitrage(
            tx_hash="0xtx1",
            block_number=1000,
            transaction_index=5,
            pools=["0xpool0", "0xpool1"],
            tokens=["0xtoken0", "0xtoken1"],
            canonical_pair=("0xtoken0", "0xtoken1"),
            net_usd=10.0,
            confirmed_gross_usd=12.0,
            gas_usd=2.0,
            validation_status="CONFIRMED",
            pool_details={
                "0xpool0": {"token0": "0xtoken0", "token1": "0xtoken1", "fee": 500, "is_v3": True},
                "0xpool1": {"token0": "0xtoken0", "token1": "0xtoken1", "fee": 500, "is_v3": True},
            },
            segment="seg1",
        )

    def test_coverage_gap_evaluates_to_unknown(self):
        """当 coverage 标记为 GAP 时，必须分类为 UNKNOWN。"""
        end_row = EndstateRow(
            tx_hash="0xtx1",
            arbitrage_block=1000,
            arbitrage_tx_index=5,
            pool_states={},
            coverage="GAP",
            source="test_rpc",
        )
        ev = evaluate_tx_timing(self.cand, end_row)
        self.assertEqual(ev.timing_class, TimingClass.UNKNOWN)
        self.assertIn("COVERAGE_GAP_IS_NOT_FULL", ev.unknown_reason)

    def test_missing_pool_stage_evaluates_to_unknown(self):
        """当 pool 缺少切片时，必须分类为 UNKNOWN。"""
        # pool1 缺少 before_tx
        pool_states = {
            "0xpool0": {
                "end_prev_block": PoolStateSnapshot(999, 10, 1, 2 * TWO_POW_96, 100, 0, 500, 999),
                "before_tx": PoolStateSnapshot(1000, 2, 1, 2 * TWO_POW_96, 100, 0, 500, 1000),
            },
            "0xpool1": {
                "end_prev_block": PoolStateSnapshot(999, 10, 1, 2 * TWO_POW_96, 100, 0, 500, 999),
                # 缺少 before_tx
            },
        }
        end_row = EndstateRow(
            tx_hash="0xtx1",
            arbitrage_block=1000,
            arbitrage_tx_index=5,
            pool_states=pool_states,
            coverage="FULL",
            source="test_rpc",
        )
        ev = evaluate_tx_timing(self.cand, end_row)
        self.assertEqual(ev.timing_class, TimingClass.UNKNOWN)
        self.assertIn("MISSING_BEFORE_TX_STAGE", ev.unknown_reason)


class TestGroup4_PlantedMutationFlippingClassification(unittest.TestCase):
    """Group 4: 植变异测试 (Mutation Test) - 验证判决结论随数据翻转，无硬编码。"""

    def setUp(self):
        self.cand = CandidateArbitrage(
            tx_hash="0xmutant_tx",
            block_number=2000,
            transaction_index=8,
            pools=["0xpool0", "0xpool1"],
            tokens=["0xtoken0", "0xtoken1"],
            canonical_pair=("0xtoken0", "0xtoken1"),
            net_usd=50.0,
            confirmed_gross_usd=55.0,
            gas_usd=5.0,
            validation_status="CONFIRMED",
            pool_details={
                "0xpool0": {"token0": "0xtoken0", "token1": "0xtoken1", "fee": 500, "is_v3": True},
                "0xpool1": {"token0": "0xtoken0", "token1": "0xtoken1", "fee": 500, "is_v3": True},
            },
            segment="seg1",
        )

    def test_mutation_flips_between_classes(self):
        """通过变异价格与费率，验证时序判决在三种主要状态间严格翻转。"""
        # 基准价格:
        # P_flat = 4.0 -> sqrtPriceX96 = 2 * 2^96
        # P_high = 5.0 -> sqrtPriceX96 = sqrt(5) * 2^96 = 2.2360679775 * 2^96
        sqrt_flat = int(2.0 * TWO_POW_96)
        sqrt_high = int(math.sqrt(5.0) * TWO_POW_96)

        # 场景 A: end_prev 有显著价差 (P=5.0 vs P=4.0, fee=500 -> multiplier = 1.25 * 0.999 > 1)
        # -> SPOT_PASSED_END_PREV
        states_a = {
            "0xpool0": {
                "end_prev_block": PoolStateSnapshot(1999, 10, 1, sqrt_high, 100, 0, 500, 1999),
                "before_tx": PoolStateSnapshot(2000, 3, 1, sqrt_high, 100, 0, 500, 2000),
            },
            "0xpool1": {
                "end_prev_block": PoolStateSnapshot(1999, 10, 2, sqrt_flat, 100, 0, 500, 1999),
                "before_tx": PoolStateSnapshot(2000, 3, 2, sqrt_flat, 100, 0, 500, 2000),
            },
        }
        ev_a = evaluate_tx_timing(
            self.cand,
            EndstateRow("0xmutant_tx", 2000, 8, states_a, "FULL", "test"),
        )
        self.assertEqual(ev_a.timing_class, TimingClass.SPOT_PASSED_END_PREV)

        # 变异 1: 将 end_prev 抹平，使差价仅在 before_tx 出现
        # -> ONLY_PRETX_B
        states_b = {
            "0xpool0": {
                "end_prev_block": PoolStateSnapshot(1999, 10, 1, sqrt_flat, 100, 0, 500, 1999),
                "before_tx": PoolStateSnapshot(2000, 3, 1, sqrt_high, 100, 0, 500, 2000),
            },
            "0xpool1": {
                "end_prev_block": PoolStateSnapshot(1999, 10, 2, sqrt_flat, 100, 0, 500, 1999),
                "before_tx": PoolStateSnapshot(2000, 3, 2, sqrt_flat, 100, 0, 500, 2000),
            },
        }
        ev_b = evaluate_tx_timing(
            self.cand,
            EndstateRow("0xmutant_tx", 2000, 8, states_b, "FULL", "test"),
        )
        self.assertEqual(ev_b.timing_class, TimingClass.ONLY_PRETX_B)

        # 变异 2: 将 before_tx 也抹平 (两个切片均平价)
        # -> BOTH_ABSENT
        states_c = {
            "0xpool0": {
                "end_prev_block": PoolStateSnapshot(1999, 10, 1, sqrt_flat, 100, 0, 500, 1999),
                "before_tx": PoolStateSnapshot(2000, 3, 1, sqrt_flat, 100, 0, 500, 2000),
            },
            "0xpool1": {
                "end_prev_block": PoolStateSnapshot(1999, 10, 2, sqrt_flat, 100, 0, 500, 1999),
                "before_tx": PoolStateSnapshot(2000, 3, 2, sqrt_flat, 100, 0, 500, 2000),
            },
        }
        ev_c = evaluate_tx_timing(
            self.cand,
            EndstateRow("0xmutant_tx", 2000, 8, states_c, "FULL", "test"),
        )
        self.assertEqual(ev_c.timing_class, TimingClass.BOTH_ABSENT)

        # 变异 3: 手续费大幅提升到 50% (500_000)，即使价格比为 1.25，乘数仍 < 1.0
        # -> BOTH_ABSENT
        states_d = {
            "0xpool0": {
                "end_prev_block": PoolStateSnapshot(1999, 10, 1, sqrt_high, 100, 0, 500_000, 1999),
                "before_tx": PoolStateSnapshot(2000, 3, 1, sqrt_high, 100, 0, 500_000, 2000),
            },
            "0xpool1": {
                "end_prev_block": PoolStateSnapshot(1999, 10, 2, sqrt_flat, 100, 0, 500_000, 1999),
                "before_tx": PoolStateSnapshot(2000, 3, 2, sqrt_flat, 100, 0, 500_000, 2000),
            },
        }
        ev_d = evaluate_tx_timing(
            self.cand,
            EndstateRow("0xmutant_tx", 2000, 8, states_d, "FULL", "test"),
        )
        self.assertEqual(ev_d.timing_class, TimingClass.BOTH_ABSENT)


class TestGroup5_RealBasisIngestionAndConservation(unittest.TestCase):
    """Group 5: 真实 T005_basis.jsonl 注入过滤与类别守恒性测试。"""

    def test_real_basis_filtering_exact_counts(self):
        """强制读取真实 T005_basis.jsonl 并验证严格 2leg samepair both-V3 行数。"""
        self.assertTrue(REAL_BASIS_PATH.exists(), f"Real basis file must exist at {REAL_BASIS_PATH}")
        candidates, meta = load_and_filter_t005_basis(REAL_BASIS_PATH)

        filter_stats = meta["filter_stats"]
        # 验证总读取行数与套利交易行数
        self.assertEqual(filter_stats["arbitrage_rows_seen"], 12403)
        self.assertEqual(filter_stats["metadata_rows"], 1)

        # 验证过滤后的有效行数为 3117 笔
        self.assertEqual(len(candidates), 3117)
        self.assertEqual(filter_stats["accepted_strict_2leg_v3"], 3117)

        # 验证剔除拆解
        self.assertEqual(filter_stats["rejected_swap_count_not_2"], 7109)
        self.assertEqual(filter_stats["rejected_touches_hooked"], 808)
        self.assertEqual(filter_stats["rejected_venue_combo_not_v3"], 1369)

        # 运行流水线（在没有外部 endstates 输入时，全部 3117 笔归入 UNKNOWN，保持守恒）
        res = run_endstate_pipeline(candidates, {}, meta["window_hours"])
        self.assertTrue(res["is_conserved"])
        self.assertEqual(res["conservation_diff"], 0)
        self.assertEqual(res["total_candidates"], 3117)
        self.assertEqual(res["class_breakdown"][TimingClass.UNKNOWN]["count"], 3117)

    def test_pipeline_with_injected_fixtures_and_retention(self):
        """注入合成 fixture 并持久保留到外部 FIXTURE_DIR，验证守恒与去重。"""
        # 构造微型 fixture
        fixture_path = FIXTURE_DIR / "sample_endstates.jsonl"
        sqrt_flat = int(2.0 * TWO_POW_96)
        sqrt_high = int(math.sqrt(5.0) * TWO_POW_96)

        cands, _ = load_and_filter_t005_basis(REAL_BASIS_PATH)
        sample_cands = cands[:10]

        fixture_rows = []
        for i, c in enumerate(sample_cands):
            # 前 3 笔构造 SPOT_PASSED_END_PREV
            # 中间 3 笔构造 ONLY_PRETX_B
            # 后 4 笔构造 BOTH_ABSENT
            p0, p1 = c.pools[0], c.pools[1]
            if i < 3:
                s0 = sqrt_high
                s1 = sqrt_flat
                s0_b = sqrt_high
                s1_b = sqrt_flat
            elif i < 6:
                s0 = sqrt_flat
                s1 = sqrt_flat
                s0_b = sqrt_high
                s1_b = sqrt_flat
            else:
                s0 = sqrt_flat
                s1 = sqrt_flat
                s0_b = sqrt_flat
                s1_b = sqrt_flat

            row_data = {
                "tx_hash": c.tx_hash,
                "arbitrage_block": c.block_number,
                "arbitrage_tx_index": c.transaction_index,
                "pool_states": {
                    p0: {
                        "end_prev_block": {"block": c.block_number - 1, "tx_index": 0, "log_index": 0, "sqrtPriceX96": s0, "liquidity": 1000, "tick": 0, "fee": 500, "source_event_block": c.block_number - 1},
                        "before_tx": {"block": c.block_number, "tx_index": c.transaction_index - 1, "log_index": 0, "sqrtPriceX96": s0_b, "liquidity": 1000, "tick": 0, "fee": 500, "source_event_block": c.block_number},
                    },
                    p1: {
                        "end_prev_block": {"block": c.block_number - 1, "tx_index": 0, "log_index": 1, "sqrtPriceX96": s1, "liquidity": 1000, "tick": 0, "fee": 500, "source_event_block": c.block_number - 1},
                        "before_tx": {"block": c.block_number, "tx_index": c.transaction_index - 1, "log_index": 1, "sqrtPriceX96": s1_b, "liquidity": 1000, "tick": 0, "fee": 500, "source_event_block": c.block_number},
                    },
                },
                "coverage": "FULL",
                "source": "injected_fixture",
            }
            fixture_rows.append(row_data)

        # 写入 fixture 文件，永不删除
        with open(fixture_path, "w", encoding="utf-8") as f:
            for r in fixture_rows:
                f.write(json.dumps(r) + "\n")

        endstates, status = load_endstates_file(fixture_path)
        self.assertTrue(status["exists"])
        self.assertEqual(len(endstates), 10)

        res = run_endstate_pipeline(sample_cands, endstates, window_hours=1.0)
        self.assertTrue(res["is_conserved"])
        self.assertEqual(res["conservation_diff"], 0)
        self.assertEqual(res["class_breakdown"][TimingClass.SPOT_PASSED_END_PREV]["count"], 3)
        self.assertEqual(res["class_breakdown"][TimingClass.ONLY_PRETX_B]["count"], 3)
        self.assertEqual(res["class_breakdown"][TimingClass.BOTH_ABSENT]["count"], 4)
        self.assertEqual(res["class_breakdown"][TimingClass.UNKNOWN]["count"], 0)


if __name__ == "__main__":
    unittest.main()
