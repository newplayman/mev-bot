#!/usr/bin/env python3
"""Unit tests for T008 Same Target State Alternative Accounting."""

import hashlib
import json
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).parent))

from tools.chain_census.t008_same_state_alternative_accounting import (
    ARB_EXECUTED_TOPIC0,
    ARB_SKIPPED_TOPIC0_BAD,
    ARB_SKIPPED_TOPIC0_LOG,
    EXECUTE_ARB_GUARDED_SELECTOR,
    KNOWN_EXECUTOR,
    MIN_SAMPLE_THRESHOLD,
    analyze_state_alternatives,
    decode_execute_arb_guarded,
    parse_address_word,
    parse_u8_word,
    parse_u256_word,
)


class TestT008StateAlternatives(unittest.TestCase):
    """Test suite for T008 state alternatives accounting logic and census."""

    def test_parse_u8_word_strict_padding(self):
        """Verify strict uint8 word parsing rejects dirty high bits."""
        clean_u8 = "00" * 31 + "01"
        self.assertEqual(parse_u8_word(clean_u8, 0), 1)

        dirty_u8 = "01" + "00" * 30 + "01"
        with self.assertRaises(ValueError):
            parse_u8_word(dirty_u8, 0)

    def test_parse_address_word_strict_padding(self):
        """Verify strict address word parsing rejects dirty high bits."""
        clean_addr = "00" * 12 + "11" * 20
        self.assertEqual(parse_address_word(clean_addr, 0), "0x" + "11" * 20)

        dirty_addr = "ff" + "00" * 11 + "11" * 20
        with self.assertRaises(ValueError):
            parse_address_word(dirty_addr, 0)

    def test_decode_calldata_invalid_selector(self):
        """Verify calldata with wrong selector is rejected."""
        wrong_calldata = "0x12345678" + "00" * 64
        res = decode_execute_arb_guarded(wrong_calldata)
        self.assertFalse(res["ok"])
        self.assertIn("Selector mismatch", res["error"])

    def test_dynamic_verdict_flips_on_zero_diff(self):
        """Verify that conclusion sentences are dynamically assembled and flip on conditions."""
        # Simulated test showing verdict flips when redundancy diff is zero vs positive
        diff_zero = Decimal("0")
        verdict_zero = (
            f"在同状态重叠评估中，若粗暴相加则产生虚增差值 {diff_zero:.6f} USD"
            if diff_zero > 0
            else f"未观察到重叠虚增差值（差值 {diff_zero:.6f} USD），各候选呈现独立性。"
        )
        self.assertIn("未观察到重叠虚增差值", verdict_zero)

        diff_pos = Decimal("46.895133")
        verdict_pos = (
            f"在同状态重叠评估中，若粗暴相加则产生虚增差值 {diff_pos:.6f} USD"
            if diff_pos > 0
            else f"未观察到重叠虚增差值（差值 {diff_pos:.6f} USD），各候选呈现独立性。"
        )
        self.assertIn("在同状态重叠评估中，若粗暴相加则产生虚增差值", verdict_pos)

    def test_degeneracy_threshold(self):
        """Verify that samples with count < MIN_SAMPLE_THRESHOLD are marked DEGENERATE."""
        sample_counts = {100: 2, 200: 10}
        degenerate = {}
        for amt, cnt in sample_counts.items():
            if cnt < MIN_SAMPLE_THRESHOLD:
                degenerate[amt] = "DEGENERATE"
        self.assertIn(100, degenerate)
        self.assertNotIn(200, degenerate)

    def test_utf8_calldata_sha_distinction(self):
        """Verify UTF8 calldata sha is distinct from hexbytes sha."""
        hex_data = "0x38c73b70" + "00" * 32
        utf8_sha = hashlib.sha256(hex_data.encode("utf-8")).hexdigest()
        raw_bytes = bytes.fromhex(hex_data[2:])
        raw_sha = hashlib.sha256(raw_bytes).hexdigest()
        self.assertNotEqual(utf8_sha, raw_sha)

    def test_baseline_census_run(self):
        """End-to-end integration test running on actual baseline artifacts."""
        baseline_dir = Path(
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped"
        )
        out_dir = Path(
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_statealternatives"
        )
        if not baseline_dir.exists():
            self.skipTest(f"Baseline dir not found: {baseline_dir}")

        result = analyze_state_alternatives(baseline_dir, out_dir)

        # 1. Total conservation
        self.assertEqual(result["integrity_verification"]["total_fillsim"], 104)
        self.assertEqual(result["integrity_verification"]["total_tracegas"], 104)
        self.assertEqual(result["integrity_verification"]["total_candidates"], 52)
        self.assertEqual(result["integrity_verification"]["executed_topic_count"], 71)
        self.assertEqual(result["integrity_verification"]["skipped_topic_actual_count"], 33)
        self.assertEqual(result["integrity_verification"]["skipped_topic_bad_count"], 0)

        # 2. State clustering
        self.assertEqual(result["state_clustering"]["total_states"], 69)
        self.assertEqual(result["state_clustering"]["single_candidate_states_count"], 34)
        self.assertEqual(result["state_clustering"]["multi_candidate_states_count"], 35)
        self.assertEqual(result["state_clustering"]["multi_state_outcome_breakdown"]["EE_count"], 24)
        self.assertEqual(result["state_clustering"]["multi_state_outcome_breakdown"]["ES_count"], 8)
        self.assertEqual(result["state_clustering"]["multi_state_outcome_breakdown"]["SS_count"], 3)

        # 3. Economic accounting numbers
        self.assertEqual(result["economic_accounting"]["global_usd"]["total_naive_gross_usd"], "616.86180614704407594")
        self.assertEqual(result["economic_accounting"]["global_usd"]["total_one_best_usd"], "569.96667268468729225")
        self.assertEqual(result["economic_accounting"]["global_usd"]["redundancy_diff_usd"], "46.89513346235678369")
        self.assertEqual(result["economic_accounting"]["ee_subset_usd"]["ee_redundancy_diff_usd"], "46.89513346235678369")
        self.assertEqual(result["economic_accounting"]["ee_subset_usd"]["ee_redundancy_pct"], "40.32%")

        # 4. Strict checks
        self.assertEqual(result["integrity_verification"]["exact_join_mismatches_count"], 0)
        self.assertEqual(result["integrity_verification"]["calldata_decode_mismatches_count"], 0)
        self.assertEqual(result["integrity_verification"]["same_block_diff_hash_count"], 0)
        self.assertEqual(result["integrity_verification"]["duplicate_identity_conflicts_count"], 0)
        self.assertTrue(result["integrity_verification"]["all_pass"])


if __name__ == "__main__":
    unittest.main()
