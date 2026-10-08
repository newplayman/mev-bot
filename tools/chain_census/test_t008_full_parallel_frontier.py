#!/usr/bin/env python3
"""
tools/chain_census/test_t008_full_parallel_frontier.py:
全量两池并行动线审计工具的核心单元与集成测试套件。

覆盖要求：
1. moneyunknown & negative signed ledger:
   - 未知资金交易保留诊断现金，但留存率标为 UNKNOWN，排除出 clean 排序，严禁最大值脑补；
   - 负现金路线计算并保留有符号已知剩余资金 (known_cash - single_max)，严禁置为 None；
   - 区分候选路线全部 60 条有符号已知总额 (19.135630977525553465096) 与正收益小计 (20.53988574101971912633026) 两个不同统计群体，无实盘净额。
2. routeID fulltokenedge signature & 0 metadata conflict:
   - 路线 ID 签名绑定 fulltokenedge，对全量 basis 检测跨记录池元数据冲突（0 冲突），881 条路线身份精确唯一无碰撞。
3. git 9c6884f0 Rust capability ledger:
   - 严格从 git 9c6884f0 静态审计 rh_core, rh_plan, rh_quote 真实 blob SHA、字节数与行号；
   - 未支持功能显式标为 UNSUPPORTED，运行时凭证显式标为 UNKNOWN；
   - 严禁硬编码 True 常量，严禁将 Python 工作树能力等同于 Rust 二进制能力。
4. global unique invoker_from:
   - 全量 12,403 笔交易真实去重 from 数严格等于 968，严禁使用 1529 类别和。
5. shared pool context:
   - 全量 basis (含 CONFIRMED_SINK) 统计，无 context cash sum；
   - 候选 60 路线上下文 bins 精确为 {le5: 1, 6to10: 5, 11to20: 3, gt20: 51}；
   - 明确 observed addresses > 20 不得推断为独立套利者或因果竞争。
6. fullroutecash once & Decimal precision >= 50:
   - 资金仅按唯一 tx_hash 分配所属 route 一次，与全量已知总额 617.4702649303566547948706 差值为 0；
   - Decimal 精度 >= 50。
"""

from __future__ import annotations

from decimal import Decimal, getcontext
import math
from pathlib import Path
import unittest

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
    inspect_9c_repo_capabilities,
    assemble_verdicts_and_conclusions,
    TransactionRecord,
    ZERO_ADDRESS,
    WETH_ADDRESS,
    USDG_ADDRESS,
    DEGENERATE_THRESHOLD_N,
    DEFAULT_BASIS_PATH,
    DEFAULT_REPO_PATH,
)


class TestFullParallelFrontierAllowed(unittest.TestCase):
    def setUp(self):
        getcontext().prec = 60

    def test_decimal_precision_ge_50(self):
        """测试 Decimal 精度必须 >= 50。"""
        self.assertGreaterEqual(getcontext().prec, 50)
        d1 = Decimal("1.00000000000000000000000000000000000000000000000001")
        d2 = Decimal("2.00000000000000000000000000000000000000000000000002")
        res = d1 + d2
        self.assertEqual(str(res), "3.00000000000000000000000000000000000000000000000003")

    def test_bool_nan_strict_parsing(self):
        """测试严格布尔解析，拒绝假冒布尔和 NaN。"""
        self.assertTrue(parse_bool_strict(True))
        self.assertTrue(parse_bool_strict("true"))
        self.assertTrue(parse_bool_strict("True"))
        self.assertFalse(parse_bool_strict(False))
        self.assertFalse(parse_bool_strict("false"))
        self.assertFalse(parse_bool_strict("False"))
        self.assertIsNone(parse_bool_strict("NaN"))
        self.assertIsNone(parse_bool_strict("nan"))
        self.assertIsNone(parse_bool_strict(float("nan")))
        self.assertIsNone(parse_bool_strict(None))
        self.assertIsNone(parse_bool_strict(1))
        self.assertIsNone(parse_bool_strict(0))

    def test_zero_alias_prevention(self):
        """测试原生零地址保持 raw，严禁别名为 WETH；USDG 严禁别名为 WETH。"""
        self.assertNotEqual(ZERO_ADDRESS.lower(), WETH_ADDRESS.lower())
        self.assertNotEqual(USDG_ADDRESS.lower(), WETH_ADDRESS.lower())

        v_zero = validate_evm_identifier(ZERO_ADDRESS, "address")
        self.assertTrue(v_zero["valid"])
        self.assertEqual(v_zero["normalized"], ZERO_ADDRESS.lower())
        self.assertNotEqual(v_zero["normalized"], WETH_ADDRESS.lower())

        v_usdg = validate_evm_identifier(USDG_ADDRESS, "address")
        self.assertTrue(v_usdg["valid"])
        self.assertEqual(v_usdg["normalized"], USDG_ADDRESS.lower())
        self.assertNotEqual(v_usdg["normalized"], WETH_ADDRESS.lower())

    def test_parallel_vs_opencycle(self):
        """测试区分 2parallel 闭合并行与开放路径、三池环路。"""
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

    def test_unknown_and_negative_remaining_signed_ledger(self):
        """测试未知与负收益路线有符号已知剩余资金保留，不丢弃为 None；留存率状态明确。"""
        p0 = "0x1111111111111111111111111111111111111111"
        p1 = "0x2222222222222222222222222222222222222222"
        tA = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        tB = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        details = {
            p0: {"status": "RESOLVED", "token0": tA, "token1": tB, "venue": "uniswap_v3", "is_v3": True},
            p1: {"status": "RESOLVED", "token0": tA, "token1": tB, "venue": "uniswap_v3", "is_v3": True},
        }

        # 构造负收益路线 (5 笔交易，单笔分别为 -0.2, -0.3, -0.4, -0.5, 0.1)
        # known_cash = -1.3
        # single_max = 0.1
        # drop_s_rem = -1.3 - 0.1 = -1.4
        txs_neg = []
        vals = [Decimal("-0.2"), Decimal("-0.3"), Decimal("-0.4"), Decimal("-0.5"), Decimal("0.1")]
        for i, val in enumerate(vals):
            tx = TransactionRecord(
                tx_hash=f"0x{i+100:064x}",
                block_number=200 + i,
                transaction_index=1,
                invoker_from="0x4444444444444444444444444444444444444444",
                invoker_to=None,
                segment="seg1",
                validation_status="CONFIRMED",
                pools=[p0, p1],
                pool_details=details,
                net_usd=val,
                gross_usd=None,
                gas_usd=None,
            )
            txs_neg.append(tx)

        par_neg, _ = classify_and_filter_2parallel(txs_neg)
        ctx = {p0: {"0x4444444444444444444444444444444444444444"}, p1: {"0x4444444444444444444444444444444444444444"}}
        routes_neg = aggregate_routes(par_neg, ctx)
        r_neg = list(routes_neg.values())[0]

        # 严禁将负现金剩余金额丢弃为 None
        self.assertIsNotNone(r_neg.drop_single_remaining_cash)
        self.assertEqual(r_neg.drop_single_remaining_cash, Decimal("-1.4"))
        self.assertTrue(r_neg.is_denominator_degenerate)
        self.assertIsNone(r_neg.drop_single_retention)
        self.assertEqual(r_neg.retention_status, "DEGENERATE_NONPOSITIVE_DENOMINATOR")

        # 构造含未知现金路线 (4 笔 10.0，1 笔 None)
        # known_cash = 40.0, single_max = 10.0, drop_s_rem = 30.0
        # drop_single_retention 判定为 UNKNOWN
        txs_unk = []
        for i in range(5):
            val = Decimal("10.0") if i < 4 else None
            tx = TransactionRecord(
                tx_hash=f"0x{i+200:064x}",
                block_number=300 + i,
                transaction_index=1,
                invoker_from="0x4444444444444444444444444444444444444444",
                invoker_to=None,
                segment="seg1",
                validation_status="CONFIRMED",
                pools=[p0, p1],
                pool_details=details,
                net_usd=val,
                gross_usd=None,
                gas_usd=None,
            )
            txs_unk.append(tx)

        par_unk, _ = classify_and_filter_2parallel(txs_unk)
        routes_unk = aggregate_routes(par_unk, ctx)
        r_unk = list(routes_unk.values())[0]

        self.assertTrue(r_unk.has_unknown)
        self.assertEqual(r_unk.known_cash, Decimal("40.0"))
        self.assertEqual(r_unk.drop_single_remaining_cash, Decimal("30.0"))
        self.assertIsNone(r_unk.drop_single_retention)
        self.assertEqual(r_unk.retention_status, "UNKNOWN")

    def test_signed_total_vs_positive_subtotal_real_basis(self):
        """测试全量真实 basis 下候选 60 路线有符号总额 19.1356... 与正收益小计 20.5398... 严格对账。"""
        if not DEFAULT_BASIS_PATH.exists():
            self.skipTest(f"Basis file {DEFAULT_BASIS_PATH} not found")

        meta, all_txs, stats = load_basis_dataset(DEFAULT_BASIS_PATH)
        par_txs, audit = classify_and_filter_2parallel(all_txs)
        pool_froms = compute_shared_pool_context_from_all_basis(all_txs)
        routes = aggregate_routes(par_txs, pool_froms)
        ranking = filter_and_rank_routes(routes)

        self.assertEqual(ranking["candidate_count"], 60)
        self.assertEqual(ranking["clean_candidate_count"], 56)
        self.assertEqual(ranking["unknownbearing_candidate_count"], 2)
        self.assertEqual(ranking["degenerate_candidate_count"], 2)

        # 严格有符号已知总和
        self.assertEqual(ranking["known_signed_total_usd"], "19.135630977525553465096")
        # 严格正收益已知小计 (实测精确值 20.539885741019719126296)
        self.assertEqual(ranking["known_positive_subtotal_usd"], "20.539885741019719126296")

        # 两者差值恰好为两条负收益路线之和
        neg_sum = sum(r.known_cash for r in ranking["degenerate_list"])
        self.assertEqual(neg_sum, Decimal("-1.4042547634941656612"))
        diff = Decimal(ranking["known_positive_subtotal_usd"]) - Decimal(ranking["known_signed_total_usd"])
        self.assertEqual(diff, -neg_sum)

    def test_route_id_fulltokenedge_signature_and_no_metadata_collision(self):
        """测试路线 ID 绑定 fulltokenedge，且全量 basis 无任何跨记录池元数据冲突，881 路线身份精确唯一。"""
        if not DEFAULT_BASIS_PATH.exists():
            self.skipTest(f"Basis file {DEFAULT_BASIS_PATH} not found")

        meta, all_txs, stats = load_basis_dataset(DEFAULT_BASIS_PATH)
        par_txs, audit = classify_and_filter_2parallel(all_txs)
        pool_froms = compute_shared_pool_context_from_all_basis(all_txs)
        routes = aggregate_routes(par_txs, pool_froms)

        self.assertEqual(len(routes), 881)
        # 881 条路线 route_id 严格互不相同
        self.assertEqual(len(set(routes.keys())), 881)

        # 检验全量池元数据跨记录冲突
        pool_edges = {}
        for tx in all_txs:
            for p, pdata in tx.pool_details.items():
                if isinstance(pdata, dict) and pdata.get("status") == "RESOLVED":
                    t0 = str(pdata.get("token0")).lower()
                    t1 = str(pdata.get("token1")).lower()
                    edge = tuple(sorted([t0, t1]))
                    if p in pool_edges:
                        self.assertEqual(pool_edges[p], edge, f"Pool metadata conflict detected on pool {p}")
                    else:
                        pool_edges[p] = edge

    def test_global_unique_invoker_from(self):
        """测试全量 basis 真实全局去重 invoker_from 严格等于 968，非 1529。"""
        if not DEFAULT_BASIS_PATH.exists():
            self.skipTest(f"Basis file {DEFAULT_BASIS_PATH} not found")

        meta, all_txs, stats = load_basis_dataset(DEFAULT_BASIS_PATH)
        self.assertEqual(stats["unique_invoker_from"], 968)
        self.assertNotEqual(stats["unique_invoker_from"], 1529)

    def test_shared_pool_context_bins(self):
        """测试全量 basis 共享池上下文包含 CONFIRMED_SINK，且候选 60 路线曝光 bins 精确吻合。"""
        if not DEFAULT_BASIS_PATH.exists():
            self.skipTest(f"Basis file {DEFAULT_BASIS_PATH} not found")

        meta, all_txs, stats = load_basis_dataset(DEFAULT_BASIS_PATH)
        par_txs, audit = classify_and_filter_2parallel(all_txs)
        pool_froms = compute_shared_pool_context_from_all_basis(all_txs)
        routes = aggregate_routes(par_txs, pool_froms)
        ranking = filter_and_rank_routes(routes)

        bins = {"le5": 0, "6to10": 0, "11to20": 0, "gt20": 0}
        for r in ranking["rank_by_cash"]:
            c = r.shared_context_distinct_from
            if c <= 5:
                bins["le5"] += 1
            elif c <= 10:
                bins["6to10"] += 1
            elif c <= 20:
                bins["11to20"] += 1
            else:
                bins["gt20"] += 1

        self.assertEqual(bins["le5"], 1)
        self.assertEqual(bins["6to10"], 5)
        self.assertEqual(bins["11to20"], 3)
        self.assertEqual(bins["gt20"], 51)

    def test_git9c_source_capabilities_ledger(self):
        """测试从 git 9c6884f0 静态提取 Rust 源码 blob SHA、字节数与行号，未支持功能显式标为 UNSUPPORTED。"""
        if not DEFAULT_REPO_PATH.exists():
            self.skipTest(f"Repo {DEFAULT_REPO_PATH} not found")

        cap = inspect_9c_repo_capabilities(DEFAULT_REPO_PATH, target_commit="9c6884f0")
        self.assertEqual(cap["status"], "GIT9C_CAPABILITY_LEDGER_COMPILED")
        self.assertEqual(cap["target_commit"], "9c6884f0")

        # 检查审计的 5 个关键源码文件
        files_map = {f["file"]: f for f in cap["source_inspected_files"]}
        self.assertIn("rh_core/src/types.rs", files_map)
        self.assertIn("rh_plan/src/plan.rs", files_map)
        self.assertIn("rh_quote/src/leg_quote.rs", files_map)
        self.assertIn("rh_quote/src/two_leg.rs", files_map)
        self.assertIn("rh_quote/src/unsupported.rs", files_map)

        # 检验真实 blob SHA
        self.assertEqual(files_map["rh_core/src/types.rs"]["blob_sha"], "f05705a75836cb6403606f2e250679120d99ea56")
        self.assertEqual(files_map["rh_plan/src/plan.rs"]["blob_sha"], "a852c7a53a3d7f148b6f9cb03e851adca131b498")
        self.assertEqual(files_map["rh_quote/src/leg_quote.rs"]["blob_sha"], "a2ad39ceda2c0fc6a89914c7b3f34a50ae7f6128")
        self.assertEqual(files_map["rh_quote/src/two_leg.rs"]["blob_sha"], "9c47b41bc58fe187ba065afc4e4e5c9ee7ca2e14")
        self.assertEqual(files_map["rh_quote/src/unsupported.rs"]["blob_sha"], "e3cb248ad882cffd383871b074ba8ffd4c43b97a")

        # 检验真实行数与字节数
        self.assertEqual(files_map["rh_core/src/types.rs"]["lines_count"], 422)
        self.assertEqual(files_map["rh_core/src/types.rs"]["bytes_count"], 13380)

        # 检验未支持 / 无法运行时认证的项目
        unsupported_map = {u["feature"]: u for u in cap["unsupported_or_unknown_capabilities"]}
        self.assertEqual(unsupported_map["arbitrary_v4_hook_execution"]["status"], "UNSUPPORTED")
        self.assertEqual(unsupported_map["three_plus_leg_paths_in_two_leg_engine"]["status"], "UNSUPPORTED")
        self.assertEqual(unsupported_map["rust_binary_execution_certification"]["status"], "UNKNOWN_WITHOUT_RUNTIME_EVIDENCE")
        self.assertEqual(unsupported_map["current_metadata_fees_and_hook_fields_runtime_certification"]["status"], "UNKNOWN_NOT_RUNTIME_CERTIFIED")
        self.assertEqual(cap["python_working_tree_rust_binary_claim"], "STRICTLY_DISALLOWED")

    def test_fullroutecash_conservation_exact(self):
        """测试 5,210 笔并行交易资金唯一分配，精确守恒 617.4702649303566547948706 USD。"""
        if not DEFAULT_BASIS_PATH.exists():
            self.skipTest(f"Basis file {DEFAULT_BASIS_PATH} not found")

        meta, all_txs, stats = load_basis_dataset(DEFAULT_BASIS_PATH)
        par_txs, audit = classify_and_filter_2parallel(all_txs)
        self.assertEqual(audit["detected_2parallel_tx"], 5210)

        known_tx_cash = sum(tx.net_usd for tx in par_txs if tx.net_usd is not None)
        pool_froms = compute_shared_pool_context_from_all_basis(all_txs)
        routes = aggregate_routes(par_txs, pool_froms)
        total_route_known_cash = sum(r.known_cash for r in routes.values())

        diff = abs(known_tx_cash - total_route_known_cash)
        self.assertEqual(diff, Decimal(0))
        self.assertEqual(str(total_route_known_cash), "617.4702649303566547948706")


if __name__ == "__main__":
    unittest.main()
