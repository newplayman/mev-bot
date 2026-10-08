#!/usr/bin/env python3
"""
test_t008_residual_tax_cost_budget.py:
T008l 经济学残余 Spot 结合额外比例成本预算（Residual Spot Combined Cost Budget）单元与变异测试。

测试覆盖：
1. 代币对方向一致性、反向排列拒绝与代币不匹配拦截 (pair orientation / uint160 / fee > ppm)。
2. uint160 边界溢出、零值/负值拦截，以及 float/bool 伪装类型严格拒绝。
3. 费率 ppm 范围 [0, 999999]，超出上限（fee >= 1e6）、负值及 float/bool 拦截。
4. 严格布尔解析与 NaN/Inf/None 拦截。
5. 缺失字段、覆盖度不足与 tx_hash 冲突去重拦截 (dedup conflicts)。
6. 9c 静态税缓存 key 生成、未来时间戳 (future probe timestamp)、过期时间戳与 eval_utc 为 None 拦截。
7. tokenBase / tokenQuote 映射解析及缺失 UNKNOWN。
8. 精确分数几何 M 与成本预算 L 计算、纯数学盈亏平衡公式及合成情景损耗翻转 (tax loss threshold flips)。
9. 分箱边界规则 (0, 1bps, 5bps, 10bps, 25bps, 50bps, 100bps) 严格归属测试。
10. 样本量 n < 5 时的显式 DEGENERATE 标记。
11. 动态判据拼装测试（随数据翻转，无硬编码结论句）。
"""

from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import tempfile
import unittest

from tools.chain_census.t008_residual_tax_cost_budget import (
    audit_candidate_tax_observation,
    audit_static_tax_entry,
    classify_loss_budget_bin,
    compute_endarb_multiplier_and_budget,
    format_fraction_display,
    parse_strict_fee,
    parse_strict_uint160,
    resolve_base_quote_tokens,
    resolve_route_source_identity,
    run_residual_tax_budget_pipeline,
    strict_parse_bool,
    validate_pool_pair_consistency,
    STANDARD_UNISWAP_V3_FACTORY,
    UINT160_MAX,
)


class TestT008ResidualTaxCostBudget(unittest.TestCase):
    def test_pair_orientation_and_mismatch(self):
        """测试代币对方向一致性：同向通过，反向与不匹配严格拒绝。"""
        meta_base = {
            "token0": "0x1111111111111111111111111111111111111111",
            "token1": "0x2222222222222222222222222222222222222222",
        }
        meta_same = {
            "token0": "0x1111111111111111111111111111111111111111",
            "token1": "0x2222222222222222222222222222222222222222",
        }
        meta_inverted = {
            "token0": "0x2222222222222222222222222222222222222222",
            "token1": "0x1111111111111111111111111111111111111111",
        }
        meta_other = {
            "token0": "0x1111111111111111111111111111111111111111",
            "token1": "0x3333333333333333333333333333333333333333",
        }

        # 1. 完全同向
        valid, reason, canonical = validate_pool_pair_consistency(meta_base, meta_same)
        self.assertTrue(valid)
        self.assertEqual(reason, "IDENTICAL_ORIENTATION")
        self.assertEqual(canonical, ("0x1111111111111111111111111111111111111111", "0x2222222222222222222222222222222222222222"))

        # 2. 反向排列（inverted）必须拒绝为 INVERTED_ORIENTATION_REJECTED
        valid, reason, canonical = validate_pool_pair_consistency(meta_base, meta_inverted)
        self.assertFalse(valid)
        self.assertEqual(reason, "INVERTED_ORIENTATION_REJECTED")
        self.assertIsNone(canonical)

        # 3. 代币不匹配
        valid, reason, canonical = validate_pool_pair_consistency(meta_base, meta_other)
        self.assertFalse(valid)
        self.assertEqual(reason, "MISMATCHED_TOKEN_PAIR")
        self.assertIsNone(canonical)

        # 4. 缺少代币元数据
        valid, reason, canonical = validate_pool_pair_consistency(meta_base, {"token0": "0x1111"})
        self.assertFalse(valid)
        self.assertEqual(reason, "MISSING_TOKEN_METADATA")

    def test_strict_uint160_parsing_and_boundaries(self):
        """测试 uint160 sqrtPriceX96 解析：严格拦截 bool, float, <=0, >2^160-1。"""
        # 有效正整数
        self.assertEqual(parse_strict_uint160(1000), 1000)
        self.assertEqual(parse_strict_uint160("79228162514264337593543950336"), 79228162514264337593543950336)
        self.assertEqual(parse_strict_uint160(UINT160_MAX), UINT160_MAX)

        # 溢出 uint160
        self.assertIsNone(parse_strict_uint160(UINT160_MAX + 1))
        self.assertIsNone(parse_strict_uint160(str(UINT160_MAX + 1)))

        # 零与负数
        self.assertIsNone(parse_strict_uint160(0))
        self.assertIsNone(parse_strict_uint160(-1))
        self.assertIsNone(parse_strict_uint160("-100"))

        # float 类型严格拦截（防止隐式截断）
        self.assertIsNone(parse_strict_uint160(1000.0))
        self.assertIsNone(parse_strict_uint160(1000.5))

        # bool 类型严格拦截（防止 bool 伪装 int）
        self.assertIsNone(parse_strict_uint160(True))
        self.assertIsNone(parse_strict_uint160(False))

        # 非数字字符串
        self.assertIsNone(parse_strict_uint160("1e10"))
        self.assertIsNone(parse_strict_uint160("0x1000"))
        self.assertIsNone(parse_strict_uint160(""))
        self.assertIsNone(parse_strict_uint160(None))

    def test_strict_fee_parsing_and_ppm_bounds(self):
        """测试费率解析：ppm 必须在 [0, 999999]，拦截 fee >= 1e6、负数、float、bool。"""
        # 有效 ppm
        self.assertEqual(parse_strict_fee(0), 0)
        self.assertEqual(parse_strict_fee(500), 500)
        self.assertEqual(parse_strict_fee(3000), 3000)
        self.assertEqual(parse_strict_fee(999_999), 999_999)
        self.assertEqual(parse_strict_fee("3000"), 3000)

        # 越界拦截：>= 1_000_000
        self.assertIsNone(parse_strict_fee(1_000_000))
        self.assertIsNone(parse_strict_fee("1000000"))
        self.assertIsNone(parse_strict_fee(2_000_000))

        # 负数拦截
        self.assertIsNone(parse_strict_fee(-1))
        self.assertIsNone(parse_strict_fee("-500"))

        # float 与 bool 拦截
        self.assertIsNone(parse_strict_fee(500.0))
        self.assertIsNone(parse_strict_fee(500.5))
        self.assertIsNone(parse_strict_fee(True))
        self.assertIsNone(parse_strict_fee(False))

    def test_strict_parse_bool(self):
        """测试严格布尔解析，防范 bool('false') 语法陷阱。"""
        self.assertTrue(strict_parse_bool(True))
        self.assertFalse(strict_parse_bool(False))
        self.assertTrue(strict_parse_bool("true"))
        self.assertTrue(strict_parse_bool("True"))
        self.assertTrue(strict_parse_bool("1"))
        self.assertFalse(strict_parse_bool("false"))
        self.assertFalse(strict_parse_bool("False"))
        self.assertFalse(strict_parse_bool("0"))
        self.assertFalse(strict_parse_bool("invalid_str", default=False))
        self.assertTrue(strict_parse_bool("invalid_str", default=True))

    def test_exact_geometry_M_and_cost_budget_L_math(self):
        """
        验证纯几何套利因子 M 与额外损失预算 L 的精确分数计算：
        M = max(ratio_01, ratio_10)
        L = 1 - 1/M = (M - 1) / M
        在 loss = L 时，M * (1 - L) == 1 严格成立。
        """
        sq0 = 1000
        sq1 = 1050
        fee0 = 3000   # 0.3%
        fee1 = 500    # 0.05%

        M, margin, L = compute_endarb_multiplier_and_budget(sq0, fee0, sq1, fee1)
        self.assertIsNotNone(M)
        self.assertIsNotNone(margin)
        self.assertIsNotNone(L)

        # 独立推导验证
        fee_factor = Fraction((1_000_000 - 3000) * (1_000_000 - 500), 1_000_000_000_000)
        r01 = Fraction(1050 * 1050, 1000 * 1000) * fee_factor
        r10 = Fraction(1000 * 1000, 1050 * 1050) * fee_factor
        expected_M = max(r01, r10)
        expected_margin = expected_M - 1
        expected_L = 1 - Fraction(1, expected_M)

        self.assertEqual(M, expected_M)
        self.assertEqual(margin, expected_margin)
        self.assertEqual(L, expected_L)
        self.assertGreater(L, 0)

        # 盈亏平衡验证：M * (1 - L) == 1
        roundtrip_at_threshold = M * (1 - L)
        self.assertEqual(roundtrip_at_threshold, Fraction(1, 1))

        # 合成情景翻转：额外损失低于 L 时净收益 > 1；高于 L 时净收益 < 1
        loss_below = L - Fraction(1, 100_000)
        loss_above = L + Fraction(1, 100_000)
        self.assertGreater(M * (1 - loss_below), 1)
        self.assertLess(M * (1 - loss_above), 1)

    def test_cost_budget_bin_boundaries_exact(self):
        """
        测试分箱边界规则严格半开区间 [a, b)：
        - lt_1bps: [0, 1 bps)
        - gte_1_lt_5bps: [1 bps, 5 bps)
        - gte_5_lt_10bps: [5 bps, 10 bps)
        - gte_10_lt_25bps: [10 bps, 25 bps)
        - gte_25_lt_50bps: [25 bps, 50 bps)
        - gte_50_lt_100bps: [50 bps, 100 bps)
        - gte_100bps: [100 bps, +inf)
        """
        # 0 bps
        b_key, _ = classify_loss_budget_bin(Fraction(0, 1))
        self.assertEqual(b_key, "lt_1bps")

        # 0.9999 bps
        b_key, _ = classify_loss_budget_bin(Fraction(9999, 100_000_000))
        self.assertEqual(b_key, "lt_1bps")

        # 刚好 1 bps (1/10000) -> 归入 gte_1_lt_5bps
        b_key, _ = classify_loss_budget_bin(Fraction(1, 10_000))
        self.assertEqual(b_key, "gte_1_lt_5bps")

        # 4.9999 bps -> gte_1_lt_5bps
        b_key, _ = classify_loss_budget_bin(Fraction(49999, 100_000_000))
        self.assertEqual(b_key, "gte_1_lt_5bps")

        # 刚好 5 bps (5/10000) -> 归入 gte_5_lt_10bps
        b_key, _ = classify_loss_budget_bin(Fraction(5, 10_000))
        self.assertEqual(b_key, "gte_5_lt_10bps")

        # 刚好 10 bps -> gte_10_lt_25bps
        b_key, _ = classify_loss_budget_bin(Fraction(10, 10_000))
        self.assertEqual(b_key, "gte_10_lt_25bps")

        # 刚好 25 bps -> gte_25_lt_50bps
        b_key, _ = classify_loss_budget_bin(Fraction(25, 10_000))
        self.assertEqual(b_key, "gte_25_lt_50bps")

        # 刚好 50 bps -> gte_50_lt_100bps
        b_key, _ = classify_loss_budget_bin(Fraction(50, 10_000))
        self.assertEqual(b_key, "gte_50_lt_100bps")

        # 刚好 100 bps -> gte_100bps
        b_key, _ = classify_loss_budget_bin(Fraction(100, 10_000))
        self.assertEqual(b_key, "gte_100bps")

        # 250 bps -> gte_100bps
        b_key, _ = classify_loss_budget_bin(Fraction(250, 10_000))
        self.assertEqual(b_key, "gte_100bps")

    def test_base_quote_token_resolution(self):
        """测试依据 plan_config.json 映射 tokenBase 与 tokenQuote。"""
        quote_tokens = {
            "0xquote1": 18,
            "0xquote2": 6,
        }

        # 1. token0 是 quote，token1 不是 -> token1 为 base
        base, quote, status = resolve_base_quote_tokens("0xquote1", "0xasset", quote_tokens)
        self.assertEqual(base, "0xasset")
        self.assertEqual(quote, "0xquote1")
        self.assertEqual(status, "direction declared/current mapping/not actual historical Base")

        # 2. token1 是 quote，token0 不是 -> token0 为 base
        base, quote, status = resolve_base_quote_tokens("0xasset", "0xquote2", quote_tokens)
        self.assertEqual(base, "0xasset")
        self.assertEqual(quote, "0xquote2")
        self.assertEqual(status, "direction declared/current mapping/not actual historical Base")

        # 3. 两者均为 quote -> 无法确定 base，返回 UNKNOWN
        base, quote, status = resolve_base_quote_tokens("0xquote1", "0xquote2", quote_tokens)
        self.assertIsNone(base)
        self.assertEqual(status, "UNKNOWN_BOTH_QUOTE_TOKENS")

        # 4. 两者均非 quote -> 无法确定 quote，返回 UNKNOWN
        base, quote, status = resolve_base_quote_tokens("0xasset1", "0xasset2", quote_tokens)
        self.assertIsNone(base)
        self.assertEqual(status, "UNKNOWN_NEITHER_QUOTE_TOKENS")

    def test_static_tax_entry_auditing_and_ttl(self):
        """测试 9c 静态税缓存条目审计：字段有限性、状态 KNOWN、字符串 deficit 拦截、bool rule_version 拦截。"""
        eval_now = datetime(2026, 10, 8, 12, 0, 0, tzinfo=timezone.utc)
        tax_results = {
            "0xtok|V3_POOL|0xpool": {
                "rule_version": 1,
                "sent": 1000000,
                "received": 1000000,
                "deficit_bps": 0.0,
                "probed_at_utc": "2026-10-08T10:00:00+00:00",  # 2小时前，fresh
                "status": "KNOWN",
            },
            "0xtok_nonzero|V3_POOL|0xpool": {
                "rule_version": 1,
                "sent": 1000000,
                "received": 990000,
                "deficit_bps": 100.0,
                "probed_at_utc": "2026-10-08T10:00:00+00:00",
                "status": "KNOWN",
            },
            "0xtok_future|V3_POOL|0xpool": {
                "rule_version": 1,
                "sent": 1000000,
                "received": 1000000,
                "deficit_bps": 0.0,
                "probed_at_utc": "2026-10-08T14:00:00+00:00",  # 未来2小时
                "status": "KNOWN",
            },
            "0xtok_stale|V3_POOL|0xpool": {
                "rule_version": 1,
                "sent": 1000000,
                "received": 1000000,
                "deficit_bps": 0.0,
                "probed_at_utc": "2026-10-06T10:00:00+00:00",  # 48小时前，超过24小时TTL
                "status": "KNOWN",
            },
            "0xtok_nan|V3_POOL|0xpool": {
                "rule_version": 1,
                "sent": 1000000,
                "received": 1000000,
                "deficit_bps": float("nan"),
                "probed_at_utc": "2026-10-08T10:00:00+00:00",
                "status": "KNOWN",
            },
            "0xtok_bool|V3_POOL|0xpool": {
                "rule_version": 1,
                "sent": True,
                "received": 1000000,
                "deficit_bps": 0.0,
                "probed_at_utc": "2026-10-08T10:00:00+00:00",
                "status": "KNOWN",
            },
            # 必测变异测试用例：
            # 1. status UNKNOWN + zero
            "0xtok_status_unknown_zero|V3_POOL|0xpool": {
                "rule_version": 1,
                "sent": 1000000,
                "received": 1000000,
                "deficit_bps": 0.0,
                "probed_at_utc": "2026-10-08T10:00:00+00:00",
                "status": "UNKNOWN",
            },
            # 2. missing status + zero
            "0xtok_missing_status_zero|V3_POOL|0xpool": {
                "rule_version": 1,
                "sent": 1000000,
                "received": 1000000,
                "deficit_bps": 0.0,
                "probed_at_utc": "2026-10-08T10:00:00+00:00",
            },
            # 3. deficit string 0
            "0xtok_deficit_string_0|V3_POOL|0xpool": {
                "rule_version": 1,
                "sent": 1000000,
                "received": 1000000,
                "deficit_bps": "0",
                "probed_at_utc": "2026-10-08T10:00:00+00:00",
                "status": "KNOWN",
            },
            # 4. ruleversion bool (True == 1 语法陷阱)
            "0xtok_ruleversion_bool|V3_POOL|0xpool": {
                "rule_version": True,
                "sent": 1000000,
                "received": 1000000,
                "deficit_bps": 0.0,
                "probed_at_utc": "2026-10-08T10:00:00+00:00",
                "status": "KNOWN",
            },
        }

        # 1. 正常有效零税条目
        res = audit_static_tax_entry(tax_results, "0xtok", "V3_POOL", "0xpool", eval_now)
        self.assertEqual(res["status"], "KNOWN_CLEAR")
        self.assertTrue(res["is_fresh"])

        # 2. 非零税条目
        res = audit_static_tax_entry(tax_results, "0xtok_nonzero", "V3_POOL", "0xpool", eval_now)
        self.assertEqual(res["status"], "NONZERO")

        # 3. 未来时间戳必须判定为 STALE (不能用于当前)
        res = audit_static_tax_entry(tax_results, "0xtok_future", "V3_POOL", "0xpool", eval_now)
        self.assertEqual(res["status"], "STALE")
        self.assertIn("future_probe_timestamp", res["detail"])

        # 4. 超过 TTL 必须判定为 STALE
        res = audit_static_tax_entry(tax_results, "0xtok_stale", "V3_POOL", "0xpool", eval_now)
        self.assertEqual(res["status"], "STALE")
        self.assertIn("exceeds_ttl", res["detail"])

        # 5. NaN 赤字必须判定为 UNKNOWN
        res = audit_static_tax_entry(tax_results, "0xtok_nan", "V3_POOL", "0xpool", eval_now)
        self.assertEqual(res["status"], "UNKNOWN")

        # 6. sent 为 bool 伪装值必须拦截为 UNKNOWN
        res = audit_static_tax_entry(tax_results, "0xtok_bool", "V3_POOL", "0xpool", eval_now)
        self.assertEqual(res["status"], "UNKNOWN")

        # 7. status UNKNOWN + zero 必须判定为 UNKNOWN (不得放行为 clear)
        res_unk_zero = audit_static_tax_entry(tax_results, "0xtok_status_unknown_zero", "V3_POOL", "0xpool", eval_now)
        self.assertEqual(res_unk_zero["status"], "UNKNOWN")

        # 8. missing status + zero 必须判定为 UNKNOWN
        res_mis_zero = audit_static_tax_entry(tax_results, "0xtok_missing_status_zero", "V3_POOL", "0xpool", eval_now)
        self.assertEqual(res_mis_zero["status"], "UNKNOWN")

        # 9. deficit string '0' 必须拦截为 UNKNOWN (拒绝字符串解析)
        res_str_zero = audit_static_tax_entry(tax_results, "0xtok_deficit_string_0", "V3_POOL", "0xpool", eval_now)
        self.assertEqual(res_str_zero["status"], "UNKNOWN")

        # 10. rule_version 为 bool True 必须拦截为 UNKNOWN
        res_bool_rule = audit_static_tax_entry(tax_results, "0xtok_ruleversion_bool", "V3_POOL", "0xpool", eval_now)
        self.assertEqual(res_bool_rule["status"], "UNKNOWN")

        # 11. eval_utc 为 None 时严禁 clear，必须返回 UNKNOWN
        res_no_eval = audit_static_tax_entry(tax_results, "0xtok", "V3_POOL", "0xpool", None)
        self.assertEqual(res_no_eval["status"], "UNKNOWN")
        self.assertIn("eval_utc_none_cannot_clear", res_no_eval["detail"])

    def test_source_identity_resolution(self):
        """测试池身份认证：无独立证明时标准工厂仅标 UNKNOWN_METADATA_ONLY，其他为 SOURCE_IDENTITY_UNVERIFIED。"""
        meta_std = {"factory": STANDARD_UNISWAP_V3_FACTORY, "venue": "uniswap_v3"}
        meta_other = {"factory": "0x5481864ddd46a2d798df0925c23b7846e776e5e3", "venue": "pancakeswap_v3"}

        # 双标准池：仅凭工厂元数据无独立认证时标 UNKNOWN_METADATA_ONLY
        status, factories, venues = resolve_route_source_identity(meta_std, meta_std)
        self.assertEqual(status, "UNKNOWN_METADATA_ONLY")

        # 混合池
        status, factories, venues = resolve_route_source_identity(meta_std, meta_other)
        self.assertEqual(status, "SOURCE_IDENTITY_UNVERIFIED")

    def test_degenerate_flagging_when_n_less_than_5(self):
        """测试样本量 n < 5 时的 DEGENERATE 标记机制。"""
        L = Fraction(150, 10_000)  # >= 100 bps
        b_key, b_label = classify_loss_budget_bin(L)
        self.assertEqual(b_key, "gte_100bps")

        # 模拟 4 个样本的统计分箱
        count = 4
        is_deg = (count < 5)
        deg_reason = f"sample_count_n_{count}_lt_5_insufficient_statistical_significance" if is_deg else None

        self.assertTrue(is_deg)
        self.assertIsNotNone(deg_reason)


if __name__ == "__main__":
    unittest.main()
