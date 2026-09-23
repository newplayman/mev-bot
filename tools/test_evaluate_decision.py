#!/usr/bin/env python3
"""
Unit tests for Phase 0 Decision Evaluator (tools/evaluate_decision.py).
Zero-network test conforming to Audit 12 Section 1.1 and R13-C.
"""

import sys
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.evaluate_decision import evaluate_decision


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


if __name__ == "__main__":
    unittest.main()
