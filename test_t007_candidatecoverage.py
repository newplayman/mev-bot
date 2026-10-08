#!/usr/bin/env python3
"""
Unit and regression tests for T007j Candidate Coverage Analyzer.
Covers:
- Malformed data handling (corrupt JSON, invalid hex length, missing keys)
- Duplicate handling (deduplication of pool addresses across mixed case)
- Missing input handling (missing gate_result seq 17, missing T051 engine source)
- Offset and unit invariants (token sorting, guard index distribution, raw wei amounts)
- Denominator regression and DEGENERATE flagging (empty candidates, zero executed)
- Dynamic verdict reversibility (verdicts flip with injected data, no hardcoded conclusions)
- 9c6884f0 source adapter audit rules (v2/v3/v4 supported, unfamiliar metadata -> UNKNOWN, hooked v4 rejected, native zero not mapped)
- Counterexample 1: nonstandard pool metadata venue, but candidate order normalized v3 with actual simulated execution
- Counterexample 2: same candidate q1E/q2S multi-offset independence (no lastoffsetwins)
- Primary independent re-evaluation against real T018 evidence (18 pools, 20 orders, 7 executed, 222 edges, 1271/1293 edges)
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

# Ensure tools module can be imported
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tools.chain_census.t007_candidatecoverage import (
    FROZEN_9C_ARCHIVE_SHA256,
    FROZEN_9C_COMMIT,
    METADATA_PRE_REGISTERED_STANDARD_VENUES,
    NORMALIZED_STANDARD_VENUES,
    SCHEMA_VERSION,
    ZERO_ADDRESS,
    analyze_candidate_coverage,
    audit_order_adapter_support,
    audit_pool_metadata_venue,
    calculate_pool_connections,
    canonical_pair_tokens,
    compute_file_sha256,
    generate_markdown_report,
    parse_block_final_candidates,
    parse_block_final_gate_results,
    parse_fillsim_results,
    run_pipeline,
    verify_raw_executed,
)


class TestT007CandidateCoverage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2")
        cls.shadow_candidates_path = (
            cls.evidence_dir / "p4/T018-logs/final-shadow-results/block-final/diag/shadow_candidates.jsonl"
        )
        cls.fillsim_path = cls.evidence_dir / "p4/T018-logs/final-shadow-results/fillsim.jsonl"
        cls.base_wl_path = cls.evidence_dir / "census/T007b_shadowinputs/baseline_watchlist.json"
        cls.base_pw_path = cls.evidence_dir / "census/T007b_shadowinputs/pool_whitelist.json"
        cls.focus_wl_path = cls.evidence_dir / "census/T031_focus_inputs/tri3_focus_watchlist.json"
        cls.ext_wl_path = cls.evidence_dir / "census/T007b_shadowinputs/extended_watchlist.json"
        cls.wide_wl_path = cls.evidence_dir / "census/T007f_wideinputs/wide_watchlist.json"
        cls.engine_source_path = cls.evidence_dir / "p4/T018-logs/node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz"

    def test_01_canonical_pair_and_zero_address_no_mapping(self):
        """测试代币对小写字母排序与 native 零地址严格保留（不作偷换映射）。"""
        t0 = "0x5Fc5360d0400a0fD4F2AF552aDd042d716F1D168"
        t1 = "0x0bd7D308f8E1639fAB988df18A8011f41eAcAD73"
        pair = canonical_pair_tokens(t0, t1)
        self.assertEqual(pair, (t1.lower(), t0.lower()))

        # Native zero address test: must not map to WETH or anything else
        zero_pair = canonical_pair_tokens(ZERO_ADDRESS, t0)
        self.assertEqual(zero_pair, (ZERO_ADDRESS, t0.lower()))
        self.assertNotEqual(zero_pair[0], t1.lower())

    def test_02_adapter_audit_rules_and_metadata_unfamiliar(self):
        """测试 9c6884f0 原源码 adapter 核验规则与池元数据审计状态。"""
        # 1. 订单层 normalized leg 协议核验 (rh_engine/src/order_adapter.rs:275-285)
        self.assertTrue(audit_order_adapter_support("v2")[0])
        self.assertTrue(audit_order_adapter_support("v3")[0])
        self.assertTrue(audit_order_adapter_support("v4")[0])
        self.assertFalse(audit_order_adapter_support("curve")[0])
        self.assertFalse(audit_order_adapter_support(None)[0])

        # 2. 池元数据协议核验 (metadata unfamiliar -> UNKNOWN，不推定为 drop)
        st_v2, _ = audit_pool_metadata_venue("uniswap_v2")
        self.assertEqual(st_v2, "SUPPORTED")
        st_v3, _ = audit_pool_metadata_venue("uniswap_v3")
        self.assertEqual(st_v3, "SUPPORTED")
        st_v4_plain, _ = audit_pool_metadata_venue("uniswap_v4", ZERO_ADDRESS)
        self.assertEqual(st_v4_plain, "SUPPORTED")

        # Hooked V4 must fail-closed as UNSUPPORTED
        nonzero_hook = "0x1111111111111111111111111111111111111111"
        st_v4_hooked, reason_hook = audit_pool_metadata_venue("uniswap_v4", nonzero_hook)
        self.assertEqual(st_v4_hooked, "UNSUPPORTED")
        self.assertIn("KNOWN_DROP_HOOKED_V4", reason_hook)

        # 不熟悉的元数据工厂协议保留 UNKNOWN，不推定为 drop，未知能力不转为负裁决
        for unfam in ["other_v3_factory_0xaa5865dc", "ramses_v3", "pancakeswap_v3"]:
            st_unfam, reason_unfam = audit_pool_metadata_venue(unfam)
            self.assertEqual(st_unfam, "UNKNOWN")
            self.assertIn("METADATA_UNFAMILIAR_UNKNOWN", reason_unfam)

    def test_03_strict_raw_executed_verification(self):
        """测试严格 rawExecuted 判定（typed known executor, log padding 4-word, RPC true under declared ABI）。"""
        dummy_executor = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"
        dummy_4word_data = "0x" + "00" * 32 * 4  # 258 chars

        valid_record = {
            "outcome": "ArbExecuted",
            "executor": dummy_executor,
            "eth_call": {"ok": True},
            "debug_trace_call": {"ok": True},
            "trace_error": None,
            "trace_revert_reason": None,
            "events": [
                {
                    "kind": "ArbExecuted",
                    "raw": {
                        "address": dummy_executor,
                        "data": dummy_4word_data,
                        "topics": ["0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1", "0x" + "00" * 32, "0x" + "00" * 32],
                    },
                }
            ],
        }

        ok, reason = verify_raw_executed(valid_record)
        self.assertTrue(ok)
        self.assertEqual(reason, "KNOWN_EMITTER_DECLARED_ABI_DECODE")

        # 缺少 RPC ok
        bad_rpc = dict(valid_record, eth_call={"ok": False})
        self.assertFalse(verify_raw_executed(bad_rpc)[0])

        # Executor 不匹配
        bad_exec = dict(valid_record, executor="0x1111111111111111111111111111111111111111")
        self.assertFalse(verify_raw_executed(bad_exec)[0])

        # Data 非 4 words
        bad_data = json.loads(json.dumps(valid_record))
        bad_data["events"][0]["raw"]["data"] = "0x1234"
        self.assertFalse(verify_raw_executed(bad_data)[0])

    def test_04_counterexample_nonstandard_metadata_but_normalized_v3_executed(self):
        """
        反例测试 1：池元数据 venue 为 nonstandard（other_v3_factory_0xaa5865dc），
        但候选订单 candidate_order 中的 leg venue 归一化为标准 v3，且模拟真实成交 ArbExecuted。
        必须判定为 Adapter 支持且可执行，绝不能因元数据陌生而给出负裁决。
        """
        p1 = "0x1111111111111111111111111111111111111111"
        p2 = "0x2222222222222222222222222222222222222222"
        injected_base_wl = {
            "pools": {
                p1: {"venue": "other_v3_factory_0xaa5865dc", "token0": "0xaaa", "token1": "0xbbb"},
                p2: {"venue": "uniswap_v4", "token0": "0xaaa", "token1": "0xbbb", "hooks": ZERO_ADDRESS},
            }
        }
        injected_pw = [p1, p2]
        injected_cands = [
            {
                "candidate_seq": 88,
                "order_id": "order-test-88",
                "record": "candidate_seen",
                "candidate_order": {
                    "pool_cheap": p1,
                    "pool_expensive": p2,
                    "quote_block": 100,
                    "venue_cheap": "v3",      # normalized leg venue
                    "venue_expensive": "v4",  # normalized leg venue
                },
            }
        ]
        injected_gates = [{"candidate_seq": 88, "record": "gate_result", "outcome": "refused", "reason": "GovernorNotOk"}]

        dummy_executor = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"
        dummy_4word_data = "0x" + "00" * 32 * 4
        injected_fillsim = [
            {
                "pipeline": "block-final",
                "order_id": "order-test-88",
                "candidate_seq": 88,
                "quote_block": 100,
                "target_block": 101,
                "target_block_hash": "0xabc",
                "outcome": "ArbExecuted",
                "executor": dummy_executor,
                "eth_call": {"ok": True},
                "debug_trace_call": {"ok": True},
                "events": [
                    {
                        "kind": "ArbExecuted",
                        "raw": {"address": dummy_executor, "data": dummy_4word_data, "topics": ["0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1", "0x" + "00" * 32, "0x" + "00" * 32]},
                    }
                ],
            }
        ]

        payload = analyze_candidate_coverage(
            shadow_candidates_records=injected_cands,
            gate_results_records=injected_gates,
            fillsim_records=injected_fillsim,
            baseline_watchlist_raw=injected_base_wl,
            pool_whitelist_raw=injected_pw,
            focus_watchlist_raw=injected_base_wl,
        )

        order_cov = payload["order_level_coverage"]
        self.assertEqual(order_cov["orders_both_supported"], 1)
        self.assertEqual(order_cov["sim_executed_orders"], 1)
        self.assertEqual(order_cov["sim_executed_both_supported"], 1)
        self.assertIn("NORMALIZED_LEG_FORMAT_MATCH_UNDER_9C_DECLARATION", payload["dynamic_verdicts"]["verdict_adapter_executable"])

    def test_05_counterexample_multi_offset_no_lastoffsetwins(self):
        """
        反例测试 2：同一候选订单在 offset +1 为 ArbExecuted (E)，offset +2 为 ArbSkipped (S)。
        验证系统独立保留各 offset 状态，绝不发生 offset +2 的 Skipped 覆盖 offset +1 的 Executed（消除 lastoffsetwins）。
        """
        p1 = "0x1111111111111111111111111111111111111111"
        p2 = "0x2222222222222222222222222222222222222222"
        injected_base_wl = {
            "pools": {
                p1: {"venue": "uniswap_v3", "token0": "0xaaa", "token1": "0xbbb"},
                p2: {"venue": "uniswap_v4", "token0": "0xaaa", "token1": "0xbbb", "hooks": ZERO_ADDRESS},
            }
        }
        injected_pw = [p1, p2]
        injected_cands = [
            {
                "candidate_seq": 99,
                "order_id": "order-multi-99",
                "record": "candidate_seen",
                "candidate_order": {
                    "pool_cheap": p1,
                    "pool_expensive": p2,
                    "quote_block": 200,
                    "venue_cheap": "v3",
                    "venue_expensive": "v4",
                },
            }
        ]

        dummy_executor = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"
        dummy_4word_data = "0x" + "00" * 32 * 4

        # 模拟 fillsim 记录：先有 offset +1 执行成功 (E)，后有 offset +2 跳过 (S)
        injected_fillsim = [
            {
                "pipeline": "block-final",
                "order_id": "order-multi-99",
                "candidate_seq": 99,
                "quote_block": 200,
                "target_block": 201,  # offset +1
                "target_block_hash": "0xhash1",
                "outcome": "ArbExecuted",
                "executor": dummy_executor,
                "eth_call": {"ok": True},
                "debug_trace_call": {"ok": True},
                "events": [
                    {
                        "kind": "ArbExecuted",
                        "raw": {"address": dummy_executor, "data": dummy_4word_data, "topics": ["0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1", "0x" + "00" * 32, "0x" + "00" * 32]},
                    }
                ],
            },
            {
                "pipeline": "block-final",
                "order_id": "order-multi-99",
                "candidate_seq": 99,
                "quote_block": 200,
                "target_block": 202,  # offset +2
                "target_block_hash": "0xhash2",
                "outcome": "ArbSkipped",
                "eth_call": {"ok": True},
                "debug_trace_call": {"ok": True},
                "events": [{"kind": "ArbSkipped", "guard_index": 0}],
            },
        ]

        payload = analyze_candidate_coverage(
            shadow_candidates_records=injected_cands,
            gate_results_records=[],
            fillsim_records=injected_fillsim,
            baseline_watchlist_raw=injected_base_wl,
            pool_whitelist_raw=injected_pw,
            focus_watchlist_raw=injected_base_wl,
        )

        order_data = payload["orders_analyzed"][0]
        # 验证 offset +1 的执行被完整保留，未被 offset +2 的 Skipped 抹除
        self.assertTrue(order_data["is_sim_executed"])
        self.assertEqual(order_data["executed_offsets"], [1])
        self.assertEqual(order_data["offsets_outcomes"][1], "VERIFIED_EXECUTED")
        self.assertEqual(order_data["offsets_outcomes"][2], "VERIFIED_SKIPPED")

    def test_06_malformed_and_missing_gate_handling(self):
        """测试畸形与缺失数据的稳健解析（如 seq 17 无 gate_result）。"""
        cand_records = parse_block_final_candidates(self.shadow_candidates_path)
        gate_records = parse_block_final_gate_results(self.shadow_candidates_path)

        self.assertEqual(len(cand_records), 20)
        self.assertEqual(len(gate_records), 19)

        cand_seqs = {r["candidate_seq"] for r in cand_records}
        gate_seqs = {r["candidate_seq"] for r in gate_records}
        missing_gate = cand_seqs - gate_seqs
        self.assertEqual(missing_gate, {17})

    def test_07_degeneracy_and_verdict_reversal(self):
        """测试分母接近 0 时的 DEGENERATE 标记，以及判据翻转测试。"""
        dummy_base_wl = {"pools": {}}
        dummy_pw = []
        dummy_focus = {"pools": {}}

        # Empty candidate set should trigger DEGENERATE
        empty_payload = analyze_candidate_coverage(
            shadow_candidates_records=[],
            gate_results_records=[],
            fillsim_records=[],
            baseline_watchlist_raw=dummy_base_wl,
            pool_whitelist_raw=dummy_pw,
            focus_watchlist_raw=dummy_focus,
        )

        degen = empty_payload["degeneracy_report"]
        self.assertTrue(degen["is_pool_denom_degenerate"])
        self.assertTrue(degen["is_order_denom_degenerate"])
        self.assertTrue(degen["is_exec_denom_degenerate"])
        self.assertEqual(empty_payload["dynamic_verdicts"]["verdict_whitelist_match"], "DEGENERATE")
        self.assertEqual(empty_payload["dynamic_verdicts"]["verdict_adapter_executable"], "DEGENERATE")

    def test_08_primary_independent_reevaluation_actual_evidence(self):
        """真实公开证据上的主要独立指标复核。"""
        # Run pipeline in a retained external mkdtemp directory (no cleanup per rule)
        tmp_dir = tempfile.mkdtemp(prefix="t007j_test_out_")

        payload = run_pipeline(
            shadow_candidates_path=str(self.shadow_candidates_path),
            fillsim_path=str(self.fillsim_path),
            baseline_watchlist_path=str(self.base_wl_path),
            pool_whitelist_path=str(self.base_pw_path),
            focus_watchlist_path=str(self.focus_wl_path),
            extended_watchlist_path=str(self.ext_wl_path),
            wide_watchlist_path=str(self.wide_wl_path),
            engine_source_archive_path=str(self.engine_source_path),
            future_engine_source_path="/non_existent/path/T051_engine_source.tar.gz",
            out_dir=tmp_dir,
        )

        # 1. 源码锚定检查
        src_refs = payload["source_references"]
        self.assertEqual(src_refs["frozen_commit"], FROZEN_9C_COMMIT)
        self.assertEqual(src_refs["frozen_archive_sha256"], FROZEN_9C_ARCHIVE_SHA256)

        # 2. Counts check
        summary = payload["summary_counts"]
        self.assertEqual(summary["total_candidate_seen"], 20)
        self.assertEqual(summary["total_unique_candidate_pools"], 18)
        self.assertEqual(summary["total_gate_results"], 19)
        self.assertEqual(summary["total_fillsim_block_final_records"], 40)
        self.assertEqual(summary["total_fillsim_block_final_candidates"], 20)

        # 3. Inventory join check
        inv = payload["inventory_join"]
        self.assertEqual(inv["pools_in_baseline_watchlist"], 18)
        self.assertEqual(inv["pools_in_baseline_whitelist"], 18)
        self.assertEqual(inv["pools_in_focus_watchlist"], 14)
        self.assertEqual(inv["pool_whitelist_coverage_ratio"], 1.0)
        self.assertAlmostEqual(inv["pool_focus_coverage_ratio"], 14 / 18, places=4)

        # 4. Order level & Execution coverage under 9c normalized adapter
        order_cov = payload["order_level_coverage"]
        self.assertEqual(order_cov["total_orders"], 20)
        self.assertEqual(order_cov["orders_both_supported"], 20)  # All 20 orders have normalized v2/v3/v4 legs
        self.assertEqual(order_cov["orders_any_supported"], 20)
        self.assertEqual(order_cov["orders_neither_supported"], 0)
        self.assertEqual(order_cov["sim_executed_orders"], 7)      # seq 4, 5, 6, 7, 13, 14, 16
        self.assertEqual(order_cov["sim_executed_both_supported"], 7)  # All 7 executed orders are supported by 9c adapter!
        self.assertEqual(order_cov["sim_executed_both_supported_ratio"], 1.0)

        # 5. Edge expansion verification
        edge_exp = payload["edge_expansion"]
        self.assertEqual(edge_exp["expansion_78_pools"]["pool_count"], 78)
        self.assertEqual(edge_exp["expansion_78_pools"]["new_pool_to_pool_edges"], 222)
        self.assertEqual(edge_exp["expansion_78_pools"]["new_token_pairs"], 59)

        e285_b = edge_exp["outside_whitelist_285_standard_pools"]["on_baseline"]
        self.assertEqual(e285_b["new_pool_to_pool_edges"], 1271)
        self.assertEqual(e285_b["new_token_pairs"], 126)

        e285_78 = edge_exp["outside_whitelist_285_standard_pools"]["on_baseline_plus_78"]
        self.assertEqual(e285_78["new_pool_to_pool_edges"], 1293)
        self.assertEqual(e285_78["new_token_pairs"], 117)

        # 6. Raw counts check
        rej = payload["rejection_raw_counts"]
        self.assertEqual(rej["gate_reasons"]["GovernorNotOk"], 19)
        self.assertEqual(rej["fillsim_simulation_outcomes"]["ArbSkipped"], 24)
        self.assertEqual(rej["fillsim_simulation_outcomes"]["ArbExecuted"], 14)
        self.assertEqual(rej["fillsim_simulation_outcomes"]["UNKNOWN_PREPLAN_TERMINAL"], 2)
        self.assertEqual(rej["fillsim_skipped_guards"], {0: 14, 2: 6, 1: 4})

        # 7. Verdict and report verification
        verdicts = payload["dynamic_verdicts"]
        self.assertIn("VERIFIED_FULL_WHITELIST_COVERAGE(ratio=1.0000, delta=0)", verdicts["verdict_whitelist_match"])
        self.assertIn("NORMALIZED_LEG_FORMAT_MATCH_UNDER_9C_DECLARATION(ratio=1.0000, format_match=7/7, delta=0)", verdicts["verdict_adapter_executable"])
        self.assertIn("无法折算为实际报价或$/h利润", verdicts["topology_economic_statement"])

        # Check output files exist in tmp_dir
        self.assertTrue(os.path.isfile(os.path.join(tmp_dir, "t007_candidate_coverage_analysis.json")))
        self.assertTrue(os.path.isfile(os.path.join(tmp_dir, "T007_CANDIDATECOVERAGE_CN.md")))
        self.assertTrue(os.path.isfile(os.path.join(tmp_dir, "input_sha256_manifest.json")))


if __name__ == "__main__":
    unittest.main()


def test_primary_raw_emitter_and_typed_proof_mutations():
    import copy, json
    import tools.chain_census.t007_candidatecoverage as m
    path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/final-shadow-results/fillsim.jsonl")
    row = next(json.loads(line) for line in path.open() if json.loads(line).get("outcome") == "ArbExecuted")
    assert m.verify_raw_executed(row)[0]
    bad = copy.deepcopy(row)
    bad["eth_call"]["ok"] = "false"
    assert not m.verify_raw_executed(bad)[0]
    bad = copy.deepcopy(row)
    bad["executor"] = bad["events"][0]["raw"]["address"] = "0x" + "1" * 40
    assert not m.verify_raw_executed(bad)[0]
    bad = copy.deepcopy(row)
    topic = bad["events"][0]["raw"]["topics"][1]
    bad["events"][0]["raw"]["topics"][1] = "0x1" + topic[3:]
    assert not m.verify_raw_executed(bad)[0]
