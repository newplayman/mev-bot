#!/usr/bin/env python3
"""
Unit and regression test suite for T007i fill concentration census tool.

Validates:
1. Meaningful malformed input handling (corrupt ABI, illegal hex, truncated topics).
2. Canonical plan identity deduplication across duplicates and multiple pipelines.
3. Missing fields retention as UNKNOWN without throwing unhandled exceptions.
4. Offset exclusivity (q+1 vs q+2 strictly independent, prohibition of q1+q2 summation).
5. Native quote profit precision, unit conversion, and unconvertible reason labeling.
6. Total candidate denominator accounting (built, rejected, unknown).
7. Degeneracy self-detection (sample size n < 5 labeled DEGENERATE and excluded from final verdict).
8. Independent raw count re-evaluation against actual T018 evidence files.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict

import pytest

from tools.chain_census.t007_fillconcentration import (
    ARB_EXECUTED_TOPIC0,
    MIN_SAMPLE_SIZE_NON_DEGENERATE,
    decode_typed_6word_executed_event,
    extract_plan_identity,
    load_all_candidates,
    load_fillsim_records,
    get_observation_window_hours,
    evaluate_offset_concentration,
    assemble_final_census_decision,
    normalize_address,
    DEFAULT_FINAL_SHADOW_DIR,
)


class TestT007FillConcentration:
    """Test suite for T007 fill concentration analyzer."""

    def test_malformed_executed_abi_decode(self) -> None:
        """Verify that malformed Executed event topics or data are safely flagged as UNKNOWN."""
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
                "topics": [ARB_EXECUTED_TOPIC0, "0x" + "11" * 32, "0x" + "22" * 32],
                "data": "0x1234",
            }
        })
        assert res3["decoded"] is False
        assert res3["error"] == "DATA_LENGTH_NOT_4_WORDS"

    def test_valid_executed_abi_decode(self) -> None:
        """Verify successful decode of genuine 6-word ABI layout."""
        # 4 words: direction=1, amountIn=300000000, minProfit=84041, realizedProfit=256534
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
        res = decode_typed_6word_executed_event({"raw": {"topics": topics, "data": data_hex}})
        assert res["decoded"] is True
        assert res["token_quote"] == "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
        assert res["token_base"] == "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
        assert res["direction"] == 1
        assert res["amount_in"] == "300000000"
        assert res["min_profit"] == "84041"
        assert res["realized_profit_quote_raw"] == "256534"
        assert res["realized_profit_quote_int"] == 256534

    def test_plan_identity_extraction_and_deduplication(self) -> None:
        """Verify plan identity key derives identically across separate candidate instances."""
        co1 = {
            "order_id": "order-1",
            "arb_plan": {
                "tokenQuote": "0x5FC5360D0400A0FD4F2AF552ADD042D716F1D168",
                "tokenBase": "0x0BD7D308F8E1639FAB988DF18A8011F41EACAD73",
                "legA": "0x1111111111111111111111111111111111111111",
                "legB": "0x2222222222222222222222222222222222222222",
                "direction": 1,
                "amountIn": 1000,
            },
        }
        co2 = {
            "order_id": "order-2-diff-id",
            "arb_plan": {
                "tokenQuote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                "tokenBase": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                "legA": "0x1111111111111111111111111111111111111111",
                "legB": "0x2222222222222222222222222222222222222222",
                "direction": 1,
                "amountIn": "1000",
            },
        }
        k1, info1 = extract_plan_identity(co1)
        k2, info2 = extract_plan_identity(co2)
        assert k1 == k2
        assert info1["status"] == "BUILT"
        assert info2["status"] == "BUILT"

    def test_missing_plan_preserves_unknown(self) -> None:
        """Verify missing or rejected arb_plan gracefully preserves UNKNOWN status."""
        co_rejected = {
            "order_id": "order-rej",
            "arb_plan": None,
            "arbplan_error": "TAX_ESTIMATE_UNSUPPORTED",
        }
        k_rej, info_rej = extract_plan_identity(co_rejected)
        assert info_rej["status"] == "REJECTED"
        assert info_rej["token_quote"] == "UNKNOWN"
        assert info_rej["direction"] == "UNKNOWN"

    def test_offset_exclusivity_and_concentration_calculation(self) -> None:
        """
        Create a controlled synthetic fixture to verify:
        - Offsets q+1 and q+2 do not mix.
        - Concentration shares top1, top3, top5.
        - Tail truncation conditional USD/h.
        - Non-degenerate sample behavior (n >= 5).
        """
        # Create 6 distinct plans
        order_map: Dict[str, Dict[str, Any]] = {}
        fillsim_rows: List[Dict[str, Any]] = []

        w1 = "0000000000000000000000000000000000000000000000000000000000000001"
        w2 = "00000000000000000000000000000000000000000000000000000000000003e8"
        w3 = "0000000000000000000000000000000000000000000000000000000000000001"

        # Profits: 100, 50, 25, 15, 10, 5 (total = 205 USDG = 205 USD)
        profits = [100_000_000, 50_000_000, 25_000_000, 15_000_000, 10_000_000, 5_000_000]

        for i, prof in enumerate(profits):
            oid = f"test-order-{i}"
            order_map[oid] = {
                "order_id": oid,
                "arb_plan": {
                    "tokenQuote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                    "tokenBase": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                    "legA": f"0x{i:040x}",
                    "legB": f"0x{(i+10):040x}",
                    "direction": 1,
                    "amountIn": 1000,
                },
                "is_hooked_cheap": False,
                "is_hooked_expensive": False,
            }
            w4 = f"{prof:064x}"
            raw_event = {
                "topics": [
                    ARB_EXECUTED_TOPIC0,
                    "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168",
                    "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
                ],
                "data": "0x" + w1 + w2 + w3 + w4,
            }
            # Put in offset 1
            fillsim_rows.append({
                "quote_block": 100,
                "target_block": 101,
                "order_id": oid,
                "outcome": "ArbExecuted",
                "events": [{"raw": raw_event}],
            })
            # Also put a distinct event in offset 2 to test exclusivity
            fillsim_rows.append({
                "quote_block": 100,
                "target_block": 102,
                "order_id": oid,
                "outcome": "ArbExecuted",
                "events": [{"raw": raw_event}],
            })

        duration_hours = 2.0  # 2 hours

        eval_off1 = evaluate_offset_concentration(1, fillsim_rows, order_map, duration_hours)

        # Total is 205.0 USD
        assert eval_off1["unique_executed_plans_count"] == 6
        assert eval_off1["is_degenerate"] is False
        assert pytest.approx(eval_off1["total_simulated_gross_usd"], 0.0001) == 205.0

        # Top 1: 100 / 205 = 0.487805
        top1 = eval_off1["top1_concentration"]
        assert pytest.approx(top1["top_k_usd"], 0.0001) == 100.0
        assert pytest.approx(top1["share"], 0.0001) == (100.0 / 205.0)

        # Top 3: (100 + 50 + 25) / 205 = 175 / 205 = 0.853659
        top3 = eval_off1["top3_concentration"]
        assert pytest.approx(top3["top_k_usd"], 0.0001) == 175.0
        assert pytest.approx(top3["share"], 0.0001) == (175.0 / 205.0)

        # Tail after Top 1: remaining 105.0 USD over 2h => 52.5 USD/h
        tail1 = eval_off1["tail_after_top1"]
        assert pytest.approx(tail1["remaining_gross_usd"], 0.0001) == 105.0
        assert pytest.approx(tail1["conditional_usd_per_hour"], 0.0001) == 52.5

    def test_degeneracy_self_detection_when_n_below_5(self) -> None:
        """Verify that when unique executed plans n < 5, is_degenerate is True and excluded from verdict."""
        order_map: Dict[str, Dict[str, Any]] = {}
        fillsim_rows: List[Dict[str, Any]] = []

        w1 = "0000000000000000000000000000000000000000000000000000000000000001"
        w2 = "00000000000000000000000000000000000000000000000000000000000003e8"
        w3 = "0000000000000000000000000000000000000000000000000000000000000001"

        # Only 2 plans
        for i in range(2):
            oid = f"small-order-{i}"
            order_map[oid] = {
                "order_id": oid,
                "arb_plan": {
                    "tokenQuote": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
                    "tokenBase": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
                    "legA": f"0x{i:040x}",
                    "legB": f"0x{(i+10):040x}",
                    "direction": 1,
                    "amountIn": 1000,
                },
            }
            w4 = f"{10_000_000:064x}"
            raw_event = {
                "topics": [
                    ARB_EXECUTED_TOPIC0,
                    "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168",
                    "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
                ],
                "data": "0x" + w1 + w2 + w3 + w4,
            }
            fillsim_rows.append({
                "quote_block": 100,
                "target_block": 101,
                "order_id": oid,
                "outcome": "ArbExecuted",
                "events": [{"raw": raw_event}],
            })

        eval_small = evaluate_offset_concentration(1, fillsim_rows, order_map, 1.0)
        assert eval_small["unique_executed_plans_count"] == 2
        assert eval_small["is_degenerate"] is True
        assert "DEGENERATE" in eval_small["degradation_reason"]

        final_dec = assemble_final_census_decision(
            eval_small, eval_small, {"total_records": 2, "unique_orders_total": 2, "built_orders_count": 2, "rejected_orders_count": 0, "unknown_orders_count": 0, "unique_built_canonical_plans_count": 2}, 1.0
        )
        assert final_dec["overall_status"] == "ALL_OFFSETS_DEGENERATE"
        assert 1 in final_dec["degenerate_offsets"]
        assert len(final_dec["valid_offsets"]) == 0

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

        # Total candidate records
        assert cand_stats["total_records"] == 325
        assert cand_stats["legacy_records"] == 267
        assert cand_stats["block_final_records"] == 58
        assert cand_stats["unique_orders_total"] == 109
        assert cand_stats["unique_built_canonical_plans_count"] == 70

        # Fillsim outcome counts
        assert fillsim_stats["total_fillsim_results"] == 218
        assert fillsim_stats["outcomes"]["ArbExecuted"] == 16
        assert fillsim_stats["outcomes"]["ArbSkipped"] == 200
        assert fillsim_stats["outcomes"]["UNKNOWN_PREPLAN_TERMINAL"] == 2

        # Offsets are exactly equal: 109 in q+1 and 109 in q+2
        assert fillsim_stats["offsets"][1] == 109
        assert fillsim_stats["offsets"][2] == 109

        # Both offsets independently have 8 executed rows that deduplicate to 4 unique plans
        dur_h, _ = get_observation_window_hours(DEFAULT_FINAL_SHADOW_DIR / "supervisor.jsonl")
        assert dur_h is not None
        assert pytest.approx(dur_h, 0.01) == 1.1948

        off1 = evaluate_offset_concentration(1, fillsim_rows, order_map, dur_h)
        off2 = evaluate_offset_concentration(2, fillsim_rows, order_map, dur_h)

        assert off1["executed_rows_count"] == 8
        assert off1["unique_executed_plans_count"] == 4
        assert off1["is_degenerate"] is True

        assert off2["executed_rows_count"] == 8
        assert off2["unique_executed_plans_count"] == 4
        assert off2["is_degenerate"] is True

        # Degenerate offset excluded from pass verdict
        final_dec = assemble_final_census_decision(off1, off2, cand_stats, dur_h)
        assert final_dec["overall_status"] == "ALL_OFFSETS_DEGENERATE"
        assert final_dec["degenerate_offsets"] == [1, 2]
        assert final_dec["q1_q2_summation_prevented"] is True
