#!/usr/bin/env python3
"""
Unit and regression test suite for T007i fill concentration census tool.

Validates:
1. Strict 6-word Executed ABI decoding: known executor, topic3 padding, data length, uint8, RPC true.
2. Candidate record lifecycle denominators: candidate_seen without plan_built is retained as UNKNOWN.
3. Pipeline isolation: block-final and legacy are evaluated independently, never merged.
4. Offset exclusivity: q+1 vs q+2 strictly independent, prohibition of q1+q2 summation.
5. Deduplication across time: distinct target blocks do not collapse; conflicts resolve by max gross.
6. Duration evidence and formal EV: 4301.34s is collector time, 3899.957s is diagnostic; formal EV is UNKNOWN.
7. Degeneracy self-detection: n < 5 labeled DEGENERATE and excluded from valid pass list; n >= 5 is VALID.
8. Independent raw count re-evaluation on real T018 evidence files:
   - bf: 20 seen / 19 built / 1 preplan UNKNOWN
   - legacy: 89 seen / 89 built / 0 unknown
   - bf q1 and q2: n=7 (VALID, n>=5)
   - legacy q1 and q2: n=1 (DEGENERATE, n<5)
   - all results simulated counterfactual, no real executions.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tools.chain_census.t007_fillconcentration import (
    ARB_EXECUTED_TOPIC0,
    KNOWN_EXECUTOR,
    MIN_SAMPLE_SIZE_NON_DEGENERATE,
    decode_typed_6word_executed_event,
    extract_plan_identity,
    load_all_candidates,
    load_fillsim_records,
    get_observation_window_evidence,
    evaluate_pipeline_offset_concentration,
    assemble_final_census_decision,
    normalize_address,
    DEFAULT_FINAL_SHADOW_DIR,
)


class TestT007FillConcentration:
    """Test suite for T007 fill concentration analyzer."""

    def test_malformed_executed_abi_decode(self) -> None:
        """Verify that malformed Executed event topics or data are safely flagged with specific error."""
        # Case 1: Wrong topic count
        res1 = decode_typed_6word_executed_event({"raw": {"topics": ["0x123"], "data": "0x00"}})
        assert res1["decoded"] is False
        assert res1["error"] == "TOPICS_LENGTH_NOT_3"
        assert res1["realized_profit_quote_raw"] == "UNKNOWN"

        # Case 2: Topic0 mismatch
        res2 = decode_typed_6word_executed_event({
            "raw": {
                "topics": ["0xdeadbeef", "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168", "0x00"],
                "data": "0x" + "00" * 128,
            }
        })
        assert res2["decoded"] is False
        assert res2["error"] == "TOPIC0_MISMATCH"

        # Case 3: Data word count not 4 (not 256 hex chars)
        res3 = decode_typed_6word_executed_event({
            "raw": {
                "topics": [
                    ARB_EXECUTED_TOPIC0,
                    "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168",
                    "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
                ],
                "data": "0x1234",
            }
        })
        assert res3["decoded"] is False
        assert res3["error"] == "DATA_LENGTH_NOT_4_WORDS"

        # Case 4: Non-zero padding in indexed topics
        res4 = decode_typed_6word_executed_event({
            "raw": {
                "topics": [
                    ARB_EXECUTED_TOPIC0,
                    "0x1111111111111111111111115fc5360d0400a0fd4f2af552add042d716f1d168",
                    "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
                ],
                "data": "0x" + "00" * 128,
            }
        })
        assert res4["decoded"] is False
        assert res4["error"] == "TOPIC_PADDING_NOT_12_BYTES_ZERO"

        # Case 5: Executor address mismatch
        res5 = decode_typed_6word_executed_event({
            "raw": {
                "address": "0x0000000000000000000000000000000000000001",
                "topics": [
                    ARB_EXECUTED_TOPIC0,
                    "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168",
                    "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
                ],
                "data": "0x" + "00" * 128,
            }
        })
        assert res5["decoded"] is False
        assert "EXECUTOR_MISMATCH" in res5["error"]

        # Case 6: RPC not ok
        res6 = decode_typed_6word_executed_event(
            {
                "raw": {
                    "address": KNOWN_EXECUTOR,
                    "topics": [
                        ARB_EXECUTED_TOPIC0,
                        "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168",
                        "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
                    ],
                    "data": "0x" + "00" * 128,
                }
            },
            row_context={"eth_call": {"ok": False}, "debug_trace_call": {"ok": True}, "eth_call_outcome": "REVERT"},
        )
        assert res6["decoded"] is False
        assert res6["error"] == "RPC_SIMULATION_FAILED_OR_NOT_RETURNED"

    def test_valid_executed_abi_decode(self) -> None:
        """Verify successful decode of genuine 6-word ABI layout with known executor and RPC true."""
        w1 = "0000000000000000000000000000000000000000000000000000000000000001"
        w2 = "0000000000000000000000000000000000000000000000000000000011e1a300"
        w3 = "0000000000000000000000000000000000000000000000000000000000014849"
        w4 = "000000000000000000000000000000000000000000000000000000000003ea16"
        data_hex = "0x" + w1 + w2 + w3 + w4
        topics = [
            ARB_EXECUTED_TOPIC0,
            "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168",
            "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
        ]
        row_ctx = {
            "eth_call": {"ok": True},
            "debug_trace_call": {"ok": True},
            "eth_call_outcome": "RETURNED",
        }
        res = decode_typed_6word_executed_event(
            {"raw": {"address": KNOWN_EXECUTOR, "topics": topics, "data": data_hex}},
            row_context=row_ctx,
        )
        assert res["decoded"] is True
        assert res["token_quote"] == "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
        assert res["token_base"] == "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
        assert res["direction"] == 1
        assert res["amount_in"] == "300000000"
        assert res["min_profit"] == "84041"
        assert res["realized_profit_quote_raw"] == "256534"
        assert res["realized_profit_quote_int"] == 256534

    def test_candidate_lifecycle_denominator_accounting(self, tmp_path: Path) -> None:
        """Verify that candidates seen without plan_built remain UNKNOWN in denominator."""
        # Create synthetic pipeline directory
        bf_dir = tmp_path / "block-final" / "diag"
        bf_dir.mkdir(parents=True)
        cand_file = bf_dir / "shadow_candidates.jsonl"

        # Order 1: seen and built
        # Order 2: seen only (preplan unknown)
        records = [
            {"record": "candidate_seen", "order_id": "ord-1", "candidate_seq": 1, "quote_block": 100, "candidate_order": {"arb_plan": {"tokenQuote": "0x1111111111111111111111111111111111111111", "tokenBase": "0x2222222222222222222222222222222222222222", "legA": "0x3333333333333333333333333333333333333333", "legB": "0x4444444444444444444444444444444444444444", "direction": 1, "amountIn": 1000}}},
            {"record": "plan_built", "order_id": "ord-1", "candidate_seq": 1, "quote_block": 100, "candidate_order": {"arb_plan": {"tokenQuote": "0x1111111111111111111111111111111111111111", "tokenBase": "0x2222222222222222222222222222222222222222", "legA": "0x3333333333333333333333333333333333333333", "legB": "0x4444444444444444444444444444444444444444", "direction": 1, "amountIn": 1000}}},
            {"record": "candidate_seen", "order_id": "ord-2", "candidate_seq": 2, "quote_block": 105, "candidate_order": {"arb_plan": {"tokenQuote": "0x1111111111111111111111111111111111111111", "tokenBase": "0x2222222222222222222222222222222222222222", "legA": "0x3333333333333333333333333333333333333333", "legB": "0x4444444444444444444444444444444444444444", "direction": 1, "amountIn": 2000}}},
        ]
        with cand_file.open("w") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")

        order_map, stats = load_all_candidates(tmp_path)
        assert stats["total_records"] == 3
        assert stats["unique_orders_total"] == 2
        assert stats["built_orders_count"] == 1
        assert stats["unknown_orders_count"] == 1
        assert "ord-2" in stats["by_pipeline"]["block-final"]["unknown_order_ids"]
        assert order_map["block-final:ord-2"]["status"] == "UNKNOWN"

    def test_pipeline_isolation_and_deduplication(self) -> None:
        """
        Verify:
        - Cross-block opportunities do NOT collapse even with identical 6-tuple pools/amount.
        - Conflicts on same target block + pair select max gross without blind first-win.
        - Pipelines (legacy vs block-final) are evaluated independently and not merged.
        """
        order_map = {
            "block-final:oid-1": {"candidate_order": {"eth_price_usd_used": 2500.0, "gas_cost_usd": 0.02}, "plan_info": {"pair": "T0/T1", "pool_cheap": "0x11", "pool_expensive": "0x22"}},
            "block-final:oid-2": {"candidate_order": {"eth_price_usd_used": 2500.0, "gas_cost_usd": 0.02}, "plan_info": {"pair": "T0/T1", "pool_cheap": "0x11", "pool_expensive": "0x22"}},
            "block-final:oid-3": {"candidate_order": {"eth_price_usd_used": 2500.0, "gas_cost_usd": 0.02}, "plan_info": {"pair": "T0/T1", "pool_cheap": "0x11", "pool_expensive": "0x22"}},
            "block-final:oid-4": {"candidate_order": {"eth_price_usd_used": 2500.0, "gas_cost_usd": 0.02}, "plan_info": {"pair": "T0/T1", "pool_cheap": "0x11", "pool_expensive": "0x22"}},
            "block-final:oid-5": {"candidate_order": {"eth_price_usd_used": 2500.0, "gas_cost_usd": 0.02}, "plan_info": {"pair": "T0/T1", "pool_cheap": "0x11", "pool_expensive": "0x22"}},
            "block-final:oid-conflict-low": {"candidate_order": {"eth_price_usd_used": 2500.0, "gas_cost_usd": 0.02}, "plan_info": {"pair": "T0/T1", "pool_cheap": "0x11", "pool_expensive": "0x22"}},
            "block-final:oid-conflict-high": {"candidate_order": {"eth_price_usd_used": 2500.0, "gas_cost_usd": 0.02}, "plan_info": {"pair": "T0/T1", "pool_cheap": "0x11", "pool_expensive": "0x22"}},
        }

        # 5 distinct target blocks
        fillsim_rows = []
        for i in range(1, 6):
            oid = f"oid-{i}"
            w4 = f"{10_000_000 * i:064x}"
            raw_event = {
                "address": KNOWN_EXECUTOR,
                "topics": [
                    ARB_EXECUTED_TOPIC0,
                    "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168",
                    "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
                ],
                "data": "0x" + "00" * 31 + "01" + "00" * 31 + "01" + "00" * 31 + "01" + w4,
            }
            fillsim_rows.append({
                "pipeline": "block-final",
                "quote_block": 100 + i * 10,
                "target_block": 101 + i * 10,
                "target_block_hash": f"0xhash{i}",
                "order_id": oid,
                "outcome": "ArbExecuted",
                "events": [{"raw": raw_event}],
                "eth_call": {"ok": True},
                "debug_trace_call": {"ok": True},
                "eth_call_outcome": "RETURNED",
            })

        # Add conflict on block 200: low profit appears first, high profit appears second
        for oid, prof in [("oid-conflict-low", 5_000_000), ("oid-conflict-high", 50_000_000)]:
            w4 = f"{prof:064x}"
            raw_event = {
                "address": KNOWN_EXECUTOR,
                "topics": [
                    ARB_EXECUTED_TOPIC0,
                    "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168",
                    "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
                ],
                "data": "0x" + "00" * 31 + "01" + "00" * 31 + "01" + "00" * 31 + "01" + w4,
            }
            fillsim_rows.append({
                "pipeline": "block-final",
                "quote_block": 199,
                "target_block": 200,
                "target_block_hash": "0xhash_conflict",
                "order_id": oid,
                "outcome": "ArbExecuted",
                "events": [{"raw": raw_event}],
                "eth_call": {"ok": True},
                "debug_trace_call": {"ok": True},
                "eth_call_outcome": "RETURNED",
            })

        duration_info = {"diagnostic_window_hours": 1.0, "formal_duration_status": "UNKNOWN"}
        eval_res = evaluate_pipeline_offset_concentration("block-final", 1, fillsim_rows, order_map, duration_info)

        # 5 distinct blocks + 1 resolved conflict block = 6 distinct time opportunities
        assert eval_res["executed_raw_count"] == 7
        assert eval_res["unique_opportunities_count"] == 6
        assert eval_res["is_degenerate"] is False

        # In conflict on target_block 200, the higher profit (50 USD) won, NOT the first low one (5 USD)
        opp_200 = next(o for o in eval_res["opportunities_ranked"] if o["target_block"] == 200)
        assert opp_200["order_id"] == "oid-conflict-high"
        assert pytest.approx(opp_200["simulated_gross_usd"], 0.001) == 50.0

    def test_degeneracy_self_detection(self) -> None:
        """Verify that when sample size n < 5, evaluation is labeled DEGENERATE and excluded."""
        order_map = {
            "legacy:oid-1": {"candidate_order": {"eth_price_usd_used": 2500.0, "gas_cost_usd": 0.02}, "plan_info": {"pair": "T0/T1"}},
        }
        w4 = f"{10_000_000:064x}"
        raw_event = {
            "address": KNOWN_EXECUTOR,
            "topics": [
                ARB_EXECUTED_TOPIC0,
                "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168",
                "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
            ],
            "data": "0x" + "00" * 31 + "01" + "00" * 31 + "01" + "00" * 31 + "01" + w4,
        }
        fillsim_rows = [{
            "pipeline": "legacy",
            "quote_block": 100,
            "target_block": 101,
            "target_block_hash": "0xhash1",
            "order_id": "oid-1",
            "outcome": "ArbExecuted",
            "events": [{"raw": raw_event}],
            "eth_call": {"ok": True},
            "debug_trace_call": {"ok": True},
            "eth_call_outcome": "RETURNED",
        }]

        duration_info = {"diagnostic_window_hours": 1.0, "formal_duration_status": "UNKNOWN"}
        eval_deg = evaluate_pipeline_offset_concentration("legacy", 1, fillsim_rows, order_map, duration_info)

        assert eval_deg["unique_opportunities_count"] == 1
        assert eval_deg["is_degenerate"] is True
        assert "DEGENERATE" in eval_deg["degradation_reason"]

        final_dec = assemble_final_census_decision(
            {"legacy_q1": eval_deg},
            {"total_records": 1, "unique_orders_total": 1, "built_orders_count": 1, "rejected_orders_count": 0, "unknown_orders_count": 0, "unique_built_canonical_plans_count": 1, "by_pipeline": {}},
            duration_info,
        )
        assert final_dec["overall_status"] == "ALL_EVALUATIONS_DEGENERATE"
        assert "legacy_q1" in final_dec["degenerate_evaluations"]
        assert len(final_dec["valid_evaluations"]) == 0

    def test_primary_independent_raw_counts_re_evaluation(self) -> None:
        """
        Primary independently re-evaluates actual raw counts on provided evidence.
        Asserts exact real-world denominators and outcomes.
        """
        if not DEFAULT_FINAL_SHADOW_DIR.exists():
            pytest.skip("Evidence directory not present in environment")

        order_map, cand_stats = load_all_candidates(DEFAULT_FINAL_SHADOW_DIR)
        fillsim_file = DEFAULT_FINAL_SHADOW_DIR / "fillsim.jsonl"
        fillsim_rows, fillsim_stats = load_fillsim_records(fillsim_file)
        duration_info = get_observation_window_evidence(
            DEFAULT_FINAL_SHADOW_DIR / "supervisor.jsonl",
            DEFAULT_FINAL_SHADOW_DIR / "supervisor_final.json",
        )

        # 1. Total candidate records and exact lifecycles
        assert cand_stats["total_records"] == 325
        assert cand_stats["legacy_records"] == 267
        assert cand_stats["block_final_records"] == 58

        bf_s = cand_stats["by_pipeline"]["block-final"]
        assert bf_s["seen_count"] == 20
        assert bf_s["built_count"] == 19
        assert bf_s["unknown_count"] == 1
        assert bf_s["unknown_order_ids"] == ["lr-rhengine1791413557-16-3fdeaa57d1"]

        leg_s = cand_stats["by_pipeline"]["legacy"]
        assert leg_s["seen_count"] == 89
        assert leg_s["built_count"] == 89
        assert leg_s["unknown_count"] == 0

        assert cand_stats["unique_orders_total"] == 109
        assert cand_stats["built_orders_count"] == 108
        assert cand_stats["unknown_orders_count"] == 1
        assert cand_stats["unique_built_canonical_plans_count"] == 70

        # 2. Fillsim outcome counts
        assert fillsim_stats["total_fillsim_results"] == 218
        assert fillsim_stats["outcomes"]["ArbExecuted"] == 16
        assert fillsim_stats["outcomes"]["ArbSkipped"] == 200
        assert fillsim_stats["outcomes"]["UNKNOWN_PREPLAN_TERMINAL"] == 2
        assert fillsim_stats["offsets"][1] == 109
        assert fillsim_stats["offsets"][2] == 109

        # 3. Observation window separation
        assert pytest.approx(duration_info["collector_wall_seconds"], 0.1) == 4301.34
        assert pytest.approx(duration_info["diagnostic_window_seconds"], 0.01) == 3899.96
        assert duration_info["formal_duration_status"] == "UNKNOWN"

        # 4. Pipeline evaluations
        bf_q1 = evaluate_pipeline_offset_concentration("block-final", 1, fillsim_rows, order_map, duration_info)
        bf_q2 = evaluate_pipeline_offset_concentration("block-final", 2, fillsim_rows, order_map, duration_info)
        leg_q1 = evaluate_pipeline_offset_concentration("legacy", 1, fillsim_rows, order_map, duration_info)
        leg_q2 = evaluate_pipeline_offset_concentration("legacy", 2, fillsim_rows, order_map, duration_info)

        # Block-final has 7 distinct opportunities in both offsets (n=7 >= 5, non-degenerate)
        assert bf_q1["executed_raw_count"] == 7
        assert bf_q1["unique_opportunities_count"] == 7
        assert bf_q1["is_degenerate"] is False
        assert pytest.approx(bf_q1["total_simulated_gross_usd"], 0.001) == 3.218675

        assert bf_q2["executed_raw_count"] == 7
        assert bf_q2["unique_opportunities_count"] == 7
        assert bf_q2["is_degenerate"] is False
        assert pytest.approx(bf_q2["total_simulated_gross_usd"], 0.001) == 3.160996

        # Legacy has 1 opportunity (n=1 < 5, degenerate)
        assert leg_q1["executed_raw_count"] == 1
        assert leg_q1["unique_opportunities_count"] == 1
        assert leg_q1["is_degenerate"] is True

        assert leg_q2["executed_raw_count"] == 1
        assert leg_q2["unique_opportunities_count"] == 1
        assert leg_q2["is_degenerate"] is True

        # 5. Synthesis decision
        evaluations = {
            "block-final_q1": bf_q1,
            "block-final_q2": bf_q2,
            "legacy_q1": leg_q1,
            "legacy_q2": leg_q2,
        }
        final_dec = assemble_final_census_decision(evaluations, cand_stats, duration_info)
        assert final_dec["overall_status"] == "PARTIAL_VALID"
        assert set(final_dec["valid_evaluations"]) == {"block-final_q1", "block-final_q2"}
        assert set(final_dec["degenerate_evaluations"]) == {"legacy_q1", "legacy_q2"}
        assert final_dec["q1_q2_summation_prevented"] is True
        assert final_dec["pipeline_merging_prevented"] is True
        assert final_dec["real_execution_status"] == "UNKNOWN"
        assert final_dec["formal_hourly_status"] == "UNKNOWN"
