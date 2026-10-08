#!/usr/bin/env python3
"""
Unit and integration tests for T008b Competitor Coverage Analyzer.
Covers:
1. Malformed / negative data fixtures (corrupt json, missing required keys, invalid decimals)
2. Duplicate handling (duplicate txs across mixed case, pool dedup, exact pair canonicalization)
3. Missing fields handling (missing net_usd, missing pool_details, missing tokens)
4. Identity / native zero preservation (native zero 0x0000000000000000000000000000000000000000 not mapped)
5. Pool overlapping profit non-additivity (pool sum > dedup tx net on multi-leg txs)
6. Degeneracy logic (n < 5 flagged DEGENERATE and excluded from primary verdict; n >= 5 OK)
7. Disjoint time window constraint (disjoint windows cannot certify low competition; missing is NO_OBSERVED_CONFIRMED_ARBITRAGE)
8. Reversibility of dynamic verdicts (verdicts flip with injected data, no hardcoded conclusions)
9. Real evidence integration check against T005, T006e, and T018 datasets.
NOTE: In accordance with unattended test constraints, fixtures use mkdtemp without deletion/cleanup.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

# Ensure root directory is in sys.path
ROOT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT_DIR))

from tools.chain_census.t008_competitor_coverage import (
    DEGENERATE_SAMPLE_THRESHOLD,
    SCHEMA_VERSION,
    ZERO_ADDRESS,
    CompetitorCoverageAccumulator,
    analyze_targetmap_priority,
    build_dynamic_verdicts,
    canonical_pair_tokens,
    compute_file_sha256,
    compute_sha256,
    extract_t018_positive_simulated_routes,
    parse_decimal,
    parse_t006e_actual_spray,
    parse_t006e_candidate_pools,
    parse_t006e_receipt_pools,
    run_pipeline,
    stream_t005_basis,
)


class TestT008CompetitorCoverage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # External retainable fixture directory (retained as required by instructions)
        cls.fixture_dir = Path(tempfile.mkdtemp(prefix="t008_cov_fixtures_"))

        # Paths to actual evidence files
        cls.evidence_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2")
        cls.t005_path = cls.evidence_dir / "census/T005_basis.jsonl"
        cls.t006e_dir = cls.evidence_dir / "census/T006e_primary"
        cls.t018_dir = cls.evidence_dir / "p4/T018-logs"
        cls.base_wl_path = cls.evidence_dir / "census/T007b_shadowinputs/baseline_watchlist.json"
        cls.ext_wl_path = cls.evidence_dir / "census/T007b_shadowinputs/extended_watchlist.json"
        cls.pool_wl_path = cls.evidence_dir / "census/T007b_shadowinputs/pool_whitelist.json"

    def test_01_canonical_pair_tokens_and_zero_address(self):
        """测试代币对小写排序与 native 零地址严格保留（绝不作偷换映射）。"""
        t0 = "0x5Fc5360d0400a0fD4F2AF552aDd042d716F1D168"
        t1 = "0x0bd7D308f8E1639fAB988df18A8011f41eAcAD73"
        pair = canonical_pair_tokens(t0, t1)
        self.assertEqual(pair, (t1.lower(), t0.lower()))

        # Native zero address test: must remain 0x0000... and not map to WETH or anything else
        zero_pair = canonical_pair_tokens(ZERO_ADDRESS, t0)
        self.assertEqual(zero_pair, (ZERO_ADDRESS, t0.lower()))
        self.assertNotEqual(zero_pair[0], t1.lower())

        # Empty or None handling
        self.assertIsNone(canonical_pair_tokens(None, t1))
        self.assertIsNone(canonical_pair_tokens("", t1))

    def test_02_parse_decimal_strict(self):
        """测试 Decimal 解析的严格性（无 float 精度隐式转换，非法输入返回 None）。"""
        self.assertEqual(parse_decimal("123.456"), Decimal("123.456"))
        self.assertEqual(parse_decimal(0), Decimal("0"))
        self.assertIsNone(parse_decimal(None))
        self.assertIsNone(parse_decimal("not_a_number"))

    def test_03_malformed_and_negative_fixtures(self):
        """测试畸变与负向数据注入（跳过畸变行，正确解析正常行）。"""
        bad_json_path = self.fixture_dir / "corrupt_t005.jsonl"
        with bad_json_path.open("w", encoding="utf-8") as f:
            f.write("NOT_JSON_DATA_HERE\n")
            f.write("\n")
            f.write('{"type": "metadata", "schema": "test_meta"}\n')
            f.write('{"tx_hash": "0x111", "invoker_from": "0xAAA", "pools": ["0xP1"], "net_usd": 10.5}\n')

        acc = CompetitorCoverageAccumulator()
        records = []
        with bad_json_path.open("r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    d = json.loads(line)
                    acc.feed_t005_record(d)
                    records.append(d)
                except json.JSONDecodeError:
                    continue

        self.assertEqual(len(records), 2)
        self.assertEqual(len(acc.metadata_records), 1)
        self.assertEqual(acc.total_tx_rows_processed, 1)
        self.assertIn("0xp1", acc.pools)
        self.assertEqual(acc.pools["0xp1"]["known_net"], Decimal("10.5"))

    def test_04_duplicate_handling_and_pool_profit_overlap(self):
        """测试多 Leg 交易中的池重叠收益不可直接相加约束及重复交易哈希处理。"""
        dup_file = self.fixture_dir / "overlap_t005.jsonl"
        with dup_file.open("w", encoding="utf-8") as f:
            # 1 笔 2-Leg 交易触碰两个池 P1 与 P2，净收益 5.0 USD
            tx1 = {
                "tx_hash": "0xTX1",
                "invoker_from": "0xActorA",
                "pools": ["0xP1", "0xP2"],
                "net_usd": "5.0",
                "pool_details": {
                    "0xP1": {"token0": "0xT0", "token1": "0xT1", "venue": "v2"},
                    "0xP2": {"token0": "0xT1", "token1": "0xT2", "venue": "v3"},
                },
            }
            # 重复发送同一 tx_hash（模拟重试或重复行）
            tx1_dup = dict(tx1)
            # 另一笔单独交易触碰 P1，净收益 3.0 USD
            tx2 = {
                "tx_hash": "0xTX2",
                "invoker_from": "0xActorB",
                "pools": ["0xP1"],
                "net_usd": "3.0",
                "pool_details": {
                    "0xP1": {"token0": "0xT0", "token1": "0xT1", "venue": "v2"},
                },
            }
            f.write(json.dumps(tx1) + "\n")
            f.write(json.dumps(tx1_dup) + "\n")
            f.write(json.dumps(tx2) + "\n")

        acc = CompetitorCoverageAccumulator()
        for rec in stream_t005_basis(dup_file):
            acc.feed_t005_record(rec)

        # 验证交易级去重核算：TX1 (5.0) + TX2 (3.0) = 8.0 USD，不应为 13.0 USD
        self.assertEqual(acc.total_tx_rows_processed, 2)
        self.assertEqual(acc.dedup_known_net_usd, Decimal("8.0"))

        # 各池独立关联交易记录：
        # P1 涉及 TX1 (5.0) 和 TX2 (3.0) -> P1 known_net = 8.0
        # P2 涉及 TX1 (5.0) -> P2 known_net = 5.0
        self.assertEqual(acc.pools["0xp1"]["known_net"], Decimal("8.0"))
        self.assertEqual(acc.pools["0xp2"]["known_net"], Decimal("5.0"))

        # 核心原则：池关联收益之和 = 8.0 + 5.0 = 13.0 USD > 交易级真实净利 8.0 USD
        # 验证池收益重叠非可加性
        summed_pool_net = acc.compute_summed_pool_net()
        self.assertEqual(summed_pool_net, Decimal("13.0"))
        self.assertGreater(summed_pool_net, acc.dedup_known_net_usd)

    def test_05_missing_fields_and_none_details(self):
        """测试缺少 net_usd 或 pool_details 为 None 的健壮性。"""
        missing_file = self.fixture_dir / "missing_fields.jsonl"
        with missing_file.open("w", encoding="utf-8") as f:
            row = {
                "tx_hash": "0xTX_NULL",
                "invoker_from": "0xActorNull",
                "pools": ["0xP_NONE"],
                "net_usd": None,
                "pool_details": {"0xP_NONE": None},
            }
            f.write(json.dumps(row) + "\n")

        acc = CompetitorCoverageAccumulator()
        for rec in stream_t005_basis(missing_file):
            acc.feed_t005_record(rec)

        self.assertEqual(acc.total_tx_rows_processed, 1)
        self.assertEqual(acc.dedup_unknown_net_count, 1)
        self.assertEqual(acc.pools["0xp_none"]["unknown_count"], 1)
        self.assertEqual(acc.pools["0xp_none"]["known_count"], 0)
        self.assertEqual(acc.pools["0xp_none"]["known_net"], Decimal("0"))

    def test_06_degeneracy_and_targetmap_priority(self):
        """测试样本量 n < 5 触发 DEGENERATE 标记并降级排名的机制。"""
        acc = CompetitorCoverageAccumulator()
        # Pool A: 6 transactions (n >= 5 -> NON_DEGENERATE)
        for i in range(6):
            acc.feed_t005_record({
                "tx_hash": f"0xTX_A_{i}",
                "invoker_from": f"0xActorA_{i}",
                "pools": ["0xpool_a"],
                "net_usd": "10.0",
            })
        # Pool B: 2 transactions (n < 5 -> DEGENERATE)
        for i in range(2):
            acc.feed_t005_record({
                "tx_hash": f"0xTX_B_{i}",
                "invoker_from": f"0xActorB_{i}",
                "pools": ["0xpool_b"],
                "net_usd": "50.0",
            })

        t018_pools = {"0xpool_a", "0xpool_b"}
        targetmap = analyze_targetmap_priority(
            t005_acc=acc,
            t006e_pools=set(),
            t018_pools=t018_pools,
            baseline_watchlist_pools=t018_pools,
            extended_watchlist_pools=t018_pools,
            whitelist_pools=t018_pools,
        )

        row_a = next(r for r in targetmap if r["pool_id"] == "0xpool_a")
        row_b = next(r for r in targetmap if r["pool_id"] == "0xpool_b")

        self.assertFalse(row_a["is_degenerate"])
        self.assertIsNone(row_a["degeneracy_reason"])
        self.assertEqual(row_a["category"], "HIGH_PRIORITY_CONFIRMED_T018_MATCH")

        self.assertTrue(row_b["is_degenerate"])
        self.assertIn("SAMPLE_N_LESS_THAN_5", row_b["degeneracy_reason"])
        self.assertEqual(row_b["category"], "DEGENERATE_LOW_SAMPLE")

        # 尽管 Pool B 的单笔净利更高，但因退化排在非退化的 Pool A 之后
        self.assertLess(row_a["rank"], row_b["rank"])

    def test_07_temporal_window_disjoint_and_unobserved_classification(self):
        """测试时间窗口断裂检验与缺记录分类（只能是 NO_OBSERVED_CONFIRMED_ARBITRAGE）。"""
        acc = CompetitorCoverageAccumulator()
        # 模拟已知池
        acc.pools["0xknown"] = {
            "actors": {"0xact"},
            "tx_count": 10,
            "known_net": Decimal("100"),
            "known_count": 10,
            "unknown_count": 0,
            "token_pairs": set(),
            "venues": set(),
            "tokens": set(),
        }

        verdicts = build_dynamic_verdicts(
            t005_acc=acc,
            t018_routes_data={"physical_pools": {"0xknown"}},
            t006e_pools={"0xknown"},
            t006e_block_range=(82648007, 82736071),
            base_pools={"0xknown", "0xunobserved"},
            ext_pools={"0xknown", "0xunobserved"},
            white_pools={"0xknown", "0xunobserved"},
            targetmap_rows=[],
        )

        # 验证时间窗口不重叠检验结果为 True
        self.assertTrue(verdicts["windows_disjoint"])
        self.assertGreater(verdicts["gap_t005_t006e_blocks"], 0)
        self.assertGreater(verdicts["gap_t006e_t018_blocks"], 0)

        # 验证无记录池数量
        self.assertEqual(verdicts["base_no_observed"], 1)

    def test_08_dynamic_verdict_reversibility(self):
        """测试判据语句随输入数据动态翻转（不预先写死任何定性结论）。"""
        # 情景 1: 100% 覆盖
        acc_full = CompetitorCoverageAccumulator()
        for p in ["0xp1", "0xp2"]:
            acc_full.pools[p] = {"tx_count": 10, "actors": {"0x1"}, "known_net": Decimal("10")}

        v_full = build_dynamic_verdicts(
            t005_acc=acc_full,
            t018_routes_data={"physical_pools": {"0xp1", "0xp2"}},
            t006e_pools={"0xp1", "0xp2"},
            t006e_block_range=(82648007, 82736071),
            base_pools={"0xp1", "0xp2"},
            ext_pools={"0xp1", "0xp2"},
            white_pools={"0xp1", "0xp2"},
            targetmap_rows=[],
        )
        self.assertIn("t005_coverage=2/2=1.0000", v_full["verdict_strings"]["t018_match"])

        # 情景 2: 0% 覆盖（注入完全不同的空池集）
        acc_empty = CompetitorCoverageAccumulator()
        v_empty = build_dynamic_verdicts(
            t005_acc=acc_empty,
            t018_routes_data={"physical_pools": {"0xp1", "0xp2"}},
            t006e_pools=set(),
            t006e_block_range=(82648007, 82736071),
            base_pools={"0xp1", "0xp2"},
            ext_pools={"0xp1", "0xp2"},
            white_pools={"0xp1", "0xp2"},
            targetmap_rows=[],
        )
        self.assertIn("t005_coverage=0/2=0.0000", v_empty["verdict_strings"]["t018_match"])
        self.assertEqual(v_empty["t018_matched_count_t005"], 0)

    def test_09_real_evidence_integration(self):
        """对实际交付数据进行主端独立复核测试。"""
        # 核查 T005 文件存在
        self.assertTrue(self.t005_path.is_file(), f"T005 文件不存在: {self.t005_path}")
        self.assertTrue((self.t006e_dir / "actual_spray_accounting.json").is_file())
        self.assertTrue((self.t018_dir / "final-shadow-results/fillsim.jsonl").is_file())

        # 运行流水线
        out_dir = self.fixture_dir / "out"
        res = run_pipeline(
            t005_path=self.t005_path,
            t006e_dir=self.t006e_dir,
            t018_dir=self.t018_dir,
            baseline_watchlist_path=self.base_wl_path,
            pool_whitelist_path=self.pool_wl_path,
            extended_watchlist_path=self.ext_wl_path,
            out_dir=out_dir,
        )

        # 1. 验证 T005 交易记录数与去重净利
        t005_acc = res["t005_basis_accounting"]
        self.assertEqual(t005_acc["total_confirmed_transactions"], 12403)
        self.assertEqual(t005_acc["distinct_pools_count"], 2489)
        self.assertEqual(t005_acc["distinct_exact_pairs_count"], 1390)
        self.assertGreater(Decimal(t005_acc["deduplicated_known_net_usd"]), Decimal("2000"))

        # 2. 验证多池重叠收益与去重收益差异
        self.assertGreater(
            Decimal(t005_acc["summed_pool_known_net_usd"]),
            Decimal(t005_acc["deduplicated_known_net_usd"]),
        )
        self.assertFalse(t005_acc["pool_profit_additive_permitted"])

        # 3. 验证 T018 物理池匹配数与退化数
        t018_matching = res["t018_matching"]
        self.assertEqual(t018_matching["physical_pools_count"], 8)
        self.assertEqual(t018_matching["t005_coverage_ratio"], "1.0000")
        self.assertEqual(t018_matching["non_degenerate_pools_count"], 6)
        self.assertEqual(t018_matching["degenerate_pools_count"], 2)

        # 4. 验证时间窗口断裂检验
        temp_win = res["temporal_windows"]
        self.assertTrue(temp_win["windows_disjoint"])
        self.assertEqual(temp_win["unobserved_classification"], "NO_OBSERVED_CONFIRMED_ARBITRAGE")

        # 5. 验证交付物完整生成
        self.assertTrue((out_dir / "input_sha256_manifest.json").is_file())
        self.assertTrue((out_dir / "t008_competitor_coverage_analysis.json").is_file())
        self.assertTrue((out_dir / "targetmap_priority.json").is_file())
        self.assertTrue((out_dir / "worker_delivery.json").is_file())
        self.assertTrue((out_dir / "T008_COMPETITOR_COVERAGE_CN.md").is_file())


if __name__ == "__main__":
    unittest.main()
