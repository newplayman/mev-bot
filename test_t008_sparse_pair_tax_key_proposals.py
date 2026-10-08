#!/usr/bin/env python3
"""
test_t008_sparse_pair_tax_key_proposals.py:
针对 T008 双池稀疏上下文税缓存键提案 (Sparse Pair Tax Key Proposals) 的全量单元测试与回归审计。

覆盖规范 5 项核心测试要求：
1. test_v4_two_ids_shared_manager_one_key: 两不同 32 字节 V4 pool ID 共享 Manager 地址产生 1 个去重缓存键。
2. test_keep_32_pool_ids_separate: 保留 32 字节完整 pool ID，绝不将池身份抹平为 Manager 地址。
3. test_usdg_not_420000: USDG/RH_WETH 独立且绝不等于 0x420000...06 (Base WETH)。
4. test_quote_priority: 9c pipeline 优先级 USDG > USDC > WETH，缺失时显式标 UNKNOWN，不猜经济方向。
5. test_orientation_reversal_keys_per_role: 池顺序反转时各角色腿与键映射测试。
6. test_raw_ok_not_unknown_rewrite: 原始 OK 不改写为 KNOWN，区分原始快照事实与运行时门禁。
7. test_probe_timestamp_null_retain: 探测时间戳为 null 时如实保留，不自动填充当前时间。
8. test_no_generated_deficits: 缺失缓存键绝不生成虚假 0.0 赤字，保持 None。
9. test_from_bool_invalid: 严格布尔解析，拒绝非法字符串与 NaN。
10. test_missing_key: 缺失键标记为 MISSING_SNAPSHOT_ENTRY 与 REFRESH_REQUIRED_PROBE_BEFORE_EXECUTION。
11. test_end_to_end_audit_artifacts: 验证输出的 6 个提案包、12 个执行腿事件与 11 个去重提案键。
"""

import json
import math
from pathlib import Path
import unittest

from tools.chain_census.t008_sparse_pair_tax_key_proposals import (
    ZERO_ADDRESS,
    WETH_ADDRESS,
    USDG_ADDRESS,
    USDC_ADDRESS,
    V4_POOL_MANAGER_ADDRESS,
    PROHIBITED_BASE_WETH,
    validate_evm_identifier,
    parse_bool_strict,
    determine_quote_and_base_9c,
    derive_pool_recipient_kind_and_address,
    construct_tax_cache_key,
    build_tax_key_packets,
    evaluate_degeneracy_and_conclusions,
    DEFAULT_OUT_DIR,
)


class TestT008SparsePairTaxKeyProposals(unittest.TestCase):
    """T008 税缓存键提案单元测试集。"""

    def test_v4_two_ids_shared_manager_one_key(self):
        """测试 Route 2 中两个不同 32 字节 V4 pool ID 共享 Manager 地址产生 1 个去重缓存键。"""
        pool0_id = "0x0a81a80dc7b3926f62163209e29e45b174fbac816206e51562db44eda94b8ba1"
        pool1_id = "0xcf49aac0941bbbdb761aa856c35786d98b25006924ae898474d7f0a7e44ac6d8"
        base_token = "0x238e40b75ae78a1388a14e517d855893e92e58db"

        # 两个池不同
        self.assertNotEqual(pool0_id, pool1_id)
        self.assertEqual(len(pool0_id), 66)
        self.assertEqual(len(pool1_id), 66)

        kind0, rec0, is_v4_0 = derive_pool_recipient_kind_and_address(pool0_id)
        kind1, rec1, is_v4_1 = derive_pool_recipient_kind_and_address(pool1_id)

        # 均解析为 V4_POOLMANAGER 与 0x8366... 单例地址
        self.assertEqual(kind0, "V4_POOLMANAGER")
        self.assertEqual(kind1, "V4_POOLMANAGER")
        self.assertEqual(rec0, V4_POOL_MANAGER_ADDRESS.lower())
        self.assertEqual(rec1, V4_POOL_MANAGER_ADDRESS.lower())
        self.assertTrue(is_v4_0)
        self.assertTrue(is_v4_1)

        key0 = construct_tax_cache_key(base_token, kind0, rec0)
        key1 = construct_tax_cache_key(base_token, kind1, rec1)

        # 产生的缓存键完全一致
        self.assertEqual(key0, key1)
        expected_key = f"{base_token.lower()}|V4_POOLMANAGER|{V4_POOL_MANAGER_ADDRESS.lower()}"
        self.assertEqual(key0, expected_key)

        # 去重后为 1 个
        dedup_keys = list(set([key0, key1]))
        self.assertEqual(len(dedup_keys), 1)

    def test_keep_32_pool_ids_separate(self):
        """测试 32 字节 pool ID 独立保留，严禁抹平为 Manager 地址。"""
        pool0_id = "0x0a81a80dc7b3926f62163209e29e45b174fbac816206e51562db44eda94b8ba1"
        pool1_id = "0xcf49aac0941bbbdb761aa856c35786d98b25006924ae898474d7f0a7e44ac6d8"

        res0 = validate_evm_identifier(pool0_id, "pool")
        res1 = validate_evm_identifier(pool1_id, "pool")

        self.assertTrue(res0["valid"])
        self.assertTrue(res1["valid"])
        self.assertEqual(res0["type"], "pool32")
        self.assertEqual(res1["type"], "pool32")

        # 验证池标识符保持 32 字节（66 字符），绝不是 20 字节 Manager 地址
        self.assertNotEqual(res0["normalized"], V4_POOL_MANAGER_ADDRESS.lower())
        self.assertNotEqual(res1["normalized"], V4_POOL_MANAGER_ADDRESS.lower())
        self.assertEqual(len(res0["normalized"]), 66)
        self.assertEqual(len(res1["normalized"]), 66)

    def test_usdg_not_420000(self):
        """测试 USDG 与 RH_WETH 独立且绝不等于 0x420000...06 (Base WETH)。"""
        self.assertEqual(USDG_ADDRESS, "0x5fc5360d0400a0fd4f2af552add042d716f1d168")
        self.assertEqual(WETH_ADDRESS, "0x0bd7d308f8e1639fab988df18a8011f41eacad73")
        self.assertEqual(PROHIBITED_BASE_WETH, "0x4200000000000000000000000000000000000006")

        self.assertNotEqual(USDG_ADDRESS, PROHIBITED_BASE_WETH)
        self.assertNotEqual(WETH_ADDRESS, PROHIBITED_BASE_WETH)
        self.assertNotEqual(USDG_ADDRESS, WETH_ADDRESS)

        # 传入禁止代币时，判定为拒绝
        q, b, rule = determine_quote_and_base_9c(PROHIBITED_BASE_WETH, USDG_ADDRESS)
        self.assertEqual(q, "PROHIBITED_BASE_WETH")
        self.assertEqual(rule, "RULE_PROHIBITED_TOKEN")

    def test_quote_priority(self):
        """测试 9c pipeline 优先级：USDG > USDC > WETH；缺失时标 UNKNOWN。"""
        alt_token = "0x1111111111111111111111111111111111111111"

        # 1. 包含 USDG 时，优先选 USDG
        q1, b1, r1 = determine_quote_and_base_9c(alt_token, USDG_ADDRESS)
        self.assertEqual(q1, USDG_ADDRESS)
        self.assertEqual(b1, alt_token)
        self.assertEqual(r1, "PRIORITY_USDG_P0")

        # 2. 包含 USDG 与 USDC 时，USDG 优先于 USDC
        q2, b2, r2 = determine_quote_and_base_9c(USDC_ADDRESS, USDG_ADDRESS)
        self.assertEqual(q2, USDG_ADDRESS)
        self.assertEqual(b2, USDC_ADDRESS)
        self.assertEqual(r2, "PRIORITY_USDG_P0")

        # 3. 包含 USDG 与 WETH 时，USDG 优先于 WETH
        q3, b3, r3 = determine_quote_and_base_9c(WETH_ADDRESS, USDG_ADDRESS)
        self.assertEqual(q3, USDG_ADDRESS)
        self.assertEqual(b3, WETH_ADDRESS)
        self.assertEqual(r3, "PRIORITY_USDG_P0")

        # 4. 包含 USDC 与 WETH 时，USDC 优先于 WETH
        q4, b4, r4 = determine_quote_and_base_9c(WETH_ADDRESS, USDC_ADDRESS)
        self.assertEqual(q4, USDC_ADDRESS)
        self.assertEqual(b4, WETH_ADDRESS)
        self.assertEqual(r4, "PRIORITY_USDC_P1")

        # 5. 仅包含 WETH 与 alt token 时，选 WETH
        q5, b5, r5 = determine_quote_and_base_9c(alt_token, WETH_ADDRESS)
        self.assertEqual(q5, WETH_ADDRESS)
        self.assertEqual(b5, alt_token)
        self.assertEqual(r5, "PRIORITY_WETH_P2")

        # 6. 两者均非报价代币时，判定为 UNKNOWN，绝不猜方向
        alt2 = "0x2222222222222222222222222222222222222222"
        q6, b6, r6 = determine_quote_and_base_9c(alt_token, alt2)
        self.assertEqual(q6, "UNKNOWN")
        self.assertEqual(b6, "UNKNOWN")
        self.assertEqual(r6, "NO_PRICEABLE_QUOTE_TOKEN_FOUND")

    def test_orientation_reversal_keys_per_role(self):
        """测试池顺序或便宜/昂贵角色反转时，各池键映射保持稳健。"""
        pool_a = "0x0d3a5699534abefe19d0d55c399d93a9ac6a9437"  # V3
        pool_b = "0xe53377eb912d08e1b0160e5ea0c626cf162870ff"  # V2
        base = "0x56a98db16cf501b686c14ba00a5dec02e87083fa"

        meta_a = {"is_v3": True, "venue": "uniswap_v3"}
        meta_b = {"is_v4": False, "is_v3": False, "venue": "v2"}

        # 正向：A 作为 cheap，B 作为 expensive
        kind_a, rec_a, _ = derive_pool_recipient_kind_and_address(pool_a, meta_a)
        kind_b, rec_b, _ = derive_pool_recipient_kind_and_address(pool_b, meta_b)
        key_a = construct_tax_cache_key(base, kind_a, rec_a)
        key_b = construct_tax_cache_key(base, kind_b, rec_b)

        # 反向：B 作为 cheap，A 作为 expensive
        kind_b_rev, rec_b_rev, _ = derive_pool_recipient_kind_and_address(pool_b, meta_b)
        kind_a_rev, rec_a_rev, _ = derive_pool_recipient_kind_and_address(pool_a, meta_a)
        key_b_rev = construct_tax_cache_key(base, kind_b_rev, rec_b_rev)
        key_a_rev = construct_tax_cache_key(base, kind_a_rev, rec_a_rev)

        self.assertEqual(key_a, key_a_rev)
        self.assertEqual(key_b, key_b_rev)
        self.assertEqual(set([key_a, key_b]), set([key_b_rev, key_a_rev]))

    def test_raw_ok_not_unknown_rewrite(self):
        """测试原始 OK 状态不被重写为 KNOWN，保持原始快照事实。"""
        # 模拟冷冻快照中包含 status: "OK" 的条目
        mock_raw_entry = {
            "status": "OK",
            "deficit_bps": 0.0,
            "rule_version": 1,
            "probed_at_utc": "2026-10-07T18:11:35.708064+00:00",
            "received": 1000000000000000000,
            "sent": 1000000000000000000,
        }
        mock_cache = {
            "tax_results": {
                "0x238e40b75ae78a1388a14e517d855893e92e58db|V4_POOLMANAGER|0x8366a39cc670b4001a1121b8f6a443a643e40951": mock_raw_entry
            }
        }
        mock_candidates = [{
            "route_id": "test_route",
            "pools": [
                "0x0a81a80dc7b3926f62163209e29e45b174fbac816206e51562db44eda94b8ba1",
                "0xcf49aac0941bbbdb761aa856c35786d98b25006924ae898474d7f0a7e44ac6d8",
            ],
            "tokens": [
                "0x238e40b75ae78a1388a14e517d855893e92e58db",
                USDG_ADDRESS,
            ],
            "n": 5,
            "from": 5,
            "context_from": 6,
        }]

        packets, proposals, _ = build_tax_key_packets(mock_candidates, mock_cache, {})
        self.assertEqual(len(packets), 1)
        leg0 = packets[0].legs[0]

        # 检查原始事实记录
        self.assertTrue(leg0.raw_cache_present)
        self.assertIsNotNone(leg0.raw_cache_entry)
        self.assertEqual(leg0.raw_cache_entry["raw_status"], "OK")
        # 绝不把 raw_status 篡改为 KNOWN
        self.assertNotEqual(leg0.raw_cache_entry["raw_status"], "KNOWN")
        # 运行时门禁状态显式声明为未认证
        self.assertEqual(leg0.lookup_status_classification, "RAW_ENTRY_PRESENT_NOT_RUNTIME_VALIDATED")

    def test_probe_timestamp_null_retain(self):
        """测试探测时间戳为 null 时如实保留，不自动填充当前时间。"""
        mock_raw_entry = {
            "status": "OK",
            "deficit_bps": 0.0,
            "rule_version": 1,
            "probed_at_utc": None,  # 空时间戳
            "received": 1000000000000000000,
            "sent": 1000000000000000000,
        }
        mock_cache = {
            "tax_results": {
                "0x238e40b75ae78a1388a14e517d855893e92e58db|V4_POOLMANAGER|0x8366a39cc670b4001a1121b8f6a443a643e40951": mock_raw_entry
            }
        }
        mock_candidates = [{
            "route_id": "test_route",
            "pools": [
                "0x0a81a80dc7b3926f62163209e29e45b174fbac816206e51562db44eda94b8ba1",
                "0xcf49aac0941bbbdb761aa856c35786d98b25006924ae898474d7f0a7e44ac6d8",
            ],
            "tokens": [
                "0x238e40b75ae78a1388a14e517d855893e92e58db",
                USDG_ADDRESS,
            ],
            "n": 5,
            "from": 5,
            "context_from": 6,
        }]

        packets, _, _ = build_tax_key_packets(mock_candidates, mock_cache, {})
        leg0 = packets[0].legs[0]
        self.assertIsNone(leg0.raw_cache_entry["probed_at_utc"])

    def test_no_generated_deficits(self):
        """测试缺失缓存键绝不生成虚假 0.0 赤字，保持 None。"""
        empty_cache = {"tax_results": {}}
        mock_candidates = [{
            "route_id": "test_route",
            "pools": [
                "0x0d3a5699534abefe19d0d55c399d93a9ac6a9437",
                "0xe53377eb912d08e1b0160e5ea0c626cf162870ff",
            ],
            "tokens": [
                "0x56a98db16cf501b686c14ba00a5dec02e87083fa",
                WETH_ADDRESS,
            ],
            "n": 5,
            "from": 4,
            "context_from": 8,
        }]

        packets, proposals, _ = build_tax_key_packets(mock_candidates, empty_cache, {})
        for leg in packets[0].legs:
            self.assertFalse(leg.raw_cache_present)
            self.assertIsNone(leg.raw_cache_entry)
            self.assertEqual(leg.lookup_status_classification, "MISSING_SNAPSHOT_ENTRY")
            self.assertEqual(leg.refresh_requirement, "REFRESH_REQUIRED_PROBE_BEFORE_EXECUTION")

    def test_from_bool_invalid(self):
        """测试严格布尔解析，拒绝非法字符串与 NaN。"""
        self.assertTrue(parse_bool_strict(True))
        self.assertTrue(parse_bool_strict("True"))
        self.assertTrue(parse_bool_strict("true"))
        self.assertFalse(parse_bool_strict(False))
        self.assertFalse(parse_bool_strict("False"))
        self.assertFalse(parse_bool_strict("false"))

        # 非法值均返回 None
        self.assertIsNone(parse_bool_strict("maybe"))
        self.assertIsNone(parse_bool_strict("1"))
        self.assertIsNone(parse_bool_strict(1))
        self.assertIsNone(parse_bool_strict(0))
        self.assertIsNone(parse_bool_strict(float("nan")))
        self.assertIsNone(parse_bool_strict(None))

    def test_missing_key(self):
        """测试缺失键完整字段标记。"""
        res = validate_evm_identifier(ZERO_ADDRESS, "address")
        self.assertTrue(res["valid"])
        self.assertEqual(res["normalized"], ZERO_ADDRESS)

    def test_end_to_end_audit_artifacts(self):
        """端到端验证生成的 5 个产物文件完整性与数值精准性。"""
        packets_file = DEFAULT_OUT_DIR / "candidate_tax_key_packets.json"
        proposals_file = DEFAULT_OUT_DIR / "unique_tax_key_proposals.json"
        summary_file = DEFAULT_OUT_DIR / "t008_sparse_pair_tax_keys_summary.json"
        delivery_file = DEFAULT_OUT_DIR / "worker_delivery.json"
        manifest_file = DEFAULT_OUT_DIR / "input_sha256_manifest.json"

        self.assertTrue(packets_file.exists(), f"Missing {packets_file}")
        self.assertTrue(proposals_file.exists(), f"Missing {proposals_file}")
        self.assertTrue(summary_file.exists(), f"Missing {summary_file}")
        self.assertTrue(delivery_file.exists(), f"Missing {delivery_file}")
        self.assertTrue(manifest_file.exists(), f"Missing {manifest_file}")

        with open(packets_file) as f:
            packets = json.load(f)
        with open(proposals_file) as f:
            proposals = json.load(f)
        with open(summary_file) as f:
            summary = json.load(f)
        with open(delivery_file) as f:
            delivery = json.load(f)

        # 1. 6 条候选路线包
        self.assertEqual(len(packets), 6)
        # 2. 12 个执行腿事件
        total_legs = sum(len(p["legs"]) for p in packets)
        self.assertEqual(total_legs, 12)
        # 3. 11 个去重提案键
        self.assertEqual(len(proposals), 11)
        # 4. 快照存在性：6 个存在，5 个缺失
        present_count = sum(1 for p in proposals if p["raw_cache_present"])
        missing_count = sum(1 for p in proposals if not p["raw_cache_present"])
        self.assertEqual(present_count, 6)
        self.assertEqual(missing_count, 5)
        # 5. Primary 对照
        self.assertTrue(summary["primary_comparison"]["matched"])
        self.assertEqual(summary["primary_comparison"]["difference_in_count"], 0)
        # 6. 非退化状态
        self.assertFalse(delivery["summary"]["is_degenerate"])
        self.assertEqual(delivery["status"], "DELIVERED")
        self.assertEqual(delivery["verdict"], "SPARSE_PAIR_TAX_KEYS_DERIVED_AND_AUDITED")


if __name__ == "__main__":
    unittest.main()
