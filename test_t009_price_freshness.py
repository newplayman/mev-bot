#!/usr/bin/env python3
"""test_t009_price_freshness.py: 针对价格新鲜度分析与因果隔离的完整单元测试。

测试覆盖要求：
1. stale: 测试历史陈旧事件 (age >= 129)。
2. future: 测试违背单调时序因果的未来事件 (source_event_block > b - 1) 的隔离与捕获。
3. null: 测试缺失端点状态或 source_event_block 缺失的处理，确保保留 UNKNOWN。
4. boundarydifferentfromsource: 测试端点边界 (b - 1) 与源事件块不同的多种分箱映射。
5. txintrablk causal isolation: 测试块内套利交易前 (before_tx) 事件与跨块端点 (end_prev_block) 的因果隔离。
6. external fixture retention: 遵从无删除原则，所有临时夹具保留在 mkdtemp 目录中，不调用任何 rm/unlink/rmtree。
"""

import json
import os
from pathlib import Path
import tempfile
import unittest

from tools.chain_census.t009_price_freshness import (
    AgeBin,
    CandidateFreshnessRecord,
    PoolAgeStatus,
    PriceFreshnessEngine,
    analyze_candidate_freshness,
    assign_age_bin,
    evaluate_t007a_spot_class,
    run_pipeline,
)


class TestT009PriceFreshness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 遵从无删除原则：使用 mkdtemp 创建外部保留目录，测试结束不清理
        tmp_base = os.environ.get("TMPDIR", "/tmp")
        cls.retained_fixture_dir = Path(tempfile.mkdtemp(prefix="t009_freshness_fixtures_", dir=tmp_base))

    def _create_mock_basis_row(
        self,
        tx_hash: str = "0xabc123",
        block_number: int = 1000,
        tx_index: int = 5,
        net_usd: float = 1.25,
        pool0: str = "0xpoolA",
        pool1: str = "0xpoolB",
        fee0: int = 500,
        fee1: int = 500,
    ) -> dict:
        return {
            "tx_hash": tx_hash,
            "block_number": block_number,
            "transaction_index": tx_index,
            "type": "incumbent",
            "net_usd": net_usd,
            "pool_details": {
                pool0: {
                    "token0": "0xtoken0",
                    "token1": "0xtoken1",
                    "fee": fee0,
                },
                pool1: {
                    "token0": "0xtoken0",
                    "token1": "0xtoken1",
                    "fee": fee1,
                },
            },
        }

    def _create_mock_endstate_row(
        self,
        tx_hash: str = "0xabc123",
        arbitrage_block: int = 1000,
        arbitrage_tx_index: int = 5,
        p0_endprev_source_blk: int = 999,
        p1_endprev_source_blk: int = 999,
        p0_before_source_blk: int = 1000,
        p1_before_source_blk: int = 1000,
        p0_null: bool = False,
        p1_null: bool = False,
        boundary_complete: bool = True,
    ) -> dict:
        pool0_states = {
            "end_prev_block": None
            if p0_null
            else {
                "block": p0_endprev_source_blk,
                "source_event_block": p0_endprev_source_blk,
                "tx_index": 1,
                "log_index": 2,
                "sqrtPriceX96": "79228162514264337593543950336",
                "liquidity": "1000000000000000000",
                "source_event": "V3_SWAP",
            },
            "before_tx": {
                "block": p0_before_source_blk,
                "source_event_block": p0_before_source_blk,
                "tx_index": 2,
                "log_index": 4,
                "sqrtPriceX96": "79228162514264337593543950336",
                "liquidity": "1000000000000000000",
                "source_event": "V3_SWAP",
            },
        }
        pool1_states = {
            "end_prev_block": None
            if p1_null
            else {
                "block": p1_endprev_source_blk,
                "source_event_block": p1_endprev_source_blk,
                "tx_index": 3,
                "log_index": 5,
                "sqrtPriceX96": "79228162514264337593543950336",
                "liquidity": "1000000000000000000",
                "source_event": "V3_SWAP",
            },
            "before_tx": {
                "block": p1_before_source_blk,
                "source_event_block": p1_before_source_blk,
                "tx_index": 3,
                "log_index": 5,
                "sqrtPriceX96": "79228162514264337593543950336",
                "liquidity": "1000000000000000000",
                "source_event": "V3_SWAP",
            },
        }
        return {
            "tx_hash": tx_hash,
            "arbitrage_block": arbitrage_block,
            "arbitrage_tx_index": arbitrage_tx_index,
            "coverage": {
                "manifest_complete": True,
                "boundary_complete": boundary_complete,
            },
            "pool_states": {
                "0xpoolA": pool0_states,
                "0xpoolB": pool1_states,
            },
        }

    def test_age_binning_exact_boundaries(self):
        """测试各年龄区间的精确边界划分。"""
        self.assertEqual(assign_age_bin(0), AgeBin.BIN_0)
        self.assertEqual(assign_age_bin(1), AgeBin.BIN_1)
        self.assertEqual(assign_age_bin(2), AgeBin.BIN_2_8)
        self.assertEqual(assign_age_bin(8), AgeBin.BIN_2_8)
        self.assertEqual(assign_age_bin(9), AgeBin.BIN_9_32)
        self.assertEqual(assign_age_bin(32), AgeBin.BIN_9_32)
        self.assertEqual(assign_age_bin(33), AgeBin.BIN_33_128)
        self.assertEqual(assign_age_bin(128), AgeBin.BIN_33_128)
        self.assertEqual(assign_age_bin(129), AgeBin.BIN_129_PLUS)
        self.assertEqual(assign_age_bin(5000), AgeBin.BIN_129_PLUS)
        self.assertEqual(assign_age_bin(None), AgeBin.UNKNOWN)
        self.assertEqual(assign_age_bin("UNKNOWN"), AgeBin.UNKNOWN)
        self.assertEqual(assign_age_bin(-1), AgeBin.INVALID_OR_FUTURE)
        self.assertEqual(assign_age_bin("INVALID"), AgeBin.INVALID_OR_FUTURE)

    def test_boundary_different_from_source(self):
        """测试 boundary (b - 1) 与 source_event_block 不同的场景。"""
        # b = 1000, boundary = 999
        # Case 1: source = 999 -> age = 0
        b_row = self._create_mock_basis_row(block_number=1000)
        e_row1 = self._create_mock_endstate_row(
            arbitrage_block=1000,
            p0_endprev_source_blk=999,
            p1_endprev_source_blk=999,
        )
        rec1 = analyze_candidate_freshness(e_row1, b_row)
        self.assertEqual(rec1.effective_endprev_boundary, 999)
        self.assertEqual(rec1.paired_max_age, 0)
        self.assertEqual(rec1.age_bin, AgeBin.BIN_0)

        # Case 2: source = 998 -> age = 1
        e_row2 = self._create_mock_endstate_row(
            arbitrage_block=1000,
            p0_endprev_source_blk=998,
            p1_endprev_source_blk=998,
        )
        rec2 = analyze_candidate_freshness(e_row2, b_row)
        self.assertEqual(rec2.paired_max_age, 1)
        self.assertEqual(rec2.age_bin, AgeBin.BIN_1)

        # Case 3: p0 source = 999 (age 0), p1 source = 995 (age 4) -> paired_max_age = 4 -> '2-8'
        e_row3 = self._create_mock_endstate_row(
            arbitrage_block=1000,
            p0_endprev_source_blk=999,
            p1_endprev_source_blk=995,
        )
        rec3 = analyze_candidate_freshness(e_row3, b_row)
        self.assertEqual(rec3.pool_freshness["0xpoolA"].age, 0)
        self.assertEqual(rec3.pool_freshness["0xpoolB"].age, 4)
        self.assertEqual(rec3.paired_max_age, 4)
        self.assertEqual(rec3.age_bin, AgeBin.BIN_2_8)

    def test_stale_events(self):
        """测试陈旧事件 (age >= 129) 的正确分箱。"""
        b_row = self._create_mock_basis_row(block_number=1000)
        # source = 800 -> boundary=999, age=199 -> '129+'
        e_row = self._create_mock_endstate_row(
            arbitrage_block=1000,
            p0_endprev_source_blk=800,
            p1_endprev_source_blk=850,
        )
        rec = analyze_candidate_freshness(e_row, b_row)
        self.assertEqual(rec.paired_max_age, 199)
        self.assertEqual(rec.age_bin, AgeBin.BIN_129_PLUS)
        self.assertEqual(rec.pool_freshness["0xpoolA"].status, PoolAgeStatus.VALID)

    def test_future_event_causal_isolation(self):
        """测试未来事件 (source_event_block > b - 1) 的异常标记与因果隔离。"""
        b_row = self._create_mock_basis_row(block_number=1000)
        # source_event_block = 1005 > boundary (999) -> 出现未来事件
        e_row = self._create_mock_endstate_row(
            arbitrage_block=1000,
            p0_endprev_source_blk=1005,
            p1_endprev_source_blk=999,
        )
        rec = analyze_candidate_freshness(e_row, b_row)
        self.assertEqual(rec.pool_freshness["0xpoolA"].status, PoolAgeStatus.FUTURE)
        self.assertEqual(rec.pool_freshness["0xpoolA"].age, -6)
        self.assertEqual(rec.paired_max_age, AgeBin.INVALID_OR_FUTURE)
        self.assertEqual(rec.age_bin, AgeBin.INVALID_OR_FUTURE)

    def test_null_and_missing_input_preservation(self):
        """测试缺失或空状态的保留，绝不静默丢弃。"""
        b_row = self._create_mock_basis_row(block_number=1000)
        # poolB end_prev_block 为 None
        e_row = self._create_mock_endstate_row(
            arbitrage_block=1000,
            p0_endprev_source_blk=999,
            p1_null=True,
        )
        rec = analyze_candidate_freshness(e_row, b_row)
        self.assertEqual(rec.pool_freshness["0xpoolA"].status, PoolAgeStatus.VALID)
        self.assertEqual(rec.pool_freshness["0xpoolB"].status, PoolAgeStatus.UNKNOWN)
        self.assertIsNone(rec.pool_freshness["0xpoolB"].age)
        self.assertEqual(rec.paired_max_age, AgeBin.UNKNOWN)
        self.assertEqual(rec.age_bin, AgeBin.UNKNOWN)

    def test_tx_intrablk_causal_isolation(self):
        """测试块内交易 (before_tx) 与跨块端点 (end_prev_block) 的因果隔离。"""
        # b = 1000.
        # 在块 1000 内，before_tx 捕获了块内前序交易 source_event_block = 1000.
        # 但 end_prev_block 必须严格保存在上一个块 b-1 (999) 的状态，不能受到块内事件污染！
        b_row = self._create_mock_basis_row(block_number=1000)
        e_row = self._create_mock_endstate_row(
            arbitrage_block=1000,
            p0_endprev_source_blk=950,
            p1_endprev_source_blk=950,
            p0_before_source_blk=1000,
            p1_before_source_blk=1000,
        )
        rec = analyze_candidate_freshness(e_row, b_row)
        # end_prev_block 的 age 严格基于 boundary=999 与 source_blk=950 计算：age=49
        self.assertEqual(rec.effective_endprev_boundary, 999)
        self.assertEqual(rec.pool_freshness["0xpoolA"].source_event_block, 950)
        self.assertEqual(rec.pool_freshness["0xpoolA"].age, 49)
        self.assertEqual(rec.paired_max_age, 49)
        self.assertEqual(rec.age_bin, AgeBin.BIN_33_128)

    def test_engine_conservation_and_verdict_assembly(self):
        """测试引擎的样本守恒性与判据语句动态拼装。"""
        engine = PriceFreshnessEngine(window_hours=20.0)

        # 构造 12 个 sample 覆盖不同 bin 并且保证无退化
        b_row = self._create_mock_basis_row(block_number=100)
        for i in range(15):
            e_0 = self._create_mock_endstate_row(
                tx_hash=f"0x{i:04x}",
                arbitrage_block=100,
                p0_endprev_source_blk=99,
                p1_endprev_source_blk=99,
            )
            engine.add_record(analyze_candidate_freshness(e_0, b_row))

        summary = engine.compute_summary()
        self.assertTrue(summary["meta_summary"]["conservation"]["is_tx_conserved"])
        self.assertEqual(summary["meta_summary"]["conservation"]["tx_diff"], 0)
        self.assertEqual(summary["meta_summary"]["total_candidates"], 15)
        self.assertFalse(summary["age_bins_breakdown"][AgeBin.BIN_0]["is_degenerate"])
        self.assertTrue(summary["age_bins_breakdown"][AgeBin.BIN_1]["is_degenerate"])

        # 检查裁决中不包含硬编码结论，而是动态变量拼装
        verdicts = summary["verdicts"]
        self.assertTrue(any("全量候选交易总数=15" in v for v in verdicts))

    def test_end_to_end_pipeline_fixture_retained(self):
        """端到端流水线测试，并验证外部测试夹具完整保留在磁盘。"""
        fixture_basis = self.retained_fixture_dir / "synthetic_basis.jsonl"
        fixture_endstates = self.retained_fixture_dir / "synthetic_endstates.jsonl"
        fixture_out = self.retained_fixture_dir / "T009b_price_freshness.json"

        b_data = self._create_mock_basis_row(tx_hash="0x1111", block_number=500)
        e_data = self._create_mock_endstate_row(tx_hash="0x1111", arbitrage_block=500, p0_endprev_source_blk=499, p1_endprev_source_blk=499)

        fixture_basis.write_text(json.dumps(b_data) + "\n", encoding="utf-8")
        fixture_endstates.write_text(json.dumps(e_data) + "\n", encoding="utf-8")

        summary = run_pipeline(fixture_basis, fixture_endstates, fixture_out)
        self.assertTrue(fixture_out.exists())
        self.assertEqual(summary["meta_summary"]["total_candidates"], 1)

        # 校验 fixture 文件未被删除
        self.assertTrue(fixture_basis.exists())
        self.assertTrue(fixture_endstates.exists())
        self.assertTrue(self.retained_fixture_dir.exists())


if __name__ == "__main__":
    unittest.main()
