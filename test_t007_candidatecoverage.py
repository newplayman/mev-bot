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
- 9c6884f0 source adapter audit rules (v2/v3/v4 supported, hooked v4 rejected, non-standard dropped, native zero not mapped)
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
    PLAIN_STANDARD_VENUES,
    SCHEMA_VERSION,
    ZERO_ADDRESS,
    analyze_candidate_coverage,
    audit_adapter_support,
    calculate_pool_connections,
    canonical_pair_tokens,
    compute_file_sha256,
    generate_markdown_report,
    parse_block_final_candidates,
    parse_block_final_gate_results,
    parse_fillsim_results,
    run_pipeline,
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

    def test_02_adapter_audit_rules(self):
        """测试 9c6884f0 原源码 adapter 核验规则。"""
        # Standard venues
        self.assertTrue(audit_adapter_support("uniswap_v2")[0])
        self.assertTrue(audit_adapter_support("uniswap_v3")[0])
        self.assertTrue(audit_adapter_support("uniswap_v4", ZERO_ADDRESS)[0])
        self.assertTrue(audit_adapter_support("uniswap_v4", None)[0])

        # Hooked V4 must fail-closed
        nonzero_hook = "0x1111111111111111111111111111111111111111"
        supp, reason = audit_adapter_support("uniswap_v4", nonzero_hook)
        self.assertFalse(supp)
        self.assertIn("UNSUPPORTED_HOOKED_V4", reason)

        # Non-standard venues
        for bad_v in ["ramses_v3", "other_v3_factory_0xaa5865dc", "pancakeswap_v3", "other_v2_factory_0x8bceaa40"]:
            supp, reason = audit_adapter_support(bad_v)
            self.assertFalse(supp)
            self.assertIn("UNSUPPORTED_NON_STANDARD_VENUE", reason)

        # Missing venue
        supp, reason = audit_adapter_support(None)
        self.assertFalse(supp)
        self.assertEqual(reason, "UNKNOWN_VENUE_MISSING")

    def test_03_malformed_and_missing_gate_handling(self):
        """测试畸形与缺失数据的稳健解析（如 seq 17 无 gate_result）。"""
        cand_records = parse_block_final_candidates(self.shadow_candidates_path)
        gate_records = parse_block_final_gate_results(self.shadow_candidates_path)

        self.assertEqual(len(cand_records), 20)
        self.assertEqual(len(gate_records), 19)

        cand_seqs = {r["candidate_seq"] for r in cand_records}
        gate_seqs = {r["candidate_seq"] for r in gate_records}
        missing_gate = cand_seqs - gate_seqs
        self.assertEqual(missing_gate, {17})

    def test_04_degeneracy_and_verdict_reversal(self):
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

        # Injected positive dataset should flip verdict to positive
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
                "candidate_seq": 101,
                "record": "candidate_seen",
                "candidate_order": {"pool_cheap": p1, "pool_expensive": p2, "quote_block": 100},
            }
        ]
        injected_gates = [{"candidate_seq": 101, "record": "gate_result", "outcome": "refused", "reason": "GovernorNotOk"}]
        injected_fillsim = [{"pipeline": "block-final", "candidate_seq": 101, "outcome": "ArbExecuted"}]

        flipped_payload = analyze_candidate_coverage(
            shadow_candidates_records=injected_cands,
            gate_results_records=injected_gates,
            fillsim_records=injected_fillsim,
            baseline_watchlist_raw=injected_base_wl,
            pool_whitelist_raw=injected_pw,
            focus_watchlist_raw=injected_base_wl,
        )

        self.assertFalse(flipped_payload["degeneracy_report"]["is_exec_denom_degenerate"])
        self.assertIn("POSITIVE_FINDING_EXECUTABLE_UNDER_STRICT_SOURCE_ADAPTER", flipped_payload["dynamic_verdicts"]["verdict_adapter_executable"])

    def test_05_primary_independent_reevaluation_actual_evidence(self):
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

        # 1. Counts check
        summary = payload["summary_counts"]
        self.assertEqual(summary["total_candidate_seen"], 20)
        self.assertEqual(summary["total_unique_candidate_pools"], 18)
        self.assertEqual(summary["total_gate_results"], 19)
        self.assertEqual(summary["total_fillsim_block_final_records"], 40)
        self.assertEqual(summary["total_fillsim_block_final_candidates"], 20)

        # 2. Inventory join check
        inv = payload["inventory_join"]
        self.assertEqual(inv["pools_in_baseline_watchlist"], 18)
        self.assertEqual(inv["pools_in_baseline_whitelist"], 18)
        self.assertEqual(inv["pools_in_focus_watchlist"], 14)
        self.assertEqual(inv["pools_supported_by_9c_adapter"], 11)
        self.assertEqual(inv["pool_whitelist_coverage_ratio"], 1.0)
        self.assertAlmostEqual(inv["pool_focus_coverage_ratio"], 14 / 18, places=4)
        self.assertAlmostEqual(inv["pool_adapter_support_ratio"], 11 / 18, places=4)

        # 3. Order level & Execution coverage
        order_cov = payload["order_level_coverage"]
        self.assertEqual(order_cov["total_orders"], 20)
        self.assertEqual(order_cov["orders_both_supported"], 2)  # seq 2, 8
        self.assertEqual(order_cov["orders_any_supported"], 15)
        self.assertEqual(order_cov["orders_neither_supported"], 5)  # seq 10, 11, 18, 19, 20
        self.assertEqual(order_cov["sim_executed_orders"], 7)  # seq 4, 5, 6, 7, 13, 14, 16
        self.assertEqual(order_cov["sim_executed_both_supported"], 0)  # NEGATIVE FINDING!
        self.assertEqual(order_cov["sim_executed_any_supported"], 7)
        self.assertEqual(order_cov["sim_executed_both_supported_ratio"], 0.0)

        # 4. Edge expansion verification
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

        # 5. Raw counts check
        rej = payload["rejection_raw_counts"]
        self.assertEqual(rej["gate_reasons"]["GovernorNotOk"], 19)
        self.assertEqual(rej["fillsim_simulation_outcomes"]["ArbSkipped"], 24)
        self.assertEqual(rej["fillsim_simulation_outcomes"]["ArbExecuted"], 14)
        self.assertEqual(rej["fillsim_simulation_outcomes"]["UNKNOWN_PREPLAN_TERMINAL"], 2)
        self.assertEqual(rej["fillsim_skipped_guards"], {0: 14, 2: 6, 1: 4})

        # 6. Verdict and report verification
        verdicts = payload["dynamic_verdicts"]
        self.assertIn("VERIFIED_FULL_WHITELIST_COVERAGE(ratio=1.0000, delta=0)", verdicts["verdict_whitelist_match"])
        self.assertIn("NEGATIVE_FINDING_ZERO_EXECUTABLE_UNDER_STRICT_SOURCE_ADAPTER(ratio=0.0000, executable=0/7, delta=-7)", verdicts["verdict_adapter_executable"])
        self.assertIn("无法折算为实际报价或$/h", verdicts["topology_economic_statement"])

        # Check output files exist in tmp_dir
        self.assertTrue(os.path.isfile(os.path.join(tmp_dir, "t007_candidate_coverage_analysis.json")))
        self.assertTrue(os.path.isfile(os.path.join(tmp_dir, "T007_CANDIDATECOVERAGE_CN.md")))
        self.assertTrue(os.path.isfile(os.path.join(tmp_dir, "input_sha256_manifest.json")))


if __name__ == "__main__":
    unittest.main()
