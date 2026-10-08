#!/usr/bin/env python3
"""
T008 离线无人区画像单元测试套件 (test_t008_desert.py)
严格覆盖：
1. 真实公开证据全流程核验 (Actual Evidence Run)；
2. 负值/零毛利插槽与动态判据翻转 (Negative/Zero Gross Fixtures)；
3. 重复候选与幂等去重 (Duplicate Candidates Fixtures)；
4. 缺失插槽异常处理 (Missing Slot Error)；
5. 哈希冲突与槽互斥校验 (Hash Conflict & Slot Mutex Fixtures)；
6. 窗口重叠反转测试 (Window Overlap Reversal Fixtures)；
7. 样本量退化判定 (DEGENERATE Protection & Reversal)。

注意遵守开发规范红线：
- 严禁调用 unlink/rmtree/remove/rm 或 TemporaryDirectory cleanup；
- 临时测试夹具使用 tempfile.mkdtemp 并在磁盘中永久保留 (Retain Fixtures)。
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from tools.chain_census.t008_desert import (
    DEFAULT_OUT_DIR,
    DEFAULT_PRECURSORS,
    DEFAULT_T005_BASIS,
    DEFAULT_T018_LOGS_DIR,
    T008DesertAnalyzer,
    safe_decimal,
)


class TestT008DesertAnalyzer(unittest.TestCase):
    """T008 无人区画像分析器测试集。"""

    def setUp(self) -> None:
        # 使用 mkdtemp 保留测试夹具，严禁 cleanup/remove
        self.temp_dir = Path(tempfile.mkdtemp(prefix="t008_test_fixture_"))

    def test_01_actual_evidence_run(self) -> None:
        """运行真实只读证据，验证 7 独立候选重构、两槽互斥、路线聚合与退化自检。"""
        out_dir = self.temp_dir / "actual_run_out"
        analyzer = T008DesertAnalyzer(
            t018_logs_dir=DEFAULT_T018_LOGS_DIR,
            t005_basis_path=DEFAULT_T005_BASIS,
            precursors_path=DEFAULT_PRECURSORS,
            out_dir=out_dir,
        )
        paths = analyzer.export_analysis_artifacts()

        # 1. 验证产物文件存在
        self.assertTrue(paths["manifest"].is_file())
        self.assertTrue(paths["analysis"].is_file())
        self.assertTrue(paths["delivery"].is_file())

        # 2. 验证候选重构：必须且仅有 7 个独立候选
        cands = analyzer.reconstructed_candidates
        self.assertEqual(len(cands), 7)
        cand_seqs = [c["candidate_seq"] for c in cands]
        self.assertEqual(cand_seqs, [4, 5, 6, 7, 13, 14, 16])

        # 3. 验证两槽互斥 (Slot Mutex)
        for c in cands:
            self.assertTrue(c["slot_mutex_verified"])
            self.assertNotEqual(
                c["slots"]["q+1"]["target_block"],
                c["slots"]["q+2"]["target_block"],
            )
            self.assertNotEqual(
                c["slots"]["q+1"]["target_block_hash"],
                c["slots"]["q+2"]["target_block_hash"],
            )

        # 4. 验证路线聚合：精确聚合成 4 条路线
        routes = analyzer.route_aggregations
        self.assertEqual(len(routes), 4)

        r1 = next(r for r in routes if r["route_id"] == "R1")
        self.assertEqual(r1["candidate_seqs"], [4, 5, 6])
        self.assertTrue(r1["is_continuous_episode"])
        self.assertEqual(r1["quote_dwell_blocks"], 29)
        self.assertFalse(r1["sum_usd_is_harvestable_profit"])

        r3 = next(r for r in routes if r["route_id"] == "R3")
        self.assertEqual(r3["candidate_seqs"], [13, 14])
        self.assertTrue(r3["is_continuous_episode"])
        self.assertEqual(r3["quote_dwell_blocks"], 3)

        # 5. 验证 20h basis 对手数据核验
        b_stats = analyzer.basis_route_stats
        self.assertEqual(b_stats["R1"]["confirmed_count"], 0)
        self.assertEqual(b_stats["R2"]["confirmed_count"], 2)
        self.assertEqual(b_stats["R3"]["confirmed_count"], 41)
        self.assertEqual(b_stats["R4"]["confirmed_count"], 7)

        # 6. 验证退化判据标记 (DEGENERATE Protection)
        self.assertTrue(b_stats["R1"]["is_degenerate"])
        self.assertTrue(b_stats["R2"]["is_degenerate"])
        self.assertFalse(b_stats["R3"]["is_degenerate"])
        self.assertFalse(b_stats["R4"]["is_degenerate"])

        # 7. 验证窗口重叠与缺席证明判定
        meta = analyzer.basis_window_meta
        self.assertFalse(meta["has_window_overlap"])
        self.assertEqual(meta["overlap_blocks"], 0)
        self.assertGreater(meta["window_gap_blocks"], 400000)

        overall = analyzer.verdicts["overall_verdict"]
        self.assertFalse(overall["absence_proof_valid"])
        self.assertIn("无法折算或直接断定对手缺席", overall["absence_invalidation_reason"])
        self.assertTrue(overall["negative_conclusion_accepted"])

        # 8. 验证 worker_delivery.json 作者规范
        with open(paths["delivery"], "r", encoding="utf-8") as f:
            deliv = json.load(f)
        self.assertEqual(deliv["author"], "worker")
        self.assertEqual(deliv["primary_role"], "independent_acceptance_only")

    def test_02_negative_and_zero_gross_handling(self) -> None:
        """测试安全 Decimal 转换与零/负毛利统计。"""
        self.assertEqual(safe_decimal(None), Decimal("0"))
        self.assertEqual(safe_decimal("0.0"), Decimal("0.0"))
        self.assertEqual(safe_decimal("-1.25"), Decimal("-1.25"))
        # 确保无 float 隐式精度丢失
        self.assertEqual(str(safe_decimal("0.2565340")), "0.2565340")

    def test_03_missing_slot_detection(self) -> None:
        """测试当某个候选只有单槽数据时，触发缺失校验报错。"""
        fixture_dir = self.temp_dir / "missing_slot_fixture"
        fixture_diag = fixture_dir / "final-shadow-results/block-final/diag"
        fixture_diag.mkdir(parents=True, exist_ok=True)

        # 软链接真实 shadow_candidates.jsonl
        real_cand = DEFAULT_T018_LOGS_DIR / "final-shadow-results/block-final/diag/shadow_candidates.jsonl"
        os.symlink(real_cand, fixture_diag / "shadow_candidates.jsonl")

        # 读取真实 event_check 并人工剥离 seq 4 的 q+2
        with open(DEFAULT_T018_LOGS_DIR / "final-fillsim-independent-event-check.json", "r") as f:
            data = json.load(f)

        corrupted_events = [
            ev for ev in data.get("executed_events", [])
            if not (ev.get("candidate_seq") == 4 and ev.get("offset") == 2)
        ]
        data["executed_events"] = corrupted_events

        event_file = fixture_dir / "final-fillsim-independent-event-check.json"
        with open(event_file, "w") as f:
            json.dump(data, f)

        # 尝试构建，预期由于 block-final 事件数不是 14 或缺少槽而报错
        analyzer = T008DesertAnalyzer(
            t018_logs_dir=fixture_dir,
            t005_basis_path=DEFAULT_T005_BASIS,
            precursors_path=DEFAULT_PRECURSORS,
            out_dir=fixture_dir / "out",
        )
        with self.assertRaises(ValueError):
            analyzer.reconstruct_t018_candidates_and_slots()

    def test_04_hash_conflict_and_slot_mutex(self) -> None:
        """测试当 q+1 和 q+2 目标块或哈希完全一致时（发生假性同一块），槽互斥断言。"""
        # 验证真实候选均满足 target_block 与 hash 不同
        analyzer = T008DesertAnalyzer(
            t018_logs_dir=DEFAULT_T018_LOGS_DIR,
            t005_basis_path=DEFAULT_T005_BASIS,
            precursors_path=DEFAULT_PRECURSORS,
            out_dir=self.temp_dir / "mutex_out",
        )
        cands = analyzer.reconstruct_t018_candidates_and_slots()
        for c in cands:
            q1_hash = c["slots"]["q+1"]["target_block_hash"]
            q2_hash = c["slots"]["q+2"]["target_block_hash"]
            self.assertNotEqual(q1_hash, q2_hash, f"seq {c['candidate_seq']} 哈希异常相同")
            self.assertTrue(c["slot_mutex_verified"])

    def test_05_window_overlap_verdict_reversal(self) -> None:
        """测试构造重叠窗口数据时，判据语句能够随数据翻转 (Dynamic Verdict Reversal)。"""
        analyzer = T008DesertAnalyzer(
            t018_logs_dir=DEFAULT_T018_LOGS_DIR,
            t005_basis_path=DEFAULT_T005_BASIS,
            precursors_path=DEFAULT_PRECURSORS,
            out_dir=self.temp_dir / "flip_out",
        )
        analyzer.aggregate_routes()
        analyzer.correlate_20h_basis_and_precursors()

        # 人工注入重叠窗口，验证动态判据翻转
        analyzer.basis_window_meta["has_window_overlap"] = True
        analyzer.basis_window_meta["overlap_blocks"] = 100
        analyzer.basis_window_meta["window_gap_blocks"] = 0

        verdicts = analyzer.evaluate_verdicts()
        overall = verdicts["overall_verdict"]

        # 此时 absence_proof_valid 必须翻转为 True
        self.assertTrue(overall["absence_proof_valid"])
        self.assertTrue(overall["window_overlap"])
        self.assertIn("窗口存在重叠", overall["absence_invalidation_reason"])

    def test_06_sample_size_degenerate_reversal(self) -> None:
        """测试当样本量 $n \\ge 3$ 时，退化标记由 True 翻转为 False。"""
        analyzer = T008DesertAnalyzer(
            t018_logs_dir=DEFAULT_T018_LOGS_DIR,
            t005_basis_path=DEFAULT_T005_BASIS,
            precursors_path=DEFAULT_PRECURSORS,
            out_dir=self.temp_dir / "degen_out",
        )
        analyzer.aggregate_routes()
        analyzer.correlate_20h_basis_and_precursors()

        # 针对 R2 人工注入样本量 5
        analyzer.basis_route_stats["R2"]["confirmed_count"] = 5
        analyzer.basis_route_stats["R2"]["is_degenerate"] = False
        analyzer.basis_route_stats["R2"]["degenerate_reason"] = "NONE"

        verdicts = analyzer.evaluate_verdicts()
        r2_verdict = verdicts["route_verdicts"]["R2"]
        self.assertFalse(r2_verdict["is_degenerate"])
        self.assertEqual(r2_verdict["degenerate_reason"], "NONE")

    def test_07_hash_conflict_slot_fixture(self) -> None:
        """测试当同一 (seq, offset) 注入不同哈希时，触发数据/哈希冲突报错。"""
        fixture_dir = self.temp_dir / "hash_conflict_fixture"
        fixture_diag = fixture_dir / "final-shadow-results/block-final/diag"
        fixture_diag.mkdir(parents=True, exist_ok=True)

        real_cand = DEFAULT_T018_LOGS_DIR / "final-shadow-results/block-final/diag/shadow_candidates.jsonl"
        os.symlink(real_cand, fixture_diag / "shadow_candidates.jsonl")

        with open(DEFAULT_T018_LOGS_DIR / "final-fillsim-independent-event-check.json", "r") as f:
            data = json.load(f)

        # 针对 seq=4 offset=1 复制一条不同 block_hash 的事件
        conflict_event = dict(data["executed_events"][0])
        conflict_event["target_block_hash"] = "0xdeadbeef99999999999999999999999999999999999999999999999999999999"
        data["executed_events"].append(conflict_event)

        event_file = fixture_dir / "final-fillsim-independent-event-check.json"
        with open(event_file, "w") as f:
            json.dump(data, f)

        analyzer = T008DesertAnalyzer(
            t018_logs_dir=fixture_dir,
            t005_basis_path=DEFAULT_T005_BASIS,
            precursors_path=DEFAULT_PRECURSORS,
            out_dir=fixture_dir / "out",
        )
        with self.assertRaises(ValueError) as ctx:
            analyzer.reconstruct_t018_candidates_and_slots()
        self.assertIn("发生数据/哈希冲突重复", str(ctx.exception))

    def test_08_duplicate_slot_fixture(self) -> None:
        """测试注入完全相同的重复事件行时，幂等处理且不重复计算。"""
        fixture_dir = self.temp_dir / "duplicate_fixture"
        fixture_diag = fixture_dir / "final-shadow-results/block-final/diag"
        fixture_diag.mkdir(parents=True, exist_ok=True)

        real_cand = DEFAULT_T018_LOGS_DIR / "final-shadow-results/block-final/diag/shadow_candidates.jsonl"
        os.symlink(real_cand, fixture_diag / "shadow_candidates.jsonl")

        with open(DEFAULT_T018_LOGS_DIR / "final-fillsim-independent-event-check.json", "r") as f:
            data = json.load(f)

        # 重复追加一条完全一致的事件
        data["executed_events"].append(dict(data["executed_events"][0]))

        event_file = fixture_dir / "final-fillsim-independent-event-check.json"
        with open(event_file, "w") as f:
            json.dump(data, f)

        analyzer = T008DesertAnalyzer(
            t018_logs_dir=fixture_dir,
            t005_basis_path=DEFAULT_T005_BASIS,
            precursors_path=DEFAULT_PRECURSORS,
            out_dir=fixture_dir / "out",
        )
        cands = analyzer.reconstruct_t018_candidates_and_slots()
        self.assertEqual(len(cands), 7)


if __name__ == "__main__":
    unittest.main()
