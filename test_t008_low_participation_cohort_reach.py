#!/usr/bin/env python3
"""
test_t008_low_participation_cohort_reach.py:
T-008h 离线低参与度队列我方可达性独立审计单元测试套件。

遵循规范：
1. 无网络、无删除任何文件（不调用 unlink/rmtree/remove/rm/TemporaryDirectory cleanup；使用 mkdtemp 保留测试夹具）。
2. 包含 meaningful negative / duplicate / missing / hash conflict fixtures。
3. 验证判据变量拼装、能随数据翻转（证明无写死结论句）。
4. 验证退化判据隔离（DEGENERATE）。
5. 验证实际运行产物结构与 worker 作者标识。
"""

from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import tempfile
import unittest

from tools.chain_census.t008_low_participation_cohort_reach import (
    assemble_dynamic_verdict,
    audit_candidate_route_reachability,
    audit_pool_static_inventory,
    calc_file_sha256,
    calc_sha256,
    classify_route_structure,
    evaluate_tax_entry,
    format_tax_key,
    parse_leg_pool_id_abi,
    run_pipeline,
    DEFAULT_BASIS_PATH,
    DEFAULT_DIAGNOSTIC_COHORTS_PATH,
    DEFAULT_OUT_DIR,
    DEFAULT_PRIMARY_INDEPENDENT_COHORTS_PATH,
    DEFAULT_PRIMARY_SEED_STATIC_INVENTORY_PATH,
    DEFAULT_SHADOWINPUTS_DIR,
    STANDARD_UNISWAP_V3_FACTORY,
    V4_POOL_MANAGER_ADDRESS,
    ZERO_ADDRESS,
)


class TestT008LowParticipationCohortReach(unittest.TestCase):
    def setUp(self):
        # 遵循规则：外部 TMPDIR 下使用 mkdtemp，不自动删除，保留夹具供审计
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="t008_cohortreach_test_"))

    def test_abi_leg_parsing_and_dirty_bits(self):
        """测试 9c ABI 腿部解析：支持 20B/32B/96B/160B，拒绝高位脏位与非法长度。"""
        # 1. 20 字节标准地址
        addr_20 = "0x1111111111111111111111111111111111111111"
        self.assertEqual(parse_leg_pool_id_abi(addr_20), addr_20.lower())

        # 2. 32 字节 clean padding
        addr_32_clean = "0x" + "00" * 12 + "11" * 20
        self.assertEqual(parse_leg_pool_id_abi(addr_32_clean), addr_20.lower())

        # 3. 32 字节 dirty upper bits (负向测试)
        addr_32_dirty = "0x" + "01" * 12 + "11" * 20
        self.assertEqual(parse_leg_pool_id_abi(addr_32_dirty), "DIRTY_UPPER_BITS_V3")

        # 4. 96 字节 V2 clean (kind=2)
        v2_clean = "0x" + "00" * 24 + "0000000000000002" + "00" * 12 + "22" * 20 + "00" * 24 + "000000000000001e"
        self.assertEqual(parse_leg_pool_id_abi(v2_clean), "0x" + "22" * 20)

        # 5. 96 字节 V2 错误 kind (负向测试)
        v2_bad_kind = "0x" + "00" * 24 + "0000000000000001" + "00" * 12 + "22" * 20 + "00" * 24 + "000000000000001e"
        self.assertEqual(parse_leg_pool_id_abi(v2_bad_kind), "INVALID_V2_KIND")

        # 6. 非法长度 (负向测试)
        self.assertTrue(parse_leg_pool_id_abi("0x1234").startswith("UNSUPPORTED_LEG_LEN_"))

        # 7. strict_parse_bool 单元测试
        from tools.chain_census.t008_low_participation_cohort_reach import strict_parse_bool
        self.assertFalse(strict_parse_bool("false"))
        self.assertFalse(strict_parse_bool("0"))
        self.assertFalse(strict_parse_bool("no"))
        self.assertTrue(strict_parse_bool("true"))
        self.assertTrue(strict_parse_bool("1"))
        self.assertTrue(strict_parse_bool("yes"))
        self.assertFalse(strict_parse_bool("invalid_string", default=False))

    def test_tax_evaluation_logic(self):
        """测试税率判定逻辑：严格匹配 9c 规则，覆盖 KNOWN_CLEAR, NONZERO, STALE, UNKNOWN 及反例。"""
        now = datetime(2026, 10, 8, 12, 0, 0, tzinfo=timezone.utc)

        # 1. KNOWN_CLEAR (fresh, status OK, deficit 0.0)
        entry_clear = {
            "status": "OK",
            "deficit_bps": 0.0,
            "rule_version": 1,
            "probed_at_utc": "2026-10-08T10:00:00+00:00",
        }
        res = evaluate_tax_entry(entry_clear, now)
        self.assertEqual(res["status"], "KNOWN_CLEAR")
        self.assertEqual(res["deficit_bps"], "0.0")

        # 2. eval_utc 为 None 时，严禁判定为 KNOWN_CLEAR (反例测试)
        res_none_eval = evaluate_tax_entry(entry_clear, None)
        self.assertEqual(res_none_eval["status"], "UNKNOWN")
        self.assertEqual(res_none_eval["detail"], "eval_utc_none_cannot_verify_freshness")

        # 3. NONZERO (有税损，正赤字)
        entry_nonzero = {
            "status": "OK",
            "deficit_bps": 25.5,
            "rule_version": 1,
            "probed_at_utc": "2026-10-08T10:00:00+00:00",
        }
        res = evaluate_tax_entry(entry_nonzero, now)
        self.assertEqual(res["status"], "NONZERO")
        self.assertEqual(res["deficit_bps"], "25.5")

        # 4. 负 deficit (例如含 refund 或增溢) 遵循 9c 源码 number.abs() > 0.0，判定为 NONZERO，不直接 clear (反例测试)
        entry_negative = {
            "status": "OK",
            "deficit_bps": -5.0,
            "rule_version": 1,
            "probed_at_utc": "2026-10-08T10:00:00+00:00",
        }
        res_neg = evaluate_tax_entry(entry_negative, now)
        self.assertEqual(res_neg["status"], "NONZERO")
        self.assertIn("negative_deficit_refund", res_neg["detail"])

        # 5. 非有限数 (NaN, Inf) 及布尔值防守拒绝 (反例测试)
        entry_nan = {"status": "OK", "deficit_bps": float("nan"), "rule_version": 1, "probed_at_utc": "2026-10-08T10:00:00+00:00"}
        self.assertEqual(evaluate_tax_entry(entry_nan, now)["status"], "UNKNOWN")
        entry_bool = {"status": "OK", "deficit_bps": False, "rule_version": 1, "probed_at_utc": "2026-10-08T10:00:00+00:00"}
        self.assertEqual(evaluate_tax_entry(entry_bool, now)["status"], "UNKNOWN")

        # 6. STALE (超过 24h TTL)
        entry_stale = {
            "status": "OK",
            "deficit_bps": 0.0,
            "rule_version": 1,
            "probed_at_utc": "2026-10-06T10:00:00+00:00",
        }
        res = evaluate_tax_entry(entry_stale, now)
        self.assertEqual(res["status"], "STALE")

        # 7. 未来时间戳为 STALE (反例测试)
        entry_future = {
            "status": "OK",
            "deficit_bps": 0.0,
            "rule_version": 1,
            "probed_at_utc": "2026-10-09T10:00:00+00:00",
        }
        res_fut = evaluate_tax_entry(entry_future, now)
        self.assertEqual(res_fut["status"], "STALE")
        self.assertIn("future_probe_timestamp", res_fut["detail"])

        # 8. UNKNOWN (缺少 entry 或 rule_version 不匹配)
        self.assertEqual(evaluate_tax_entry(None, now)["status"], "UNKNOWN")
        bad_version = {"status": "OK", "deficit_bps": 0.0, "rule_version": 2}
        self.assertEqual(evaluate_tax_entry(bad_version, now)["status"], "UNKNOWN")

    def test_route_structure_classification(self):
        """测试路线结构分类：严格区分 2legs_samepair 与 3plus_legs，方向默认为 UNKNOWN。"""
        # 2-leg spatial arbitrage
        p2 = ["0xpoolA", "0xpoolB"]
        t2 = ["0xtoken0", "0xtoken1"]
        c2 = classify_route_structure(p2, t2)
        self.assertEqual(c2["group_type"], "2legs_samepair")
        self.assertIn("DIRECTION_UNKNOWN", c2["direction_proof"])

        # 3-leg multi-pool projection
        p3 = ["0xpoolA", "0xpoolB", "0xpoolC"]
        t3 = ["0xtoken0", "0xtoken1", "0xtoken2"]
        c3 = classify_route_structure(p3, t3)
        self.assertEqual(c3["group_type"], "3plus_legs")
        self.assertIn("DIRECTION_UNKNOWN", c3["direction_proof"])

        # 4-leg multi-hop
        p4 = ["0xpoolA", "0xpoolB", "0xpoolC", "0xpoolD"]
        t4 = ["0xtoken0", "0xtoken1", "0xtoken2", "0xtoken3"]
        c4 = classify_route_structure(p4, t4)
        self.assertEqual(c4["group_type"], "3plus_legs")

    def test_custom_factory_not_asserted_not_executable(self):
        """测试未认证工厂准则：仅标记 SOURCE_IDENTITY_UNVERIFIED，不得判定为 NOT_EXECUTABLE。"""
        bw = {
            "0xpoolcustom": {
                "token0": "0xt0",
                "token1": "0xt1",
                "venue": "other_v3_factory_0x5481864d",
                "factory": "0x5481864ddd46a2d798df0925c23b7846e776e5e3",
                "fee": 3000,
                "is_v3": True,
                "is_v4": False,
            }
        }
        cfg = {"allow_hooked_v4": False, "allow_algebra": False}
        res = audit_pool_static_inventory(
            "0xpoolcustom", bw, {}, {"0xpoolcustom"}, {}, cfg, None
        )
        self.assertEqual(res["source_identity_status"], "SOURCE_IDENTITY_UNVERIFIED")
        # 确认未被误加 NOT_EXECUTABLE 判据
        self.assertNotIn("NOT_EXECUTABLE", res["barriers"])

    def test_hooked_pool_predicate_restriction(self):
        """测试 Hook 源码谓词限制：当 allow_hooked_v4=false 时，带 Hook 池严格触发谓词阻碍。"""
        bw = {
            "0xpoolhooked": {
                "token0": "0xt0",
                "token1": "0xt1",
                "venue": "uniswap_v4",
                "hooks": "0x06a889870c8f83640d6816319f72e2aa579b6080",
                "fee": 3000,
                "is_v3": False,
                "is_v4": True,
            }
        }
        cfg_restricted = {"allow_hooked_v4": False, "allow_algebra": False}
        res_restricted = audit_pool_static_inventory(
            "0xpoolhooked", bw, {}, {"0xpoolhooked"}, {}, cfg_restricted, None
        )
        self.assertIn("BARRIER_HOOKED_V4_RESTRICTED", res_restricted["barriers"])

        # 反向测试：若配置允许，则该谓词解除
        cfg_allowed = {"allow_hooked_v4": True, "allow_algebra": False}
        res_allowed = audit_pool_static_inventory(
            "0xpoolhooked", bw, {}, {"0xpoolhooked"}, {}, cfg_allowed, None
        )
        self.assertNotIn("BARRIER_HOOKED_V4_RESTRICTED", res_allowed["barriers"])

    def test_actual_pair_closure_verification(self):
        """测试实际 pairclosure 闭合核验：两池必须在 metadata 中实际交易同代币对才能 NORMALIZED_FORMAT_MATCH。"""
        pools_inv = {
            "0xpoola": {
                "metadata_present": True,
                "metadata": {"token0": "0xt0", "token1": "0xt1"},
                "whitelist_present": True,
                "barriers": [],
                "source_identity_status": "VERIFIED",
                "tax_evaluations": [],
            },
            "0xpoolb_match": {
                "metadata_present": True,
                "metadata": {"token0": "0xt1", "token1": "0xt0"},
                "whitelist_present": True,
                "barriers": [],
                "source_identity_status": "VERIFIED",
                "tax_evaluations": [],
            },
            "0xpoolc_mismatch": {
                "metadata_present": True,
                "metadata": {"token0": "0xt0", "token1": "0xt2"},
                "whitelist_present": True,
                "barriers": [],
                "source_identity_status": "VERIFIED",
                "tax_evaluations": [],
            },
        }
        plan_cfg = {"quote_tokens": {"0xt0": {}}}

        # 匹配闭合用例
        route_match = {"route_id": "r_match", "pools": ["0xpoola", "0xpoolb_match"], "tokens": ["0xt0", "0xt1"]}
        res_match = audit_candidate_route_reachability(route_match, pools_inv, plan_cfg)
        self.assertTrue(res_match["pair_closure_verified"])
        self.assertTrue(res_match["normalized_format_match"])

        # 代币对不闭合反例 (虽为 2 池 2 代币，但 poolC 实际涉及代币不同)
        route_mismatch = {"route_id": "r_mismatch", "pools": ["0xpoola", "0xpoolc_mismatch"], "tokens": ["0xt0", "0xt1"]}
        res_mismatch = audit_candidate_route_reachability(route_mismatch, pools_inv, plan_cfg)
        self.assertFalse(res_mismatch["pair_closure_verified"])
        self.assertFalse(res_mismatch["normalized_format_match"])
        self.assertIn("BARRIER_METADATA_PAIR_CLOSURE_MISMATCH", res_mismatch["source_predicate_barriers"])

    def test_token_base_tax_unknown_not_confirmed_barrier(self):
        """测试税门控：tokenBase 方向未知时源税障碍为 UNKNOWN，不误报为确认的 source predicate barrier。"""
        pools_inv = {
            "0xpoola": {
                "metadata_present": True,
                "metadata": {"token0": "0xt0", "token1": "0xt1"},
                "whitelist_present": True,
                "barriers": [],
                "source_identity_status": "VERIFIED",
                "tax_evaluations": [{"key": "0xt1|V3_POOL|0xpoola", "eval": {"status": "UNKNOWN"}}],
            },
            "0xpoolb": {
                "metadata_present": True,
                "metadata": {"token0": "0xt0", "token1": "0xt1"},
                "whitelist_present": True,
                "barriers": [],
                "source_identity_status": "VERIFIED",
                "tax_evaluations": [],
            },
        }
        plan_cfg = {"quote_tokens": {"0xt0": {}}, "require_base_tax_clear": True}
        route = {"route_id": "r_tax", "pools": ["0xpoola", "0xpoolb"], "tokens": ["0xt0", "0xt1"]}
        res = audit_candidate_route_reachability(route, pools_inv, plan_cfg)
        self.assertEqual(res["tax_gate_verdict"], "TAX_GATE_UNKNOWN_DIRECTION_UNPROVED")
        # 确认未将税率未知错误加为确认的源码障碍
        self.assertNotIn("BARRIER_TAX_NOT_KNOWN_CLEAR", res["source_predicate_barriers"])

    def test_dynamic_verdict_assembly_flips_with_data(self):
        """测试结论句随判据变量动态拼装并随数据翻转（证明非写死字符串）。"""
        v1 = assemble_dynamic_verdict(
            total_routes=10,
            two_leg_count=10,
            three_plus_count=0,
            barrier_routes_count=0,
            unverified_factory_routes_count=0,
            missing_meta_routes_count=0,
            retention_ratio=Decimal("0.8500"),
            degen_routes_count=1,
        )
        self.assertIn("10 routes are 2-leg spatial arbitrage", v1)
        self.assertIn("retention ratio is 0.8500", v1)
        self.assertNotIn("BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS", v1)

        # 翻转数据：出现 3+ legs
        v2 = assemble_dynamic_verdict(
            total_routes=10,
            two_leg_count=2,
            three_plus_count=8,
            barrier_routes_count=8,
            unverified_factory_routes_count=4,
            missing_meta_routes_count=2,
            retention_ratio=Decimal("0.1200"),
            degen_routes_count=8,
        )
        self.assertIn("8 routes are stored multi-pool projections", v2)
        self.assertIn("8/10 routes encounter confirmed adapter structural barrier", v2)
        self.assertIn("retention ratio is 0.1200", v2)
        self.assertIn("Degenerate segment routes (n<5 in all observation bins) count is 8/10", v2)
        self.assertNotEqual(v1, v2)

    def test_full_pipeline_output_conservation_and_artifacts(self):
        """测试真实只读数据全量流水线运行：完全守恒 13/24/178 队列与工件签名。"""
        out_test_dir = self.tmp_dir / "out"
        res = run_pipeline(
            basis_path=DEFAULT_BASIS_PATH,
            primary_independent_cohorts_path=DEFAULT_PRIMARY_INDEPENDENT_COHORTS_PATH,
            diagnostic_cohorts_path=DEFAULT_DIAGNOSTIC_COHORTS_PATH,
            shadowinputs_dir=DEFAULT_SHADOWINPUTS_DIR,
            primary_seed_inventory_path=DEFAULT_PRIMARY_SEED_STATIC_INVENTORY_PATH,
            out_dir=out_test_dir,
        )

        # 1. 验证 13/24/178 队列数量与金额完全精确匹配
        c1 = res["cohorts"]["cohort_from_le_1"]
        self.assertEqual(c1["matched_route_count"], 13)
        self.assertEqual(c1["total_cohort_tx_count"], 92)
        self.assertEqual(c1["total_cohort_known_net_usd"], "21.3110390708578921520")
        self.assertEqual(c1["total_cohort_unknown_net_count"], 0)

        c2 = res["cohorts"]["cohort_from_le_2"]
        self.assertEqual(c2["matched_route_count"], 24)
        self.assertEqual(c2["total_cohort_tx_count"], 203)
        self.assertEqual(c2["total_cohort_known_net_usd"], "21.84636608088320361263")
        self.assertEqual(c2["total_cohort_unknown_net_count"], 46)

        c5 = res["cohorts"]["cohort_from_le_5"]
        self.assertEqual(c5["matched_route_count"], 178)
        self.assertEqual(c5["total_cohort_tx_count"], 1244)
        self.assertEqual(c5["total_cohort_known_net_usd"], "86.88795676493627767041")
        self.assertEqual(c5["total_cohort_unknown_net_count"], 56)

        # 2. 验证 Top 20 候选组已排序且不为空
        top20 = res["top20_prioritized_candidate_groups"]
        self.assertEqual(len(top20), 20)
        self.assertEqual(top20[0]["rank"], 1)
        # 第一名是 13.764149... USD 的 3 池三角套利路线
        self.assertEqual(top20[0]["pool_count"], 3)
        self.assertEqual(top20[0]["group_type"], "3plus_legs")
        self.assertIn("BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS", top20[0]["source_predicate_barriers"])

        # 3. 验证工件存在性与 worker 署名
        delivery_file = out_test_dir / "worker_delivery.json"
        self.assertTrue(delivery_file.is_file())
        deliv = json.loads(delivery_file.read_text())
        self.assertEqual(deliv["author"], "worker")
        self.assertEqual(deliv["status"], "DELIVERED")

        counter_file = out_test_dir / "T008_counterexamples.json"
        self.assertTrue(counter_file.is_file())
        counters = json.loads(counter_file.read_text())
        self.assertEqual(counters["author"], "worker")
        self.assertEqual(counters["counterexample_4_duplicate_route_hash"]["duplicate_hash_conflicts"], 0)
        self.assertEqual(counters["counterexample_5_unknown_net_transactions"]["unknown_net_counts"]["cohort_from_le_5"], 56)
        # 验证反例 6 动态缺失池数量严格等于实际计算的 61
        self.assertEqual(counters["counterexample_6_metadata_missing"]["missing_metadata_pools_count"], 61)


if __name__ == "__main__":
    unittest.main()

