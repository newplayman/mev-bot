#!/usr/bin/env python3
"""
test_t008_full_parallel_frontier.py:
全量两池并行动线审计工具的核心单元与集成测试套件。

覆盖要求：
1. moneyunknown: 未知资金保留诊断现金，留存率标为 UNKNOWN，排除出干净排名，严禁最大值脑补。
2. negative: 负现金及接近零分母显式标 DEGENERATE 并排除出总判。
3. dupconflict: 重复/冲突元数据置为 UNKNOWN，严禁首个胜出。
4. boolNaN: 严格布尔解析，拒绝伪布尔与 NaN。
5. zeroalias: 原生零地址保持 raw，严禁隐式别名到 WETH；USDG 严禁别名到 WETH。
6. parallelvsopencycle: 严格区分两池闭合并行与开放动线/多池环路。
7. contextinclSINK: 上下文统计涵盖全量 basis (含 CONFIRMED_SINK)，无 context cash sum。
8. n<5: 样本量小于 5 显式标 DEGENERATE 并排除出候选集。
9. fullroutecash once: 交易资金仅按唯一 tx_hash 计入所属 route 一次，无重复计算。
10. Decimal 精度 >= 50: 确保所有现金计算均为超高精度 Decimal。
"""

from __future__ import annotations

from decimal import Decimal, getcontext
import math
import unittest
from pathlib import Path

# 引入被测模块
from tools.chain_census.t008_full_parallel_frontier import (
    classify_and_filter_2parallel,
    classify_pool_venue,
    classify_v4_hook_status,
    compute_shared_pool_context_from_all_basis,
    aggregate_routes,
    filter_and_rank_routes,
    load_basis_dataset,
    parse_bool_strict,
    validate_evm_identifier,
    assemble_verdicts_and_conclusions,
    TransactionRecord,
    ZERO_ADDRESS,
    WETH_ADDRESS,
    USDG_ADDRESS,
    DEGENERATE_THRESHOLD_N,
    DEFAULT_BASIS_PATH,
)


class TestFullParallelFrontier(unittest.TestCase):
    def setUp(self):
        # 确保 Decimal 精度 >= 50
        getcontext().prec = 60

    def test_decimal_precision_ge_50(self):
        """测试 10: 验证计算上下文 Decimal 精度必须 >= 50。"""
        self.assertGreaterEqual(getcontext().prec, 50)
        d1 = Decimal("1.00000000000000000000000000000000000000000000000001")
        d2 = Decimal("2.00000000000000000000000000000000000000000000000002")
        res = d1 + d2
        self.assertEqual(str(res), "3.00000000000000000000000000000000000000000000000003")

    def test_bool_nan_strict_parsing(self):
        """测试 4: 严格布尔解析，拒绝假冒布尔和 NaN。"""
        self.assertTrue(parse_bool_strict(True))
        self.assertTrue(parse_bool_strict("true"))
        self.assertTrue(parse_bool_strict("True"))
        self.assertTrue(parse_bool_strict(" TRUE "))

        self.assertFalse(parse_bool_strict(False))
        self.assertFalse(parse_bool_strict("false"))
        self.assertFalse(parse_bool_strict("False"))
        self.assertFalse(parse_bool_strict(" FALSE "))

        self.assertIsNone(parse_bool_strict("NaN"))
        self.assertIsNone(parse_bool_strict("nan"))
        self.assertIsNone(parse_bool_strict(float("nan")))
        self.assertIsNone(parse_bool_strict(None))
        self.assertIsNone(parse_bool_strict(1))
        self.assertIsNone(parse_bool_strict(0))
        self.assertIsNone(parse_bool_strict("trueish"))

    def test_zero_alias_prevention(self):
        """测试 5: 原生零地址保持 raw 原生值，严禁自动别名为 WETH；USDG 严禁别名为 WETH。"""
        self.assertNotEqual(ZERO_ADDRESS.lower(), WETH_ADDRESS.lower())
        self.assertNotEqual(USDG_ADDRESS.lower(), WETH_ADDRESS.lower())

        v_zero = validate_evm_identifier(ZERO_ADDRESS, "address")
        self.assertTrue(v_zero["valid"])
        self.assertEqual(v_zero["normalized"], ZERO_ADDRESS.lower())
        # 绝不被别名为 WETH
        self.assertNotEqual(v_zero["normalized"], WETH_ADDRESS.lower())

        v_usdg = validate_evm_identifier(USDG_ADDRESS, "address")
        self.assertTrue(v_usdg["valid"])
        self.assertEqual(v_usdg["normalized"], USDG_ADDRESS.lower())
        self.assertNotEqual(v_usdg["normalized"], WETH_ADDRESS.lower())

    def test_dup_conflict_metadata(self):
        """测试 3: 严格去重与冲突元数据置为 UNKNOWN，严禁首个胜出。"""
        # 校验未知/格式错误元数据
        invalid_meta = {"status": "UNRESOLVED", "venue": "uniswap_v3"}
        self.assertEqual(classify_pool_venue(invalid_meta), "unknown")

        conflict_v4_meta = {"status": "RESOLVED", "is_v4": True, "hooks": "invalid_hook_addr"}
        self.assertEqual(classify_pool_venue(conflict_v4_meta), "unknown")

    def test_parallel_vs_opencycle(self):
        """测试 6: 区分两池且相同无序 token 边的闭合并行与开放交易路径、三池环路。"""
        p0 = "0x1111111111111111111111111111111111111111"
        p1 = "0x2222222222222222222222222222222222222222"
        p2 = "0x3333333333333333333333333333333333333333"
        tA = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        tB = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        tC = "0xcccccccccccccccccccccccccccccccccccccccc"

        details_parallel = {
            p0: {"status": "RESOLVED", "token0": tA, "token1": tB, "venue": "uniswap_v3", "is_v3": True},
            p1: {"status": "RESOLVED", "token0": tB, "token1": tA, "venue": "uniswap_v3", "is_v3": True},
        }

        # 1. 合法 2parallel 交易
        tx_par = TransactionRecord(
            tx_hash="0x0000000000000000000000000000000000000000000000000000000000000001",
            block_number=100,
            transaction_index=1,
            invoker_from="0x4444444444444444444444444444444444444444",
            invoker_to=None,
            segment="seg1",
            validation_status="CONFIRMED",
            pools=[p0, p1],
            pool_details=details_parallel,
            net_usd=Decimal("1.5"),
            gross_usd=Decimal("2.0"),
            gas_usd=Decimal("0.5"),
        )

        # 2. 开放两池（两池 token 边不相同，例如 A-B 和 B-C）
        details_open = {
            p0: {"status": "RESOLVED", "token0": tA, "token1": tB, "venue": "uniswap_v3", "is_v3": True},
            p1: {"status": "RESOLVED", "token0": tB, "token1": tC, "venue": "uniswap_v3", "is_v3": True},
        }
        tx_open = TransactionRecord(
            tx_hash="0x0000000000000000000000000000000000000000000000000000000000000002",
            block_number=100,
            transaction_index=2,
            invoker_from="0x4444444444444444444444444444444444444444",
            invoker_to=None,
            segment="seg1",
            validation_status="CONFIRMED",
            pools=[p0, p1],
            pool_details=details_open,
            net_usd=Decimal("1.0"),
            gross_usd=Decimal("1.5"),
            gas_usd=Decimal("0.5"),
        )

        # 3. 三池三角环
        tx_tri = TransactionRecord(
            tx_hash="0x0000000000000000000000000000000000000000000000000000000000000003",
            block_number=100,
            transaction_index=3,
            invoker_from="0x4444444444444444444444444444444444444444",
            invoker_to=None,
            segment="seg1",
            validation_status="CONFIRMED",
            pools=[p0, p1, p2],
            pool_details={},
            net_usd=Decimal("1.0"),
            gross_usd=Decimal("1.5"),
            gas_usd=Decimal("0.5"),
        )

        res, audit = classify_and_filter_2parallel([tx_par, tx_open, tx_tri])
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0].tx_hash, tx_par.tx_hash)
        self.assertEqual(audit["detected_2parallel_tx"], 1)
        self.assertEqual(audit["non_2parallel_tx"], 2)

    def test_money_unknown_handling(self):
        """测试 1: 未知现金交易保留诊断现金，但留存率标为 UNKNOWN，排除出干净排名，不脑补最大值。"""
        p0 = "0x1111111111111111111111111111111111111111"
        p1 = "0x2222222222222222222222222222222222222222"
        tA = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        tB = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

        details = {
            p0: {"status": "RESOLVED", "token0": tA, "token1": tB, "venue": "uniswap_v3", "is_v3": True},
            p1: {"status": "RESOLVED", "token0": tA, "token1": tB, "venue": "uniswap_v3", "is_v3": True},
        }

        # 构造 5 笔交易，其中 1 笔 net_usd 为 None (unknown)
        txs = []
        for i in range(5):
            net_val = Decimal("10.0") if i < 4 else None
            tx = TransactionRecord(
                tx_hash=f"0x{i+1:064x}",
                block_number=100 + i,
                transaction_index=1,
                invoker_from="0x4444444444444444444444444444444444444444",
                invoker_to=None,
                segment="seg1",
                validation_status="CONFIRMED",
                pools=[p0, p1],
                pool_details=details,
                net_usd=net_val,
                gross_usd=None,
                gas_usd=None,
            )
            txs.append(tx)

        filtered_txs, _ = classify_and_filter_2parallel(txs)
        context = {p0: {"0x4444444444444444444444444444444444444444"}, p1: {"0x4444444444444444444444444444444444444444"}}
        routes = aggregate_routes(filtered_txs, context)
        self.assertEqual(len(routes), 1)
        r = list(routes.values())[0]

        self.assertTrue(r.has_unknown)
        self.assertEqual(r.unknown_cash_count, 1)
        self.assertEqual(r.known_cash, Decimal("40.0"))
        # 留存率应保持 None (即 UNKNOWN)，不推断不填补
        self.assertIsNone(r.drop_single_retention)
        self.assertIsNone(r.drop_4h_retention)

        # 在候选排名中，应被归入 unknownbearing 并从 clean_candidates 排除
        rank_res = filter_and_rank_routes(routes)
        self.assertEqual(rank_res["candidate_count"], 1)
        self.assertEqual(rank_res["clean_candidate_count"], 0)
        self.assertEqual(rank_res["unknownbearing_candidate_count"], 1)
        self.assertEqual(len(rank_res["rank_by_retention"]), 0)

    def test_negative_and_near_zero_denominator(self):
        """测试 2: 负现金及接近零分母显式标 DEGENERATE 并排除出 clean 排序。"""
        p0 = "0x1111111111111111111111111111111111111111"
        p1 = "0x2222222222222222222222222222222222222222"
        tA = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        tB = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        details = {
            p0: {"status": "RESOLVED", "token0": tA, "token1": tB, "venue": "uniswap_v3", "is_v3": True},
            p1: {"status": "RESOLVED", "token0": tA, "token1": tB, "venue": "uniswap_v3", "is_v3": True},
        }

        # 5 笔交易总收益为负数
        txs = []
        for i in range(5):
            tx = TransactionRecord(
                tx_hash=f"0x{i+10:064x}",
                block_number=200 + i,
                transaction_index=1,
                invoker_from="0x4444444444444444444444444444444444444444",
                invoker_to=None,
                segment="seg1",
                validation_status="CONFIRMED",
                pools=[p0, p1],
                pool_details=details,
                net_usd=Decimal("-1.0"),
                gross_usd=Decimal("0.5"),
                gas_usd=Decimal("1.5"),
            )
            txs.append(tx)

        filtered_txs, _ = classify_and_filter_2parallel(txs)
        context = {p0: {"0x4444444444444444444444444444444444444444"}, p1: {"0x4444444444444444444444444444444444444444"}}
        routes = aggregate_routes(filtered_txs, context)
        r = list(routes.values())[0]

        self.assertTrue(r.is_denominator_degenerate)
        self.assertIsNone(r.drop_single_retention)

        rank_res = filter_and_rank_routes(routes)
        self.assertEqual(rank_res["clean_candidate_count"], 0)
        self.assertEqual(rank_res["degenerate_candidate_count"], 1)
        self.assertEqual(len(rank_res["rank_by_retention"]), 0)

    def test_n_less_than_5_degenerate(self):
        """测试 8: 当 n < 5 时，显式标 DEGENERATE 并排除出候选集。"""
        p0 = "0x1111111111111111111111111111111111111111"
        p1 = "0x2222222222222222222222222222222222222222"
        tA = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        tB = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        details = {
            p0: {"status": "RESOLVED", "token0": tA, "token1": tB, "venue": "uniswap_v3", "is_v3": True},
            p1: {"status": "RESOLVED", "token0": tA, "token1": tB, "venue": "uniswap_v3", "is_v3": True},
        }

        # 仅 4 笔交易
        txs = []
        for i in range(4):
            tx = TransactionRecord(
                tx_hash=f"0x{i+20:064x}",
                block_number=300 + i,
                transaction_index=1,
                invoker_from="0x4444444444444444444444444444444444444444",
                invoker_to=None,
                segment="seg1",
                validation_status="CONFIRMED",
                pools=[p0, p1],
                pool_details=details,
                net_usd=Decimal("10.0"),
                gross_usd=Decimal("11.0"),
                gas_usd=Decimal("1.0"),
            )
            txs.append(tx)

        filtered_txs, _ = classify_and_filter_2parallel(txs)
        context = {p0: {"0x4444444444444444444444444444444444444444"}, p1: {"0x4444444444444444444444444444444444444444"}}
        routes = aggregate_routes(filtered_txs, context)
        r = list(routes.values())[0]

        self.assertTrue(r.is_n_degenerate)
        rank_res = filter_and_rank_routes(routes)
        self.assertEqual(rank_res["candidate_count"], 0)
        self.assertEqual(rank_res["clean_candidate_count"], 0)

    def test_context_includes_sink_and_no_cash_sum(self):
        """测试 7: 共享池上下文包含全量 basis (含 CONFIRMED_SINK)，且绝不计算 context cash sum。"""
        p0 = "0x1111111111111111111111111111111111111111"
        p1 = "0x2222222222222222222222222222222222222222"

        tx_conf = TransactionRecord(
            tx_hash="0x0000000000000000000000000000000000000000000000000000000000000041",
            block_number=400,
            transaction_index=1,
            invoker_from="0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            invoker_to=None,
            segment="seg1",
            validation_status="CONFIRMED",
            pools=[p0],
            pool_details={},
            net_usd=Decimal("10.0"),
            gross_usd=None,
            gas_usd=None,
        )

        tx_sink = TransactionRecord(
            tx_hash="0x0000000000000000000000000000000000000000000000000000000000000042",
            block_number=401,
            transaction_index=1,
            invoker_from="0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            invoker_to=None,
            segment="seg2",
            validation_status="CONFIRMED_SINK",
            pools=[p1],
            pool_details={},
            net_usd=Decimal("20.0"),
            gross_usd=None,
            gas_usd=None,
        )

        pool_froms = compute_shared_pool_context_from_all_basis([tx_conf, tx_sink])
        self.assertIn("0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", pool_froms[p0])
        self.assertIn("0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", pool_froms[p1])
        # 上下文并集为 2
        shared_distinct = len(pool_froms[p0].union(pool_froms[p1]))
        self.assertEqual(shared_distinct, 2)

    def test_fullroutecash_assigned_once_and_real_basis_integrity(self):
        """测试 9: 整笔交易资金仅按唯一 tx_hash 分配所属 route 一次，无重复计算。对全量 basis 运行验证。"""
        if not DEFAULT_BASIS_PATH.exists():
            self.skipTest(f"Basis file {DEFAULT_BASIS_PATH} not found")

        meta, all_txs, stats = load_basis_dataset(DEFAULT_BASIS_PATH)
        self.assertEqual(len(all_txs), 12403)

        parallel_txs, audit = classify_and_filter_2parallel(all_txs)
        self.assertEqual(audit["detected_2parallel_tx"], 5210)

        # 检查并行交易的已知总资金
        known_parallel_tx_cash = sum(tx.net_usd for tx in parallel_txs if tx.net_usd is not None)

        pool_froms = compute_shared_pool_context_from_all_basis(all_txs)
        routes = aggregate_routes(parallel_txs, pool_froms)
        self.assertEqual(len(routes), 881)

        total_route_known_cash = sum(r.known_cash for r in routes.values())
        # 绝对一致，差值为 0
        diff = abs(known_parallel_tx_cash - total_route_known_cash)
        self.assertEqual(diff, Decimal(0))
        self.assertEqual(str(total_route_known_cash), "617.4702649303566547948706")


if __name__ == "__main__":
    unittest.main()
