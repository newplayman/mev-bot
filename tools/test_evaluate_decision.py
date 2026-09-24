#!/usr/bin/env python3
"""
Unit tests for Phase 0 Decision Evaluator (tools/evaluate_decision.py).
Zero-network test conforming to Audit 12 Section 1.1, R13-C, and R14-WP3.
"""

import sys
import json
import unittest
from pathlib import Path
from typing import Dict, Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.evaluate_decision import evaluate_decision

THREE_STATES = {"WORTH_PHASE1", "NOT_COMPETITIVE_WITH_FREE_INFRA", "INSUFFICIENT_EVIDENCE"}


def make_valid_mock_data() -> Dict[str, Any]:
    """Construct complete synthetic report data satisfying all E1-E4 gates."""
    return {
        "capability": {
            "endpoints": {
                "ep1": {
                    "websocket_capability": {"pending_subscribe_ok": True},
                    "eip_1898_supported": True,
                    "historical_state_depth": {"head-128": {"supported": True}},
                    "eth_getLogs_capability": {"wildcard": {"max_block_span": 200}},
                },
                "ep2": {
                    "websocket_capability": {"pending_subscribe_ok": False},
                    "eip_1898_supported": True,
                    "historical_state_depth": {"head-128": {"supported": False}},
                    "eth_getLogs_capability": {"wildcard": {"max_block_span": 50}},
                },
            }
        },
        "latency": {
            "rtt_distribution_by_endpoint": {
                "ep1": {"sample_count": 100, "p50_ms": 100.0},
                "ep2": {"sample_count": 100, "p50_ms": 120.0},
            }
        },
        "pending": {
            "aggregate": {
                "overall_visibility_ratio": 0.45,
                "total_mined_transactions": 1200,
            }
        },
        "census": {
            "observation_window": {
                "total_consecutive_blocks": 2000,
            },
            "categories": {
                "cyclic_arbitrage": {"status": "ACTIVE", "event_count": 25},
                "sandwich": {"status": "ACTIVE", "event_count": 8},
                "liquidation": {"status": "DEGENERATE", "event_count": 0},
            },
        },
    }


class TestEvaluateDecision(unittest.TestCase):
    def test_evaluate_decision_output(self):
        report = evaluate_decision()
        self.assertIn("decision", report)
        self.assertIn(
            report["decision"],
            ["WORTH_PHASE1", "NOT_COMPETITIVE_WITH_FREE_INFRA", "INSUFFICIENT_EVIDENCE", "INSUFFICIENT_DATA"]
        )
        self.assertIn("citations", report)
        self.assertIn("source_charter", report["citations"])
        self.assertIn("source_audit11", report["citations"])
        self.assertIn("input_manifest", report)
        self.assertGreater(len(report["input_manifest"]["inputs"]), 0)

        # Appended assertions for R14-WP3 three-state & strategy separation
        self.assertIn(report["decision"], THREE_STATES)
        self.assertIn("strategies", report)
        self.assertIn("by_strategy", report)
        for strat_key in ("mempool", "backrun", "other"):
            self.assertIn(strat_key, report["strategies"])
            self.assertIn(report["strategies"][strat_key]["decision"], THREE_STATES)

        expr_names = [e["name"] for e in report["evaluation_matrix"]["expressions"]]
        self.assertEqual(
            expr_names,
            [
                "E1_PENDING_MEMPOOL_VISIBILITY",
                "E2_HISTORICAL_STATE_DEPTH",
                "E3_WILDCARD_LOG_SPAN",
                "E4_ACTIVE_INCUMBENTS_OBSERVED",
            ],
        )

    def test_e1_e2_e3_pass_but_e4_no_evidence_not_worth(self):
        """E1/E2/E3 satisfied but E4 has no evidence (or fails) must NEVER yield WORTH_PHASE1."""
        # Case A: E4 missing evidence (empty categories / missing observation window)
        data_missing_e4 = make_valid_mock_data()
        data_missing_e4["census"] = {"observation_window": {}, "categories": {}}
        report_a = evaluate_decision(loaded_data_override=data_missing_e4, write_output=False)
        self.assertNotEqual(report_a["decision"], "WORTH_PHASE1")
        self.assertEqual(report_a["decision"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(report_a["strategies"]["mempool"]["decision"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(report_a["strategies"]["backrun"]["decision"], "INSUFFICIENT_EVIDENCE")

        # Case B: E4 observed with sufficient window (2000 blocks) but 0 incumbents found
        data_zero_e4 = make_valid_mock_data()
        data_zero_e4["census"]["categories"]["cyclic_arbitrage"]["event_count"] = 0
        data_zero_e4["census"]["categories"]["sandwich"]["event_count"] = 0
        report_b = evaluate_decision(loaded_data_override=data_zero_e4, write_output=False)
        self.assertNotEqual(report_b["decision"], "WORTH_PHASE1")
        self.assertEqual(report_b["decision"], "NOT_COMPETITIVE_WITH_FREE_INFRA")
        self.assertEqual(report_b["strategies"]["mempool"]["decision"], "NOT_COMPETITIVE_WITH_FREE_INFRA")
        self.assertEqual(report_b["strategies"]["backrun"]["decision"], "NOT_COMPETITIVE_WITH_FREE_INFRA")

    def test_mined_200_high_visibility_is_insufficient_evidence(self):
        """100-499 mined samples (e.g. mined=200) with high visibility must be INSUFFICIENT_EVIDENCE, not NOT_COMPETITIVE."""
        data = make_valid_mock_data()
        data["pending"]["aggregate"]["overall_visibility_ratio"] = 0.92
        data["pending"]["aggregate"]["total_mined_transactions"] = 200

        report = evaluate_decision(loaded_data_override=data, write_output=False)
        e1_expr = report["evaluation_matrix"]["expressions"][0]
        self.assertEqual(e1_expr["name"], "E1_PENDING_MEMPOOL_VISIBILITY")
        self.assertEqual(e1_expr["status"], "INSUFFICIENT_SAMPLE")
        self.assertFalse(e1_expr["sample_sufficient"])

        self.assertEqual(report["decision"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(report["strategies"]["mempool"]["decision"], "INSUFFICIENT_EVIDENCE")
        # Backrun does not depend on pending mempool sample
        self.assertEqual(report["strategies"]["backrun"]["decision"], "WORTH_PHASE1")

    def test_all_gates_satisfied_with_complete_data_worth_phase1(self):
        """When data is complete and E1, E2, E3, E4 all pass, decision is WORTH_PHASE1."""
        data = make_valid_mock_data()
        report = evaluate_decision(loaded_data_override=data, write_output=False)
        self.assertEqual(report["decision"], "WORTH_PHASE1")
        self.assertEqual(report["strategies"]["mempool"]["decision"], "WORTH_PHASE1")
        self.assertEqual(report["strategies"]["backrun"]["decision"], "WORTH_PHASE1")
        for expr in report["evaluation_matrix"]["expressions"]:
            self.assertEqual(expr["status"], "PASS")
            self.assertTrue(expr["evaluated_value"])

    def test_missing_file_or_field_does_not_become_zero(self):
        """Missing file or missing field must be recorded as None / MISSING_DATA and yield INSUFFICIENT_EVIDENCE, never converted to 0."""
        # 1. Missing input file
        data_missing_file = make_valid_mock_data()
        data_missing_file["census"] = None
        report_missing_file = evaluate_decision(loaded_data_override=data_missing_file, write_output=False)
        self.assertEqual(report_missing_file["decision"], "INSUFFICIENT_EVIDENCE")
        for s in ("mempool", "backrun", "other"):
            self.assertEqual(report_missing_file["strategies"][s]["decision"], "INSUFFICIENT_EVIDENCE")

        # 2. Missing pending fields (aggregate empty)
        data_missing_pen_field = make_valid_mock_data()
        data_missing_pen_field["pending"] = {"aggregate": {}}
        report_pen = evaluate_decision(loaded_data_override=data_missing_pen_field, write_output=False)
        metrics_pen = report_pen["evaluation_matrix"]["metrics"]
        self.assertIsNone(metrics_pen["visibility_ratio"])
        self.assertIsNone(metrics_pen["total_mined_observed"])
        self.assertEqual(report_pen["evaluation_matrix"]["expressions"][0]["status"], "MISSING_DATA")
        self.assertEqual(report_pen["decision"], "INSUFFICIENT_EVIDENCE")

        # 3. Missing census fields
        data_missing_cen_field = make_valid_mock_data()
        data_missing_cen_field["census"] = {"observation_window": {"total_consecutive_blocks": 2000}, "categories": {}}
        report_cen = evaluate_decision(loaded_data_override=data_missing_cen_field, write_output=False)
        metrics_cen = report_cen["evaluation_matrix"]["metrics"]
        self.assertIsNone(metrics_cen["observed_cyclic_arbitrages"])
        self.assertIsNone(metrics_cen["observed_sandwiches"])
        self.assertEqual(report_cen["evaluation_matrix"]["expressions"][3]["status"], "MISSING_DATA")
        self.assertEqual(report_cen["decision"], "INSUFFICIENT_EVIDENCE")

    def test_strategy_separation_pending_invisibility_does_not_fail_backrun(self):
        """Pending mempool invisibility fails mempool strategy, but does not veto post-trade backrun strategy."""
        data = make_valid_mock_data()
        data["pending"]["aggregate"]["overall_visibility_ratio"] = 0.01  # < 0.10
        data["pending"]["aggregate"]["total_mined_transactions"] = 5000  # >= 500

        report = evaluate_decision(loaded_data_override=data, write_output=False)
        self.assertEqual(report["strategies"]["mempool"]["decision"], "NOT_COMPETITIVE_WITH_FREE_INFRA")
        self.assertEqual(report["strategies"]["backrun"]["decision"], "WORTH_PHASE1")
        self.assertEqual(report["strategies"]["other"]["decision"], "INSUFFICIENT_EVIDENCE")
        self.assertEqual(
            report["strategies"]["other"]["gate_results"]["LIQUIDATION_CENSUS_OBSERVATION"]["status"],
            "DEGENERATE",
        )


if __name__ == "__main__":
    unittest.main()
