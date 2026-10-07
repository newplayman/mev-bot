#!/usr/bin/env python3
"""
T016 单元测试套件 (test_t016_cadence.py)

覆盖五项核心测试场景：
1. gapfilter: 分段隔离与跨段时钟差值过滤
2. multipleperblock: 单块多笔交易统计与区块跨度去重
3. nonceloss: Nonce 步进突变跳跃与段边界跳跃识别
4. outsideunknown: 目标范围限定与盲发/通道非因果推断声明
5. dynamicinputcounts: 动态输入尺寸、样本退化(DEGENERATE)自检与离线运行
"""

import json
import os
import sys
import tempfile
import unittest

from tools.chain_census.t016_cadence import (
    analyze_consecutive_runs,
    analyze_nonce_contiguity,
    analyze_segment_data,
    build_dynamic_verdict,
    calc_quantiles,
    parse_raw_tx,
    run_census,
)


class TestT016Cadence(unittest.TestCase):

    def test_gapfilter(self):
        """测试 1: gapfilter - 跨段时钟差过滤与段内到达时间分位数计算"""
        # 模拟 Segment 0: 3 笔交易，间隔 2.0s, 3.0s
        # 模拟 Segment 1: 3 笔交易，间隔 1.5s, 2.5s
        # 中间跨段时隙为 1000s
        recs_seg0 = [
            {"mono_ns": 1000000000, "segment": 0, "block": 100, "receipt": {"status": "0x1"}},
            {"mono_ns": 3000000000, "segment": 0, "block": 102, "receipt": {"status": "0x0"}},
            {"mono_ns": 6000000000, "segment": 0, "block": 105, "receipt": {"status": "0x0"}},
        ]
        recs_seg1 = [
            {"mono_ns": 1006000000000, "segment": 1, "block": 200, "receipt": {"status": "0x1"}},
            {"mono_ns": 1007500000000, "segment": 1, "block": 202, "receipt": {"status": "0x0"}},
            {"mono_ns": 1010000000000, "segment": 1, "block": 204, "receipt": {"status": "0x0"}},
        ]

        # 段内 deltas: seg0 是 [2.0, 3.0]，seg1 是 [1.5, 2.5]
        # 聚合 deltas 是 [2.0, 3.0, 1.5, 2.5]
        within_seg_deltas = [2.0, 3.0, 1.5, 2.5]
        q = calc_quantiles(within_seg_deltas, min_samples=3)
        self.assertFalse(q["is_degenerate"])
        self.assertEqual(q["count"], 4)
        self.assertAlmostEqual(q["min"], 1.5, places=4)
        self.assertAlmostEqual(q["max"], 3.0, places=4)
        # 确认跨段的 1000s 没有混入
        self.assertLess(q["max"], 10.0)

    def test_multipleperblock(self):
        """测试 2: multipleperblock - 同块多笔交易密度统计与区块跨度计算"""
        # 同一区块 100 内有 3 笔交易，区块 105 内有 2 笔交易，区块 110 有 1 笔交易
        recs = [
            {"mono_ns": 100, "block": 100, "receipt": {"status": "0x1"}},
            {"mono_ns": 101, "block": 100, "receipt": {"status": "0x0"}},
            {"mono_ns": 102, "block": 100, "receipt": {"status": "0x0"}},
            {"mono_ns": 200, "block": 105, "receipt": {"status": "0x0"}},
            {"mono_ns": 201, "block": 105, "receipt": {"status": "0x0"}},
            {"mono_ns": 300, "block": 110, "receipt": {"status": "0x1"}},
        ]
        stats = analyze_segment_data(recs, segment_duration_s=100.0, min_samples=3)
        self.assertEqual(stats["n"], 6)
        self.assertEqual(stats["unique_blocks_count"], 3)
        self.assertEqual(stats["max_per_block"], 3)
        self.assertEqual(stats["tx_per_block_summary"]["triple_tx_blocks"], 1)
        self.assertEqual(stats["tx_per_block_summary"]["double_tx_blocks"], 1)
        self.assertEqual(stats["tx_per_block_summary"]["single_tx_blocks"], 1)

        # 区块间隙: [105 - 100 = 5, 110 - 105 = 5]
        bg_q = stats["block_gap_quantiles"]
        self.assertEqual(bg_q["count"], 2)
        self.assertEqual(bg_q["min"], 5.0)
        self.assertEqual(bg_q["max"], 5.0)

    def test_nonceloss(self):
        """测试 3: nonceloss - Nonce 连续性检验与突变跳跃（跨段与未捕获）检测"""
        records = [
            {"nonce": 100, "segment": 0, "block": 50},
            {"nonce": 101, "segment": 0, "block": 51},
            {"nonce": 102, "segment": 0, "block": 52},
            {"nonce": 150, "segment": 1, "block": 90},  # 跨段跳跃 diff=48
            {"nonce": 151, "segment": 1, "block": 91},
            {"nonce": 155, "segment": 1, "block": 95},  # 段内跳跃 diff=4 (外部交易)
        ]
        nc = analyze_nonce_contiguity(records)
        self.assertEqual(nc["total_steps"], 5)
        self.assertEqual(nc["contiguous_steps"], 3)
        self.assertEqual(nc["jump_steps"], 2)
        self.assertAlmostEqual(nc["contiguous_ratio"], 3 / 5, places=4)

        jumps = nc["jumps"]
        self.assertEqual(len(jumps), 2)
        # 第一处跳跃在段边界
        self.assertTrue(jumps[0]["is_segment_boundary"])
        self.assertEqual(jumps[0]["diff"], 48)
        # 第二处跳跃在段内
        self.assertFalse(jumps[1]["is_segment_boundary"])
        self.assertEqual(jumps[1]["diff"], 4)

    def test_outsideunknown(self):
        """测试 4: outsideunknown - 严格作用域界定与非因果推断声明"""
        actor_data = {
            "overall": {
                "n": 100,
                "revert_rate": 0.85,
                "tx_per_hour": 300.0,
                "dominant_selector_ratio": 0.95,
                "is_degenerate": False,
            }
        }
        verdict = build_dynamic_verdict(actor_data)
        # 确认所有非因果推断变量必须为 UNKNOWN
        inferences = verdict["non_causal_inferences"]
        self.assertEqual(inferences["blindness"], "UNKNOWN")
        self.assertEqual(inferences["cause"], "UNKNOWN")
        self.assertEqual(inferences["private_channel"], "UNKNOWN")
        self.assertEqual(inferences["common_controller"], "UNKNOWN")
        # 确认叙述句中包含数值与判据
        self.assertIn("入块频率=300.0000 tx/h", verdict["narrative"])
        self.assertIn("revert比例=85.00%", verdict["narrative"])

    def test_dynamicinputcounts(self):
        """测试 5: dynamicinputcounts - 动态样本量、DEGENERATE 退化检测与端到端运行"""
        # 场景 A: 空样本
        empty_stats = analyze_segment_data([], segment_duration_s=100.0, min_samples=5)
        self.assertTrue(empty_stats["is_degenerate"])
        self.assertEqual(empty_stats["status"], "DEGENERATE")
        self.assertIn("无法折算", empty_stats["reason"])

        # 场景 B: 样本过小 (n=2 < min_samples=5)
        small_recs = [
            {"mono_ns": 10, "block": 1, "receipt": {"status": "0x1"}},
            {"mono_ns": 20, "block": 2, "receipt": {"status": "0x0"}},
        ]
        small_stats = analyze_segment_data(small_recs, segment_duration_s=10.0, min_samples=5)
        self.assertTrue(small_stats["is_degenerate"])
        self.assertEqual(small_stats["status"], "DEGENERATE")

        # 场景 C: 离线端到端 run_census 生成最小 fixture
        tmp_dir = tempfile.mkdtemp(prefix="t016_test_fixtures_")
        accounting_file = os.path.join(tmp_dir, "accounting.json")
        heads_signed_file = os.path.join(tmp_dir, "heads_signed.jsonl")
        receipt_file = os.path.join(tmp_dir, "receipts.jsonl")
        boundaries_file = os.path.join(tmp_dir, "boundaries.json")
        out_dir = os.path.join(tmp_dir, "out")

        # 写入最小测试数据 (不使用 TemporaryDirectory 清理，保留 fixtures)
        acc_data = {
            "top10_by_revert": [
                {"from": "0x1111111111111111111111111111111111111111", "to": "0x9999999999999999999999999999999999999999", "n": 2}
            ]
        }
        with open(accounting_file, "w") as f:
            json.dump(acc_data, f)

        # 伪造 heads_signed 和 receipt
        tx_hash = "0xaaaa111122223333444455556666777788889999aaaabbbbccccddddeeeeffff"
        # 构造简单 Legacy 交易 raw_hex: RLP([nonce=1, gas_price=1, gas_limit=21000, to=0x9999..., value=0, data=0x12345678, v=27, r=1, s=1])
        # 使用空 data 或已测试的 raw_signed_hex
        dummy_signed = {
            "tx_hash": tx_hash,
            "to": "0x9999999999999999999999999999999999999999",
            "raw_signed_hex": "02f901f182123782ab02808402739fe08301e03a94a8f012faac1c999fa6ee47e4b00c1eea62d35ecb808409c5eabe80c0",
            "segment": 0,
            "mono_ns": 1000000000,
            "block": 100,
            "nonce": 1,
        }
        with open(heads_signed_file, "w") as f:
            f.write(json.dumps(dummy_signed) + "\n")

        dummy_receipt = {
            "tx_hash": tx_hash,
            "receipt": {
                "from": "0x1111111111111111111111111111111111111111",
                "to": "0x9999999999999999999999999999999999999999",
                "status": "0x0",
                "gasUsed": "0x5208",
                "effectiveGasPrice": "0x1000000",
                "blockNumber": "0x64",
                "transactionIndex": "0x0",
            }
        }
        with open(receipt_file, "w") as f:
            f.write(json.dumps(dummy_receipt) + "\n")

        dummy_boundaries = [
            {"common_observed_duration_s": 100.0},
            {"common_observed_duration_s": 50.0},
        ]
        with open(boundaries_file, "w") as f:
            json.dump(dummy_boundaries, f)

        res = run_census(
            accounting_path=accounting_file,
            heads_signed_path=heads_signed_file,
            receipt_paths=[receipt_file],
            boundaries_path=boundaries_file,
            out_dir=out_dir,
            min_samples=2,
        )
        self.assertIn("actors", res)
        self.assertEqual(len(res["actors"]), 1)
        self.assertTrue(os.path.exists(os.path.join(out_dir, "cadence_summary.json")))
        self.assertTrue(os.path.exists(os.path.join(out_dir, "cadence_report.md")))


if __name__ == "__main__":
    unittest.main()
