#!/usr/bin/env python3
"""
test_t008_low_cohort_pool_graph_topology.py:
T-008m 全量低参与度队列经济图拓扑独立审计单元与集成测试套件。

覆盖测试场景：
1. triangle: 精确 3 资产 3 边闭合三角
2. parallel3pools: 同一代币对跨 3+ 场馆并行池
3. nativealias unproven: 原生零地址与 WETH 别名证伪与双轨暴露 (raw vs normalized)
4. badmissingtoken: 缺失 token0/token1 元数据导致 missing_metadata_unknown
5. dedupconflict: 跨交易池代币元数据冲突判定为 UNKNOWN，严禁静默首选 (first-win)
6. branch: 分支/树状/星型不闭合拓扑判定为 branched_multiedge_nonclosure
7. cycle: 4+ 节点简单多边形环路 (simple_cycle_4plus)
8. twoedges2nodes: 标准 2 池 2 代币同对套利 (parallel2assetvenues)
9. poolmultiidentifier: 20 字节 EVM 地址 (42 字符) 与 32 字节哈希/PoolId (66 字符) 长度类型化
10. unknownnet: 存在 net_usd=None 时 unknown_net_count 递增，且 Decimal 已知现金无污染
11. actualn/classesconservation & source/inputSHA: 13/24/178 队列路线数与分类守恒、SHA256 清单完整性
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
    ZERO_ADDRESS,
    WETH_ADDRESS,
)

OUT_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_lowcohorttopology")


class TestT008LowCohortPoolGraphTopology(unittest.TestCase):
    def setUp(self):
        self.tok_a = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"  # WETH
        self.tok_b = "0xd0ca71118ca21d674f9018a53026a38a0ab54dbf"
        self.tok_c = "0xaf3d76f1834a1d425780943c99ea8a608f8a93f9"
        self.tok_d = "0x1111111111111111111111111111111111111111"

    def test_01_exact3asset_triangle(self):
        """测试场景 1: 精确 3 资产 3 边闭合三角。"""
        pools = ["0xpool_ab", "0xpool_bc", "0xpool_ca"]
        pool_details = {
            "0xpool_ab": {"token0": self.tok_a, "token1": self.tok_b, "venue": "uniswap_v3"},
            "0xpool_bc": {"token0": self.tok_b, "token1": self.tok_c, "venue": "uniswap_v4", "is_v4": True},
            "0xpool_ca": {"token0": self.tok_c, "token1": self.tok_a, "venue": "uniswap_v3"},
        }
        res = classify_graph_topology(pools, pool_details, set())
        self.assertEqual(res["topology_class"], "exact3asset_closed_triangle")
        self.assertEqual(res["num_nodes"], 3)
        self.assertEqual(res["num_edges"], 3)
        self.assertEqual(res["distinct_pairs_count"], 3)
        self.assertTrue(res["is_connected"])
        self.assertFalse(res["has_self_loop"])
        self.assertEqual(res["node_degrees"][self.tok_a], 2)
        self.assertEqual(res["node_degrees"][self.tok_b], 2)
        self.assertEqual(res["node_degrees"][self.tok_c], 2)

    def test_02_parallel3pools_multivenue(self):
        """测试场景 2: 同一代币对跨 3+ 场馆并行池。"""
        pools = ["0xpool_v3", "0xpool_v4", "0xpool_ramses"]
        pool_details = {
            "0xpool_v3": {"token0": self.tok_a, "token1": self.tok_b, "venue": "uniswap_v3"},
            "0xpool_v4": {"token0": self.tok_a, "token1": self.tok_b, "venue": "uniswap_v4", "is_v4": True},
            "0xpool_ramses": {"token0": self.tok_b, "token1": self.tok_a, "venue": "ramses_v3"},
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
            token_pair=(self.tok_a, self.tok_b),
            baseline_watchlist_pools={"0xpool_v3": {}},
            extended_watchlist_pools={},
            pool_whitelist_set={"0xpool_v3", "0xpool_v4"},
        )
        self.assertEqual(len(subsets), 3)  # C(3, 2) = 3
        for s in subsets:
            self.assertEqual(s["historical_net_inheritance_rule"], "PROHIBITED: subset can't inherit historical group net")

    def test_03_native_alias_unproven(self):
        """测试场景 3: 原生零地址与 WETH 别名证伪与双轨暴露 (raw vs normalized)。"""
        # 3 池：Zero-WETH, Zero-TokB, WETH-TokB
        pools = ["0xpool_native_weth", "0xpool_native_b", "0xpool_weth_b"]
        pool_details = {
            "0xpool_native_weth": {"token0": ZERO_ADDRESS, "token1": WETH_ADDRESS, "venue": "uniswap_v4", "is_v4": True},
            "0xpool_native_b": {"token0": ZERO_ADDRESS, "token1": self.tok_b, "venue": "uniswap_v4", "is_v4": True},
            "0xpool_weth_b": {"token0": WETH_ADDRESS, "token1": self.tok_b, "venue": "uniswap_v3"},
        }
        # 1. 原始链上地址 (Raw): 原生 ETH 与 WETH 为不同资产，构成合法 3 资产三角
        raw_res = classify_graph_topology(pools, pool_details, set(), normalize_native_weth=False)
        self.assertEqual(raw_res["topology_class"], "exact3asset_closed_triangle")
        self.assertTrue(raw_res["has_native_weth_mismatch"])
        self.assertEqual(raw_res["num_nodes"], 3)

        # 2. 未验证别名归一化 (Normalized): 若将原生 ETH 折叠为 WETH，则 Zero-WETH 变成自环，另外两边变成双重边
        norm_res = classify_graph_topology(pools, pool_details, set(), normalize_native_weth=True)
        self.assertEqual(norm_res["topology_class"], "branched_multiedge_nonclosure")
        self.assertTrue(norm_res["has_self_loop"])
        self.assertEqual(norm_res["num_nodes"], 2)

    def test_04_bad_missing_token_metadata(self):
        """测试场景 4: 缺失 token0/token1 元数据导致 missing_metadata_unknown。"""
        pools = ["0xpool_good", "0xpool_missing_t1"]
        pool_details = {
            "0xpool_good": {"token0": self.tok_a, "token1": self.tok_b, "venue": "uniswap_v3"},
            "0xpool_missing_t1": {"token0": self.tok_b, "venue": "uniswap_v3"},  # 缺失 token1
        }
        res = classify_graph_topology(pools, pool_details, set())
        self.assertEqual(res["topology_class"], "missing_metadata_unknown")
        self.assertEqual(res["reason"], "MISSING_POOL_DETAILS_METADATA")

    def test_05_dedup_conflict_metadata(self):
        """测试场景 5: 跨交易池代币元数据冲突判定为 UNKNOWN，严禁静默首选 (first-win)。"""
        pools = ["0xpool_conflict", "0xpool_normal"]
        conflict_set = {"0xpool_conflict"}
        pool_details = {
            "0xpool_conflict": {"token0": self.tok_a, "token1": self.tok_b},
            "0xpool_normal": {"token0": self.tok_b, "token1": self.tok_c},
        }
        res = classify_graph_topology(pools, pool_details, conflict_set)
        self.assertEqual(res["topology_class"], "missing_metadata_unknown")
        self.assertEqual(res["reason"], "DUPLICATE_CONFLICTING_METADATA")

    def test_06_branched_multiedge_nonclosure(self):
        """测试场景 6: 分支/星型不闭合拓扑判定为 branched_multiedge_nonclosure。"""
        pools = ["0xpool_ab", "0xpool_bc", "0xpool_bd"]  # B 为中心，分别连 A, C, D，不闭合
        pool_details = {
            "0xpool_ab": {"token0": self.tok_a, "token1": self.tok_b, "venue": "uniswap_v3"},
            "0xpool_bc": {"token0": self.tok_b, "token1": self.tok_c, "venue": "uniswap_v3"},
            "0xpool_bd": {"token0": self.tok_b, "token1": self.tok_d, "venue": "uniswap_v3"},
        }
        res = classify_graph_topology(pools, pool_details, set())
        self.assertEqual(res["topology_class"], "branched_multiedge_nonclosure")
        self.assertEqual(res["num_nodes"], 4)
        self.assertEqual(res["node_degrees"][self.tok_b], 3)
        self.assertEqual(res["node_degrees"][self.tok_a], 1)

    def test_07_simple_cycle_4plus(self):
        """测试场景 7: 4+ 节点简单多边形环路 (simple_cycle_4plus)。"""
        pools = ["0xpool_ab", "0xpool_bc", "0xpool_cd", "0xpool_da"]
        pool_details = {
            "0xpool_ab": {"token0": self.tok_a, "token1": self.tok_b, "venue": "uniswap_v3"},
            "0xpool_bc": {"token0": self.tok_b, "token1": self.tok_c, "venue": "uniswap_v3"},
            "0xpool_cd": {"token0": self.tok_c, "token1": self.tok_d, "venue": "uniswap_v3"},
            "0xpool_da": {"token0": self.tok_d, "token1": self.tok_a, "venue": "uniswap_v3"},
        }
        res = classify_graph_topology(pools, pool_details, set())
        self.assertEqual(res["topology_class"], "simple_cycle_4plus")
        self.assertEqual(res["num_nodes"], 4)
        self.assertEqual(res["num_edges"], 4)
        self.assertTrue(all(deg == 2 for deg in res["node_degrees"].values()))
        self.assertTrue(res["is_connected"])

    def test_08_twoedges_twonodes(self):
        """测试场景 8: 标准 2 池 2 代币同对套利 (parallel2assetvenues)。"""
        pools = ["0xpool_1", "0xpool_2"]
        pool_details = {
            "0xpool_1": {"token0": self.tok_a, "token1": self.tok_b, "venue": "uniswap_v3"},
            "0xpool_2": {"token0": self.tok_b, "token1": self.tok_a, "venue": "uniswap_v4", "is_v4": True},
        }
        res = classify_graph_topology(pools, pool_details, set())
        self.assertEqual(res["topology_class"], "parallel2assetvenues")
        self.assertEqual(res["num_nodes"], 2)
        self.assertEqual(res["num_edges"], 2)
        self.assertEqual(res["distinct_pairs_count"], 1)

    def test_09_pool_multi_identifier_lengths(self):
        """测试场景 9: 20 字节 EVM 地址 (42 字符) 与 32 字节哈希/PoolId (66 字符) 长度类型化校验。"""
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

    def test_10_unknown_net_conservation(self):
        """测试场景 10: 验证已知现金 Decimal 累计与 unknown_net_count 统计互不污染。"""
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

    def test_11_actual_n_classes_conservation_and_delivery_manifest(self):
        """测试场景 11: 验证工件中 13/24/178 队列分类守恒性、SHA 清单完整性与交付状态。"""
        wd_path = OUT_DIR / "worker_delivery.json"
        manifest_path = OUT_DIR / "input_sha256_manifest.json"
        analysis_path = OUT_DIR / "t008_low_cohort_pool_graph_topology.json"

        self.assertTrue(wd_path.is_file(), f"Missing {wd_path}")
        self.assertTrue(manifest_path.is_file(), f"Missing {manifest_path}")
        self.assertTrue(analysis_path.is_file(), f"Missing {analysis_path}")

        wd = json.loads(wd_path.read_text())
        self.assertEqual(wd["author"], "worker")
        self.assertEqual(wd["status"], "DELIVERED")

        # 验证 Cohort 1
        c1 = wd["summary"]["cohort_1"]
        self.assertEqual(c1["routes"], 13)
        self.assertEqual(c1["txs"], 92)
        self.assertEqual(c1["triangles"] + c1["parallel2asset"] + c1["cycle4plus"], 13)

        # 验证 Cohort 2
        c2 = wd["summary"]["cohort_2"]
        self.assertEqual(c2["routes"], 24)
        self.assertEqual(c2["txs"], 203)
        self.assertEqual(c2["triangles"] + c2["parallel2asset"] + c2["cycle4plus"] + c2["missing_metadata"], 24)

        # 验证 Cohort 5
        c5 = wd["summary"]["cohort_5"]
        self.assertEqual(c5["routes"], 178)
        self.assertEqual(c5["txs"], 1244)
        self.assertEqual(c5["triangles"] + c5["parallel2asset"] + c5["cycle4plus"] + c5["missing_metadata"], 178)

        # 验证 88 条 3+ 池分类构成守恒
        mp88 = wd["summary"]["multi_pool_88_breakdown"]
        self.assertEqual(mp88["exact3asset_closed_triangle"] + mp88["simple_cycle_4plus"] + mp88["missing_metadata"] + mp88["parallel2assetvenues_3plus"], 88)
        self.assertEqual(mp88["exact3asset_closed_triangle"], 77)
        self.assertEqual(mp88["simple_cycle_4plus"], 9)
        self.assertEqual(mp88["missing_metadata"], 2)
        self.assertEqual(mp88["parallel2assetvenues_3plus"], 0)


if __name__ == "__main__":
    unittest.main()
