#!/usr/bin/env python3
"""
test_t013_live_bounds.py: 离线单元测试，覆盖 crossed / zero / reversed / missing / LpositivebutnoEV / degenerate 等关键场景。

严格遵循规范：
1. 离线运行，严禁任何网络/RPC/HTTP调用；
2. 严禁删除任何文件 (no unlink/rmtree/remove/rm/TemporaryDirectory cleanup)；
3. 保留 fixtures，使用 tempfile.mkdtemp 位于外部 TMPDIR 下；
4. 校验结论随数据动态拼装，验证非写死。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest

from tools.chain_census.t013_live_bounds import (
    validate_and_extract_live_pools,
    evaluate_live_bounds_ladder,
    run_t013_live_bounds,
    swap_exact_input_bounded,
    get_nearest_tick_bounds,
)


def create_mock_t010_payload(
    hash_matched: bool = True,
    upstream_verdict: str = "COHERENT_VERIFIED",
    pool0_liq: int = 1000000000000000000,
    pool1_liq: int = 1000000000000000000,
    pool0_fee: int = 3000,
    pool1_fee: int = 500,
    pool0_tick: int = 30,
    pool1_tick: int = 30,
    pool0_t0: str = "0x1111111111111111111111111111111111111111",
    pool0_t1: str = "0x2222222222222222222222222222222222222222",
    pool1_t0: str = "0x1111111111111111111111111111111111111111",
    pool1_t1: str = "0x2222222222222222222222222222222222222222",
    pool0_sqrt: int = 79347087983666005045280518415,
    pool1_sqrt: int = 79347087983666005045280518415,
) -> dict:
    """生成合规的 T010 EIP-1898 探针 Mock 数据结构。"""
    return {
        "schema_version": "t010_coherent_probe/1.0",
        "probe_parameters": {
            "fixed_head_n": 40123456,
            "header_hash": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "recheck_hash": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "hash_matched": hash_matched,
            "final_head_observed": 40123456,
            "head_delta": 0,
            "eip1898_blockref": {
                "blockHash": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "requireCanonical": True,
            },
            "pools": [
                "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
                "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
            ],
        },
        "metrics": {
            "total_batch_calls": 12,
            "valid_decoded_fields_count": 12,
            "missing_or_failed_fields_count": 0,
            "final_verdict": upstream_verdict,
        },
        "pool_coherence": {
            "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca": {
                "coherent": True,
                "reasons": [],
                "slot0": {"sqrtPriceX96": pool0_sqrt, "tick": pool0_tick},
                "liquidity": pool0_liq,
                "fee": pool0_fee,
                "tickSpacing": 60,
                "token0": pool0_t0,
                "token1": pool0_t1,
            },
            "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a": {
                "coherent": True,
                "reasons": [],
                "slot0": {"sqrtPriceX96": pool1_sqrt, "tick": pool1_tick},
                "liquidity": pool1_liq,
                "fee": pool1_fee,
                "tickSpacing": 60,
                "token0": pool1_t0,
                "token1": pool1_t1,
            },
        },
    }


class TestT013LiveBounds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 使用外部 TMPDIR 保留 fixtures，严禁删除
        cls.tmp_base = os.environ.get("TMPDIR", "/Volumes/My Passport/Local-Migrations/codex-t2/tmp")
        cls.fixture_dir = tempfile.mkdtemp(prefix="t013_fixtures_", dir=cls.tmp_base)

    def _write_fixture(self, name: str, data: dict) -> str:
        filepath = os.path.join(self.fixture_dir, name)
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        return filepath

    def test_missing_input_file_returns_pendingunknown(self):
        """测试 missing: 输入文件缺失返回 PENDINGUNKNOWN_INPUT_MISSING，且 nofileexistsEV。"""
        res = run_t013_live_bounds(input_file_path=os.path.join(self.fixture_dir, "nonexistent.json"))
        self.assertEqual(res["final_verdict"], "PENDINGUNKNOWN_INPUT_MISSING")
        self.assertEqual(res["our_ev"], "UNKNOWN")
        self.assertIsNone(res["ev_usd"])
        self.assertFalse(res["metrics"]["input_exists"])
        self.assertIn("PENDINGUNKNOWN", res["assembled_conclusion"])
        self.assertIn("无法折算", res["usd_conversion_note"])

    def test_zero_liquidity_declines_verification(self):
        """测试 zero: 当某池当前流动性 L=0 时，强校验拒绝并判定 UNKNOWN_VERIFICATION_DECLINED。"""
        payload = create_mock_t010_payload(pool0_liq=0)
        fpath = self._write_fixture("zero_liq.json", payload)
        res = run_t013_live_bounds(input_file_path=fpath)
        self.assertEqual(res["final_verdict"], "UNKNOWN_VERIFICATION_DECLINED")
        self.assertEqual(res["our_ev"], "UNKNOWN")
        self.assertIsNone(res["ev_usd"])
        self.assertTrue(res["is_degenerate"])
        self.assertIn("liquidity_non_positive", str(res.get("validation_errors")))

    def test_zero_fee_is_allowed(self):
        """测试 zero 费率：当前规范规定 fee 允许为 0 (0 <= fee < 1000000)。"""
        payload = create_mock_t010_payload(pool0_fee=0, pool1_fee=0)
        fpath = self._write_fixture("zero_fee.json", payload)
        res = run_t013_live_bounds(input_file_path=fpath)
        self.assertNotEqual(res["final_verdict"], "UNKNOWN_VERIFICATION_DECLINED")
        self.assertEqual(res["metrics"]["verified_coherent_pools"], 2)

    def test_reversed_token_pair_declines_verification(self):
        """测试 reversed: 两池代币对不匹配或反向，强校验拒绝。"""
        payload = create_mock_t010_payload(
            pool1_t0="0x2222222222222222222222222222222222222222",
            pool1_t1="0x1111111111111111111111111111111111111111",
        )
        fpath = self._write_fixture("reversed_pair.json", payload)
        res = run_t013_live_bounds(input_file_path=fpath)
        self.assertEqual(res["final_verdict"], "UNKNOWN_VERIFICATION_DECLINED")
        self.assertIn("UNKNOWN", res["our_ev"])

    def test_hash_unverified_declines_verification(self):
        """测试 hashverifiedstatus 失败时，拒绝主张并返回 UNKNOWN。"""
        payload = create_mock_t010_payload(hash_matched=False)
        fpath = self._write_fixture("hash_mismatch.json", payload)
        res = run_t013_live_bounds(input_file_path=fpath)
        self.assertEqual(res["final_verdict"], "UNKNOWN_VERIFICATION_DECLINED")

    def test_crossed_boundary_protection(self):
        """测试 crossed: 边界截断保护，输入若试图跨越最近 tick spacing 边界，模型截断不会跨界。"""
        sqrt_current = 79347087983666005045280518415  # tick 30
        t_low, t_high, s_low, s_high = get_nearest_tick_bounds(30, 60)
        huge_amount = 10**30
        consumed, out, s_next = swap_exact_input_bounded(
            sqrt_price_current=sqrt_current,
            sqrt_price_limit=s_low,
            liquidity=10**18,
            amount_in=huge_amount,
            fee_pips=3000,
            zero_for_one=True,
        )
        self.assertEqual(s_next, s_low)
        self.assertLess(consumed, huge_amount)

    def test_l_positive_but_no_ev_conservative_claim(self):
        """测试 LpositivebutnoEV: 两池当前 L>0，但因无套利或无外部经济数据，ourEV=UNKNOWN，USD=null。"""
        payload = create_mock_t010_payload(
            pool0_sqrt=79347087983666005045280518415,
            pool1_sqrt=79347087983666005045280518415,
            pool0_tick=30,
            pool1_tick=30,
        )
        fpath = self._write_fixture("equal_price_no_arb.json", payload)
        res = run_t013_live_bounds(input_file_path=fpath)
        self.assertEqual(res["final_verdict"], "HYPOTHETICAL_FINITE_GEOMETRY_ZERO_OR_NEGATIVE")
        self.assertEqual(res["our_ev"], "UNKNOWN")
        self.assertIsNone(res["ev_usd"])
        self.assertFalse(res["persistent_opportunity_claimed"])
        self.assertEqual(res["metrics"]["best_profit_native"], 0)
        self.assertIn("无法折算，原因是 gas/tax/futureqbpriority/capital/execution unknown", res["usd_conversion_note"])
        self.assertIn("结论为负是完全可接受", res["assembled_conclusion"])

    def test_hypothetical_positive_ladder(self):
        """测试在有理论几何价差时，阶梯成功测得理论正向差值，但 EV 依然为 UNKNOWN，USD 为 null。"""
        # Pool 0: tick 40, fee 100
        # Pool 1: tick 20, fee 100
        # 两池均在 [0, 60] tick 边界内，但价格不同且费率低
        s0 = 79386762310000000000000000000
        s1 = 79307413650000000000000000000
        payload = create_mock_t010_payload(
            pool0_sqrt=s0,
            pool1_sqrt=s1,
            pool0_tick=40,
            pool1_tick=20,
            pool0_fee=100,
            pool1_fee=100,
        )
        fpath = self._write_fixture("arb_candidate.json", payload)
        res = run_t013_live_bounds(input_file_path=fpath)
        self.assertEqual(res["our_ev"], "UNKNOWN")
        self.assertIsNone(res["ev_usd"])
        self.assertFalse(res["persistent_opportunity_claimed"])
        self.assertIn("HYPOTHETICAL_FINITE_GEOMETRY", res["final_verdict"])
        self.assertFalse(res["is_degenerate"])

    def test_degenerate_detection_when_ladder_sample_too_small(self):
        """测试退化判据自检: 当几何无法支持足够阶梯 (n < 5) 时标记 DEGENERATE。"""
        # 构造 s_in 刚好在 limit 边缘
        t_low, t_high, s_low, s_high = get_nearest_tick_bounds(0, 60)
        payload = create_mock_t010_payload(
            pool0_sqrt=s_low,  # 触碰下限
            pool1_sqrt=s_low,
            pool0_tick=0,
            pool1_tick=0,
        )
        fpath = self._write_fixture("degenerate_sample.json", payload)
        res = run_t013_live_bounds(input_file_path=fpath)
        self.assertTrue(res["is_degenerate"])
        self.assertEqual(res["final_verdict"], "DEGENERATE")
        self.assertIn("DEGENERATE", res["assembled_conclusion"])


if __name__ == "__main__":
    unittest.main()
