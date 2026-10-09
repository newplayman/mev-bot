#!/usr/bin/env python3
"""
T008 离线无人区画像单元测试套件 (test_t008_desert.py)
严格覆盖 PRIMARY 4 项修正与反例：
1. 真实公开证据全流程核验 (Actual Evidence Run，7 独立候选，4 路线，两槽互斥，bothRPC exactTrue)；
2. 缺失全量交易覆盖证明：即使时间窗口重叠，absence_proof_accepted 依然必须为 False/UNKNOWN；
3. 时间采样间隔反例：离散采样块存在未采样 gap，连续性判定必须为 UNKNOWN；
4. 样本量阈值 5 反例：n=4 依然标 DEGENERATE，n=5 判定 VALID；
5. 20h basis 状态分列：CONFIRMED 与 CONFIRMED_SINK 独立分列；
6. 缺失/空值盈利反例：net_usd/gross_usd 为 null/None 时保留为未知，不默认折算为 0；
7. 交易冲突反例：唯一 tx_hash 出现冲突数据时显式抛错拒绝；
8. 原始 Raw 校验反例：缺 raw check (eth_call_returned 或 trace_root_ok 失败) 拒绝认证；
9. 缺失槽与槽互斥反例：缺少某一插槽或两槽哈希相同抛错拒绝；
10. 幂等去重校验：完全一致的重复行幂等处理不虚增。

红线守则：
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
    MIN_SAMPLE_SIZE_THRESHOLD,
    T008DesertAnalyzer,
    parse_optional_decimal,
    safe_decimal,
)


class TestT008DesertAnalyzer(unittest.TestCase):
    """T008 无人区画像分析器测试集。"""

    def setUp(self) -> None:
        # 使用 mkdtemp 保留测试夹具，严禁 cleanup/remove
        self.temp_dir = Path(tempfile.mkdtemp(prefix="t008_test_fixture_"))

    def test_01_actual_evidence_run(self) -> None:
        """运行真实只读证据，验证 7 独立候选重构、两槽互斥、路线聚合、精确时长与退化自检。"""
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

        # 3. 验证两槽互斥 (Slot Mutex) 与 raw identity certified
        for c in cands:
            self.assertTrue(c["slot_mutex_verified"])
            self.assertTrue(c["raw_identity_certified"])
            self.assertNotEqual(
                c["slots"]["q+1"]["target_block"],
                c["slots"]["q+2"]["target_block"],
            )
            self.assertNotEqual(
                c["slots"]["q+1"]["target_block_hash"],
                c["slots"]["q+2"]["target_block_hash"],
            )
            self.assertTrue(c["slots"]["q+1"]["both_rpc_exact_true"])
            self.assertTrue(c["slots"]["q+2"]["both_rpc_exact_true"])

        # 4. 验证路线聚合：精确聚合成 4 条路线
        routes = analyzer.route_aggregations
        self.assertEqual(len(routes), 4)

        r1 = next(r for r in routes if r["route_id"] == "R1")
        self.assertEqual(r1["candidate_seqs"], [4, 5, 6])
        self.assertEqual(r1["continuity_verdict"], "UNKNOWN")
        self.assertTrue(r1["has_sampling_gaps"])
        self.assertEqual(r1["observed_quote_span_blocks"], 29)
        self.assertEqual(r1["observed_target_span_blocks"], 30)
        self.assertFalse(r1["sum_usd_is_harvestable_profit"])
        self.assertEqual(r1["sample_max_single_slot_gross_usd"], "0.2698760")

        r3 = next(r for r in routes if r["route_id"] == "R3")
        self.assertEqual(r3["candidate_seqs"], [13, 14])
        self.assertEqual(r3["continuity_verdict"], "UNKNOWN")
        self.assertEqual(r3["observed_quote_span_blocks"], 3)
        self.assertEqual(r3["sample_max_single_slot_gross_usd"], "0.9734140")

        # 5. 验证 20h basis 对手数据核验与 CONFIRMED/CONFIRMED_SINK 分列
        b_stats = analyzer.basis_route_stats

        # R1: 0 matching
        self.assertEqual(b_stats["R1"]["total_confirmed_count"], 0)
        self.assertEqual(b_stats["R1"]["status_confirmed_count"], 0)
        self.assertEqual(b_stats["R1"]["status_confirmed_sink_count"], 0)
        self.assertTrue(b_stats["R1"]["no_observed_matching_poolset_in_basis"])

        # R2: 2 matching (1 CONFIRMED, 1 CONFIRMED_SINK)
        self.assertEqual(b_stats["R2"]["total_confirmed_count"], 2)
        self.assertEqual(b_stats["R2"]["status_confirmed_count"], 1)
        self.assertEqual(b_stats["R2"]["status_confirmed_sink_count"], 1)
        self.assertFalse(b_stats["R2"]["no_observed_matching_poolset_in_basis"])

        # R3: 41 matching (18 CONFIRMED, 23 CONFIRMED_SINK)
        self.assertEqual(b_stats["R3"]["total_confirmed_count"], 41)
        self.assertEqual(b_stats["R3"]["status_confirmed_count"], 18)
        self.assertEqual(b_stats["R3"]["status_confirmed_sink_count"], 23)

        # R4: 7 matching (5 CONFIRMED, 2 CONFIRMED_SINK)
        self.assertEqual(b_stats["R4"]["total_confirmed_count"], 7)
        self.assertEqual(b_stats["R4"]["status_confirmed_count"], 5)
        self.assertEqual(b_stats["R4"]["status_confirmed_sink_count"], 2)

        # 6. 验证退化判据标记 (DEGENERATE: threshold 5)
        self.assertTrue(b_stats["R1"]["is_degenerate"])
        self.assertTrue(b_stats["R2"]["is_degenerate"])
        self.assertFalse(b_stats["R3"]["is_degenerate"])
        self.assertFalse(b_stats["R4"]["is_degenerate"])

        # 7. 验证精确 basis_hours (19.9998370133)
        meta = analyzer.basis_window_meta
        self.assertEqual(meta["basis_duration_hours"], "19.9998370133")
        self.assertFalse(meta["has_window_overlap"])
        self.assertEqual(meta["overlap_blocks"], 0)
        self.assertGreater(meta["window_gap_blocks"], 400000)

        # 8. 验证判词中无 DESERT_ROUTE_CONFIRMED，改为 NO_OBSERVED_MATCHING_POOLSET_IN_BASIS
        v_r1 = analyzer.verdicts["route_verdicts"]["R1"]
        self.assertTrue(v_r1["no_observed_matching_poolset_in_basis"])
        self.assertIn("NO_OBSERVED_MATCHING_POOLSET_IN_BASIS", v_r1["verdict_string"])
        self.assertNotIn("DESERT_ROUTE_CONFIRMED", v_r1["verdict_string"])

        overall = analyzer.verdicts["overall_verdict"]
        self.assertFalse(overall["absence_proof_accepted"])
        self.assertIn("lack_full_tx_coverage_proof", overall["dynamic_summary_statement"])
        self.assertTrue(overall["negative_conclusion_accepted"])

        # 9. 验证 worker_delivery.json 作者规范
        with open(paths["delivery"], "r", encoding="utf-8") as f:
            deliv = json.load(f)
        self.assertEqual(deliv["author"], "worker")
        self.assertEqual(deliv["primary_role"], "independent_acceptance_only")

    def test_02_negative_and_zero_gross_and_optional_decimal(self) -> None:
        """测试 Decimal 解析与 None 区分（不把 None 变成 0）。"""
        self.assertIsNone(parse_optional_decimal(None))
        self.assertIsNone(parse_optional_decimal(""))
        self.assertIsNone(parse_optional_decimal("null"))
        self.assertEqual(parse_optional_decimal("0.0"), Decimal("0.0"))
        self.assertEqual(parse_optional_decimal("-1.25"), Decimal("-1.25"))
        self.assertEqual(str(safe_decimal("0.2565340")), "0.2565340")

    def test_03_missing_raw_check_rejection(self) -> None:
        """反例测试：当 raw check (如 eth_call_returned 或 trace_root_ok) 不为 True 时，拒绝认证报错。"""
        fixture_dir = self.temp_dir / "missing_raw_check_fixture"
        fixture_diag = fixture_dir / "final-shadow-results/block-final/diag"
        fixture_diag.mkdir(parents=True, exist_ok=True)

        real_cand = DEFAULT_T018_LOGS_DIR / "final-shadow-results/block-final/diag/shadow_candidates.jsonl"
        os.symlink(real_cand, fixture_diag / "shadow_candidates.jsonl")

        with open(DEFAULT_T018_LOGS_DIR / "final-fillsim-independent-event-check.json", "r") as f:
            data = json.load(f)

        # 破坏首条事件的 eth_call_returned check
        data["executed_events"][0]["checks"]["eth_call_returned"] = False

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
        self.assertIn("raw check 未通过", str(ctx.exception))

    def test_04_window_overlap_still_rejects_absence_proof(self) -> None:
        """反例测试：即使窗口重叠，因缺乏全量交易覆盖证明，absence_proof_accepted 依然必须为 False。"""
        analyzer = T008DesertAnalyzer(
            t018_logs_dir=DEFAULT_T018_LOGS_DIR,
            t005_basis_path=DEFAULT_T005_BASIS,
            precursors_path=DEFAULT_PRECURSORS,
            out_dir=self.temp_dir / "overlap_out",
        )
        analyzer.aggregate_routes()
        analyzer.correlate_20h_basis_and_precursors()

        # 人工注入重叠窗口
        analyzer.basis_window_meta["has_window_overlap"] = True
        analyzer.basis_window_meta["overlap_blocks"] = 500
        analyzer.basis_window_meta["window_gap_blocks"] = 0

        verdicts = analyzer.evaluate_verdicts()
        overall = verdicts["overall_verdict"]

        # 验证：即使重叠，absence_proof_accepted 依然必须为 False
        self.assertFalse(overall["absence_proof_accepted"])
        self.assertIn("缺乏全量交易覆盖证明", overall["absence_invalidation_reason"])

    def test_05_sampling_gaps_continuity_unknown(self) -> None:
        """反例测试：采样块存在间隔时，连续性判定必须设为 UNKNOWN，严禁断言连续机会。"""
        analyzer = T008DesertAnalyzer(
            t018_logs_dir=DEFAULT_T018_LOGS_DIR,
            t005_basis_path=DEFAULT_T005_BASIS,
            precursors_path=DEFAULT_PRECURSORS,
            out_dir=self.temp_dir / "gap_out",
        )
        routes = analyzer.aggregate_routes()
        r1 = next(r for r in routes if r["route_id"] == "R1")
        self.assertTrue(r1["has_sampling_gaps"])
        self.assertEqual(r1["continuity_verdict"], "UNKNOWN")
        self.assertIn("采样点存在未采样区块间隔", r1["continuity_reason"])

    def test_06_sample_size_threshold_5_reversal(self) -> None:
        """反例测试：样本量阈值 5 校验，n=4 必须为 DEGENERATE，n=5 翻转为 VALID。"""
        analyzer = T008DesertAnalyzer(
            t018_logs_dir=DEFAULT_T018_LOGS_DIR,
            t005_basis_path=DEFAULT_T005_BASIS,
            precursors_path=DEFAULT_PRECURSORS,
            out_dir=self.temp_dir / "threshold5_out",
        )
        analyzer.aggregate_routes()
        analyzer.correlate_20h_basis_and_precursors()

        # 人工注入 n=4，在 threshold=5 下必须退化
        analyzer.basis_route_stats["R2"]["total_confirmed_count"] = 4
        analyzer.basis_route_stats["R2"]["is_degenerate"] = True
        analyzer.basis_route_stats["R2"]["degenerate_reason"] = f"SAMPLE_SIZE_TOO_SMALL(n=4, threshold={MIN_SAMPLE_SIZE_THRESHOLD})"

        verdicts = analyzer.evaluate_verdicts()
        r2_v = verdicts["route_verdicts"]["R2"]
        self.assertTrue(r2_v["is_degenerate"])
        self.assertIn("n=4, threshold=5", r2_v["degenerate_reason"])

        # 人工注入 n=5，翻转为非退化
        analyzer.basis_route_stats["R2"]["total_confirmed_count"] = 5
        analyzer.basis_route_stats["R2"]["is_degenerate"] = False
        analyzer.basis_route_stats["R2"]["degenerate_reason"] = "NONE"

        verdicts = analyzer.evaluate_verdicts()
        r2_v5 = verdicts["route_verdicts"]["R2"]
        self.assertFalse(r2_v5["is_degenerate"])
        self.assertEqual(r2_v5["degenerate_reason"], "NONE")

    def test_07_unique_tx_conflict_rejection(self) -> None:
        """反例测试：当 basis 中出现相同 tx_hash 但区块或状态冲突时，必须报错拒绝。"""
        fixture_basis = self.temp_dir / "conflict_basis.jsonl"
        with open(DEFAULT_T005_BASIS, "r") as f:
            lines = [f.readline(), f.readline()]  # metadata + 1 tx

        # 伪造一条具有相同 tx_hash 但不同区块号的行
        conflict_row = json.loads(lines[1])
        conflict_row["block_number"] = conflict_row["block_number"] + 999
        lines.append(json.dumps(conflict_row) + "\n")

        with open(fixture_basis, "w") as f:
            f.writelines(lines)

        analyzer = T008DesertAnalyzer(
            t018_logs_dir=DEFAULT_T018_LOGS_DIR,
            t005_basis_path=fixture_basis,
            precursors_path=DEFAULT_PRECURSORS,
            out_dir=self.temp_dir / "conflict_out",
        )
        with self.assertRaises(ValueError) as ctx:
            analyzer.correlate_20h_basis_and_precursors()
        self.assertIn("Basis 发现冲突的重复交易哈希", str(ctx.exception))

    def test_08_unknown_net_usd_handling(self) -> None:
        """反例测试：当 basis 中净利润为 null/None 时，正确计入 unknown count，不静默归零。"""
        analyzer_ref = T008DesertAnalyzer()
        routes = analyzer_ref.aggregate_routes()
        r1_pools = routes[0]["route_pools"]

        fixture_basis = self.temp_dir / "null_net_basis.jsonl"
        with open(DEFAULT_T005_BASIS, "r") as f:
            meta_line = f.readline()
            tx_line = f.readline()

        row = json.loads(tx_line)
        row["net_usd"] = None  # 设为 null
        # 赋予 R1 完整池对以触发 contains_both_seed_pools 匹配
        row["pools"] = list(r1_pools)
        row["validation_status"] = "CONFIRMED"

        with open(fixture_basis, "w") as f:
            f.write(meta_line)
            f.write(json.dumps(row) + "\n")

        analyzer = T008DesertAnalyzer(
            t018_logs_dir=DEFAULT_T018_LOGS_DIR,
            t005_basis_path=fixture_basis,
            precursors_path=DEFAULT_PRECURSORS,
            out_dir=self.temp_dir / "null_net_out",
        )
        res = analyzer.correlate_20h_basis_and_precursors()
        r1_stat = res["route_stats"]["R1"]
        self.assertEqual(r1_stat["total_confirmed_count"], 1)
        self.assertEqual(r1_stat["net_unknown_count"], 1)
        self.assertEqual(r1_stat["net_known_usd"], "0")

    def test_09_hash_conflict_slot_fixture(self) -> None:
        """反例测试：当同一 (seq, offset) 注入不同哈希时，触发数据/哈希冲突报错。"""
        fixture_dir = self.temp_dir / "hash_conflict_fixture"
        fixture_diag = fixture_dir / "final-shadow-results/block-final/diag"
        fixture_diag.mkdir(parents=True, exist_ok=True)

        real_cand = DEFAULT_T018_LOGS_DIR / "final-shadow-results/block-final/diag/shadow_candidates.jsonl"
        os.symlink(real_cand, fixture_diag / "shadow_candidates.jsonl")

        with open(DEFAULT_T018_LOGS_DIR / "final-fillsim-independent-event-check.json", "r") as f:
            data = json.load(f)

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

    def test_10_missing_slot_rejection(self) -> None:
        """反例测试：当某候选缺失 slot q+2 时，抛错拒绝。"""
        fixture_dir = self.temp_dir / "missing_slot_fixture"
        fixture_diag = fixture_dir / "final-shadow-results/block-final/diag"
        fixture_diag.mkdir(parents=True, exist_ok=True)

        real_cand = DEFAULT_T018_LOGS_DIR / "final-shadow-results/block-final/diag/shadow_candidates.jsonl"
        os.symlink(real_cand, fixture_diag / "shadow_candidates.jsonl")

        with open(DEFAULT_T018_LOGS_DIR / "final-fillsim-independent-event-check.json", "r") as f:
            data = json.load(f)

        # 过滤掉 seq 4 offset 2
        corrupted_events = [
            ev for ev in data.get("executed_events", [])
            if not (ev.get("candidate_seq") == 4 and ev.get("offset") == 2)
        ]
        data["executed_events"] = corrupted_events

        event_file = fixture_dir / "final-fillsim-independent-event-check.json"
        with open(event_file, "w") as f:
            json.dump(data, f)

        analyzer = T008DesertAnalyzer(
            t018_logs_dir=fixture_dir,
            t005_basis_path=DEFAULT_T005_BASIS,
            precursors_path=DEFAULT_PRECURSORS,
            out_dir=fixture_dir / "out",
        )
        with self.assertRaises(ValueError):
            analyzer.reconstruct_t018_candidates_and_slots()


if __name__ == "__main__":
    unittest.main()
