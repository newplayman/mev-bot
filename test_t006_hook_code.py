#!/usr/bin/env python3
"""test_t006_hook_code.py: T006 Hook 字节码离线解析器与证据矩阵单元测试套件。

覆盖要求：
1. PUSH 数据内 selector 假阳性防护（PUSHdata selectorfalsepositive）
2. 相同与现网运行时代码哈希计算与匹配（same/runtime code hashes）
3. 畸形十六进制隔离（malformedhex）
4. 截断字节码隔离（truncation）
5. 零字节码识别（zero bytecode / EOA）
6. 未知机制状态动态翻转与结论无硬编码（unknownmechanism flips）
7. 窗口重叠警告与隔离不相加（overlapwarnings）
8. 真实排名数据必须载入与 Top 10 证据矩阵校验（Realranked input mandatory）
9. 夹具保留与无删除纪律（no file deletion）
"""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.chain_census.t006_hook_code import (
    EIP1167_PREFIX,
    EIP1167_SUFFIX,
    KNOWN_DOSSIER_RECORDS,
    V4_AUXILIARY_HOOK_SELECTORS,
    V4_OFFICIAL_HOOK_SELECTORS,
    BytecodeAnalysisResult,
    HookEvidenceRow,
    _calc_keccak,
    build_evidence_matrix,
    check_minimal_proxy,
    disassemble_evm,
    extract_top10_ranked_hooks,
    generate_markdown_report,
    parse_bytecode_hex,
    scan_selectors_with_context,
)

REAL_RANKED_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005g_corrected/t005g_hook_reach.json"
)


class TestT006HookCode(unittest.TestCase):
    def setUp(self):
        # 使用外部 TMPDIR 创建临时测试目录，绝对不删除保留夹具
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="t006_test_fixtures_"))

    def test_01_push_data_selector_false_positive(self):
        """测试 1: PUSH32 内部数据载荷伪装成 beforeSwap selector (0x575e24b4) 时，
        指令级解析器必须正确忽略该载荷，严禁误报为 selector (假阳性 = 0)。"""
        # beforeSwap 选择器: 575e24b4
        # 构造字节码：
        # PUSH1 0x80 (6080)
        # PUSH32 载荷前 4 字节为 575e24b4，后 28 字节为 00 (7f 575e24b4 00...00)
        # STOP (00)
        fake_payload = "575e24b4" + "00" * 28
        bytecode_hex = "6080" + "7f" + fake_payload + "00"
        raw_bytes = bytes.fromhex(bytecode_hex)

        instructions, trunc = disassemble_evm(raw_bytes)
        self.assertIsNone(trunc, "合法字节码反汇编不应产生截断异常")
        self.assertEqual(len(instructions), 3, "指令数应为 PUSH1, PUSH32, STOP 共 3 条")
        self.assertEqual(instructions[1].opname, "PUSH32")
        self.assertEqual(instructions[1].payload.hex().lower(), fake_payload.lower())

        # 扫描选择器
        snippets = scan_selectors_with_context(instructions, V4_OFFICIAL_HOOK_SELECTORS)
        self.assertEqual(
            len(snippets),
            0,
            "PUSH32 内部数据载荷绝不可被判定为有效 selector dispatch，假阳性必须为 0",
        )

        # 对比：真实的 PUSH4 dispatch 序列
        real_dispatch_hex = "608063575e24b41460205700"  # PUSH1, PUSH4 575e24b4, EQ, PUSH1 0x20, JUMPI, STOP
        real_bytes = bytes.fromhex(real_dispatch_hex)
        real_instructions, _ = disassemble_evm(real_bytes)
        real_snippets = scan_selectors_with_context(real_instructions, V4_OFFICIAL_HOOK_SELECTORS)
        self.assertEqual(len(real_snippets), 1, "真正的 PUSH4 dispatch 必须被成功检出")
        self.assertEqual(real_snippets[0].selector, "0x575e24b4")
        self.assertTrue(real_snippets[0].has_dispatch_evidence, "跟随 EQ 与 JUMPI 的序列必须标记为 dispatch evidence")

    def test_02_same_runtime_code_hashes(self):
        """测试 2: 验证字节码的 SHA-256 和 Keccak-256 计算的一致性与正确性。"""
        sample_hex = "6080604052348015600f57600080fd5b50"
        raw_bytes = bytes.fromhex(sample_hex)
        expected_sha = hashlib.sha256(raw_bytes).hexdigest()
        expected_keccak = _calc_keccak(raw_bytes)

        res = parse_bytecode_hex("0x1111111111111111111111111111111111111111", "0x" + sample_hex)
        self.assertEqual(res.status, "VALID")
        self.assertEqual(res.sha256_hash, expected_sha)
        self.assertEqual(res.keccak256_hash, expected_keccak)
        self.assertEqual(res.bytecode_len_bytes, len(raw_bytes))

    def test_03_malformed_hex_quarantine(self):
        """测试 3: 畸形非 hex 字符与奇数长度 hex 必须被隔离 (QUARANTINED)。"""
        # 非法字符
        res_bad_char = parse_bytecode_hex("0x2222222222222222222222222222222222222222", "0xZZZZ1234")
        self.assertEqual(res_bad_char.status, "QUARANTINED")
        self.assertIn("MALFORMED_HEX", res_bad_char.quarantine_reason)

        # 奇数长度
        res_odd = parse_bytecode_hex("0x2222222222222222222222222222222222222222", "0x123")
        self.assertEqual(res_odd.status, "QUARANTINED")
        self.assertIn("Odd hex length", res_odd.quarantine_reason)

    def test_04_truncation_quarantine(self):
        """测试 4: 在 PUSH 载荷内部发生截断的字节码必须被隔离。"""
        # PUSH4 需要 4 字节，但只给 2 字节
        trunc_hex = "6080631234"
        res_trunc = parse_bytecode_hex("0x3333333333333333333333333333333333333333", "0x" + trunc_hex)
        self.assertEqual(res_trunc.status, "QUARANTINED")
        self.assertIn("TRUNCATED_BYTECODE", res_trunc.quarantine_reason)

    def test_05_zero_bytecode(self):
        """测试 5: 空字节码、0x 必须被正确识别为 ZERO_BYTECODE。"""
        res_empty = parse_bytecode_hex("0x4444444444444444444444444444444444444444", "0x")
        self.assertEqual(res_empty.status, "ZERO_BYTECODE")
        self.assertEqual(res_empty.bytecode_len_bytes, 0)
        self.assertIn("EMPTY_OR_EOA_BYTECODE", res_empty.quarantine_reason)

    def test_06_eip1167_minimal_proxy_exact_pattern(self):
        """测试 6: EIP-1167 极简代理必须严格遵循 45 字节精确模式。"""
        target_addr_hex = "abcdef0123456789abcdef0123456789abcdef01"
        proxy_hex = EIP1167_PREFIX.hex() + target_addr_hex + EIP1167_SUFFIX.hex()
        raw_bytes = bytes.fromhex(proxy_hex)

        is_proxy, target = check_minimal_proxy(raw_bytes)
        self.assertTrue(is_proxy, "精确符合 EIP-1167 的字节码必须被识别为 minimal proxy")
        self.assertEqual(target.lower(), "0x" + target_addr_hex.lower())

        # 微小篡改测试（后缀差 1 字节）
        corrupt_bytes = raw_bytes[:-1] + b"\x00"
        is_p2, t2 = check_minimal_proxy(corrupt_bytes)
        self.assertFalse(is_p2, "篡改任何一字节均不得判定为 EIP-1167 代理")
        self.assertIsNone(t2)

    def test_07_unknown_mechanism_flips_and_verdict_assembly(self):
        """测试 7: 未知机制根据数据判定翻转，无硬编码写死结论。"""
        # 构造已知的条目
        known_top = [
            {
                "hook_address": "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044",
                "basis_realized": {"known_net_usd": 303.91, "known_net_usd_per_h": 15.2, "known_net_count": 675},
                "permission_mask_hex": "0x2044",
                "permission_flags": ["before_initialize", "after_swap", "after_swap_returns_delta"],
            }
        ]
        # 构造未知机制条目
        unknown_top = [
            {
                "hook_address": "0x9999999999999999999999999999999999999999",
                "basis_realized": {"known_net_usd": 10.0, "known_net_usd_per_h": 0.5, "known_net_count": 2},
                "permission_mask_hex": "0x0000",
                "permission_flags": [],
            }
        ]

        # 运行矩阵装配
        rows_known, sum_known = build_evidence_matrix(known_top, {})
        self.assertEqual(sum_known["unknown_mechanism_count"], 0)
        self.assertIn("analyzed_top=1", sum_known["verdict_assembled"])

        rows_unk, sum_unk = build_evidence_matrix(unknown_top, {})
        self.assertEqual(sum_unk["unknown_mechanism_count"], 1)
        self.assertTrue(rows_unk[0].assessment["unknown_mechanism"])
        self.assertTrue(rows_unk[0].assessment["sample_degenerate"], "样本 n=2 应标记为 DEGENERATE")
        self.assertEqual(sum_unk["degenerate_sample_count"], 1)

        # 验证报告中必须包含负结论声明
        self.assertTrue(sum_known["negative_verdict_acceptable"])
        self.assertIn("不要粉饰", sum_known["negative_verdict_statement"])

    def test_08_overlap_warnings(self):
        """测试 8: 窗口重叠提示与 groups overlap notsum 原则。"""
        top_data = [
            {
                "hook_address": "0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088",
                "basis_realized": {"known_net_usd": 145.15, "known_net_usd_per_h": 7.26, "known_net_count": 193},
                "permission_mask_hex": "0x2088",
                "permission_flags": ["before_initialize", "before_swap", "before_swap_returns_delta"],
            }
        ]
        rows, summary = build_evidence_matrix(top_data, {})
        self.assertIn("groups overlap notsum", summary["overlap_warning"])
        md = generate_markdown_report(rows, summary)
        self.assertIn("禁止求和相加", md)

    def test_09_real_ranked_input_mandatory(self):
        """测试 9: 载入真实 t005g_hook_reach.json，提取 TOP 10 真实非零 Hook 并校验。"""
        self.assertTrue(REAL_RANKED_PATH.exists(), f"真实排名输入文件不存在: {REAL_RANKED_PATH}")

        top10 = extract_top10_ranked_hooks(REAL_RANKED_PATH)
        self.assertEqual(len(top10), 10, "必须提取恰好 10 个真实非零 Hook")

        # 确保排除了 UNKNOWN_HOOK 与零地址
        addresses = [h["hook_address"].lower() for h in top10]
        self.assertNotIn("unknown_hook", addresses, "UNKNOWN_HOOK 必须被严格跳过")
        self.assertNotIn("0x" + "0" * 40, addresses, "全零地址必须被跳过")

        # 检查排序单调递减
        usds = [h.get("basis_realized", {}).get("known_net_usd", 0.0) for h in top10]
        for i in range(len(usds) - 1):
            self.assertGreaterEqual(
                usds[i], usds[i + 1], "TOP 10 必须按 known_net_usd 降序排列"
            )

        # 运行证据矩阵拼装
        rows, summary = build_evidence_matrix(top10, {})
        self.assertEqual(len(rows), 10)
        self.assertEqual(summary["top_count"], 10)

        for r in rows:
            # 纪律验证
            self.assertEqual(r.assessment["attainable_own_ev"], "UNKNOWN")
            self.assertFalse(r.assessment["rebate_profit_assumed"])
            self.assertEqual(r.window_hours, 20.0)
            self.assertGreater(r.groupnet_usd, 0.0)
            self.assertGreater(r.groupnet_usd_per_h, 0.0)

        # 验证退化样本计数（Top 10 中是否有样本量小于 5 的地址）
        # a4e6 (n=2), 06a8/d405 等
        self.assertGreaterEqual(summary["degenerate_sample_count"], 1)

    def test_10_no_file_deletion_and_fixture_retention(self):
        """测试 10: 验证测试运行过程中保留临时夹具目录，严禁删除。"""
        test_file = self.tmp_dir / "fixture_evidence.json"
        test_file.write_text(json.dumps({"test": "retained"}))
        self.assertTrue(test_file.exists())
        self.assertTrue(self.tmp_dir.exists())
        # 测试结束后不清理 tmp_dir，保留在磁盘


if __name__ == "__main__":
    unittest.main()
