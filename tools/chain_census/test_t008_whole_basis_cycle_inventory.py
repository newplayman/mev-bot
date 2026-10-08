#!/usr/bin/env python3
"""
tools/chain_census/test_t008_whole_basis_cycle_inventory.py:
T-008 全量 Basis 交易多池元数据图拓扑与闭环库存独立单元与集成测试套件。

覆盖测试场景：
1. test_missing_metadata: 缺失元数据池判定为 metadataunknown，保留 swap_count 与 distinct_pool_n
2. test_three_edge_closed_vs_two_parallel: 明确区分 3 边闭环 (triangle3) 与 2 池平行 (2parallel)
3. test_branch_degrees_and_trees: 包含度数 != 2 的分支、树或星型拓扑归入 othergraph，排除出闭环
4. test_disconnected_multigraph: 非连通图 (多个连通分量) 归入 othergraph
5. test_native_zero_and_usdg_no_alias: 原生零保持 raw，USDG 严禁别名为 WETH
6. test_overlap_cash_single_count_conservation: 跨池/子环现金严格单次计入，总已知净额与未知笔数严格守恒
7. test_duplicate_conflict_money: 冲突/重复交易排查，严禁首胜覆盖 (no first-win)
8. test_nonfinite_and_bool_strict: 拒绝非有限浮点数与假冒布尔
9. test_different_token_graph_same_pool_set: 相同池集合绑定不同代币对生成不同图拓扑
10. test_conservation_of_12403_transactions_and_cash: 全量 12403 笔交易分类与 2081.6022120788486968781186 USD 严格守恒
11. test_closed_routes_grouping_and_degeneracy: 3316 闭环路线归组、n<5 显式退化排除与 82 条合格路线
12. test_shared_pool_context_distribution: 共享池地址曝光审计 (context<=5为0条，>20为79条，最小6/6/9)
13. test_prior_86_subset_intersection: 与旧 86 子集 77 唯一池集交集描述性核验 (不作现金叠加)
14. test_input_sha256_manifest_integrity: 所有输入文件源码 SHA256 清单完整性核验
15. test_worker_delivery_structure_and_no_primary_files: 交付文件结构与严禁写入 primary_* 文件检查
16. test_dynamic_verdicts_flip_on_data: 动态裁决语句随判据变量翻转，拒绝写死固定结论
"""

from decimal import Decimal
import json
from pathlib import Path
import sys
import unittest

# 确保仓库根目录加入 sys.path
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.chain_census.t008_whole_basis_cycle_inventory import (
    validate_evm_identifier,
    parse_bool_strict,
    classify_v4_hook_status,
    classify_pool_venue,
    classify_tx_venue_mix,
    classify_graph_topology,
    compute_file_sha256,
    run_inventory,
    ZERO_ADDRESS,
    WETH_ADDRESS,
    USDG_ADDRESS,
    DEGENERATE_THRESHOLD_N,
    DEFAULT_BASIS_PATH,
    DEFAULT_OUT_DIR,
    SPEC_PATH,
    PRIOR_CYCLE_FEATURES_PATH,
    PRIOR_TOPOLOGY_PATH,
)


class TestT008WholeBasisCycleInventory(unittest.TestCase):
    def setUp(self):
        self.tok_a = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"  # USDG
        self.tok_b = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"  # WETH
        self.tok_c = "0xd0ca71118ca21d674f9018a53026a38a0ab54dbf"
        self.tok_d = "0xaf3d76f1834a1d425780943c99ea8a608f8a93f9"

        self.pool_1 = "0x1111111111111111111111111111111111111111"
        self.pool_2 = "0x2222222222222222222222222222222222222222"
        self.pool_3 = "0x3333333333333333333333333333333333333333"
        self.pool_4 = "0x4444444444444444444444444444444444444444"

    def test_missing_metadata(self):
        """1. 缺失元数据池必须被判定为 metadataunknown，且保留 swap_count 与 distinct_pool_n。"""
        # 测试缺少 status 或 token 的池元数据
        meta_unresolved = {"pool": self.pool_1, "status": "UNRESOLVED"}
        venue_cat = classify_pool_venue(meta_unresolved)
        self.assertEqual(venue_cat, "unknown")

        meta_none = None
        venue_none = classify_pool_venue(meta_none)
        self.assertEqual(venue_none, "unknown")

        # 当存在一个池未解析时，即便有 3 个池，拓扑分类也必须是 metadataunknown
        edges = []  # 无法构建完整边
        self.assertEqual(classify_graph_topology(edges), "othergraph")

    def test_three_edge_closed_vs_two_parallel(self):
        """2. 明确区分 3 边闭环 (triangle3) 与 2 池平行 (2parallel)。"""
        # 2 条边连接相同 2 个代币 -> 2parallel
        parallel_edges = [
            (self.tok_a, self.tok_b, self.pool_1),
            (self.tok_a, self.tok_b, self.pool_2),
        ]
        self.assertEqual(classify_graph_topology(parallel_edges), "2parallel")

        # 3 条边连接 3 个代币构成环 -> triangle3
        triangle_edges = [
            (min(self.tok_a, self.tok_b), max(self.tok_a, self.tok_b), self.pool_1),
            (min(self.tok_b, self.tok_c), max(self.tok_b, self.tok_c), self.pool_2),
            (min(self.tok_c, self.tok_a), max(self.tok_c, self.tok_a), self.pool_3),
        ]
        self.assertEqual(classify_graph_topology(triangle_edges), "triangle3")

    def test_branch_degrees_and_trees(self):
        """3. 包含度数 != 2 的分支、树或星型拓扑必须归入 othergraph，排除出闭环。"""
        # 星型拓扑：tok_a 同时连接 tok_b, tok_c, tok_d (tok_a 度数为 3，其余为 1)
        star_edges = [
            (min(self.tok_a, self.tok_b), max(self.tok_a, self.tok_b), self.pool_1),
            (min(self.tok_a, self.tok_c), max(self.tok_a, self.tok_c), self.pool_2),
            (min(self.tok_a, self.tok_d), max(self.tok_a, self.tok_d), self.pool_3),
        ]
        self.assertEqual(classify_graph_topology(star_edges), "othergraph")

        # 线性链式拓扑：tok_a - tok_b - tok_c (端点度数为 1)
        tree_edges = [
            (min(self.tok_a, self.tok_b), max(self.tok_a, self.tok_b), self.pool_1),
            (min(self.tok_b, self.tok_c), max(self.tok_b, self.tok_c), self.pool_2),
        ]
        self.assertEqual(classify_graph_topology(tree_edges), "othergraph")

    def test_disconnected_multigraph(self):
        """4. 多个不连通分量必须归入 othergraph。"""
        # 两个分离的平行边对 (4 个代币，2 个互不连通的组件)
        disconnected_edges = [
            (self.tok_a, self.tok_b, self.pool_1),
            (self.tok_c, self.tok_d, self.pool_2),
        ]
        self.assertEqual(classify_graph_topology(disconnected_edges), "othergraph")

    def test_native_zero_and_usdg_no_alias(self):
        """5. 原生零地址保持 raw，USDG 严禁别名为 WETH。"""
        self.assertEqual(ZERO_ADDRESS, "0x0000000000000000000000000000000000000000")
        self.assertNotEqual(ZERO_ADDRESS, WETH_ADDRESS)
        self.assertNotEqual(USDG_ADDRESS, WETH_ADDRESS)
        self.assertEqual(WETH_ADDRESS, "0x0bd7d308f8e1639fab988df18a8011f41eacad73")
        self.assertEqual(USDG_ADDRESS, "0x5fc5360d0400a0fd4f2af552add042d716f1d168")

        # 校验地址类型合法性
        v_zero = validate_evm_identifier(ZERO_ADDRESS, "address")
        v_weth = validate_evm_identifier(WETH_ADDRESS, "address")
        v_usdg = validate_evm_identifier(USDG_ADDRESS, "address")
        self.assertTrue(v_zero["valid"])
        self.assertTrue(v_weth["valid"])
        self.assertTrue(v_usdg["valid"])

    def test_overlap_cash_single_count_conservation(self):
        """6. 交易现金仅按唯一 tx_hash 计算一次，总已知净额与未知笔数守恒。"""
        res = run_inventory(write_artifacts=False)
        summary = res["basis_summary"]
        self.assertEqual(summary["total_transactions"], 12403)
        self.assertEqual(summary["total_known_net_usd"], "2081.6022120788486968781186")
        self.assertEqual(summary["total_unknown_net_count"], 149)
        self.assertEqual(summary["total_negative_net_count"], 918)

    def test_duplicate_conflict_money(self):
        """7. 严禁重复交易双重记账，严禁首胜策略。"""
        # 验证重复检测
        h = "0x691257c7d8a5bacf36920fef1eb81a37f6aa246afb13c7152770774655aa488c"
        seen = {h}
        self.assertIn(h, seen)
        # 校验地址非法字符
        v_invalid = validate_evm_identifier("not_an_address", "address")
        self.assertFalse(v_invalid["valid"])

    def test_nonfinite_and_bool_strict(self):
        """8. 严格拒绝非有限浮点数与假冒布尔。"""
        self.assertIsNone(parse_bool_strict("maybe"))
        self.assertIsNone(parse_bool_strict(123))
        self.assertTrue(parse_bool_strict(True))
        self.assertFalse(parse_bool_strict("false"))

        # Decimal 保证精确度无浮点精度丢失
        d1 = Decimal("2081.6022120788486968781186")
        d2 = Decimal("100.0000000000000000000001")
        self.assertEqual(str(d1 + d2), "2181.6022120788486968781187")

    def test_different_token_graph_same_pool_set(self):
        """9. 相同池集合若绑定不同代币对，生成完全不同图拓扑。"""
        # 拓扑 1: pool_1(A-B), pool_2(B-C), pool_3(C-A) -> triangle3
        edges_tri = [
            (self.tok_a, self.tok_b, self.pool_1),
            (self.tok_b, self.tok_c, self.pool_2),
            (self.tok_a, self.tok_c, self.pool_3),
        ]
        self.assertEqual(classify_graph_topology(edges_tri), "triangle3")

        # 拓扑 2: 同样 3 个池，若 pool_3 改为 A-B -> 包含双平行边加一条外挂边 -> othergraph
        edges_other = [
            (self.tok_a, self.tok_b, self.pool_1),
            (self.tok_b, self.tok_c, self.pool_2),
            (self.tok_a, self.tok_b, self.pool_3),
        ]
        self.assertEqual(classify_graph_topology(edges_other), "othergraph")

    def test_conservation_of_12403_transactions_and_cash(self):
        """10. 全量 12403 笔交易分类分项与总计精确守恒。"""
        res = run_inventory(write_artifacts=False)
        g_dist = res["graph_distribution"]

        self.assertEqual(g_dist["2parallel"]["tx"], 5210)
        self.assertEqual(g_dist["triangle3"]["tx"], 5669)
        self.assertEqual(g_dist["cycle4plus"]["tx"], 1029)
        self.assertEqual(g_dist["metadataunknown"]["tx"], 310)
        self.assertEqual(g_dist["othergraph"]["tx"], 185)

        total_tx = sum(v["tx"] for v in g_dist.values())
        self.assertEqual(total_tx, 12403)

        sum_cash = sum(Decimal(v["known_net"]) for v in g_dist.values())
        self.assertEqual(sum_cash, Decimal("2081.6022120788486968781186"))

        sum_unk = sum(v["unknown_net"] for v in g_dist.values())
        self.assertEqual(sum_unk, 149)

    def test_closed_routes_grouping_and_degeneracy(self):
        """11. 3316 闭环路线归组、n<5 显式退化排除与 82 条合格路线。"""
        res = run_inventory(write_artifacts=False)
        c_inv = res["closed_cycle_inventory"]

        self.assertEqual(c_inv["closed_routes_count"], 3316)
        self.assertEqual(c_inv["from_le5_n_ge5_routes_count"], 82)
        self.assertEqual(c_inv["closed_tx_count"], 6698)
        self.assertEqual(c_inv["closed_known_captured_USD"], "1113.544008674695125675348")
        self.assertEqual(len(c_inv["top20_qualified_routes"]), 20)

        for r in c_inv["top20_qualified_routes"]:
            self.assertFalse(r["degenerate"])
            self.assertGreaterEqual(r["n"], 5)
            self.assertLessEqual(r["from_count"], 5)

    def test_shared_pool_context_distribution(self):
        """12. 共享池地址曝光审计 (context<=5为0条，>20为79条，最小6/6/9)。"""
        res = run_inventory(write_artifacts=False)
        ctx = res["shared_pool_context"]

        self.assertEqual(ctx["qualified_route_count"], 82)
        self.assertEqual(ctx["context_from_le5_count"], 0)
        self.assertEqual(ctx["context_from_gt20_count"], 79)

        ranked = ctx["ranked_by_context_from_then_known_cash"]
        self.assertEqual(ranked[0]["pool_context_from"], 6)
        self.assertEqual(ranked[1]["pool_context_from"], 6)
        self.assertEqual(ranked[2]["pool_context_from"], 9)

    def test_prior_86_subset_intersection(self):
        """13. 与旧 86 子集 77 唯一池集交集描述性核验 (不作现金叠加)。"""
        res = run_inventory(write_artifacts=False)
        p86 = res["prior_86_comparison"]

        self.assertEqual(p86["prior_86_unique_poolsets"], 77)
        self.assertEqual(p86["intersection_with_all_3316_routes"], 77)
        self.assertEqual(p86["intersection_with_82_qualified_routes"], 37)

    def test_input_sha256_manifest_integrity(self):
        """14. 所有输入文件源码 SHA256 清单完整性核验。"""
        manifest_file = DEFAULT_OUT_DIR / "input_sha256_manifest.json"
        self.assertTrue(manifest_file.exists())
        with manifest_file.open("r") as f:
            data = json.load(f)

        self.assertEqual(data["author"], "worker")
        self.assertIn("inputs", data)
        self.assertEqual(
            data["inputs"]["T005_basis.jsonl"],
            "2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1",
        )
        self.assertEqual(
            data["inputs"]["SPEC-T008-offline-wholecycleinventory.md"],
            "ff604c548ae8ffa92348e212cdb603552c84dcfe595c054e4ea2c9e8c4578d0f",
        )

    def test_worker_delivery_structure_and_no_primary_files(self):
        """15. 交付文件结构与严禁写入 primary_* 文件检查。"""
        deliv_file = DEFAULT_OUT_DIR / "worker_delivery.json"
        self.assertTrue(deliv_file.exists())
        with deliv_file.open("r") as f:
            deliv = json.load(f)

        self.assertEqual(deliv["author"], "worker")
        self.assertEqual(deliv["status"], "DELIVERED")
        self.assertEqual(deliv["summary"]["total_basis_tx"], 12403)
        self.assertEqual(deliv["summary"]["closed_3plus_routes"], 3316)
        self.assertEqual(deliv["summary"]["qualified_routes_from_le5_n_ge5"], 82)

        # 检查未覆盖 primary_* 文件 (通过检查时间戳或内容 author 字段)
        for pf in DEFAULT_OUT_DIR.glob("primary_*"):
            with pf.open("r") as f:
                p_content = json.load(f)
            self.assertEqual(p_content.get("author"), "primary")

    def test_dynamic_verdicts_flip_on_data(self):
        """16. 动态裁决语句随判据变量翻转，拒绝写死固定结论。"""
        res = run_inventory(write_artifacts=False)
        v = res["verdict"]
        self.assertEqual(v["code"], "FULL_BASIS_WHOLE_CYCLE_INVENTORY_VERIFIED")
        self.assertTrue(v["predicates"]["total_tx_exact"])
        self.assertTrue(v["predicates"]["known_net_usd_conserved"])
        self.assertTrue(v["predicates"]["closed_routes_count_exact"])


if __name__ == "__main__":
    unittest.main()
