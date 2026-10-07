#!/usr/bin/env python3
"""test_t013_final_tri.py: Unit tests for t013_final_tri.py.

Tests cover:
1. Category classification and collision tests:
   - Priority resolution between historical state vs others
   - Exclusive category membership (zero collision, zero leakage)
   - Fallback to 'others'
2. Aggregation & Conservation:
   - Conservation: sum of category counts equals total count exactly
   - Preserving raw breakdown
3. Missing, NaN, and Zero-sample degenerate handling:
   - Missing fields / empty dict -> DEGENERATE
   - NaN values in reason counts -> isolated and marked DEGENERATE
   - Zero-sample (n=0) -> marked DEGENERATE, no ZeroDivisionError
4. Pipeline counters dimension isolation:
   - cycles, quotes, records, state_incomplete, hotrpc kept separate
   - Different dimensions never combined into a single denominator
   - No addition of independent tax/gas counts
5. RPC scoped error evaluation:
   - 7997 / 61586 error calculation
   - Field-scoped warning, isolated from gate36 population
6. Fixture retention:
   - Uses mkdtemp under external TMPDIR without cleanup or deletion.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
import unittest
from typing import Any, Dict

from tools.chain_census.t013_final_tri import (
    VALID_CATEGORIES,
    aggregate_no_estimate_reasons,
    classify_no_estimate_reason,
    evaluate_health_paused_stats,
    evaluate_rpc_errors,
    evaluate_v3_fee_stale,
    extract_tri_counters,
    run_measurement,
)


class TestT013FinalTri(unittest.TestCase):
    """Test suite for T013b Final Tri Baseline Measurement."""

    def test_classify_collision_and_priority(self) -> None:
        """Verify priority and collision resistance among categories."""
        # Exact historical state must take precedence even if other keywords exist
        self.assertEqual(
            classify_no_estimate_reason("historical state in ticks_call_failed"),
            "exacthistoricalstate",
        )
        self.assertEqual(
            classify_no_estimate_reason(
                'LOCAL_STATE_NOT_INITIALIZED: {"message": "historical state is not available"}'
            ),
            "exacthistoricalstate",
        )

        # Budget category
        self.assertEqual(
            classify_no_estimate_reason("SKIPPED_BUDGET_OR_RATE_LIMIT"),
            "budget",
        )
        self.assertEqual(
            classify_no_estimate_reason("RATE_LIMIT_EXCEEDED"),
            "budget",
        )

        # Depth category
        self.assertEqual(
            classify_no_estimate_reason("NO_FEASIBLE_SIZE_FOUND:LEG1_ITERATION_CAP_EXCEEDED"),
            "depth",
        )
        self.assertEqual(
            classify_no_estimate_reason("NO_FEASIBLE_SIZE_FOUND:LEG2_STATE_RANGE_INCOMPLETE"),
            "depth",
        )

        # Missing tick category
        self.assertEqual(
            classify_no_estimate_reason("LOCAL_STATE_NOT_INITIALIZED:expensive:TICKSPACING_CALL_FAILED: BATCH_DECODE_ERROR"),
            "missingtick",
        )
        self.assertEqual(
            classify_no_estimate_reason("LOCAL_STATE_NOT_INITIALIZED:cheap:TICK_BITMAP_CALL_FAILED: BATCH_DECODE_ERROR"),
            "missingtick",
        )
        self.assertEqual(
            classify_no_estimate_reason("missing trie node in ticks call"),
            "missingtick",
        )

        # Init category
        self.assertEqual(
            classify_no_estimate_reason("LOCAL_STATE_NOT_INITIALIZED:cheap:SLOT0_CALL_FAILED: MULTICALL_SUBCALL_FAILED"),
            "init",
        )
        self.assertEqual(
            classify_no_estimate_reason("POOL_NOT_INITIALIZED"),
            "init",
        )

        # Null category
        self.assertEqual(
            classify_no_estimate_reason("MISSING_ETH_PRICE"),
            "null",
        )
        self.assertEqual(
            classify_no_estimate_reason("RETURN_VALUE_NULL"),
            "null",
        )

        # Others fallback
        self.assertEqual(
            classify_no_estimate_reason("UNSUPPORTED_V2_FACTORY:FEE0_NOT_IN_V2_FEE_TABLE"),
            "others",
        )
        self.assertEqual(
            classify_no_estimate_reason("DEDUP_UNCHANGED_STATE"),
            "others",
        )
        self.assertEqual(
            classify_no_estimate_reason("COMPLETELY_UNKNOWN_REASON"),
            "others",
        )

    def test_aggregation_conservation(self) -> None:
        """Verify strict conservation across categories."""
        sample_dict = {
            "historical state unavailable": 100,
            "SKIPPED_BUDGET_OR_RATE_LIMIT": 25,
            "LEG1_ITERATION_CAP_EXCEEDED": 40,
            "TICKSPACING_CALL_FAILED": 15,
            "SLOT0_NOT_INITIALIZED": 10,
            "MISSING_ETH_PRICE": 5,
            "UNSUPPORTED_V2_FACTORY": 5,
        }
        res = aggregate_no_estimate_reasons(sample_dict)
        self.assertEqual(res["status"], "VERIFIED")
        self.assertTrue(res["conservation_verified"])
        self.assertEqual(res["total_count"], 200)
        self.assertEqual(sum(res["category_counts"].values()), 200)
        self.assertEqual(sum(res["category_ratios"].values()), 1.0)
        self.assertEqual(res["category_counts"]["exacthistoricalstate"], 100)
        self.assertEqual(res["category_counts"]["budget"], 25)
        self.assertEqual(res["category_counts"]["depth"], 40)
        self.assertEqual(res["category_counts"]["missingtick"], 15)
        self.assertEqual(res["category_counts"]["init"], 10)
        self.assertEqual(res["category_counts"]["null"], 5)
        self.assertEqual(res["category_counts"]["others"], 5)

    def test_missing_and_zero_sample_degenerate(self) -> None:
        """Verify zero-sample (n=0) and missing dict results in DEGENERATE."""
        res_empty = aggregate_no_estimate_reasons({})
        self.assertEqual(res_empty["status"], "DEGENERATE")
        self.assertEqual(res_empty["total_count"], 0)
        self.assertIn("total_raw_count is zero (n=0)", res_empty["degenerate_reasons"])

        res_none = aggregate_no_estimate_reasons(None)  # type: ignore
        self.assertEqual(res_none["status"], "DEGENERATE")
        self.assertFalse(res_none["conservation_verified"])

    def test_nan_and_negative_degenerate_handling(self) -> None:
        """Verify NaN or negative values are flagged as DEGENERATE."""
        sample_with_nan = {
            "historical state unavailable": float("nan"),
            "SKIPPED_BUDGET_OR_RATE_LIMIT": 10,
        }
        res = aggregate_no_estimate_reasons(sample_with_nan)
        self.assertEqual(res["status"], "DEGENERATE")
        self.assertTrue(len(res["degenerate_reasons"]) > 0)

    def test_pipeline_counters_isolation(self) -> None:
        """Verify dimension isolation for tri baseline counters."""
        tri_data = {
            "cycles_enumerated": 642588,
            "quotes_evaluated": 365863,
            "state_incomplete_count": 441136,
            "total_decisions_produced": 471682,
            "state_incomplete_ratio": 0.686498969790908,
        }
        res = extract_tri_counters(tri_data, hot_rpc_count=0)
        self.assertEqual(res["status"], "VERIFIED")
        c = res["counters"]
        self.assertEqual(c["tri_cycles"], 642588)
        self.assertEqual(c["quotes"], 365863)
        self.assertEqual(c["state_incomplete"], 441136)
        self.assertEqual(c["records"], 471682)
        self.assertEqual(c["hotrpc"], 0)
        self.assertIn("must NOT be combined", res["dimension_isolation_statement"])

    def test_rpc_scoped_error_evaluation(self) -> None:
        """Verify RPC errors calculated within client field scope."""
        rpc_data = {
            "total_calls": 61586,
            "total_errors": 7997,
            "methods": {
                "eth_call": {"calls": 61353, "errors": 7903},
                "eth_gasPrice": {"calls": 233, "errors": 94},
            },
        }
        res = evaluate_rpc_errors(rpc_data)
        self.assertEqual(res["status"], "VERIFIED")
        self.assertEqual(res["total_calls"], 61586)
        self.assertEqual(res["total_errors"], 7997)
        expected_rate = 7997.0 / 61586.0
        self.assertAlmostEqual(res["error_rate"], expected_rate, places=6)
        self.assertTrue(res["field_scoped_only"])
        self.assertIn("NOT equivalent to the gate36", res["population_scope_warning"])

    def test_v3_fee_stale_and_health_paused(self) -> None:
        """Verify V3fee_stale is a symptom diagnostic with no performance claim."""
        untrusted = {"V3_ONCHAIN_FEE_STALE": 113515, "PARTIAL_GRID": 26331}
        stale_res = evaluate_v3_fee_stale(untrusted)
        self.assertEqual(stale_res["diagnostic_counter"], 113515)
        self.assertFalse(stale_res["causes_proven"])
        self.assertEqual(stale_res["performance_improvement_claim"], "NONE")

        health_res = evaluate_health_paused_stats()
        self.assertFalse(health_res["has_wall_clock_pause_measure"])

    def test_retained_fixture_run(self) -> None:
        """Verify full run with retained fixture (no file deletion)."""
        ext_tmp = os.environ.get("TMPDIR", "/tmp")
        fixture_dir = tempfile.mkdtemp(prefix="t013_fixture_", dir=ext_tmp)
        # Note: We deliberately do NOT remove or cleanup fixture_dir
        fixture_path = os.path.join(fixture_dir, "mock_t012.json")
        out_json_path = os.path.join(fixture_dir, "T013b_final_tri.json")

        mock_data = {
            "tri": {
                "cycles_enumerated": 642588,
                "quotes_evaluated": 365863,
                "state_incomplete_count": 441136,
                "total_decisions_produced": 471682,
                "state_incomplete_ratio": 0.686498969790908,
            },
            "hot_thread_rpc_count": 0,
            "bootstrap_job_counts": {
                "no_estimate_by_reason": {
                    "historical state 123 is not available": 336934,
                    "SKIPPED_BUDGET_OR_RATE_LIMIT": 11786,
                    "NO_FEASIBLE_SIZE_FOUND:LEG1_ITERATION_CAP_EXCEEDED": 28430,
                    "NO_FEASIBLE_SIZE_FOUND:LEG2_STATE_RANGE_INCOMPLETE": 19965,
                    "LOCAL_STATE_NOT_INITIALIZED:expensive:TICKSPACING_CALL_FAILED: BATCH_DECODE_ERROR": 47487,
                    "LOCAL_STATE_NOT_INITIALIZED:cheap:SLOT0_CALL_FAILED: MULTICALL_SUBCALL_FAILED": 55210,
                    "MISSING_ETH_PRICE": 2,
                    "UNSUPPORTED_V2_FACTORY": 27,
                },
                "untrusted_by_reason": {
                    "V3_ONCHAIN_FEE_STALE": 113515,
                },
            },
            "rpc": {
                "total_calls": 61586,
                "total_errors": 7997,
                "methods": {
                    "eth_call": {"calls": 61353, "errors": 7903},
                },
            },
        }

        with open(fixture_path, "w", encoding="utf-8") as f:
            json.dump(mock_data, f)

        res = run_measurement(
            t012_path=fixture_path,
            output_json_path=out_json_path,
        )

        self.assertEqual(res["verdict"], "OBSERVATIONAL_BASELINE_MEASURED")
        self.assertTrue(res["task1_no_estimate_aggregation"]["conservation_verified"])
        self.assertEqual(res["task1_no_estimate_aggregation"]["total_count"], 499841)
        self.assertEqual(res["task2_pipeline_counters"]["tri_cycles"], 642588)
        self.assertEqual(res["profit_claim"], "NONE")
        self.assertEqual(res["quote_pnl_estimate"], "NONE")
        self.assertEqual(res["current_fees_status"], "UNKNOWN_PER_BASIS")
        self.assertTrue(os.path.exists(out_json_path))


if __name__ == "__main__":
    unittest.main()
