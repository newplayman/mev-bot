#!/usr/bin/env python3
"""
tools/onchain_research/gen_g003_test.py
Unit tests for G-003 audit tools:
- Checks feed timestamp UTC conversion, weekday parsing, unit conversion (1e8 -> USD).
- Checks bytecode caller equality guard validator.
- Checks bounty findings schema, non-exhaustive coverage denominator and INSUFFICIENT_EVIDENCE verdict.
Retains test data files in external named directory without auto-deletion.
"""

import unittest
import os
import sys
import json
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from gen_g003_audit import (
    parse_feed_round,
    analyze_oracle_opening_feed,
    validate_caller_guard_bytecode,
    analyze_bounty_mechanics,
    ADDRS
)

TEST_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g003/fix1")


class TestGenG003(unittest.TestCase):
    def setUp(self):
        TEST_DIR.mkdir(parents=True, exist_ok=True)
        self.test_feed_path = TEST_DIR / "retained_test_feed_sample.jsonl"
        # Write test feed sample without auto-deletion (retained file)
        feed_records = [
            {"round": 101, "answer": 12550000000, "updatedAt": 1727481600},  # 2024-09-28T00:00:00Z, Saturday (weekday=5)
            {"round": 102, "answer": 12600000000, "updatedAt": 1727654400},  # 2024-09-30T00:00:00Z, Monday (weekday=0, gap 48h)
            {"round": 103, "answer": 12500000000, "updatedAt": 1727703030}   # 2024-09-30T13:30:30Z, Monday
        ]
        with open(self.test_feed_path, "w") as f:
            for r in feed_records:
                f.write(json.dumps(r) + "\n")

    def test_feed_parsing_and_unit_conversion(self):
        # Round 101: 1727481600 -> 2024-09-28T00:00:00+00:00, weekday 5 (Saturday)
        parsed = parse_feed_round({"round": 101, "answer": 12550000000, "updatedAt": 1727481600})
        self.assertEqual(parsed["round"], 101)
        self.assertEqual(parsed["weekday"], 5)
        self.assertIn("2024-09-28", parsed["utc_iso"])
        self.assertAlmostEqual(parsed["price_usd"], 125.50, places=2)

    def test_oracle_feed_gaps_and_verdict(self):
        res = analyze_oracle_opening_feed(str(self.test_feed_path))
        self.assertEqual(res["rounds_count"], 3)
        self.assertEqual(len(res["max_weekend_gaps"]), 2)
        top_gap = res["max_weekend_gaps"][0]
        # Check gap between 1727481600 and 1727654400 is 172800s (48.0 hours)
        self.assertEqual(top_gap["gap_seconds"], 172800)
        self.assertEqual(top_gap["gap_hours"], 48.0)
        # Check verdict is INSUFFICIENT_EVIDENCE
        self.assertEqual(res["overall_verdict"], "INSUFFICIENT_EVIDENCE")
        self.assertIn("NOT_TRADABLE_EDGE", res["tradable_edge_assessment"])
        self.assertIn("Morpho Blue", res["venue_coverage"]["inspected_contracts"][0]["protocol"])

    def test_caller_guard_bytecode_validator(self):
        # Synthetic bytecode containing CALLER (0x33) -> PUSH32 target -> AND -> EQ -> JUMPI
        caller_code = "6000336001600160a01b037f000000000000000000000000b078cc304a0b264c5f3680dc0488954accd02e87161461064d57"
        check_pos = validate_caller_guard_bytecode(caller_code, "0xb078cc304a0b264c5f3680dc0488954accd02e87")
        self.assertTrue(check_pos["has_guard"])
        self.assertEqual(check_pos["pc"], "0x2")

        # Non-guarded bytecode
        check_neg = validate_caller_guard_bytecode("600060205260206000f3", "0xb078cc304a0b264c5f3680dc0488954accd02e87")
        self.assertFalse(check_neg["has_guard"])

    def test_bounty_mechanics_schema_and_verdict(self):
        res = analyze_bounty_mechanics()
        self.assertEqual(res["overall_verdict"], "INSUFFICIENT_EVIDENCE")
        self.assertIn("3 inspected functions", res["coverage_denominator"])
        funcs = {f["name"]: f for f in res["inspected_functions"]}
        self.assertIn("Staking.rebase", funcs)
        self.assertIn("Distributor.distribute", funcs)
        self.assertIn("TWAP.checkpoint", funcs)

        # Full addresses are verified (42 chars, checksummed or lower)
        for f in res["inspected_functions"]:
            self.assertEqual(len(f["contract_address"]), 42)
            self.assertTrue(f["contract_address"].startswith("0x"))

        # Distributor is restricted, Staking and TWAP are anyone-callable
        self.assertIn("RESTRICTED_ACCESS", funcs["Distributor.distribute"]["reward_semantics"])
        self.assertIn("UNKNOWN", funcs["Staking.rebase"]["reward_semantics"])
        self.assertIn("UNKNOWN", funcs["TWAP.checkpoint"]["reward_semantics"])


if __name__ == "__main__":
    unittest.main()
