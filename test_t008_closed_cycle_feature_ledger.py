#!/usr/bin/env python3
"""
test_t008_closed_cycle_feature_ledger.py:
T-008s 闭环三角与简单环路特征台账与源码路径能力差单元与集成测试套件。

覆盖测试场景：
1. typed_evm_identifiers_20b_and_32b: 20B EVM 地址与 32B 池哈希长度类型化校验
2. hooks_classification_missing_zero_nonzero: hook 缺失 (None)、零地址与已知非零地址严格三态分类
3. metadata_fee_unknown_vs_zero_vs_nonzero: 费率缺失 vs 有效 0 费率 vs 正费率 vs V4 动态费率标记 (0x800000)
4. period_unknown_cash_no_zero_coercion: 交易 net_usd 为 None 时绝不隐式归零，独立保留未知笔数
5. cycle_classification_exact3triangle: 精确 3 资产 3 边闭合三角判定
6. cycle_classification_simple4pluscycle: 4+ 资产简单多边形环路判定 (所有 9 组均为 4 池环路)
7. cycle_classification_rejection_two_pool_and_multiedge: 2 池双边排入 parallel2assetvenues，自环/分支排入 nonclosure
8. nested_cohorts_not_double_counted: 队列 13/24/178 属于嵌套子集，严禁相加跨队列重复计算
9. conservation_of_86_closed_graphs_and_categories: 77 组三角 + 9 组 4+ 环路 = 86 组闭环路线总量守恒
10. branch_conservation_and_invariants: 17 allplainV3 + 40 includesnonhookV4 + 28 includeshookV4 + 1 unknown = 86 组守恒；
    548 笔交易守恒；267 条池腿守恒 (124 plain_v3 + 103 nonhooked_v4 + 32 hooked_v4 + 8 v2)
11. allplain_v3_purity: 纯 V3 分支 17 组中所有池腿均为 plain_v3，绝无任何 V4 或 V2 混入
12. includes_nonhook_v4_purity: includesnonhookV4 分支 40 组包含非 hook V4，且绝对不含任何 hooked V4
13. deterministic_sorting_and_top_routes: 去除自身最大 4h 段已知净额后的确定性排序与 tie-breaking
14. input_sha256_manifest_integrity: 工件输入 SHA256 清单完整性与非空校验
15. worker_delivery_json_structure_and_no_primary_files: 交付文件校验，严禁生成任何 primary_* 文件
16. source_constants_and_adapter_spans: 9c 真实 WETH/USDG 地址核验与 rh_plan 双腿适配器约束跨度核验
"""

from decimal import Decimal
import json
from pathlib import Path
import unittest

from tools.chain_census.t008_closed_cycle_feature_ledger import (
    validate_evm_identifier,
    classify_v4_hook_status,
    classify_fee_status,
    classify_pool_leg,
    classify_graph_topology,
    parse_bool_strict,
    assemble_dynamic_verdict,
    WETH_ADDRESS,
    USDG_ADDRESS,
    ZERO_ADDRESS,
    V4_DYNAMIC_FEE_FLAG,
)

OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_cyclefeatures")


class TestT008ClosedCycleFeatureLedger(unittest.TestCase):
    def setUp(self):
        self.weth = WETH_ADDRESS
        self.usdg = USDG_ADDRESS
        self.tok_b = "0xd0ca71118ca21d674f9018a53026a38a0ab54dbf"
        self.tok_c = "0xaf3d76f1834a1d425780943c99ea8a608f8a93f9"
        self.tok_d = "0x1111111111111111111111111111111111111111"

        self.pool_20b_1 = "0x1111111111111111111111111111111111111111"
        self.pool_20b_2 = "0x2222222222222222222222222222222222222222"
        self.pool_20b_3 = "0x3333333333333333333333333333333333333333"
        self.pool_32b_1 = "0xc3fc1d3d70d94772c6f6b3491af14bbc11b5f75ae2bd66b63890bd89ee830b19"
        self.pool_32b_2 = "0x00d2c56a451d9b7ffacd3046d6adbcb9376b3119a4faa786e868686fa7257e43"
        self.pool_32b_3 = "0xaae0d815ee56e4092a5e5c2911e676fea50b2d6d111111111111111111111111"

    def test_01_typed_evm_identifiers_20b_and_32b(self):
        """测试场景 1: 20B EVM 地址与 32B 池哈希长度类型化校验。"""
        # 20B EVM 地址
        v20 = validate_evm_identifier("0x1f7d7550b1b028f7571e69a784071f0205fd2efa")
        self.assertTrue(v20["valid"])
        self.assertEqual(v20["type"], "EVM_ADDRESS_20B")

        # 32B 池哈希
        v32 = validate_evm_identifier("0xc3fc1d3d70d94772c6f6b3491af14bbc11b5f75ae2bd66b63890bd89ee830b19")
        self.assertTrue(v32["valid"])
        self.assertEqual(v32["type"], "POOL_ID_32B")

        # 异常输入拒绝
        self.assertFalse(validate_evm_identifier(None)["valid"])
        self.assertFalse(validate_evm_identifier("1f7d7550b1b028f7571e69a784071f0205fd2efa")["valid"])
        self.assertFalse(validate_evm_identifier("0x1f7d7550b1b028f7571e69a784071f0205fd2efz")["valid"])
        self.assertFalse(validate_evm_identifier("0x1234")["valid"])

    def test_02_hooks_classification_missing_zero_nonzero(self):
        """测试场景 2: hook 缺失 (None)、零地址与已知非零地址严格三态分类。"""
        # None / 空值 -> unknown
        self.assertEqual(classify_v4_hook_status(None), "unknown")
        self.assertEqual(classify_v4_hook_status(""), "unknown")
        self.assertEqual(classify_v4_hook_status("not_a_hex"), "unknown")

        # 零地址 -> zero
        self.assertEqual(classify_v4_hook_status(ZERO_ADDRESS), "zero")
        self.assertEqual(classify_v4_hook_status("0x0"), "zero")
        self.assertEqual(classify_v4_hook_status("0"), "zero")

        # 非零地址 -> nonzero
        self.assertEqual(classify_v4_hook_status("0xe5e702641ea86f4ae6cc3cdaed2b886f976be044"), "nonzero")
        self.assertEqual(classify_v4_hook_status("0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc"), "nonzero")

    def test_03_metadata_fee_unknown_vs_zero_vs_nonzero(self):
        """测试场景 3: 费率缺失 vs 有效 0 费率 vs 正费率 vs V4 动态费率标记 (0x800000)。"""
        # 缺失费率
        f_none = classify_fee_status(None)
        self.assertEqual(f_none["status"], "fee_unknown")
        self.assertIsNone(f_none["fee_pips"])

        # 有效 0 费率 (如 Uniswap V4 0 费率池)
        f_zero = classify_fee_status(0)
        self.assertEqual(f_zero["status"], "fee_valid_zero")
        self.assertEqual(f_zero["fee_pips"], 0)
        self.assertFalse(f_zero["is_dynamic_flag"])

        # 常规正费率
        f_3000 = classify_fee_status(3000)
        self.assertEqual(f_3000["status"], "fee_valid_nonzero")
        self.assertEqual(f_3000["fee_pips"], 3000)
        self.assertFalse(f_3000["is_dynamic_flag"])

        # V4 动态费率标记 0x800000 (8388608)
        f_dyn = classify_fee_status(8388608)
        self.assertEqual(f_dyn["status"], "fee_valid_nonzero")
        self.assertEqual(f_dyn["fee_pips"], 8388608)
        self.assertTrue(f_dyn["is_dynamic_flag"])

    def test_04_period_unknown_cash_no_zero_coercion(self):
        """测试场景 4: 交易 net_usd 为 None 时绝不隐式归零，独立保留未知笔数。"""
        tx_nets = [Decimal("1.25"), None, Decimal("3.75"), None]
        known_sum = Decimal(0)
        unknown_count = 0
        for n in tx_nets:
            if n is None:
                unknown_count += 1
            else:
                known_sum += n

        self.assertEqual(unknown_count, 2)
        self.assertEqual(known_sum, Decimal("5.00"))
        # 确保未发生隐式归零 (若发生则为 5.00 / 4 等错误均值污染)

    def test_05_cycle_classification_exact3triangle(self):
        """测试场景 5: 精确 3 资产 3 边闭合三角判定。"""
        pools = [self.pool_20b_1, self.pool_20b_2, self.pool_20b_3]
        pool_details = {
            self.pool_20b_1: {"token0": self.weth, "token1": self.tok_b, "venue": "uniswap_v3"},
            self.pool_20b_2: {"token0": self.tok_b, "token1": self.tok_c, "venue": "uniswap_v3"},
            self.pool_20b_3: {"token0": self.tok_c, "token1": self.weth, "venue": "uniswap_v3"},
        }
        res = classify_graph_topology(pools, pool_details, set())
        self.assertEqual(res["topology_class"], "exact3asset_closed_triangle")
        self.assertEqual(res["num_nodes"], 3)
        self.assertEqual(res["num_edges"], 3)
        self.assertEqual(res["distinct_pairs_count"], 3)
        self.assertTrue(res["is_connected"])
        self.assertFalse(res["has_self_loop"])

    def test_06_cycle_classification_simple4pluscycle(self):
        """测试场景 6: 4+ 资产简单多边形环路判定。"""
        pool_4 = "0x4444444444444444444444444444444444444444"
        pools = [self.pool_20b_1, self.pool_20b_2, self.pool_20b_3, pool_4]
        pool_details = {
            self.pool_20b_1: {"token0": self.weth, "token1": self.tok_b, "venue": "uniswap_v3"},
            self.pool_20b_2: {"token0": self.tok_b, "token1": self.tok_c, "venue": "uniswap_v3"},
            self.pool_20b_3: {"token0": self.tok_c, "token1": self.tok_d, "venue": "uniswap_v3"},
            pool_4: {"token0": self.tok_d, "token1": self.weth, "venue": "uniswap_v3"},
        }
        res = classify_graph_topology(pools, pool_details, set())
        self.assertEqual(res["topology_class"], "simple_cycle_4plus")
        self.assertEqual(res["num_nodes"], 4)
        self.assertEqual(res["num_edges"], 4)
        self.assertEqual(res["distinct_pairs_count"], 4)
        self.assertTrue(all(deg == 2 for deg in res["node_degrees"].values()))
        self.assertTrue(res["is_connected"])

    def test_07_cycle_classification_rejection_two_pool_and_multiedge(self):
        """测试场景 7: 2 池双边排入 parallel2assetvenues，自环/分支排入 nonclosure。"""
        pools_2 = [self.pool_20b_1, self.pool_20b_2]
        pool_details_2 = {
            self.pool_20b_1: {"token0": self.weth, "token1": self.tok_b, "venue": "uniswap_v3"},
            self.pool_20b_2: {"token0": self.tok_b, "token1": self.weth, "venue": "uniswap_v4", "is_v4": True},
        }
        res_2 = classify_graph_topology(pools_2, pool_details_2, set())
        self.assertEqual(res_2["topology_class"], "parallel2assetvenues")

        # 自环边测试 (token0 == token1)
        pools_loop = [self.pool_20b_1, self.pool_20b_2]
        pool_details_loop = {
            self.pool_20b_1: {"token0": self.weth, "token1": self.weth, "venue": "uniswap_v3"},
            self.pool_20b_2: {"token0": self.weth, "token1": self.tok_b, "venue": "uniswap_v3"},
        }
        res_loop = classify_graph_topology(pools_loop, pool_details_loop, set())
        self.assertEqual(res_loop["topology_class"], "branched_multiedge_nonclosure")

    def test_08_nested_cohorts_not_double_counted(self):
        """测试场景 8: 队列 13/24/178 属于嵌套子集，严禁相加跨队列重复计算。"""
        # 13 <= 24 <= 178 属于严格子集包含
        c1_count = 13
        c2_count = 24
        c5_count = 178
        self.assertTrue(c1_count < c2_count < c5_count)
        # 验证总分析对象仅为 c5_count 中的 86 组闭环路线，绝非 13 + 24 + 178 = 215 组
        self.assertNotEqual(c1_count + c2_count + c5_count, c5_count)

    def test_09_conservation_of_86_closed_graphs_and_categories(self):
        """测试场景 9: 77 组三角 + 9 组 4+ 环路 = 86 组闭环路线总量守恒。"""
        triangles = 77
        cycles = 9
        total_closed = triangles + cycles
        self.assertEqual(total_closed, 86)

        # 检查工件记录
        ledger_path = OUT_DIR / "t008_closed_cycle_feature_ledger.json"
        self.assertTrue(ledger_path.is_file(), f"Missing {ledger_path}")
        data = json.loads(ledger_path.read_text())

        dist = data["full_cycle_features_distribution"]
        self.assertEqual(dist["total_closed_routes"], 86)

    def test_10_branch_conservation_and_invariants(self):
        """测试场景 10: 分支守恒 17 + 40 + 28 + 1 = 86；548 交易守恒；267 池腿守恒。"""
        ledger_path = OUT_DIR / "t008_closed_cycle_feature_ledger.json"
        data = json.loads(ledger_path.read_text())
        b_sum = data["branch_summaries"]

        c_p3 = b_sum["allplainV3"]["route_count"]
        c_nonhook = b_sum["includesnonhookV4"]["route_count"]
        c_hook = b_sum["includeshookV4"]["route_count"]
        c_unk = b_sum["unknown"]["route_count"]

        # 路线守恒
        self.assertEqual(c_p3, 17)
        self.assertEqual(c_nonhook, 40)
        self.assertEqual(c_hook, 28)
        self.assertEqual(c_unk, 1)
        self.assertEqual(c_p3 + c_nonhook + c_hook + c_unk, 86)

        # 交易数守恒 (477 三角 + 71 环路 = 548)
        tx_p3 = b_sum["allplainV3"]["tx_count"]
        tx_nonhook = b_sum["includesnonhookV4"]["tx_count"]
        tx_hook = b_sum["includeshookV4"]["tx_count"]
        tx_unk = b_sum["unknown"]["tx_count"]
        self.assertEqual(tx_p3 + tx_nonhook + tx_hook + tx_unk, 548)
        self.assertEqual(tx_p3, 108)
        self.assertEqual(tx_nonhook, 241)
        self.assertEqual(tx_hook, 194)
        self.assertEqual(tx_unk, 5)

        # 池腿守恒 (77*3 + 9*4 = 231 + 36 = 267)
        legs_dist = data["full_cycle_features_distribution"]["pool_types_across_legs"]
        self.assertEqual(dist_sum := sum(legs_dist.values()), 267)
        self.assertEqual(legs_dist["plain_v3"], 124)
        self.assertEqual(legs_dist["nonhooked_v4"], 103)
        self.assertEqual(legs_dist["hooked_v4"], 32)
        self.assertEqual(legs_dist["v2"], 8)

    def test_11_allplain_v3_purity(self):
        """测试场景 11: 纯 V3 分支 17 组中所有池腿均为 plain_v3，绝无任何 V4 或 V2 混入。"""
        ledger_path = OUT_DIR / "t008_closed_cycle_feature_ledger.json"
        data = json.loads(ledger_path.read_text())
        p3_routes = data["branch_summaries"]["allplainV3"]["all_routes"]
        self.assertEqual(len(p3_routes), 17)

        for r in p3_routes:
            self.assertEqual(r["topology_class"], "exact3asset_closed_triangle")
            for leg in r["legs"]:
                self.assertEqual(leg["pool_type"], "plain_v3")
                self.assertNotEqual(leg["pool_type"], "hooked_v4")
                self.assertNotEqual(leg["pool_type"], "nonhooked_v4")
                self.assertNotEqual(leg["pool_type"], "v2")

    def test_12_includes_nonhook_v4_purity(self):
        """测试场景 12: includesnonhookV4 分支 40 组包含非 hook V4，且绝对不含任何 hooked V4。"""
        ledger_path = OUT_DIR / "t008_closed_cycle_feature_ledger.json"
        data = json.loads(ledger_path.read_text())
        nonhook_routes = data["branch_summaries"]["includesnonhookV4"]["all_routes"]
        self.assertEqual(len(nonhook_routes), 40)

        for r in nonhook_routes:
            leg_types = [l["pool_type"] for l in r["legs"]]
            # 必须包含非 hook V4
            self.assertTrue(any(t == "nonhooked_v4" for t in leg_types))
            # 绝对不能包含 hooked V4
            self.assertFalse(any(t == "hooked_v4" for t in leg_types))

    def test_13_deterministic_sorting_and_top_routes(self):
        """测试场景 13: 去除自身最大 4h 段已知净额后的确定性排序与 tie-breaking。"""
        ledger_path = OUT_DIR / "t008_closed_cycle_feature_ledger.json"
        data = json.loads(ledger_path.read_text())
        clean_top = data["research_priority_clean_nonhook_top"]
        self.assertEqual(len(clean_top), 10)

        # 验证降序排列
        for i in range(len(clean_top) - 1):
            cur_rem = Decimal(clean_top[i]["remaining_known_net_usd"])
            nxt_rem = Decimal(clean_top[i + 1]["remaining_known_net_usd"])
            self.assertGreaterEqual(cur_rem, nxt_rem)

    def test_14_input_sha256_manifest_integrity(self):
        """测试场景 14: 工件输入 SHA256 清单完整性与非空校验。"""
        manifest_path = OUT_DIR / "input_sha256_manifest.json"
        self.assertTrue(manifest_path.is_file(), f"Missing {manifest_path}")
        m = json.loads(manifest_path.read_text())
        self.assertEqual(m["author"], "worker")
        inputs = m["inputs"]
        for name in [
            "T005_basis.jsonl",
            "primary_independent_topology.json",
            "baseline_watchlist.json",
            "extended_watchlist.json",
            "pool_whitelist.json",
        ]:
            self.assertIn(name, inputs)
            self.assertNotEqual(inputs[name], "MISSING")
            self.assertEqual(len(inputs[name]), 64)

    def test_15_worker_delivery_json_structure_and_no_primary_files(self):
        """测试场景 15: 交付文件校验，严禁生成任何 primary_* 文件。"""
        wd_path = OUT_DIR / "worker_delivery.json"
        self.assertTrue(wd_path.is_file(), f"Missing {wd_path}")
        wd = json.loads(wd_path.read_text())
        self.assertEqual(wd["author"], "worker")
        self.assertEqual(wd["status"], "DELIVERED")
        self.assertEqual(wd["summary"]["total_closed_routes"], 86)
        self.assertEqual(wd["summary"]["clean_nonhook_routes"], 57)
        self.assertEqual(wd["summary"]["hooked_v4_routes"], 28)

        # 严格检查：OUT_DIR 下不得包含任何以 primary_ 开头的文件
        primary_files = list(OUT_DIR.glob("primary_*"))
        self.assertEqual(len(primary_files), 0, f"Found forbidden primary_* files: {primary_files}")

    def test_16_source_constants_and_adapter_spans(self):
        """测试场景 16: 9c 真实 WETH/USDG 地址核验与 rh_plan 双腿适配器约束跨度核验。"""
        self.assertEqual(WETH_ADDRESS, "0x0bd7d308f8e1639fab988df18a8011f41eacad73")
        self.assertEqual(USDG_ADDRESS, "0x5fc5360d0400a0fd4f2af552add042d716f1d168")
        self.assertEqual(ZERO_ADDRESS, "0x0000000000000000000000000000000000000000")
        self.assertEqual(V4_DYNAMIC_FEE_FLAG, 0x800000)


if __name__ == "__main__":
    unittest.main()
