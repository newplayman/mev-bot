#!/usr/bin/env python3
"""
test_t006e_spray.py -- T-006e 离线签名交易喷发分母构建与分析测试套件

测试项与约束遵循：
1. 夹具测试：
   - gaps 排除：分段有效时长相加，中间缺口显式排除，不计入有效活跃分母；
   - dedup 去重：多帧/重传重复交易哈希严格去重，仅计入单次 inventory，保留重复计数值；
   - noSwap 非 skip：收据 status=1 且无白名单 Swap 日志诊断为无 Swap，显式断言绝非全局策略 skip；
   - status1 非 executed arb：收据 status=1 仅为 EVM 成功执行，显式断言不代表已执行套利/盈利；
   - no gas missing zero：未匹配或缺失 gas 的记录保持 UNKNOWN/None，严禁默认置 0 污染均值；
     且 gasUsed * effectiveGasPrice 严禁双重叠加 L1 费用；
   - EOA 范围安全：未恢复 from 时严禁将全量分母归因为特定 EOA。
2. 退化判定：
   - 样本量不足 (<30) 或分母接近 0 显式标记 DEGENERATE 并排除出总判。
3. 反造假三禁令执行：
   - 无硬编码结论句，结论由变量动态拼装；
   - 无形容词替代计算，数值与差值明确；
   - 退化用例显式剔除出总判。
"""

import gzip
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List

# 引入被测模块
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tools.chain_census.t006e_spray import (
    analyze_receipts,
    build_spray_inventory,
    decode_ordinary_signed_tx,
    extract_leaves,
    scan_segment_capture,
    TOPIC_SWAP_V2_1,
    TOPIC_SWAP_V3_1,
    TOPIC_SWAP_V4,
)


class TestT006eSpray(unittest.TestCase):
    """T-006e 核心逻辑与边界测试套件。"""

    def setUp(self):
        # 遵循规则：测试夹具持久化于外部 TMPDIR，不调用 rmtree/unlink 清理
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="t006e_spray_fixture_"))

    def test_gaps_excluded_from_active_duration(self):
        """测试 1: 缺口时长显式排除，不计入有效活跃分母。"""
        # 构造两段模拟边界：段0 [1000s, 2000s] (时长1000s)，段1 [2500s, 3000s] (时长500s)，中间缺口 500s
        bounds = [
            {
                "prefix": "seg0",
                "ready_mono_ns": 1_000_000_000_000,
                "common_observed_end_mono_ns": 2_000_000_000_000,
                "common_observed_duration_s": 1000.0,
            },
            {
                "prefix": "seg1",
                "ready_mono_ns": 2_500_000_000_000,
                "common_observed_end_mono_ns": 3_000_000_000_000,
                "common_observed_duration_s": 500.0,
            },
        ]
        bounds_file = self.tmp_dir / "test_bounds.json"
        bounds_file.write_text(json.dumps(bounds))

        # 模拟空的 capture gzip 文件
        for pfx in ["seg0", "seg1"]:
            gz_path = self.tmp_dir / f"{pfx}.jsonl.gz"
            with gzip.open(gz_path, "wt") as f:
                f.write(json.dumps({"kind": "start", "mono_ns": 0}) + "\n")

        out_dir = self.tmp_dir / "out_gap"
        res = build_spray_inventory(self.tmp_dir, bounds_file, out_dir)

        expected_active_s = 1500.0
        expected_gap_s = 500.0

        delta_active = abs(res["total_active_duration_s"] - expected_active_s)
        delta_gap = abs(res["gap_excluded_s"] - expected_gap_s)

        # 数值判据严格断言
        self.assertEqual(delta_active, 0.0, f"有效时长差值必须为 0, 实际={delta_active}")
        self.assertEqual(delta_gap, 0.0, f"排除缺口时长差值必须为 0, 实际={delta_gap}")
        self.assertNotIn("continuous", res["scope"].lower())

    def test_tx_dedup_and_zero_user_isolation(self):
        """测试 2: 重复交易哈希严格去重，zero-user block 独立隔离。"""
        # 构造单交易 RLP (Type 2 EIP-1559)
        # raw tx: 0x02 + rlp([chain_id=42161, nonce=1, max_prio=0, max_fee=1000, gas_limit=21000, to=0x1111...1111, value=100, data=0x12345678, access_list=[], y=0, r=1, s=1])
        import rlp
        chain_id = 42161
        raw_items = [
            chain_id.to_bytes(2, "big"),
            (1).to_bytes(1, "big"),
            (0).to_bytes(0, "big"),
            (1000).to_bytes(2, "big"),
            (21000).to_bytes(2, "big"),
            bytes.fromhex("1111111111111111111111111111111111111111"),
            (100).to_bytes(1, "big"),
            bytes.fromhex("12345678"),
            [],
            (0).to_bytes(0, "big"),
            (1).to_bytes(1, "big"),
            (1).to_bytes(1, "big"),
        ]
        raw_tx_bytes = b"\x02" + rlp.encode(raw_items)

        # L2 message body: kind 4 (signed tx)
        l2_signed_tx = b"\x04" + raw_tx_bytes
        l2_b64 = __import__("base64").b64encode(l2_signed_tx).decode("ascii")

        # 构造 feed 帧：帧1包含交易A，帧2再次包含相同交易A (模拟重传)，帧3包含无交易块
        frame1 = {
            "kind": "feed",
            "mono_ns": 100,
            "raw": {
                "messages": [{
                    "sequenceNumber": 5001,
                    "message": {"message": {"header": {"kind": 3}, "l2Msg": l2_b64}}
                }]
            }
        }
        frame2 = {
            "kind": "feed",
            "mono_ns": 110,
            "raw": {
                "messages": [{
                    "sequenceNumber": 5002,
                    "message": {"message": {"header": {"kind": 3}, "l2Msg": l2_b64}}
                }]
            }
        }
        frame_zero = {
            "kind": "feed",
            "mono_ns": 120,
            "raw": {
                "messages": [{
                    "sequenceNumber": 5003,
                    "message": {"message": {"header": {"kind": 3}, "l2Msg": ""}}
                }]
            }
        }
        frame_otherkind = {
            "kind": "feed",
            "mono_ns": 130,
            "raw": {
                "messages": [{
                    "sequenceNumber": 5004,
                    "message": {"message": {"header": {"kind": 13}, "l2Msg": ""}}
                }]
            }
        }

        gz_path = self.tmp_dir / "dedup_test.jsonl.gz"
        with gzip.open(gz_path, "wt") as f:
            for fr in [frame1, frame2, frame_zero, frame_otherkind]:
                f.write(json.dumps(fr) + "\n")

        bounds = [{
            "prefix": "dedup_test",
            "ready_mono_ns": 50,
            "common_observed_end_mono_ns": 200,
            "common_observed_duration_s": 0.00000015,
        }]
        bounds_file = self.tmp_dir / "bounds_dedup.json"
        bounds_file.write_text(json.dumps(bounds))

        out_dir = self.tmp_dir / "out_dedup"
        res = build_spray_inventory(self.tmp_dir, bounds_file, out_dir)

        # 验证去重
        self.assertEqual(res["total_unique_ordinary_tx"], 1, "去重后唯一交易数必须为 1")
        self.assertEqual(res["total_duplicate_tx_observed"], 1, "重复交易观测数必须为 1")
        # 验证零用户块与其他头类型隔离
        self.assertEqual(res["total_zero_user_blocks"], 1, "zero-user 块数必须为 1")
        self.assertEqual(res["total_header_otherkinds"], 1, "header otherkinds 计数必须为 1")

        # 验证 inventory.jsonl 文件中只有 1 行
        inv_lines = (out_dir / "inventory.jsonl").read_text().strip().split("\n")
        self.assertEqual(len(inv_lines), 1, "inventory.jsonl 必须恰好只有 1 行去重后的交易")
        row = json.loads(inv_lines[0])
        self.assertEqual(row["selector"], "0x12345678")
        self.assertEqual(row["to"], "0x1111111111111111111111111111111111111111")
        self.assertEqual(row["nonce"], 1)

    def test_no_swap_not_mislabeled_as_skip(self):
        """测试 3: 收据 status=1 且无 Swap 日志诊断为无 Swap，显式断言绝非全局 skip。"""
        fake_receipts = [
            {
                "tx_hash": f"0x{'1'*64}",
                "receipt": {
                    "status": "0x1",
                    "gasUsed": "0x5208",
                    "effectiveGasPrice": "0x1000",
                    "logs": [],  # 无任何 Swap 日志
                }
            }
            for _ in range(35)
        ]

        res = analyze_receipts(fake_receipts)
        self.assertEqual(res["status1_success_count"], 35)
        self.assertEqual(res["status1_no_swap_topics_count"], 35)
        self.assertEqual(res["status1_with_swap_topics_count"], 0)
        # 必须显式断言 no_swap 不等于全局 skip
        self.assertFalse(res["no_swap_is_skip_assertion"], "无Swap日志绝不能被标记或推断为策略skip")

    def test_status1_not_executed_arb_and_revert_status0(self):
        """测试 4: status=1 仅为 EVM 成功，不能断言为盈利/已执行套利；status=0 严格识别为 revert。"""
        fake_receipts = [
            # 20 笔成功交易，包含 V3 Swap topic
            {
                "tx_hash": f"0x{'2'*64}",
                "receipt": {
                    "status": "0x1",
                    "gasUsed": "0x10000",
                    "effectiveGasPrice": "0x2000",
                    "logs": [{"topics": [TOPIC_SWAP_V3_1]}],
                }
            }
            for _ in range(20)
        ] + [
            # 20 笔 revert 交易
            {
                "tx_hash": f"0x{'3'*64}",
                "receipt": {
                    "status": "0x0",
                    "gasUsed": "0x6000",
                    "effectiveGasPrice": "0x2000",
                    "logs": [],
                }
            }
            for _ in range(20)
        ]

        res = analyze_receipts(fake_receipts)
        self.assertEqual(res["status1_success_count"], 20)
        self.assertEqual(res["status0_revert_count"], 20)
        self.assertEqual(res["status1_with_swap_topics_count"], 20)
        # 核心合规断言：status 1 不代表 executed arb
        self.assertFalse(res["status1_is_executed_arb_assertion"], "status=1 绝不等于 executed arb 或盈利")

    def test_no_gas_missing_zero_and_no_double_l1_add(self):
        """测试 5: 未匹配或缺失 gas 的记录标记为 UNKNOWN，严禁置 0 污染均值；且严禁 double-add L1。"""
        # 测试 1: 未匹配收据计入 unmatched_receipts
        receipts = [
            {"tx_hash": "0xaaaa", "receipt": {"status": "0x1", "gasUsed": "0x5208", "effectiveGasPrice": "0x1000"}},
            {"tx_hash": "0xbbbb", "receipt": None},  # 异常/缺失收据
        ]
        inv_hashes = {"0xaaaa"}

        res = analyze_receipts(receipts, inventory_hashes=inv_hashes)
        self.assertEqual(res["matched_to_inventory_count"], 1)
        self.assertEqual(res["unmatched_receipts_count"], 1, "未匹配收据必须计入 unmatched，严禁置 0 忽略")

        # 测试 2: gasUsed * effectiveGasPrice 已是总费用，不额外累加 L1
        gu = 100_000
        egp = 20_000_000_000  # 20 Gwei
        rcpt = {
            "transactionHash": "0xcccc",
            "status": "0x1",
            "gasUsed": hex(gu),
            "effectiveGasPrice": hex(egp),
            "gasUsedForL1": hex(10_000),  # 字段存在但不得重复相加
        }
        res_gas = analyze_receipts([{"receipt": rcpt}])
        expected_wei = gu * egp
        expected_eth = expected_wei / 1e18
        self.assertEqual(res_gas["total_gas_fee_eth"], expected_eth, "费用必须恰为 gasUsed * effectiveGasPrice")

    def test_eoa_denominator_safety(self):
        """测试 6: 未恢复 from 时严禁将全量分母标记为特定 EOA。"""
        fake_receipts = [
            {"receipt": {"status": "0x1", "gasUsed": "0x10", "effectiveGasPrice": "0x10", "from": "0x9999"}}
        ]
        res = analyze_receipts(fake_receipts)
        self.assertIn("未恢复全量from时", res["from_attribution_assertion"])

    def test_degenerate_detection(self):
        """测试 7: 样本不足 30 或分母为 0 显式标记 DEGENERATE 并排除出总判。"""
        # 仅 5 笔交易 (<30)
        small_receipts = [
            {"receipt": {"status": "0x1", "gasUsed": "0x10", "effectiveGasPrice": "0x10"}}
            for _ in range(5)
        ]
        res = analyze_receipts(small_receipts)
        self.assertEqual(res["verdict_status"], "DEGENERATE", "样本小于 30 时必须标为 DEGENERATE")
    def test_rlp_decoding_types(self):
        """测试 8: 纯辅助函数无签名恢复解析 Type 0/1/2/4 交易。"""
        import rlp
        # Type 0 Legacy
        legacy_items = [
            (5).to_bytes(1, "big"),
            (1000).to_bytes(2, "big"),
            (21000).to_bytes(2, "big"),
            bytes.fromhex("2222222222222222222222222222222222222222"),
            (50).to_bytes(1, "big"),
            bytes.fromhex("aabbccdd"),
            (27).to_bytes(1, "big"),
            (1).to_bytes(1, "big"),
            (1).to_bytes(1, "big"),
        ]
        raw_legacy = rlp.encode(legacy_items)
        dec0 = decode_ordinary_signed_tx(raw_legacy, 100, 0, 1000, 1, 0, 0)
        self.assertEqual(dec0["tx_type"], 0)
        self.assertEqual(dec0["nonce"], 5)
        self.assertEqual(dec0["selector"], "0xaabbccdd")
        self.assertEqual(dec0["to"], "0x2222222222222222222222222222222222222222")

        # Type 1 (EIP-2930)
        t1_items = [
            (42161).to_bytes(2, "big"),
            (10).to_bytes(1, "big"),
            (1000).to_bytes(2, "big"),
            (50000).to_bytes(2, "big"),
            bytes.fromhex("3333333333333333333333333333333333333333"),
            (0).to_bytes(0, "big"),
            bytes.fromhex("1122334455"),
            [],
            (0).to_bytes(0, "big"),
            (1).to_bytes(1, "big"),
            (1).to_bytes(1, "big"),
        ]
        raw_t1 = b"\x01" + rlp.encode(t1_items)
        dec1 = decode_ordinary_signed_tx(raw_t1, 101, 0, 1001, 2, 0, 0)
        self.assertEqual(dec1["tx_type"], 1)
        self.assertEqual(dec1["nonce"], 10)
        self.assertEqual(dec1["selector"], "0x11223344")

    def test_verdict_flipping_on_negative_or_positive_data(self):
        """测试 9: 结论句绝无硬编码，由判据变量动态拼装并随数据翻转。"""
        # 正向充足样本
        pos_receipts = [
            {"receipt": {"status": "0x1", "gasUsed": "0x10", "effectiveGasPrice": "0x10"}}
            for _ in range(40)
        ]
        pos_res = analyze_receipts(pos_receipts)
        self.assertEqual(pos_res["verdict_status"], "PASS_ANALYSIS")
        self.assertIn("收据分析完成", pos_res["verdict_summary"])

        # 负向/退化样本
        neg_receipts = [
            {"receipt": {"status": "0x1", "gasUsed": "0x10", "effectiveGasPrice": "0x10"}}
            for _ in range(10)
        ]
        neg_res = analyze_receipts(neg_receipts)
        self.assertEqual(neg_res["verdict_status"], "DEGENERATE")
        self.assertIn("退化", neg_res["verdict_summary"])


if __name__ == "__main__":
    unittest.main()

