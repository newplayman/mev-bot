"""test_t017_causalinput.py: T017 因果输入严格安全验证与回归测试集。

遵循核心原则与第一性原理：
1. 脚本禁止预先写死任何结论性句子，所有结论由判据变量拼装并可随数据翻转；
2. 禁止形容词替代计算，数值断言紧扣具体值与差值；
3. 保留所有测试 fixture (使用 external TMPDIR / mkdtemp，绝不删除任何文件)；
4. 严格证明旧 bug ("direction_verified": "false" 因 bool("false")==True 错误路由至 QB_PLUS1)，
   并验证新逻辑 fail-closed 保持为 UNKNOWN；
5. 全面覆盖 typed booleans, 32-byte 0x64hex, 非负整型, evidence_level 白名单, source 有效性,
   解析异常行, 以及直接 dataclass 绕过解析器的安全拦截。
"""

import gzip
import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.chain_census.t006_qb_split import (
    CandidateCategory,
    EvidenceParseDiagnostics,
    QBSplitEngine,
    TimingClass,
    TriggerEvidence,
    classify_tx_timing,
    is_valid_0x64hex,
    normalize_0x64hex,
    parse_strict_nonnegative_int,
    parse_trigger_evidence_file,
    validate_trigger_evidence_syntax,
)

TMPDIR_ENV = os.environ.get("TMPDIR", "/tmp")
FIXTURE_DIR = Path(tempfile.mkdtemp(prefix="t017_causal_fixtures_", dir=TMPDIR_ENV))

# 32-byte 规范测试用哈希常量 (0x + 64 hex = 66 chars)
HEX32_ARB_REAL = "0x691257c7d8a5bacf36920fef1eb81a37f6aa246afb13c7152770774655aa488c"
HEX32_TRIG_REAL = "0x1111111111111111111111111111111111111111111111111111111111111111"
HEX32_ALT_TRIG = "0x2222222222222222222222222222222222222222222222222222222222222222"


class TestGroup1_TypedBooleanAndIntegerSafety(unittest.TestCase):
    """Group 1: 严格布尔与非负整型输入安全及旧 bug 翻转对比测试。"""

    def test_old_bug_string_false_routes_to_unknown_now(self):
        """核心回归：旧代码中 'direction_verified': 'false' 会被 bool('false') 误判为 True 从而归入 QB_PLUS1；
        新逻辑严格执行 typed boolean 校验，fail-closed 保持为 UNKNOWN。
        """
        fixture_file = FIXTURE_DIR / "string_false_evidence.jsonl"
        evidence_line = {
            "tx_hash": HEX32_ARB_REAL,
            "trigger_tx_hash": HEX32_TRIG_REAL,
            "trigger_block": 81709344,
            "trigger_tx_index": 1,
            "arbitrage_block": 81709345,
            "arbitrage_tx_index": 3,
            # 旧 bug: JSON 字符串 "false"
            "direction_verified": "false",
            "pool_match_verified": True,
            "evidence_level": "CAUSAL_VERIFIED",
            "source": "regression_test",
        }
        with open(fixture_file, "w", encoding="utf-8") as f:
            f.write(json.dumps(evidence_line) + "\n")

        # 1. 验证旧 bug 根源：在普通 Python 中 bool("false") 是 True
        raw_bool_eval = bool(evidence_line["direction_verified"])
        self.assertTrue(raw_bool_eval, "Baseline proof: raw bool('false') evaluates to True in Python")

        # 2. 验证新解析器严格 fail-closed：direction_verified 必须为严格的 False
        diag = EvidenceParseDiagnostics()
        parsed = parse_trigger_evidence_file(fixture_file, diagnostics=diag)
        self.assertEqual(diag.total_lines, 1)
        self.assertEqual(diag.valid_count, 1)
        self.assertEqual(diag.invalid_reasons.get("TYPED_BOOLEAN_REQUIRED_FOR_DIRECTION"), 1)

        ev_list = parsed[HEX32_ARB_REAL]
        self.assertEqual(len(ev_list), 1)
        self.assertFalse(ev_list[0].direction_verified)

        # 3. 验证时序分类：绝不能归入 QB_PLUS1，必须保持为 UNKNOWN 且原因明确为 DIRECTION_NOT_VERIFIED
        row = {
            "tx_hash": HEX32_ARB_REAL,
            "block_number": 81709345,
            "transaction_index": 3,
            "validation_status": "CONFIRMED",
            "net_usd": 10.0,
        }
        cat, reason, cand = classify_tx_timing(row, ev_list)
        self.assertEqual(cat, TimingClass.UNKNOWN)
        self.assertEqual(reason, "DIRECTION_NOT_VERIFIED")
        self.assertEqual(cand, CandidateCategory.CANDIDATE_EPISODE_ASSOCIATED)

    def test_string_true_and_integer_booleans_fail_closed(self):
        """验证 'true', 1, 0 等非纯布尔类型全部 fail-closed 为 False。"""
        fixture_file = FIXTURE_DIR / "non_typed_booleans.jsonl"
        with open(fixture_file, "w", encoding="utf-8") as f:
            # line 1: direction_verified = "true" (字符串)
            f.write(json.dumps({
                "tx_hash": HEX32_ARB_REAL,
                "trigger_tx_hash": HEX32_TRIG_REAL,
                "trigger_block": 81709344,
                "trigger_tx_index": 1,
                "arbitrage_block": 81709345,
                "arbitrage_tx_index": 3,
                "direction_verified": "true",
                "pool_match_verified": True,
                "evidence_level": "CAUSAL_VERIFIED",
                "source": "test_src",
            }) + "\n")
            # line 2: pool_match_verified = 1 (整数)
            f.write(json.dumps({
                "tx_hash": HEX32_TRIG_REAL,
                "trigger_tx_hash": HEX32_ALT_TRIG,
                "trigger_block": 81709344,
                "trigger_tx_index": 1,
                "arbitrage_block": 81709345,
                "arbitrage_tx_index": 3,
                "direction_verified": True,
                "pool_match_verified": 1,
                "evidence_level": "CAUSAL_VERIFIED",
                "source": "test_src",
            }) + "\n")

        diag = EvidenceParseDiagnostics()
        parsed = parse_trigger_evidence_file(fixture_file, diagnostics=diag)
        self.assertEqual(diag.total_lines, 2)
        self.assertEqual(diag.valid_count, 2)

        # 两条记录均 fail-closed 为 False
        ev1 = parsed[HEX32_ARB_REAL][0]
        self.assertFalse(ev1.direction_verified)

        ev2 = parsed[HEX32_TRIG_REAL][0]
        self.assertFalse(ev2.pool_match_verified)

    def test_integer_strictness_rejects_bool_and_negative(self):
        """parse_strict_nonnegative_int 严密防守：拒绝 bool (True/False)、负数、字符串和浮点数。"""
        self.assertIsNone(parse_strict_nonnegative_int(True))
        self.assertIsNone(parse_strict_nonnegative_int(False))
        self.assertIsNone(parse_strict_nonnegative_int(-1))
        self.assertIsNone(parse_strict_nonnegative_int("100"))
        self.assertIsNone(parse_strict_nonnegative_int(100.5))
        self.assertIsNone(parse_strict_nonnegative_int(None))
        self.assertEqual(parse_strict_nonnegative_int(0), 0)
        self.assertEqual(parse_strict_nonnegative_int(81709345), 81709345)


class TestGroup2_HexHashAndSyntaxNormalization(unittest.TestCase):
    """Group 2: 32 字节 0x64hex 严格语法与大小写规范化测试。"""

    def test_hash_regex_validation_and_normalization(self):
        """测试 66 字符合法哈希识别与非合规哈希拦截。"""
        # 合法小写
        valid_lower = "0x" + "ab" * 32
        self.assertTrue(is_valid_0x64hex(valid_lower))
        self.assertEqual(normalize_0x64hex(valid_lower), valid_lower)

        # 合法大写规范化为小写
        valid_upper = "0x" + "AB" * 32
        self.assertTrue(is_valid_0x64hex(valid_upper))
        self.assertEqual(normalize_0x64hex(valid_upper), valid_lower)

        # 非法情况：短哈希、无 0x 前缀、非法字符、过长哈希、非字符串
        self.assertFalse(is_valid_0x64hex("0xarb01"))
        self.assertIsNone(normalize_0x64hex("0xarb01"))
        self.assertFalse(is_valid_0x64hex("ab" * 32))
        self.assertFalse(is_valid_0x64hex("0x" + "gh" * 32))
        self.assertFalse(is_valid_0x64hex("0x" + "ab" * 33))
        self.assertFalse(is_valid_0x64hex(12345))
        self.assertFalse(is_valid_0x64hex(None))

    def test_parser_diagnostics_on_invalid_hash(self):
        """验证解析器在遇到非法哈希时记录 INVALID_OR_MISSING_TX_HASH 并不予准入。"""
        fixture_file = FIXTURE_DIR / "invalid_hash_evidence.jsonl"
        with open(fixture_file, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "tx_hash": "0xshort_fake_hash",
                "trigger_tx_hash": HEX32_TRIG_REAL,
                "trigger_block": 1000,
                "trigger_tx_index": 1,
                "arbitrage_block": 1001,
                "arbitrage_tx_index": 2,
                "direction_verified": True,
                "pool_match_verified": True,
                "evidence_level": "CAUSAL_VERIFIED",
                "source": "test",
            }) + "\n")

        diag = EvidenceParseDiagnostics()
        parsed = parse_trigger_evidence_file(fixture_file, diagnostics=diag)
        self.assertEqual(diag.total_lines, 1)
        self.assertEqual(diag.valid_count, 0)
        self.assertEqual(diag.invalid_reasons.get("INVALID_OR_MISSING_TX_HASH"), 1)
        self.assertEqual(len(parsed), 0)


class TestGroup3_EvidenceLevelAndSourceValidation(unittest.TestCase):
    """Group 3: evidence_level 白名单与 source 必填非空校验测试。"""

    def test_disallowed_evidence_level_rejected(self):
        """任何不在白名单 (CAUSAL_VERIFIED, PRECEDING_POOL_SWAP_ONLY) 内的级别均被拒绝。"""
        fixture_file = FIXTURE_DIR / "disallowed_evidence_level.jsonl"
        with open(fixture_file, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "tx_hash": HEX32_ARB_REAL,
                "trigger_tx_hash": HEX32_TRIG_REAL,
                "trigger_block": 1000,
                "trigger_tx_index": 1,
                "arbitrage_block": 1001,
                "arbitrage_tx_index": 2,
                "direction_verified": True,
                "pool_match_verified": True,
                "evidence_level": "UNTRUSTED_ARBITRARY_LEVEL",
                "source": "test",
            }) + "\n")

        diag = EvidenceParseDiagnostics()
        parsed = parse_trigger_evidence_file(fixture_file, diagnostics=diag)
        self.assertEqual(diag.valid_count, 0)
        self.assertEqual(diag.invalid_reasons.get("DISALLOWED_EVIDENCE_LEVEL: UNTRUSTED_ARBITRARY_LEVEL"), 1)

    def test_empty_or_whitespace_source_rejected(self):
        """source 为空字符串、仅含空白或非字符串时均被拒绝。"""
        fixture_file = FIXTURE_DIR / "empty_source.jsonl"
        with open(fixture_file, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "tx_hash": HEX32_ARB_REAL,
                "trigger_tx_hash": HEX32_TRIG_REAL,
                "trigger_block": 1000,
                "trigger_tx_index": 1,
                "arbitrage_block": 1001,
                "arbitrage_tx_index": 2,
                "direction_verified": True,
                "pool_match_verified": True,
                "evidence_level": "CAUSAL_VERIFIED",
                "source": "   ",
            }) + "\n")

        diag = EvidenceParseDiagnostics()
        parsed = parse_trigger_evidence_file(fixture_file, diagnostics=diag)
        self.assertEqual(diag.valid_count, 0)
        self.assertEqual(diag.invalid_reasons.get("EMPTY_OR_NON_STRING_SOURCE"), 1)


class TestGroup4_DirectDataClassBypassSafety(unittest.TestCase):
    """Group 4: 绕过解析器直接传入未受控 TriggerEvidence 数据类的语法拦截测试。"""

    def test_direct_malformed_dataclass_intercepted(self):
        """直接构造 TriggerEvidence 绕过解析器，传入非法哈希/布尔/来源，分类器安全拦截。"""
        row = {"tx_hash": HEX32_ARB_REAL, "block_number": 1001, "transaction_index": 5}

        # 1. 构造短哈希 dataclass
        ev_short_hash = TriggerEvidence(
            tx_hash="0xshort",
            trigger_tx_hash=HEX32_TRIG_REAL,
            trigger_block=1000,
            trigger_tx_index=1,
            arbitrage_block=1001,
            arbitrage_tx_index=5,
            direction_verified=True,
            pool_match_verified=True,
            evidence_level="CAUSAL_VERIFIED",
            source="test",
        )
        cat, reason, _ = classify_tx_timing(row, [ev_short_hash])
        self.assertEqual(cat, TimingClass.UNKNOWN)
        self.assertIn("MALFORMED_EVIDENCE: INVALID_TX_HASH_SYNTAX", reason)

        # 2. 构造非严格布尔 dataclass
        ev_fake_bool = TriggerEvidence(
            tx_hash=HEX32_ARB_REAL,
            trigger_tx_hash=HEX32_TRIG_REAL,
            trigger_block=1000,
            trigger_tx_index=1,
            arbitrage_block=1001,
            arbitrage_tx_index=5,
            direction_verified="not_a_bool",  # 非法
            pool_match_verified=True,
            evidence_level="CAUSAL_VERIFIED",
            source="test",
        )
        cat, reason, _ = classify_tx_timing(row, [ev_fake_bool])
        self.assertEqual(cat, TimingClass.UNKNOWN)
        self.assertIn("MALFORMED_EVIDENCE: INVALID_DIRECTION_VERIFIED_BOOLEAN", reason)

        # 3. 构造非法负数区块号
        ev_neg_block = TriggerEvidence(
            tx_hash=HEX32_ARB_REAL,
            trigger_tx_hash=HEX32_TRIG_REAL,
            trigger_block=-10,  # 非法负数
            trigger_tx_index=1,
            arbitrage_block=1001,
            arbitrage_tx_index=5,
            direction_verified=True,
            pool_match_verified=True,
            evidence_level="CAUSAL_VERIFIED",
            source="test",
        )
        cat, reason, _ = classify_tx_timing(row, [ev_neg_block])
        self.assertEqual(cat, TimingClass.UNKNOWN)
        self.assertIn("MALFORMED_EVIDENCE: INVALID_TRIGGER_BLOCK", reason)


class TestGroup5_ParserExceptionRowsAndPrecursorsPreservation(unittest.TestCase):
    """Group 5: 损坏行隔离、全量 Precursors UNKNOWN 守恒与邻近性绝不冒充触发测试。"""

    def test_corrupted_json_and_non_dict_rows_handled_gracefully(self):
        """损坏的 JSON 格式行或非字典行被解析器隔离，并计入 diagnostics。"""
        fixture_file = FIXTURE_DIR / "corrupted_rows.jsonl"
        with open(fixture_file, "w", encoding="utf-8") as f:
            f.write("{invalid json syntax\n")
            f.write("[\"not\", \"a\", \"dict\"]\n")
            f.write(json.dumps({
                "tx_hash": HEX32_ARB_REAL,
                "trigger_tx_hash": HEX32_TRIG_REAL,
                "trigger_block": 1000,
                "trigger_tx_index": 1,
                "arbitrage_block": 1001,
                "arbitrage_tx_index": 2,
                "direction_verified": True,
                "pool_match_verified": True,
                "evidence_level": "CAUSAL_VERIFIED",
                "source": "valid_line",
            }) + "\n")

        diag = EvidenceParseDiagnostics()
        parsed = parse_trigger_evidence_file(fixture_file, diagnostics=diag)
        self.assertEqual(diag.total_lines, 3)
        self.assertEqual(diag.valid_count, 1)
        self.assertEqual(diag.invalid_reasons.get("JSON_PARSE_ERROR"), 1)
        self.assertEqual(diag.invalid_reasons.get("ROW_NOT_DICT"), 1)
        self.assertEqual(len(parsed[HEX32_ARB_REAL]), 1)

    def test_precursors_flag_false_preserves_unknown_no_adjacency_claim(self):
        """严格验证：precursors.jsonl 格式下 direction_verified=False 时，即使区块相邻 (lag=1)，
        绝不能宣称因果触发，严格保留为 TimingClass.UNKNOWN。
        """
        row = {
            "tx_hash": HEX32_ARB_REAL,
            "block_number": 81709345,
            "transaction_index": 3,
            "validation_status": "CONFIRMED",
            "net_usd": 8.88,
        }
        # 即使相邻块 (81709344 与 81709345) 存在池 swap 前序，由于方向未证实且仅为池前序，绝不能当作因果
        ev = TriggerEvidence(
            tx_hash=HEX32_ARB_REAL,
            trigger_tx_hash="",
            trigger_block=None,
            trigger_tx_index=None,
            arbitrage_block=81709345,
            arbitrage_tx_index=3,
            direction_verified=False,
            pool_match_verified=False,
            evidence_level="PRECEDING_POOL_SWAP_ONLY",
            source="/data/census_p3as1/logs",
            precursors=[{
                "pool": "0x475a7b994a6e5a9166c2df026fdff494b9c06b72",
                "tx_hash": HEX32_TRIG_REAL,
                "block": 81709344,
                "tx_index": 1,
            }],
        )
        cat, reason, cand = classify_tx_timing(row, [ev])
        self.assertEqual(cat, TimingClass.UNKNOWN)
        self.assertEqual(reason, "PRECEDING_POOL_SWAP_ONLY_NOT_CAUSAL_PROOF")
        self.assertEqual(cand, CandidateCategory.CANDIDATE_POOL_SWAP_ONLY)


if __name__ == "__main__":
    unittest.main()
