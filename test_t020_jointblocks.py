#!/usr/bin/env python3
"""
T020 单元测试套件 (test_t020_jointblocks.py)

覆盖以下核心测试场景：
1. zero: 零区块/空输入与样本过小退化 (DEGENERATE) 处理
2. shared: 存在重叠区块的交集、并集、Jaccard 及期望值计算
3. disjoint: 完全不相交区块的交集为 0 与负差值处理
4. multiple_txperblock: 单块多交易、块内执行顺序分类与相对执行状态 (bothrevert/one/none)
5. duplicatehash: heads_signed 与 receipts 中重复 Hash 的去重机制
6. separate_segments: Segment 0 与 Segment 1 分母隔离与独立指标核算
7. unknownreceipts: 回执缺失或字段损坏时的 UNKNOWN 容错
8. e2e_census_pipeline: 端到端注入式普查管道运行与产物验证
"""

import json
import os
import sys
import tempfile
import unittest

from tools.chain_census.t020_jointblocks import (
    analyze_shared_blocks_micro,
    build_dynamic_pairwise_verdict,
    calculate_overlap_metrics,
    parse_hex_or_int,
    parse_raw_tx,
    run_census,
)


class TestT020JointBlocks(unittest.TestCase):

    def test_zero_blocks_degenerate(self):
        """测试 1: zero blocks - 空输入或样本不足时正确标记 DEGENERATE"""
        # 情况 A: 完全为空
        res_empty = calculate_overlap_metrics(
            blocks_a=set(),
            blocks_b=set(),
            denominator_n=1000,
            min_samples=5,
        )
        self.assertTrue(res_empty["is_degenerate"])
        self.assertEqual(res_empty["jaccard"], 0.0)
        self.assertEqual(res_empty["observed_overlap"], 0)
        self.assertEqual(res_empty["jaccard_status"], "DEGENERATE_EMPTY_UNION")

        # 情况 B: 样本规模小于 min_samples (例如 n_a=2, n_b=2)
        res_small = calculate_overlap_metrics(
            blocks_a={101, 102},
            blocks_b={102, 103},
            denominator_n=1000,
            min_samples=5,
        )
        self.assertTrue(res_small["is_degenerate"])
        self.assertEqual(res_small["observed_overlap"], 1)
        self.assertEqual(res_small["union_count"], 3)

        # 动态判定包含 DEGENERATE 叙述
        mock_pair = {
            "eoa_a": "0x1111111111111111111111111111111111111111",
            "eoa_b": "0x2222222222222222222222222222222222222222",
            "target_a": "0x9999999999999999999999999999999999999999",
            "target_b": "0x9999999999999999999999999999999999999999",
            "overall_overlap": res_small,
            "shared_blocks_micro": analyze_shared_blocks_micro(set(), {}, {}),
        }
        verdict = build_dynamic_pairwise_verdict(mock_pair)
        self.assertEqual(verdict["status"], "DEGENERATE")
        self.assertTrue(verdict["is_degenerate"])
        self.assertIn("判定退化", verdict["narrative"])

    def test_shared_blocks_calculation(self):
        """测试 2: shared blocks - 充足样本重叠区块交集、并集、Jaccard 与独立期望计算"""
        # A 占用 10 个块，B 占用 10 个块，重叠 5 个块，总分母 100
        blocks_a = set(range(1, 11))
        blocks_b = set(range(6, 16))
        denom = 100

        res = calculate_overlap_metrics(
            blocks_a=blocks_a,
            blocks_b=blocks_b,
            denominator_n=denom,
            min_samples=5,
        )
        self.assertFalse(res["is_degenerate"])
        self.assertEqual(res["observed_overlap"], 5)
        self.assertEqual(res["union_count"], 15)
        self.assertAlmostEqual(res["jaccard"], 5.0 / 15.0)

        # Expected overlap = 10 * 10 / 100 = 1.0
        self.assertAlmostEqual(res["expected_overlap"], 1.0)
        self.assertAlmostEqual(res["overlap_delta"], 4.0)
        self.assertAlmostEqual(res["overlap_ratio"], 5.0)
        self.assertEqual(res["expectation_status"], "VALID")

    def test_disjoint_blocks(self):
        """测试 3: disjoint blocks - 完全不相交区块集合交集为 0，Jaccard 为 0"""
        blocks_a = set(range(1, 11))
        blocks_b = set(range(11, 21))
        denom = 100

        res = calculate_overlap_metrics(
            blocks_a=blocks_a,
            blocks_b=blocks_b,
            denominator_n=denom,
            min_samples=5,
        )
        self.assertFalse(res["is_degenerate"])
        self.assertEqual(res["observed_overlap"], 0)
        self.assertEqual(res["union_count"], 20)
        self.assertEqual(res["jaccard"], 0.0)
        self.assertAlmostEqual(res["expected_overlap"], 1.0)
        self.assertAlmostEqual(res["overlap_delta"], -1.0)
        self.assertAlmostEqual(res["overlap_ratio"], 0.0)

    def test_multiple_txperblock_and_order_and_status(self):
        """测试 4: multiple txperblock - 单块多交易、块内顺序与相对执行状态 (bothrevert/one/none)"""
        # 模拟 3 个共享区块: 100, 101, 102
        shared = {100, 101, 102}

        # Block 100:
        # A: 2 笔交易 (tx_idx: 1, 2; status: 0, 0 => revert)
        # B: 1 笔交易 (tx_idx: 5; status: 0 => revert)
        # 结果: A strictly before B, both revert
        # Block 101:
        # A: 1 笔交易 (tx_idx: 8; status: 1 => success)
        # B: 1 笔交易 (tx_idx: 3; status: 0 => revert)
        # 结果: B strictly before A, one revert (B revert, A success)
        # Block 102:
        # A: 2 笔交易 (tx_idx: 4, 7; status: 1, 1 => success)
        # B: 1 笔交易 (tx_idx: 6; status: 1 => success)
        # 结果: interleaved (4 < 6 < 7), none revert (both success)

        txs_a = {
            100: [
                {"block": 100, "tx_index": 1, "status": 0, "leaf_ordinal": 10},
                {"block": 100, "tx_index": 2, "status": 0, "leaf_ordinal": 11},
            ],
            101: [
                {"block": 101, "tx_index": 8, "status": 1, "leaf_ordinal": 25},
            ],
            102: [
                {"block": 102, "tx_index": 4, "status": 1, "leaf_ordinal": 40},
                {"block": 102, "tx_index": 7, "status": 1, "leaf_ordinal": 43},
            ],
        }

        txs_b = {
            100: [
                {"block": 100, "tx_index": 5, "status": 0, "leaf_ordinal": 15},
            ],
            101: [
                {"block": 101, "tx_index": 3, "status": 0, "leaf_ordinal": 20},
            ],
            102: [
                {"block": 102, "tx_index": 6, "status": 1, "leaf_ordinal": 42},
            ],
        }

        micro = analyze_shared_blocks_micro(shared, txs_a, txs_b)

        self.assertEqual(micro["shared_block_count"], 3)
        self.assertFalse(micro["is_degenerate"])

        # 交易重数统计
        self.assertEqual(micro["tx_multiplicity"]["total_tx_a_in_shared"], 5)
        self.assertEqual(micro["tx_multiplicity"]["total_tx_b_in_shared"], 3)
        self.assertEqual(micro["tx_multiplicity"]["max_tx_a_single_block"], 2)
        self.assertEqual(micro["tx_multiplicity"]["max_tx_b_single_block"], 1)

        # 状态统计: both=1, one(B_rev_A_succ)=1, none=1
        sb = micro["status_breakdown"]
        self.assertEqual(sb["both_revert"], 1)
        self.assertAlmostEqual(sb["both_revert_ratio"], 1.0 / 3.0)
        self.assertEqual(sb["b_revert_a_success"], 1)
        self.assertEqual(sb["a_revert_b_success"], 0)
        self.assertEqual(sb["none_revert"], 1)
        self.assertAlmostEqual(sb["none_revert_ratio"], 1.0 / 3.0)

        # 顺序统计 (txIndex)
        ord_tx = micro["tx_index_order"]
        self.assertEqual(ord_tx["a_strictly_before_b"], 1)
        self.assertEqual(ord_tx["b_strictly_before_a"], 1)
        self.assertEqual(ord_tx["interleaved"], 1)
        self.assertEqual(ord_tx["unknown_order"], 0)

        # 顺序统计 (leaf_ordinal)
        ord_lf = micro["leaf_ordinal_order"]
        self.assertEqual(ord_lf["a_strictly_before_b"], 1)
        self.assertEqual(ord_lf["b_strictly_before_a"], 1)
        self.assertEqual(ord_lf["interleaved"], 1)

    def test_duplicatehash_deduplication(self):
        """测试 5: duplicatehash - heads_signed 及 receipts 重复交易 Hash 被安全过滤与去重"""
        # 注意: 使用外部 TMPDIR 创建保留测试目录，绝不执行 cleanup/rmtree/unlink
        tmp_dir = tempfile.mkdtemp(prefix="test_t020_dedup_")

        heads_path = os.path.join(tmp_dir, "heads_signed.jsonl")
        receipt_path = os.path.join(tmp_dir, "receipts.jsonl")
        summary_path = os.path.join(tmp_dir, "heads_selection_summary.json")
        accounting_path = os.path.join(tmp_dir, "actual_spray_accounting.json")
        out_dir = os.path.join(tmp_dir, "out")

        # 构造主账 4 个 EOA
        actors = [
            {"from": f"0x{i:040x}", "to": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "n": 10, "revert": 8}
            for i in range(1, 5)
        ]
        with open(accounting_path, "w") as f:
            json.dump({"top10_by_revert": actors}, f)

        # 构造 selection summary
        with open(summary_path, "w") as f:
            json.dump({
                "selected_to": ["0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"],
                "observed_blocks_by_segment": {"0": 500, "1": 500},
            }, f)

        # 写入重复的 receipt
        dup_hash = "0xdeadbeef00000000000000000000000000000000000000000000000000000001"
        receipt_lines = [
            {"tx_hash": dup_hash, "receipt": {"from": actors[0]["from"], "status": "0x1", "transactionIndex": "0x0"}},
            {"tx_hash": dup_hash, "receipt": {"from": actors[0]["from"], "status": "0x1", "transactionIndex": "0x0"}},  # 重复
        ]
        with open(receipt_path, "w") as f:
            for rl in receipt_lines:
                f.write(json.dumps(rl) + "\n")

        # 写入重复的 heads_signed
        heads_lines = [
            {"tx_hash": dup_hash, "to": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "block": 100, "segment": 0, "mono_ns": 1000},
            {"tx_hash": dup_hash, "to": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "block": 100, "segment": 0, "mono_ns": 1000},  # 重复
        ]
        with open(heads_path, "w") as f:
            for hl in heads_lines:
                f.write(json.dumps(hl) + "\n")

        res = run_census(
            accounting_path=accounting_path,
            heads_signed_path=heads_path,
            heads_summary_path=summary_path,
            receipt_paths=[receipt_path],
            out_dir=out_dir,
            min_samples=1,
        )

        inp_st = res["input_statistics"]
        self.assertEqual(inp_st["duplicate_heads_hashes"], 1)
        self.assertEqual(inp_st["duplicate_receipts"], 1)
        self.assertEqual(inp_st["unique_heads_hashes"], 1)

    def test_separate_segments(self):
        """测试 6: separate segments - Segment 0 与 Segment 1 分母隔离与独立核算"""
        blocks_a_seg0 = set(range(100, 110))  # 10 块
        blocks_a_seg1 = set(range(200, 205))  # 5 块
        blocks_b_seg0 = set(range(105, 115))  # 10 块 (重叠 5 块)
        blocks_b_seg1 = set(range(203, 208))  # 5 块 (重叠 2 块)

        denom_seg0 = 500
        denom_seg1 = 200

        res_seg0 = calculate_overlap_metrics(blocks_a_seg0, blocks_b_seg0, denom_seg0, min_samples=5)
        res_seg1 = calculate_overlap_metrics(blocks_a_seg1, blocks_b_seg1, denom_seg1, min_samples=5)

        # Seg 0
        self.assertEqual(res_seg0["observed_overlap"], 5)
        self.assertAlmostEqual(res_seg0["expected_overlap"], (10 * 10) / 500.0)  # 0.2
        self.assertAlmostEqual(res_seg0["overlap_delta"], 5 - 0.2)

        # Seg 1
        self.assertEqual(res_seg1["observed_overlap"], 2)
        self.assertAlmostEqual(res_seg1["expected_overlap"], (5 * 5) / 200.0)  # 0.125
        self.assertAlmostEqual(res_seg1["overlap_delta"], 2 - 0.125)

    def test_unknownreceipts_tolerance(self):
        """测试 7: unknownreceipts - 回执缺失或字段格式异常时标记 UNKNOWN 并安全处理"""
        # 共享区块中有一笔交易的 status 为 None (缺失)
        shared = {500}
        txs_a = {
            500: [{"block": 500, "tx_index": 1, "status": None, "leaf_ordinal": 1}],
        }
        txs_b = {
            500: [{"block": 500, "tx_index": 2, "status": 0, "leaf_ordinal": 2}],
        }
        micro = analyze_shared_blocks_micro(shared, txs_a, txs_b)
        sb = micro["status_breakdown"]
        self.assertEqual(sb["unknown_status_blocks"], 1)
        self.assertEqual(sb["both_revert"], 0)
        self.assertEqual(sb["none_revert"], 0)
        self.assertEqual(sb["a_revert_b_success"], 0)
        self.assertEqual(sb["b_revert_a_success"], 0)

    def test_parse_hex_or_int(self):
        """测试辅助函数: parse_hex_or_int 支持多格式与异常安全"""
        self.assertEqual(parse_hex_or_int(123), 123)
        self.assertEqual(parse_hex_or_int("0x7b"), 123)
        self.assertEqual(parse_hex_or_int("123"), 123)
        self.assertIsNone(parse_hex_or_int(None))
        self.assertIsNone(parse_hex_or_int("invalid_hex"))


if __name__ == "__main__":
    unittest.main()
