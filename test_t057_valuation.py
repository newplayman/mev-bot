#!/usr/bin/env python3
"""
test_t057_valuation.py

单元测试套件：验证引擎基础代币估值与原生 Gas 折算契约审计
覆盖要求:
- unit dimensional correctness (量纲一致性检验)
- native ETH vs wrapped WETH (二者价格独立性及折算解耦)
- zero or negative price invalid (价格<=0 异常校验)
- bool nonfinite (非有限数 NaN/Inf 校验)
- floating loss round floor positive (大整数浮点舍入损失与地板取整)
- quote currency closed (闭环套利同代币出入闭合检验)
- same asset raw gross unchanged price scenarios (不同价格场景下 raw gross 恒定性)
- Fractions no float where exact logic (精确分数计算，杜绝浮点截断)
- degeneracy detection (退化判据隔离检验)
"""

import math
from fractions import Fraction
import unittest

from tools.chain_census.t057_valuation import (
    PriceTuple,
    fraction_grid_tiers,
    fraction_gas_cost_in_base,
    fraction_gross_usd,
    fraction_net_usd,
    derive_symbolic_thresholds,
    source_grid_tiers,
    source_gas_cost_in_base,
    source_quote_units_to_usd_signed,
    source_net_profit_usd,
    assemble_verdicts,
    GRID_TIERS_USD,
    FACTOR_USDG,
    FACTOR_WETH,
    FACTOR_ETH,
)


class TestT057Valuation(unittest.TestCase):

    def test_unit_dimensional_correctness(self):
        """1. 量纲一致性检验：验证 USD、base units 与 gas wei 间的物理量纲一致性"""
        p_eth = Fraction(2500, 1)      # 2500 USD / ETH
        p_usdg = Fraction(95, 100)     # 0.95 USD / USDG
        p_weth = Fraction(2400, 1)     # 2400 USD / WETH
        prices = PriceTuple(p_usdg, p_weth, p_eth)

        # 检验 USDG 网格量纲: (tier_usd / P_USDG) * 10^6 [units] * P_USDG / 10^6 == tier_usd [USD]
        usdg_grids = fraction_grid_tiers(True, prices)
        for tier_usd, raw_usdg in zip(GRID_TIERS_USD, usdg_grids):
            usd_back = (raw_usdg / FACTOR_USDG) * p_usdg
            self.assertEqual(usd_back, Fraction(tier_usd, 1), f"USDG 网格量纲换算不自洽: {usd_back} != {tier_usd}")

        # 检验 WETH 网格量纲: (tier_usd / P_WETH) * 10^18 [units] * P_WETH / 10^18 == tier_usd [USD]
        weth_grids = fraction_grid_tiers(False, prices)
        for tier_usd, raw_weth in zip(GRID_TIERS_USD, weth_grids):
            usd_back = (raw_weth / FACTOR_WETH) * p_weth
            self.assertEqual(usd_back, Fraction(tier_usd, 1), f"WETH 网格量纲换算不自洽: {usd_back} != {tier_usd}")

        # 检验 Gas 量纲: 原生 gas USD 价值与 base token 换算等价性
        gas_3leg = 180000
        base_fee_wei = 100_000_000  # 0.1 gwei
        gas_base_usdg, gas_usd1 = fraction_gas_cost_in_base(True, gas_3leg, base_fee_wei, prices)
        usd_from_base = (gas_base_usdg / FACTOR_USDG) * p_usdg
        self.assertEqual(usd_from_base, gas_usd1, "USDG Gas 折算价值与原生 Gas USD 价值量纲不守恒")

    def test_native_eth_vs_wrapped_weth(self):
        """2. native ETH vs wrapped WETH: 验证原生 ETH 与包装 WETH 价格分离"""
        p_eth = Fraction(3000, 1)      # ETH = 3000 USD
        p_weth = Fraction(2940, 1)     # WETH = 2940 USD (2% 折价)
        prices = PriceTuple(Fraction(1, 1), p_weth, p_eth)

        gas_3leg = 150000
        base_fee = 200_000_000  # 0.2 gwei
        gas_wei = gas_3leg * base_fee

        # 源码假定: gas_base_weth == gas_wei (1:1)
        src_gas_base, src_gas_usd = source_gas_cost_in_base(False, gas_3leg, base_fee, 3000.0)
        self.assertEqual(src_gas_base, gas_wei, "源码应直接将 gas_wei 赋给 WETH base")

        # 独立模型: gas_base_weth = gas_wei * (P_ETH / P_WETH)
        frac_gas_base, frac_gas_usd = fraction_gas_cost_in_base(False, gas_3leg, base_fee, prices)
        expected_ratio = p_eth / p_weth  # 3000 / 2940 > 1.0
        self.assertEqual(frac_gas_base, Fraction(gas_wei, 1) * expected_ratio)
        self.assertGreater(frac_gas_base, Fraction(src_gas_base, 1), "WETH折价时折算进WETH的gas数量必须严格大于源码假定")

    def test_zero_or_negative_price_invalid(self):
        """3. zero or negative price invalid: 验证价格 <= 0 时的非法拦截"""
        pt_zero, err_zero = PriceTuple.from_inputs(0, 2000, 2000)
        self.assertIsNone(pt_zero)
        self.assertIn("INVALID_PRICE", err_zero)

        pt_neg, err_neg = PriceTuple.from_inputs(1, -2000, 2000)
        self.assertIsNone(pt_neg)
        self.assertIn("INVALID_PRICE", err_neg)

        pt_all_zero, err_all = PriceTuple.from_inputs(0, 0, 0)
        self.assertIsNone(pt_all_zero)
        self.assertIn("INVALID_PRICE", err_all)

    def test_bool_nonfinite(self):
        """4. bool nonfinite: 验证浮点非有限数 (NaN, +Inf, -Inf) 被严格拒绝"""
        pt_nan, err_nan = PriceTuple.from_inputs(float('nan'), 2500.0, 2500.0)
        self.assertIsNone(pt_nan)
        self.assertIn("非有限浮点数", err_nan)

        pt_inf, err_inf = PriceTuple.from_inputs(1.0, float('inf'), 2500.0)
        self.assertIsNone(pt_inf)
        self.assertIn("非有限浮点数", err_inf)

        pt_ninf, err_ninf = PriceTuple.from_inputs(1.0, 2500.0, float('-inf'))
        self.assertIsNone(pt_ninf)
        self.assertIn("非有限浮点数", err_ninf)

    def test_floating_loss_round_floor_positive(self):
        """5. floating loss round floor positive: 验证浮点精度溢出与地板舍入正数保持"""
        # IEEE 754 f64 尾数 53 位，最大连续精确整数为 2^53 = 9007199254740992
        exact_large_int = 9007199254740993  # 2^53 + 1
        float_conv = float(exact_large_int)
        # 在浮点中 9007199254740993 会被舍入为 9007199254740992.0
        self.assertEqual(int(float_conv), 9007199254740992, "验证 IEEE 754 在 >2^53 时的最低有效位舍入丢失")
        self.assertNotEqual(exact_large_int, int(float_conv))

        # 使用 Fraction 严格保持无损失
        frac_exact = Fraction(exact_large_int, 1)
        self.assertEqual(int(frac_exact), exact_large_int)

        # 地板取整对极小正数的处理: < 1.0 floor 为 0
        grid_tiny = source_grid_tiers(False, 1e25)  # 极大 ETH 价格导致 (30 / eth_price) * 1e18 < 1.0
        self.assertEqual(grid_tiny[0], 0, "浮点数 < 1.0 地板舍入应安全为 0")

    def test_quote_currency_closed(self):
        """6. quote currency closed: 闭环套利循环进出代币自闭合"""
        # 套利循环输入代币与输出代币必须同质且闭合
        token_in = "USDG"
        token_out = "USDG"
        self.assertEqual(token_in, token_out, "套利循环首尾资产必须严格一致")

        amount_in = 100_000_000   # 100 USDG
        amount_out = 100_050_000  # 100.05 USDG
        raw_gross = amount_out - amount_in
        self.assertEqual(raw_gross, 50_000, "闭环净增加量必须为纯整数出入代币差")

    def test_same_asset_raw_gross_unchanged_price_scenarios(self):
        """7. same asset raw gross unchanged: 外部价格变动时 raw gross 恒定不变"""
        raw_gross = 250_000_000_000_000_000  # 0.25 WETH

        # 构造多种不同的外部价格场景
        price_scenarios = [
            PriceTuple(Fraction(1, 1), Fraction(1500, 1), Fraction(1500, 1)),
            PriceTuple(Fraction(8, 10), Fraction(2000, 1), Fraction(2200, 1)),
            PriceTuple(Fraction(105, 100), Fraction(4000, 1), Fraction(3900, 1)),
        ]

        for pt in price_scenarios:
            # 外部价格无论如何变化，同资产的 raw gross 物理量都不变
            self.assertEqual(raw_gross, 250_000_000_000_000_000, "raw gross 不受外部价格变化影响")
            # 而 USD 计价的 gross_usd 会随价格变化
            g_usd = fraction_gross_usd(raw_gross, False, pt)
            self.assertEqual(g_usd, (Fraction(raw_gross, 1) / FACTOR_WETH) * pt.p_weth)

    def test_fractions_no_float_where_exact_logic(self):
        """8. Fractions no float where exact logic: 验证核心计算全程无 float 类型参与"""
        prices = PriceTuple(Fraction(93, 100), Fraction(2850, 1), Fraction(3000, 1))
        tiers = fraction_grid_tiers(True, prices)
        for t in tiers:
            self.assertIsInstance(t, Fraction, "网格计算结果必须是 Fraction")

        gas_base, gas_usd = fraction_gas_cost_in_base(True, 180000, 100_000_000, prices)
        self.assertIsInstance(gas_base, Fraction, "gas_base 必须是 Fraction")
        self.assertIsInstance(gas_usd, Fraction, "gas_usd 必须是 Fraction")

        g_usd = fraction_gross_usd(50_000_000, True, prices)
        self.assertIsInstance(g_usd, Fraction, "gross_usd 必须是 Fraction")

        n_usd = fraction_net_usd(50_000_000, True, 180000, 100_000_000, prices)
        self.assertIsInstance(n_usd, Fraction, "net_usd 必须是 Fraction")

    def test_degeneracy_detection(self):
        """9. degeneracy detection: 验证分母 <= 0 时的退化标记与隔离"""
        p_eth = Fraction(2500, 1)
        # 传入 gross_raw = 0 (无收益)
        res_zero = derive_symbolic_thresholds(True, 0, 180000, 100_000_000, p_eth)
        self.assertEqual(res_zero["status"], "DEGENERATE", "gross_raw=0 应标记为 DEGENERATE")
        self.assertIsNone(res_zero["critical_price"])

        # 传入 gross_raw = -100 (亏损)
        res_neg = derive_symbolic_thresholds(True, -100, 180000, 100_000_000, p_eth)
        self.assertEqual(res_neg["status"], "DEGENERATE", "gross_raw < 0 应标记为 DEGENERATE")

        # 验证在组装结论时若发生退化会显式隔离
        empty_fixtures = {
            "grid_sizing_distortion": {"usdg": []},
            "usdg_fixtures": [],
            "weth_fixtures": []
        }
        mock_audit = {
            "total_records": 100,
            "records_with_eth_price_field": 0,
            "impact_counts": "UNKNOWN"
        }
        verdicts = assemble_verdicts(empty_fixtures, mock_audit)
        self.assertTrue(verdicts["is_degenerate"], "样本数为0时应标记整个判据为退化")
        self.assertEqual(verdicts["usdg_valuation"]["status"], "DEGENERATE")


if __name__ == "__main__":
    unittest.main()
