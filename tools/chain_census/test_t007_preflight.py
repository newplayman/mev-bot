#!/usr/bin/env python3
"""
tools/chain_census/test_t007_preflight.py

单元测试套件：验证 t007_preflight.py 的集合运算、守恒性、元数据覆盖、
税率覆盖、路由拓扑条件与动态结论组装机制。
"""

import unittest
import os
import sys
import json
import tempfile

# 引入被测试模块
from tools.chain_census.t007_preflight import (
    compute_sha256,
    parse_and_normalize_pool_whitelist,
    parse_and_normalize_watchlist,
    compute_set_relations,
    evaluate_metadata_coverage,
    evaluate_tax_cache_coverage,
    analyze_route_construction_conditions,
    generate_dynamic_verdict,
    run_preflight_analysis
)


class TestT007Preflight(unittest.TestCase):

    def test_parse_and_normalize_pool_whitelist_valid_and_duplicates(self):
        # 包含重复与大写混合
        raw_pw = [
            "0x00131FFF4D3E1C2803DDC190264E028E6BBD35DF",
            "0x00131fff4d3e1c2803ddc190264e028e6bbd35df",  # 重复
            "0x000F9B9D0ABC961A3883C1BA9476E78DACF6DA67DE1629FE511CE132A8FCBC50", # V4 (66字符)
            "invalid_non_hex"  # 畸变
        ]
        res = parse_and_normalize_pool_whitelist(raw_pw)
        self.assertEqual(res["raw_count"], 4)
        self.assertEqual(res["unique_count"], 2)
        self.assertEqual(res["duplicate_count"], 1)
        self.assertEqual(res["malformed_count"], 1)
        self.assertEqual(res["v2_v3_count"], 1)
        self.assertEqual(res["v4_count"], 1)
        self.assertFalse(res["valid"])  # 因为有 malformed

    def test_parse_and_normalize_watchlist_valid(self):
        raw_wl = {
            "pools": {
                "0x00131fff4d3e1c2803ddc190264e028e6bbd35df": {"fee": 500},
                "0x000f9b9d0abc961a3883c1ba9476e78dacf6da67de1629fe511ce132a8fcbc50": {"fee": 3000}
            }
        }
        res = parse_and_normalize_watchlist(raw_wl)
        self.assertTrue(res["valid"])
        self.assertEqual(res["unique_count"], 2)
        self.assertEqual(res["v2_v3_count"], 1)
        self.assertEqual(res["v4_count"], 1)

    def test_compute_set_relations_conservation(self):
        pw_set = {"0xa", "0xb", "0xc", "0xd"}
        wl_set = {"0xb", "0xc", "0xe"}
        res = compute_set_relations(pw_set, wl_set)

        self.assertEqual(res["whitelist_count"], 4)
        self.assertEqual(res["watchlist_count"], 3)
        self.assertEqual(res["intersection_count"], 2)  # b, c
        self.assertEqual(res["complement_count"], 2)    # a, d
        self.assertEqual(res["watchlist_only_count"], 1) # e
        # 守恒律验证
        self.assertEqual(res["conservation_delta"], 0)
        self.assertTrue(res["is_conservative"])

    def test_evaluate_metadata_coverage_and_degeneracy(self):
        # 1. 正常子集
        comp = ["0xa", "0xb", "0xc"]
        candidates = {
            "0xa": {"token0": "0xt1", "token1": "0xt2"},
            "0xb": {"token0": "0xt3", "token1": "0xt4"}
        }
        res = evaluate_metadata_coverage(comp, candidates)
        self.assertEqual(res["complement_total"], 3)
        self.assertEqual(res["resolved_count"], 2)
        self.assertEqual(res["unresolved_count"], 1)
        self.assertAlmostEqual(res["coverage_fraction"], 2/3)
        self.assertFalse(res["is_degenerate"])

        # 2. 退化场景 (n=0)
        res_deg = evaluate_metadata_coverage([], candidates)
        self.assertTrue(res_deg["is_degenerate"])
        self.assertEqual(res_deg["coverage_fraction"], 0.0)

    def test_evaluate_tax_cache_coverage_cleared_and_refused(self):
        pools_meta = {
            "0xpool1": {"token0": "0xt0", "token1": "0xt1"},
            "0xpool2": {"token0": "0xt0", "token1": "0xt2_bad"},
            "0xpool3": {"token0": "0xt0", "token1": "0xt3_missing"}
        }
        tax_data = {
            "tax_results": {
                "0xt0": {"status": "OK", "buy_tax_bps": 0, "sell_tax_bps": 0},
                "0xt1": {"status": "OK", "buy_tax_bps": 0, "sell_tax_bps": 0},
                "0xt2_bad": {"status": "TAX_DETECTED", "buy_tax_bps": 500, "sell_tax_bps": 500}
            }
        }
        res = evaluate_tax_cache_coverage(pools_meta, tax_data, require_base_tax_clear=True)
        self.assertEqual(res["evaluated_pools_total"], 3)
        self.assertEqual(res["clear_pools_count"], 1)       # pool1
        self.assertEqual(res["tax_refused_pools_count"], 1) # pool2 (tax not cleared)
        self.assertEqual(res["missing_tax_pools_count"], 1) # pool3 (missing token)
        self.assertAlmostEqual(res["clear_ratio"], 1/3)
        self.assertFalse(res["is_degenerate"])

    def test_evaluate_tax_cache_coverage_degeneracy(self):
        # 空池字典应判定退化
        res = evaluate_tax_cache_coverage({}, {"tax_results": {}})
        self.assertTrue(res["is_degenerate"])
        self.assertEqual(res["evaluated_pools_total"], 0)

    def test_dynamic_verdict_flipping_logic(self):
        # 验证结论由判据变量拼装并可随数据翻转
        # 场景 A: 存在未解析池与完整文件
        conservation = {
            "is_conservative": True,
            "intersection_count": 100,
            "complement_count": 50,
            "whitelist_count": 150
        }
        metadata_cov = {
            "complement_total": 50,
            "unresolved_count": 20,
            "resolved_count": 30
        }
        tax_cov = {
            "is_degenerate": False,
            "clear_pools_count": 25,
            "evaluated_pools_total": 30,
            "clear_ratio": 25/30
        }
        file_checks = {
            "f1": {"exists": True},
            "f2": {"exists": True}
        }
        verdict = generate_dynamic_verdict(conservation, metadata_cov, tax_cov, file_checks)
        self.assertTrue(verdict["is_ready_for_baseline_shadow"])
        self.assertFalse(verdict["is_fully_resolved_for_all_expanded"])
        self.assertIn("未解析", verdict["verdict_summary"])
        self.assertIn("严格守恒", verdict["verdict_summary"])

        # 场景 B: 缺失文件时翻转为不可执行
        file_checks_bad = {"f1": {"exists": False}}
        verdict_bad = generate_dynamic_verdict(conservation, metadata_cov, tax_cov, file_checks_bad)
        self.assertFalse(verdict_bad["is_ready_for_baseline_shadow"])
        self.assertIn("输入文件缺失", verdict_bad["verdict_summary"])

    def test_end_to_end_preflight_on_actual_pulled_data(self):
        preflight_dir = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_shadow_expansion/preflight"
        if not os.path.isdir(preflight_dir):
            self.skipTest("Preflight artifacts directory not present")

        out_tmp = tempfile.mktemp(suffix=".json")
        try:
            res = run_preflight_analysis(preflight_dir, out_tmp)
            # 验证实际拉回的文件校验
            fc = res["files_verification"]
            self.assertTrue(fc["watchlist.json"]["exists"])
            self.assertTrue(fc["pool_whitelist.json"]["exists"])
            self.assertTrue(fc["plan_config.json"]["exists"])
            self.assertTrue(fc["tax_cache.json"]["exists"])

            # 验证实际 SHA256 与 T018 记录完全一致
            self.assertEqual(fc["watchlist.json"]["sha256"], "83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3")
            self.assertEqual(fc["pool_whitelist.json"]["sha256"], "73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308")
            self.assertEqual(fc["plan_config.json"]["sha256"], "bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba")
            self.assertEqual(fc["tax_cache.json"]["sha256"], "69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc")

            # 验证集合代数
            sa = res["set_algebra"]
            self.assertEqual(sa["whitelist_total"], 3674)
            self.assertEqual(sa["watchlist_total"], 3023)
            self.assertEqual(sa["intersection_count"], 2938)
            self.assertEqual(sa["complement_count"], 736)
            self.assertEqual(sa["watchlist_only_count"], 85)
            self.assertTrue(sa["is_conservative"])
            self.assertEqual(sa["conservation_delta"], 0)

            # 验证元数据解析
            mc = res["metadata_coverage"]
            self.assertEqual(mc["complement_total"], 736)
            self.assertEqual(mc["resolved_count"], 78)
            self.assertEqual(mc["unresolved_count"], 658)

            # 验证税率覆盖 (78 个候选池)
            tc = res["tax_coverage"]
            self.assertEqual(tc["evaluated_pools_total"], 78)
            self.assertGreaterEqual(tc["clear_pools_count"], 0)

            # 验证路由拓扑分析
            rt = res["route_topology"]
            self.assertEqual(len(rt["route_conditions"]), 4)

            # 验证动态结论有效组装
            verdict = res["dynamic_verdict"]
            self.assertTrue(verdict["is_ready_for_baseline_shadow"])
            self.assertFalse(verdict["is_fully_resolved_for_all_expanded"])
            self.assertIn("736", verdict["verdict_summary"])
            self.assertIn("658", verdict["verdict_summary"])
        finally:
            if os.path.exists(out_tmp):
                os.remove(out_tmp)


if __name__ == "__main__":
    unittest.main()
