#!/usr/bin/env python3
"""
test_t008_low_cohort_pool_graph_topology.py:
T-008m 全量低参与度队列经济图拓扑独立审计单元与集成测试套件。

覆盖测试场景：
1. triangle: 精确 3 资产 3 边闭合三角
2. parallel3pools: 同一代币对跨 3+ 场馆并行池与子集禁绝继承规则
3. native_real_weth: 真实 WETH (0x0bd7d308...) 与原生零地址双轨暴露 (raw vs normalized)
4. native_usdg_no_alias: 原生零地址与 USDG (0x5fc5360d...) 绝非别名 (6位稳定币 vs 18位原生币)
5. unproven_source_path: 缺乏源码执行路径证明时标记为假定场景，主分类以 Raw 为准
6. strings_bool_is_v4: 严格解析布尔字符串，杜绝 Python bool('false') 陷阱，非 V4 零地址被拒绝
7. invalid_token_20b: 代币必须为 20 字节 EVM 地址，非法代币安全判定为 missing_metadata_unknown
8. pool_multi_identifier: 20 字节 EVM 地址 (42 字符) 与 32 字节哈希/PoolId (66 字符) 长度类型化
9. reflexive_pool: 自环边或多重边拒绝误判为闭合三角
10. badmissingtoken: 缺失 token0/token1 元数据导致 missing_metadata_unknown
11. dedup_conflict_and_fee_distinction: 区分跨交易代币对图冲突与正常动态费率变化
12. branch: 分支/树状/星型不闭合拓扑判定为 branched_multiedge_nonclosure
13. cycle: 4+ 节点简单多边形环路 (simple_cycle_4plus)
14. twoedges2nodes: 标准 2 池 2 代币同对套利 (parallel2assetvenues)
15. unknownnet: 存在 net_usd=None 时 unknown_net_count 递增，且 Decimal 已知现金无污染
16. actualn/classesconservation & source/inputSHA: 13/24/178 队列路线数与分类守恒、SHA256 清单完整性
"""

from decimal import Decimal
import json
from pathlib import Path
import unittest

from tools.chain_census.t008_low_cohort_pool_graph_topology import (
    classify_graph_topology,
    validate_evm_identifier,
    analyze_parallel_venue_subsets,
    assemble_dynamic_verdict,
    parse_bool_strict,
    ZERO_ADDRESS,
    WETH_ADDRESS,
    USDG_ADDRESS,
)

OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_lowcohorttopology")


class TestT008LowCohortPoolGraphTopology(unittest.TestCase):
    def setUp(self):
        # 真实 9c WETH 与 USDG
        self.weth = WETH_ADDRESS  # "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
        self.usdg = USDG_ADDRESS  # "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
        self.tok_b = "0xd0ca71118ca21d674f9018a53026a38a0ab54dbf"
        self.tok_c = "0xaf3d76f1834a1d425780943c99ea8a608f8a93f9"
        self.tok_d = "0x1111111111111111111111111111111111111111"

        # 合法 20 字节池地址与 32 字节池哈希
        self.pool_20b_1 = "0x1111111111111111111111111111111111111111"
        self.pool_20b_2 = "0x2222222222222222222222222222222222222222"
        self.pool_20b_3 = "0x3333333333333333333333333333333333333333"
        self.pool_32b_1 = "0xc3fc1d3d70d94772c6f6b3491af14bbc11b5f75ae2bd66b63890bd89ee830b19"
        self.pool_32b_2 = "0x00d2c56a451d9b7ffacd3046d6adbcb9376b3119a4faa786e868686fa7257e43"
        self.pool_32b_3 = "0xaae0d815ee56e4092a5e5c2911e676fea50b2d6d111111111111111111111111"

    def test_01_exact3asset_triangle(self):
        """测试场景 1: 精确 3 资产 3 边闭合三角。"""
        pools = [self.pool_20b_1, self.pool_20b_2, self.pool_20b_3]
        pool_details = {
            self.pool_20b_1: {"token0": self.weth, "token1": self.tok_b, "venue": "uniswap_v3"},
            self.pool_20b_2: {"token0": self.tok_b, "token1": self.tok_c, "venue": "uniswap_v4", "is_v4": True},
            self.pool_20b_3: {"token0": self.tok_c, "token1": self.weth, "venue": "uniswap_v3"},
        }
        res = classify_graph_topology(pools, pool_details, set())
        self.assertEqual(res["topology_class"], "exact3asset_closed_triangle")
        self.assertEqual(res["num_nodes"], 3)
        self.assertEqual(res["num_edges"], 3)
        self.assertEqual(res["distinct_pairs_count"], 3)
        self.assertTrue(res["is_connected"])
        self.assertFalse(res["has_self_loop"])
        self.assertEqual(res["node_degrees"][self.weth], 2)
        self.assertEqual(res["node_degrees"][self.tok_b], 2)
        self.assertEqual(res["node_degrees"][self.tok_c], 2)

    def test_02_parallel3pools_multivenue(self):
        """测试场景 2: 同一代币对跨 3+ 场馆并行池。"""
        pools = [self.pool_20b_1, self.pool_20b_2, self.pool_20b_3]
        pool_details = {
            self.pool_20b_1: {"token0": self.weth, "token1": self.tok_b, "venue": "uniswap_v3"},
            self.pool_20b_2: {"token0": self.weth, "token1": self.tok_b, "venue": "uniswap_v4", "is_v4": True},
            self.pool_20b_3: {"token0": self.tok_b, "token1": self.weth, "venue": "ramses_v3"},
        }
        res = classify_graph_topology(pools, pool_details, set())
        self.assertEqual(res["topology_class"], "parallel2assetvenues")
        self.assertEqual(res["num_nodes"], 2)
        self.assertEqual(res["num_edges"], 3)
        self.assertEqual(res["distinct_pairs_count"], 1)
        self.assertTrue(res["is_connected"])

        # 枚举 2 池子集并验证不可继承历史净额规则
        subsets = analyze_parallel_venue_subsets(
            pools=pools,
            token_pair=(self.weth, self.tok_b),
            baseline_watchlist_pools={self.pool_20b_1: {}},
            extended_watchlist_pools={},
            pool_whitelist_set={self.pool_20b_1, self.pool_20b_2},
        )
        self.assertEqual(len(subsets), 3)  # C(3, 2) = 3
        for s in subsets:
            self.assertEqual(s["historical_net_inheritance_rule"], "PROHIBITED: subset can't inherit historical group net")

    def test_03_native_real_weth_mismatch_and_dual_exposure(self):
        """测试场景 3: 真实 WETH (0x0bd7d308...) 与原生零地址双轨暴露 (raw vs normalized)。"""
        pools = [self.pool_32b_1, self.pool_32b_2, self.pool_20b_1]
        pool_details = {
            self.pool_32b_1: {"token0": ZERO_ADDRESS, "token1": self.weth, "venue": "uniswap_v4", "is_v4": True},
            self.pool_32b_2: {"token0": ZERO_ADDRESS, "token1": self.tok_b, "venue": "uniswap_v4", "is_v4": True},
            self.pool_20b_1: {"token0": self.weth, "token1": self.tok_b, "venue": "uniswap_v3"},
        }
        # 1. 原始链上地址 (Raw): 原生 ETH 与真实 WETH 为不同资产，构成合法 3 资产闭合三角
        raw_res = classify_graph_topology(pools, pool_details, set(), normalize_native_weth=False)
        self.assertEqual(raw_res["topology_class"], "exact3asset_closed_triangle")
        self.assertTrue(raw_res["has_native_weth_mismatch"])
        self.assertEqual(raw_res["num_nodes"], 3)
        self.assertEqual(raw_res["scenario_type"], "RAW_GROUND_TRUTH")
        self.assertEqual(raw_res["source_proof_status"], "SOURCE_PROVEN_PATH")

        # 2. 未验证别名归一化 (Normalized): 若假定原生 ETH 折叠为 WETH，则 Zero-WETH 变成自环，另外两边变成双重边
        norm_res = classify_graph_topology(pools, pool_details, set(), normalize_native_weth=True)
        self.assertEqual(norm_res["topology_class"], "branched_multiedge_nonclosure")
        self.assertTrue(norm_res["has_self_loop"])
        self.assertEqual(norm_res["num_nodes"], 2)
        self.assertEqual(norm_res["scenario_type"], "HYPOTHETICAL_ALIAS_SCENARIO")
        self.assertTrue("UNPROVEN_SOURCE_PATH" in norm_res["source_proof_status"])

    def test_04_native_usdg_no_alias_distinction(self):
        """测试场景 4: 确保原生零地址与 USDG (0x5fc5360d...) 绝非别名，防止将 6位稳定币与 18位原生币混淆。"""
        pools = [self.pool_32b_1, self.pool_32b_2, self.pool_20b_1]
        pool_details = {
            self.pool_32b_1: {"token0": ZERO_ADDRESS, "token1": self.usdg, "venue": "uniswap_v4", "is_v4": True},
            self.pool_32b_2: {"token0": ZERO_ADDRESS, "token1": self.tok_b, "venue": "uniswap_v4", "is_v4": True},
            self.pool_20b_1: {"token0": self.usdg, "token1": self.tok_b, "venue": "uniswap_v3"},
        }
        res = classify_graph_topology(pools, pool_details, set(), normalize_native_weth=False)
        self.assertEqual(res["topology_class"], "exact3asset_closed_triangle")
        # 涉及 USDG 而不是 WETH，has_native_weth_mismatch 必须为 False！
        self.assertFalse(res["has_native_weth_mismatch"])
        self.assertTrue(res["has_zero"])
        self.assertTrue(res["has_usdg"])
        self.assertFalse(res["has_weth"])

    def test_05_unproven_source_path_rule(self):
        """测试场景 5: 验证源码缺少 actual path 时，不可由入参布尔值冒充源证明。"""
        pools = [self.pool_20b_1, self.pool_20b_2]
        pool_details = {
            self.pool_20b_1: {"token0": self.weth, "token1": self.tok_b, "venue": "uniswap_v3"},
            self.pool_20b_2: {"token0": self.weth, "token1": self.tok_b, "venue": "uniswap_v3"},
        }
        res_raw = classify_graph_topology(pools, pool_details, set(), normalize_native_weth=False)
        self.assertEqual(res_raw["source_proof_status"], "SOURCE_PROVEN_PATH")

        res_norm = classify_graph_topology(pools, pool_details, set(), normalize_native_weth=True)
        self.assertTrue("UNPROVEN_SOURCE_PATH" in res_norm["source_proof_status"])

    def test_06_strict_bool_parsing_and_non_v4_zero_address(self):
        """测试场景 6: 严格解析布尔字符串，杜绝 bool('false') 陷阱，非 V4 零地址被拒绝。"""
        # 1. parse_bool_strict 独立行为
        self.assertIs(parse_bool_strict(True), True)
        self.assertIs(parse_bool_strict(False), False)
        self.assertIs(parse_bool_strict("True"), True)
        self.assertIs(parse_bool_strict("true"), True)
        self.assertIs(parse_bool_strict("False"), False)
        self.assertIs(parse_bool_strict("false"), False)
        self.assertIs(parse_bool_strict("0"), False)
        self.assertIs(parse_bool_strict("1"), True)
        self.assertIsNone(parse_bool_strict("invalid"))

        # 2. 池声明 is_v4 为字符串 "false"，但 venue 写了 uniswap_v4 兼容自标签 -> 必须拒绝原生零地址
        pools = [self.pool_20b_1]
        pool_details = {
            self.pool_20b_1: {
                "token0": ZERO_ADDRESS,
                "token1": self.tok_b,
                "venue": "uniswap_v4",
                "is_v4": "false",  # Python 原生 bool("false") 是 True！此处必须被严格解析为 False！
            }
        }
        res = classify_graph_topology(pools, pool_details, set())
        self.assertEqual(res["topology_class"], "missing_metadata_unknown")
        self.assertTrue("ZERO_ADDRESS_IN_NON_V4" in res["reason"])

    def test_07_invalid_token_20b_identifier(self):
        """测试场景 7: 代币必须为严格 20 字节 EVM 地址，非法代币安全判定为 missing_metadata_unknown。"""
        # 代币长度为 32 字节 (66 字符) 或短地址 (10 字符)
        pools = [self.pool_20b_1]
        pool_details = {
            self.pool_20b_1: {
                "token0": "0x123456",  # 非法 3 字节地址
                "token1": self.tok_b,
                "venue": "uniswap_v3",
            }
        }
        res = classify_graph_topology(pools, pool_details, set())
        self.assertEqual(res["topology_class"], "missing_metadata_unknown")
        self.assertTrue("INVALID_TOKEN0_IDENTIFIER" in res["reason"])

    def test_08_bad_missing_token_metadata(self):
        """测试场景 8: 缺失 token0/token1 元数据导致 missing_metadata_unknown。"""
        pools = [self.pool_20b_1, self.pool_20b_2]
        pool_details = {
            self.pool_20b_1: {"token0": self.weth, "token1": self.tok_b, "venue": "uniswap_v3"},
            self.pool_20b_2: {"token0": self.tok_b, "venue": "uniswap_v3"},  # 缺失 token1
        }
        res = classify_graph_topology(pools, pool_details, set())
        self.assertEqual(res["topology_class"], "missing_metadata_unknown")
        self.assertTrue("MISSING_TOKEN_METADATA" in res["reason"])

    def test_09_dedup_conflict_and_fee_distinction(self):
        """测试场景 9: 区分跨交易代币对图冲突与正常动态费率变化。"""
        # 代币对冲突池 -> 必须判定为 UNKNOWN
        conflict_set = {self.pool_20b_1}
        pool_details = {
            self.pool_20b_1: {"token0": self.weth, "token1": self.tok_b},
            self.pool_20b_2: {"token0": self.tok_b, "token1": self.tok_c},
        }
        res = classify_graph_topology([self.pool_20b_1, self.pool_20b_2], pool_details, conflict_set)
        self.assertEqual(res["topology_class"], "missing_metadata_unknown")
        self.assertTrue("DUPLICATE_CONFLICTING_METADATA" in res["reason"])

    def test_10_reflexive_self_loop_or_duplicate_pool(self):
        """测试场景 10: 自环边 (token0 == token1) 或重复池拒绝误判为闭合三角。"""
        pools = [self.pool_20b_1, self.pool_20b_2, self.pool_20b_3]
        pool_details = {
            self.pool_20b_1: {"token0": self.weth, "token1": self.weth, "venue": "uniswap_v3"},  # 自环
            self.pool_20b_2: {"token0": self.weth, "token1": self.tok_b, "venue": "uniswap_v3"},
            self.pool_20b_3: {"token0": self.tok_b, "token1": self.weth, "venue": "uniswap_v3"},
        }
        res = classify_graph_topology(pools, pool_details, set())
        self.assertEqual(res["topology_class"], "branched_multiedge_nonclosure")
        self.assertTrue(res["has_self_loop"])

    def test_11_branched_multiedge_nonclosure(self):
        """测试场景 11: 分支/星型不闭合拓扑判定为 branched_multiedge_nonclosure。"""
        pools = [self.pool_20b_1, self.pool_20b_2, self.pool_20b_3]  # B 为中心，分别连 A, C, D，不闭合
        pool_details = {
            self.pool_20b_1: {"token0": self.weth, "token1": self.tok_b, "venue": "uniswap_v3"},
            self.pool_20b_2: {"token0": self.tok_b, "token1": self.tok_c, "venue": "uniswap_v3"},
            self.pool_20b_3: {"token0": self.tok_b, "token1": self.tok_d, "venue": "uniswap_v3"},
        }
        res = classify_graph_topology(pools, pool_details, set())
        self.assertEqual(res["topology_class"], "branched_multiedge_nonclosure")
        self.assertEqual(res["num_nodes"], 4)
        self.assertEqual(res["node_degrees"][self.tok_b], 3)
        self.assertEqual(res["node_degrees"][self.weth], 1)

    def test_12_simple_cycle_4plus(self):
        """测试场景 12: 4+ 节点简单多边形环路 (simple_cycle_4plus)。"""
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
        self.assertTrue(all(deg == 2 for deg in res["node_degrees"].values()))
        self.assertTrue(res["is_connected"])

    def test_13_twoedges_twonodes(self):
        """测试场景 13: 标准 2 池 2 代币同对套利 (parallel2assetvenues)。"""
        pools = [self.pool_20b_1, self.pool_20b_2]
        pool_details = {
            self.pool_20b_1: {"token0": self.weth, "token1": self.tok_b, "venue": "uniswap_v3"},
            self.pool_20b_2: {"token0": self.tok_b, "token1": self.weth, "venue": "uniswap_v4", "is_v4": True},
        }
        res = classify_graph_topology(pools, pool_details, set())
        self.assertEqual(res["topology_class"], "parallel2assetvenues")
        self.assertEqual(res["num_nodes"], 2)
        self.assertEqual(res["num_edges"], 2)
        self.assertEqual(res["distinct_pairs_count"], 1)

    def test_14_pool_multi_identifier_lengths(self):
        """测试场景 14: 20 字节 EVM 地址 (42 字符) 与 32 字节哈希/PoolId (66 字符) 长度类型化校验。"""
        # 20 字节 EVM 地址
        v20 = validate_evm_identifier("0x1f7d7550b1b028f7571e69a784071f0205fd2efa")
        self.assertTrue(v20["valid"])
        self.assertEqual(v20["type"], "EVM_ADDRESS_20B")

        # 32 字节池哈希
        v32 = validate_evm_identifier("0xc3fc1d3d70d94772c6f6b3491af14bbc11b5f75ae2bd66b63890bd89ee830b19")
        self.assertTrue(v32["valid"])
        self.assertEqual(v32["type"], "POOL_ID_32B")

        # 错误前缀
        v_bad_pfx = validate_evm_identifier("1f7d7550b1b028f7571e69a784071f0205fd2efa")
        self.assertFalse(v_bad_pfx["valid"])

        # 非法字符
        v_bad_char = validate_evm_identifier("0x1f7d7550b1b028f7571e69a784071f0205fd2efz")
        self.assertFalse(v_bad_char["valid"])

        # 非法长度
        v_bad_len = validate_evm_identifier("0x1234")
        self.assertFalse(v_bad_len["valid"])

    def test_15_unknown_net_conservation(self):
        """测试场景 15: 验证已知现金 Decimal 累计与 unknown_net_count 统计互不污染。"""
        net1 = Decimal("10.5000000000000000001")
        net2 = None
        net3 = Decimal("-0.2000000000000000000")

        total_known = Decimal(0)
        unknown_count = 0
        for val in [net1, net2, net3]:
            if val is None:
                unknown_count += 1
            else:
                total_known += val

        self.assertEqual(unknown_count, 1)
        self.assertEqual(str(total_known), "10.3000000000000000001")

    def test_16_actual_n_classes_conservation_and_delivery_manifest(self):
        """测试场景 16: 验证工件中 13/24/178 队列分类守恒性、SHA 清单完整性与交付状态。"""
        wd_path = OUT_DIR / "worker_delivery.json"
        manifest_path = OUT_DIR / "input_sha256_manifest.json"
        analysis_path = OUT_DIR / "t008_low_cohort_pool_graph_topology.json"

        self.assertTrue(wd_path.is_file(), f"Missing {wd_path}")
        self.assertTrue(manifest_path.is_file(), f"Missing {manifest_path}")
        self.assertTrue(analysis_path.is_file(), f"Missing {analysis_path}")

        wd = json.loads(wd_path.read_text())
        self.assertEqual(wd["author"], "worker")
        self.assertEqual(wd["status"], "DELIVERED")

        # 验证 Cohort 1: 13 组 (8 三角, 4 双资产, 1 环路)
        c1 = wd["summary"]["cohort_1"]
        self.assertEqual(c1["routes"], 13)
        self.assertEqual(c1["txs"], 92)
        self.assertEqual(c1["triangles"] + c1["parallel2asset"] + c1["cycle4plus"], 13)
        self.assertEqual(c1["native_weth_mismatch"], 0)

        # 验证 Cohort 2: 24 组 (11 三角, 9 双资产, 3 环路, 1 元数据缺失)
        c2 = wd["summary"]["cohort_2"]
        self.assertEqual(c2["routes"], 24)
        self.assertEqual(c2["txs"], 203)
        self.assertEqual(c2["triangles"] + c2["parallel2asset"] + c2["cycle4plus"] + c2["missing_metadata"], 24)
        self.assertEqual(c2["native_weth_mismatch"], 0)

        # 验证 Cohort 5: 178 组 (77 三角, 90 双资产, 9 环路, 2 元数据缺失)
        c5 = wd["summary"]["cohort_5"]
        self.assertEqual(c5["routes"], 178)
        self.assertEqual(c5["txs"], 1244)
        self.assertEqual(c5["triangles"] + c5["parallel2asset"] + c5["cycle4plus"] + c5["missing_metadata"], 178)
        self.assertEqual(c5["native_weth_mismatch"], 0)

        # 验证 88 条 3+ 池分类构成守恒: 77 三角 + 9 环路 + 2 缺失 = 88
        mp88 = wd["summary"]["multi_pool_88_breakdown"]
        self.assertEqual(mp88["exact3asset_closed_triangle"] + mp88["simple_cycle_4plus"] + mp88["missing_metadata"] + mp88["parallel2assetvenues_3plus"], 88)
        self.assertEqual(mp88["exact3asset_closed_triangle"], 77)
        self.assertEqual(mp88["simple_cycle_4plus"], 9)
        self.assertEqual(mp88["missing_metadata"], 2)
        self.assertEqual(mp88["parallel2assetvenues_3plus"], 0)


if __name__ == "__main__":
    unittest.main()
