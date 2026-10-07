"""test_t006_qb_split.py: T006 套利交易触发时序严格拆分与类别重叠统计测试集。

遵循纪律与规则：
1. 包含不超过 5 个逻辑测试组 (logical groups)；
2. 任何断言紧扣具体数值与差值，严禁用形容词替代计算；
3. 保留所有测试产生的 fixture 文件（使用 external TMPDIR / mkdtemp，无 unlink/rmtree/rm/TemporaryDirectory cleanup）；
4. 强制校验真实 T005_basis.jsonl (12403 笔 / 19.999837h / $2081.602212 净额 / 守恒性)；
5. 种植变异测试 (planted lag mutation) 验证时序与判决结论随数据自动翻转。
"""

import gzip
import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.chain_census.t006_qb_split import (
    CandidateCategory,
    QBSplitEngine,
    TimingClass,
    TriggerEvidence,
    check_is_crossfee,
    classify_tx_timing,
    run_pipeline,
)

REAL_BASIS_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl"
)

# 确保在外部 TMPDIR 或当前 workspace scratch 下创建保留目录，永不删除
TMPDIR_ENV = os.environ.get("TMPDIR", "/tmp")
FIXTURE_DIR = Path(tempfile.mkdtemp(prefix="t006_fixtures_", dir=TMPDIR_ENV))

# 符合以太坊 32-byte 规范 (66 字符 0x + 64 hex) 的测试用交易哈希
HEX32_ARB01 = "0x" + "01" * 32
HEX32_ARB02 = "0x" + "02" * 32
HEX32_ARB03 = "0x" + "03" * 32
HEX32_ARB10 = "0x" + "10" * 32
HEX32_ARB11 = "0x" + "11" * 32
HEX32_ARB12 = "0x" + "12" * 32
HEX32_ARB20 = "0x" + "20" * 32
HEX32_DUP01 = "0x" + "d1" * 32
HEX32_NET01 = "0x" + "e1" * 32
HEX32_NET02 = "0x" + "e2" * 32
HEX32_CONTRACT = "0x" + "c0" * 32

HEX32_TRIG01 = "0x" + "f1" * 32
HEX32_TRIG02 = "0x" + "f2" * 32
HEX32_TRIG03 = "0x" + "f3" * 32
HEX32_TRIG11 = "0x" + "fa" * 32
HEX32_TRIG12 = "0x" + "fb" * 32
HEX32_TRIGA = "0x" + "aa" * 32
HEX32_TRIGB = "0x" + "bb" * 32


class TestGroup1_SameBlockAndReverseDirection(unittest.TestCase):
    """Group 1: 同块内序前后与反向判定逻辑测试。"""

    def test_same_block_valid_ordering_verified(self):
        """套利交易在同一区块且序号严格晚于触发交易，证实同块后发套利。"""
        row = {
            "tx_hash": HEX32_ARB01,
            "block_number": 1000,
            "transaction_index": 10,
            "validation_status": "CONFIRMED",
            "net_usd": 5.0,
            "swap_count": 2,
            "touches_hooked": False,
        }
        ev = TriggerEvidence(
            tx_hash=HEX32_ARB01,
            trigger_tx_hash=HEX32_TRIG01,
            trigger_block=1000,
            trigger_tx_index=3,
            arbitrage_block=1000,
            arbitrage_tx_index=10,
            direction_verified=True,
            pool_match_verified=True,
            evidence_level="CAUSAL_VERIFIED",
            source="rpc_receipt_test",
        )
        cat, reason, cand = classify_tx_timing(row, [ev])
        self.assertEqual(cat, TimingClass.SAME_BLOCK_LATER)
        self.assertEqual(reason, "")
        self.assertEqual(cand, CandidateCategory.NONE)

    def test_same_block_invalid_ordering_arbitrage_not_later(self):
        """套利交易在触发交易之前或序号相同，不符合同块后发时序因果。"""
        row = {
            "tx_hash": HEX32_ARB02,
            "block_number": 1000,
            "transaction_index": 2,
            "validation_status": "CONFIRMED",
            "net_usd": 3.0,
        }
        ev = TriggerEvidence(
            tx_hash=HEX32_ARB02,
            trigger_tx_hash=HEX32_TRIG02,
            trigger_block=1000,
            trigger_tx_index=5,
            arbitrage_block=1000,
            arbitrage_tx_index=2,
            direction_verified=True,
            pool_match_verified=True,
            evidence_level="CAUSAL_VERIFIED",
            source="test",
        )
        cat, reason, cand = classify_tx_timing(row, [ev])
        self.assertEqual(cat, TimingClass.UNKNOWN)
        self.assertIn("SAME_BLOCK_ORDERING_INVALID", reason)

    def test_same_block_reverse_direction_not_verified(self):
        """交易方向未证实 (direction_verified=False) 时，严禁归入严格证实类别。"""
        row = {
            "tx_hash": HEX32_ARB03,
            "block_number": 1000,
            "transaction_index": 8,
            "validation_status": "CONFIRMED",
            "net_usd": 2.5,
        }
        ev = TriggerEvidence(
            tx_hash=HEX32_ARB03,
            trigger_tx_hash=HEX32_TRIG03,
            trigger_block=1000,
            trigger_tx_index=4,
            arbitrage_block=1000,
            arbitrage_tx_index=8,
            direction_verified=False,
            pool_match_verified=True,
            evidence_level="CAUSAL_VERIFIED",
            source="test",
        )
        cat, reason, cand = classify_tx_timing(row, [ev])
        self.assertEqual(cat, TimingClass.UNKNOWN)
        self.assertEqual(reason, "DIRECTION_NOT_VERIFIED")
        self.assertEqual(cand, CandidateCategory.CANDIDATE_EPISODE_ASSOCIATED)


class TestGroup2_MissingHashAndFalseAssociation(unittest.TestCase):
    """Group 2: 缺失哈希、池未匹配与前序池交互虚假关联隔离测试。"""

    def test_missing_trigger_tx_hash(self):
        """缺失 trigger_tx_hash 时无法构成链上因果凭证。"""
        row = {"tx_hash": HEX32_ARB10, "block_number": 1001, "transaction_index": 5}
        ev = TriggerEvidence(
            tx_hash=HEX32_ARB10,
            trigger_tx_hash="",
            trigger_block=1000,
            trigger_tx_index=2,
            arbitrage_block=1001,
            arbitrage_tx_index=5,
            direction_verified=True,
            pool_match_verified=True,
            evidence_level="CAUSAL_VERIFIED",
            source="test",
        )
        cat, reason, _ = classify_tx_timing(row, [ev])
        self.assertEqual(cat, TimingClass.UNKNOWN)
        self.assertEqual(reason, "MISSING_TRIGGER_TX_HASH")

    def test_pool_match_not_verified(self):
        """池匹配未证实 (pool_match_verified=False) 无法证明触发因果。"""
        row = {"tx_hash": HEX32_ARB11, "block_number": 1001, "transaction_index": 5}
        ev = TriggerEvidence(
            tx_hash=HEX32_ARB11,
            trigger_tx_hash=HEX32_TRIG11,
            trigger_block=1000,
            trigger_tx_index=2,
            arbitrage_block=1001,
            arbitrage_tx_index=5,
            direction_verified=True,
            pool_match_verified=False,
            evidence_level="CAUSAL_VERIFIED",
            source="test",
        )
        cat, reason, _ = classify_tx_timing(row, [ev])
        self.assertEqual(cat, TimingClass.UNKNOWN)
        self.assertEqual(reason, "POOL_MATCH_NOT_VERIFIED")

    def test_preceding_pool_swap_only_remains_candidate(self):
        """证据级别仅为 PRECEDING_POOL_SWAP_ONLY 时，保持为候选，严禁进入严格证实。"""
        row = {"tx_hash": HEX32_ARB12, "block_number": 1001, "transaction_index": 5}
        ev = TriggerEvidence(
            tx_hash=HEX32_ARB12,
            trigger_tx_hash=HEX32_TRIG12,
            trigger_block=1000,
            trigger_tx_index=2,
            arbitrage_block=1001,
            arbitrage_tx_index=5,
            direction_verified=True,
            pool_match_verified=True,
            evidence_level="PRECEDING_POOL_SWAP_ONLY",
            source="test",
        )
        cat, reason, cand = classify_tx_timing(row, [ev])
        self.assertEqual(cat, TimingClass.UNKNOWN)
        self.assertEqual(reason, "PRECEDING_POOL_SWAP_ONLY_NOT_CAUSAL_PROOF")
        self.assertEqual(cand, CandidateCategory.CANDIDATE_POOL_SWAP_ONLY)


class TestGroup3_DuplicateAndConflictingLinks(unittest.TestCase):
    """Group 3: 重复证据去重、冲突证据判定与交易哈希防重累加测试。"""

    def test_conflicting_trigger_evidence_marked_conflict(self):
        """当外部证据对同一 tx_hash 指向不同触发区块时，严格标记为 CONFLICT。"""
        row = {"tx_hash": HEX32_ARB20, "block_number": 1005, "transaction_index": 1}
        ev1 = TriggerEvidence(
            tx_hash=HEX32_ARB20,
            trigger_tx_hash=HEX32_TRIGA,
            trigger_block=1004,
            trigger_tx_index=1,
            arbitrage_block=1005,
            arbitrage_tx_index=1,
            direction_verified=True,
            pool_match_verified=True,
            evidence_level="CAUSAL_VERIFIED",
            source="src1",
        )
        ev2 = TriggerEvidence(
            tx_hash=HEX32_ARB20,
            trigger_tx_hash=HEX32_TRIGB,
            trigger_block=1003,
            trigger_tx_index=2,
            arbitrage_block=1005,
            arbitrage_tx_index=1,
            direction_verified=True,
            pool_match_verified=True,
            evidence_level="CAUSAL_VERIFIED",
            source="src2",
        )
        cat, reason, _ = classify_tx_timing(row, [ev1, ev2])
        self.assertEqual(cat, TimingClass.CONFLICT)
        self.assertIn("CONFLICTING_TRIGGER_EVIDENCE", reason)

    def test_duplicate_arbitrage_tx_hash_not_double_counted(self):
        """同一 tx_hash 重复出现时，只计入一次利润，严禁二次累加。"""
        engine = QBSplitEngine()
        engine.process_metadata({"total_window_seconds": 3600.0})
        row1 = {
            "tx_hash": HEX32_DUP01,
            "validation_status": "CONFIRMED",
            "net_usd": 10.0,
            "swap_count": 2,
        }
        row2 = {
            "tx_hash": HEX32_DUP01,
            "validation_status": "CONFIRMED",
            "net_usd": 10.0,
            "swap_count": 2,
        }
        res1 = engine.process_row(row1)
        res2 = engine.process_row(row2)
        self.assertTrue(res1)
        self.assertFalse(res2)
        self.assertEqual(engine.total_valid_tx_count, 1)
        self.assertEqual(engine.duplicate_tx_count, 1)
        self.assertAlmostEqual(engine.total_net_usd, 10.0, places=6)


class TestGroup4_NullNetAndMissingFieldsConservation(unittest.TestCase):
    """Group 4: 空净额隔离、非确认状态排除与计数守恒测试。"""

    def test_null_net_counts_conserved_and_not_imputed_as_zero(self):
        """net_usd 为 None 时，计数归入 unknown_net，金额不被伪造为 0.0。"""
        engine = QBSplitEngine()
        engine.process_metadata({"total_window_seconds": 7200.0})
        row_known = {
            "tx_hash": HEX32_NET01,
            "validation_status": "CONFIRMED",
            "net_usd": 15.0,
            "swap_count": 3,
        }
        row_null = {
            "tx_hash": HEX32_NET02,
            "validation_status": "CONFIRMED",
            "net_usd": None,
            "swap_count": 3,
        }
        engine.process_row(row_known)
        engine.process_row(row_null)
        summary = engine.finalize()

        self.assertEqual(summary["overall_totals"]["total_valid_tx_count"], 2)
        self.assertEqual(summary["overall_totals"]["known_net_tx_count"], 1)
        self.assertEqual(summary["overall_totals"]["unknown_net_tx_count"], 1)
        self.assertAlmostEqual(summary["overall_totals"]["total_known_net_usd"], 15.0, places=6)

    def test_non_confirmed_status_excluded(self):
        """CONFIRMED_SINK_CONTRACT 与 UNCONFIRMED 等状态严格排除出套利统计。"""
        engine = QBSplitEngine()
        engine.process_metadata({"total_window_seconds": 3600.0})
        row_sink_contract = {
            "tx_hash": HEX32_CONTRACT,
            "validation_status": "CONFIRMED_SINK_CONTRACT",
            "net_usd": 50.0,
        }
        self.assertFalse(engine.process_row(row_sink_contract))
        self.assertEqual(engine.total_valid_tx_count, 0)
        self.assertEqual(engine.total_net_usd, 0.0)


class TestGroup5_CategoriesWindowConservationAndPlantedLagMutation(unittest.TestCase):
    """Group 5: 真实基准守恒性、重叠分类展开与种植变异翻转判定测试。"""

    def test_real_basis_full_sample_and_window_conservation(self):
        """强制加载真实 T005_basis.jsonl，验证全量 12403 笔与 $2081.602212 严格守恒。"""
        self.assertTrue(REAL_BASIS_PATH.exists(), f"Missing real basis: {REAL_BASIS_PATH}")

        test_out_dir = FIXTURE_DIR / "real_basis_run"
        summary = run_pipeline(
            basis_path=REAL_BASIS_PATH,
            trigger_evidence_path=None,
            out_dir=test_out_dir,
        )

        # 1. 窗口与总样本守恒断言
        self.assertEqual(summary["overall_totals"]["total_valid_tx_count"], 12403)
        self.assertAlmostEqual(summary["metadata"]["total_window_hours"], 19.999837, places=5)
        self.assertEqual(summary["overall_totals"]["known_net_tx_count"], 12254)
        self.assertEqual(summary["overall_totals"]["unknown_net_tx_count"], 149)
        self.assertAlmostEqual(
            summary["overall_totals"]["total_known_net_usd"], 2081.602212, places=4
        )
        self.assertAlmostEqual(
            summary["overall_totals"]["total_net_usd_per_h"], 104.0810, places=3
        )

        # 2. 真实数据下无显式证实证据，严格 QB+1 必须为 0，且标记为 DEGENERATE
        strict_split = summary["strict_timing_split"]
        self.assertEqual(strict_split[TimingClass.QB_PLUS1]["tx_count"], 0)
        self.assertTrue(strict_split[TimingClass.QB_PLUS1]["is_degenerate"])
        self.assertEqual(strict_split[TimingClass.UNKNOWN]["tx_count"], 12403)

        # 3. 候选关联精确断言
        cand = summary["candidate_association"]
        self.assertEqual(cand["candidate_tx_count"], 985)
        self.assertAlmostEqual(cand["candidate_net_usd"], 222.154680, places=4)
        self.assertAlmostEqual(cand["candidate_net_usd_per_h"], 11.1078, places=3)

        # 4. 5 维度重叠边缘断言
        cats = summary["overlapping_categories_marginal"]
        self.assertEqual(cats["2legplain"]["tx_count"], 4486)
        self.assertEqual(cats["3leg"]["tx_count"], 5892)
        self.assertEqual(cats["hooked"]["tx_count"], 2860)
        self.assertEqual(cats["crossfee"]["tx_count"], 5340)
        self.assertEqual(cats["whitelistoutside"]["tx_count"], 3184)

        # 5. 守恒性检验：时序分类与正交网格金额必须精确等于全局总额
        timing_net_sum = sum(v["net_usd"] for v in strict_split.values())
        self.assertAlmostEqual(timing_net_sum, summary["overall_totals"]["total_known_net_usd"], places=4)

        grid_net_sum = sum(v["net_usd"] for v in summary["orthogonal_grid_summary"].values())
        self.assertAlmostEqual(grid_net_sum, summary["overall_totals"]["total_known_net_usd"], places=4)

    def test_planted_lag_mutation_flips_classification(self):
        """种植变异测试：当注入证实触发证据且变异 lag 时，严格分类与动态结论随之翻转。"""
        # 1. 注入 lag=1 证据 (QB_PLUS1)
        ev_lag1 = TriggerEvidence(
            tx_hash="0x691257c7d8a5bacf36920fef1eb81a37f6aa246afb13c7152770774655aa488c",
            trigger_tx_hash="0x" + "5e" * 32,
            trigger_block=81709344,
            trigger_tx_index=1,
            arbitrage_block=81709345,
            arbitrage_tx_index=3,
            direction_verified=True,
            pool_match_verified=True,
            evidence_level="CAUSAL_VERIFIED",
            source="planted_mutation",
        )
        engine_lag1 = QBSplitEngine(trigger_evidence_map={ev_lag1.tx_hash: [ev_lag1]})
        engine_lag1.process_metadata({"total_window_seconds": 3600.0})
        # 第一条真实 row
        row = {
            "tx_hash": "0x691257c7d8a5bacf36920fef1eb81a37f6aa246afb13c7152770774655aa488c",
            "block_number": 81709345,
            "transaction_index": 3,
            "validation_status": "CONFIRMED",
            "net_usd": 12.3456,
            "swap_count": 2,
            "touches_hooked": False,
        }
        engine_lag1.process_row(row)
        summary1 = engine_lag1.finalize()
        self.assertEqual(summary1["strict_timing_split"][TimingClass.QB_PLUS1]["tx_count"], 1)
        self.assertEqual(summary1["strict_timing_split"][TimingClass.QB_PLUS2PLUS]["tx_count"], 0)
        self.assertIn("QB+1 笔数 n=1", summary1["verdicts"][0])

        # 2. 变异 lag 从 1 突变为 2 (QB_PLUS2PLUS)
        ev_lag2 = TriggerEvidence(
            tx_hash="0x691257c7d8a5bacf36920fef1eb81a37f6aa246afb13c7152770774655aa488c",
            trigger_tx_hash="0x" + "5e" * 32,
            trigger_block=81709343,  # 81709345 - 81709343 = lag 2
            trigger_tx_index=1,
            arbitrage_block=81709345,
            arbitrage_tx_index=3,
            direction_verified=True,
            pool_match_verified=True,
            evidence_level="CAUSAL_VERIFIED",
            source="planted_mutation",
        )
        engine_lag2 = QBSplitEngine(trigger_evidence_map={ev_lag2.tx_hash: [ev_lag2]})
        engine_lag2.process_metadata({"total_window_seconds": 3600.0})
        engine_lag2.process_row(row)
        summary2 = engine_lag2.finalize()
        # 观察分类从 QB_PLUS1 翻转为 QB_PLUS2PLUS
        self.assertEqual(summary2["strict_timing_split"][TimingClass.QB_PLUS1]["tx_count"], 0)
        self.assertEqual(summary2["strict_timing_split"][TimingClass.QB_PLUS2PLUS]["tx_count"], 1)
        self.assertIn("QB+1 笔数 n=0", summary2["verdicts"][0])


if __name__ == "__main__":
    unittest.main()
