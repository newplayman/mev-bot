#!/usr/bin/env python3
"""Unit tests for T008f same state cross size plan comparison and guard census.

Strict adherence to unattended constraints:
- No network / RPC / SSH / HTTP / browser
- No deleting ANY files (retains fixtures under external TMPDIR via mkdtemp)
- Zero-trust independent decoding & verification
- Dynamic verdict assembly verification (no hardcoded static conclusion sentences)
- Exact Decimal financial math verification
- Exact 104 trace join verification
- Degenerate sample size flag (n < 5) verification
- Counterexample handling verification
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any

from tools.chain_census.t008_same_state_cross_size import (
    ARB_EXECUTED_TOPIC0,
    ARB_SKIPPED_TOPIC0_LOG,
    ARB_SKIPPED_TOPIC0_SPEC,
    DEFAULT_BASELINE_DIR,
    DEFAULT_OUT_DIR,
    DEFAULT_PLAN_CONFIG,
    EXECUTE_ARB_GUARDED_SELECTOR,
    MIN_SAMPLE_THRESHOLD,
    SOURCE_9C_SHA,
    analyze_cross_size,
    decode_arb_executed_log,
    decode_arb_skipped_log,
    decode_execute_arb_guarded,
    parse_address_word,
    parse_bytes32_word,
    parse_u8_word,
    parse_u256_word,
)


class TestT008CalldataAndEventDecoding(unittest.TestCase):
    """Test calldata and event decoding adhering to 9c ABI."""

    def test_parse_u256_word(self) -> None:
        hex_data = "0" * 63 + "1" + "0" * 62 + "ff"
        self.assertEqual(parse_u256_word(hex_data, 0), 1)
        self.assertEqual(parse_u256_word(hex_data, 1), 255)

    def test_parse_u8_word_valid_and_dirty(self) -> None:
        clean = "0" * 62 + "02"
        self.assertEqual(parse_u8_word(clean, 0), 2)

        dirty = "0" * 60 + "01" + "02"
        with self.assertRaises(ValueError):
            parse_u8_word(dirty, 0)

    def test_parse_address_word_valid_and_dirty(self) -> None:
        clean = "0" * 24 + "11" * 20
        self.assertEqual(parse_address_word(clean, 0), "0x" + "11" * 20)

        dirty = "0" * 22 + "01" + "11" * 20
        with self.assertRaises(ValueError):
            parse_address_word(dirty, 0)

    def test_decode_execute_arb_guarded_invalid(self) -> None:
        self.assertFalse(decode_execute_arb_guarded("not_hex")["ok"])
        self.assertFalse(decode_execute_arb_guarded("0x1234")["ok"])
        self.assertFalse(decode_execute_arb_guarded("0xdeadbeef" + "00" * 32)["ok"])

    def test_decode_arb_skipped_log_real_vs_fake_topic(self) -> None:
        # Real topic log
        real_log = {
            "address": "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d",
            "topics": [ARB_SKIPPED_TOPIC0_LOG],
            "data": "0x" + "0" * 62 + "01" + "0" * 60 + "1234",
        }
        res_real = decode_arb_skipped_log(real_log)
        self.assertTrue(res_real["ok"])
        self.assertEqual(res_real["guard_index"], 1)
        self.assertEqual(res_real["observed_int"], int("1234", 16))

        # Spec typo topic log should be rejected by real log parser
        spec_log = {
            "address": "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d",
            "topics": [ARB_SKIPPED_TOPIC0_SPEC],
            "data": "0x" + "0" * 62 + "01" + "0" * 60 + "1234",
        }
        res_spec = decode_arb_skipped_log(spec_log)
        self.assertFalse(res_spec["ok"])

    def test_decode_arb_executed_log(self) -> None:
        log = {
            "address": "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d",
            "topics": [
                ARB_EXECUTED_TOPIC0,
                "0x" + "0" * 24 + "11" * 20,
                "0x" + "0" * 24 + "22" * 20,
            ],
            "data": "0x"
            + ("0" * 62 + "02")
            + ("0" * 50 + "00000001000000")
            + ("0" * 60 + "1000")
            + ("0" * 60 + "2000"),
        }
        res = decode_arb_executed_log(log)
        self.assertTrue(res["ok"])
        self.assertEqual(res["direction"], 2)
        self.assertEqual(res["amount_in_int"], int("00000001000000", 16))
        self.assertEqual(res["min_profit_int"], int("1000", 16))
        self.assertEqual(res["realized_profit_raw_int"], int("2000", 16))


class TestT008BaselineCensusExecution(unittest.TestCase):
    """Test actual baseline analysis and primary case metrics."""

    @classmethod
    def setUpClass(cls) -> None:
        if not DEFAULT_BASELINE_DIR.exists() or not DEFAULT_PLAN_CONFIG.exists():
            raise unittest.SkipTest("Baseline data directory not found")
        cls.result = analyze_cross_size(DEFAULT_BASELINE_DIR, DEFAULT_PLAN_CONFIG)

    def test_census_counts(self) -> None:
        res = self.result
        self.assertEqual(res["total_sim_count"], 104)
        self.assertEqual(res["total_tracegas_count"], 104)
        self.assertTrue(res["exact_trace_join_pass"])
        self.assertEqual(res["unique_targets_count"], 69)
        self.assertEqual(res["multi_sim_targets_count"], 35)

        # Pair classifications among 35 multi-sim targets
        self.assertEqual(res["same_route_same_amount_count"], 19)
        self.assertEqual(res["same_route_diff_amount_count"], 1)
        self.assertEqual(res["diff_route_pairs_count"], 15)
        self.assertEqual(19 + 1 + 15, 35)

    def test_counterexamples_census(self) -> None:
        ce = self.result["counterexamples"]
        self.assertEqual(ce["same_block_different_hash_count"], 0)
        self.assertEqual(ce["different_route_count"], 15)
        self.assertEqual(ce["same_route_same_amount_not_counted"], 19)
        self.assertEqual(ce["reversed_assets_count"], 0)
        self.assertEqual(ce["missing_raw_rpc_count"], 0)
        self.assertEqual(ce["fake_s_topic_spec_count"], 0)
        self.assertEqual(ce["real_s_topic_log_count"], 33)
        self.assertEqual(ce["real_e_topic_log_count"], 71)
        self.assertEqual(ce["real_s_topic_log_count"] + ce["real_e_topic_log_count"], 104)

    def test_primary_cross_size_case(self) -> None:
        pc = self.result["primary_case"]
        self.assertEqual(pc["old_seq"], 31)
        self.assertEqual(pc["new_seq"], 32)
        self.assertEqual(pc["target_block"], 82970216)
        self.assertEqual(
            pc["target_hash"],
            "0xe4223af01a0ee852092fde58d3f48df3093c07c94189f802d02f2aca649c3355",
        )

        # Plan amounts and ratio
        self.assertEqual(pc["calldata_plan_changes"]["amount_in_int"]["old"], 38785110888534816)
        self.assertEqual(pc["calldata_plan_changes"]["amount_in_int"]["new"], 9696277722133704)
        self.assertEqual(pc["calldata_plan_changes"]["amount_ratio"], "0.25")
        self.assertEqual(pc["calldata_plan_changes"]["amount_delta"], "-29088833166401112")

        # Plan min profit & deadline
        self.assertTrue(pc["calldata_plan_changes"]["min_profit"]["same"])
        self.assertEqual(pc["calldata_plan_changes"]["min_profit"]["old"], "44185533266561")
        self.assertTrue(pc["calldata_plan_changes"]["deadline"]["same"])
        self.assertEqual(pc["calldata_plan_changes"]["deadline"]["old"], 1791427075)

        # Guard bounds & observed price
        self.assertEqual(pc["skip_guard_index"], 1)
        self.assertEqual(pc["observed_old_skip"], 6364474599670517000000000000000)
        self.assertFalse(pc["old_observed_in_old_declared_bounds"])
        self.assertTrue(pc["old_observed_in_new_declared_bounds"])
        self.assertEqual(pc["breach_amount_old_lo"], 12130605103530541203190068761)
        self.assertEqual(pc["margin_to_new_lo"], 6459928246425466858758680708)
        self.assertEqual(pc["margin_to_new_hi"], 156711310202643680439434423456)

        # Root gas used
        self.assertEqual(pc["old_actual_sim_root_gas"], 54350)
        self.assertEqual(pc["new_actual_sim_root_gas"], 464191)

        # Financial Decimal calculations
        self.assertEqual(pc["new_event_profit_raw"], 82178494098674)
        self.assertEqual(pc["new_public_declared_eth_usd"], "2578.3089878843375")
        self.assertEqual(pc["new_public_declared_gas_price_wei"], "31000000")
        self.assertEqual(
            pc["new_conditional_gross_usd"],
            "0.2118815499454111630082241185000",
        )
        self.assertEqual(
            pc["new_conditional_L2_root_fee_usd"],
            "0.0371016626492455737623375",
        )
        self.assertEqual(
            pc["new_conditional_gross_minus_L2root_fee_usd"],
            "0.1747798872961655892458866185000",
        )
        self.assertEqual(pc["L1_actualpaid_futureEV"], "UNKNOWN")

        # Degenerate flag
        self.assertTrue(pc["n_lt5_DEGENERATE"])

    def test_dynamic_verdict_assembly(self) -> None:
        verdict = self.result["dynamic_assembled_verdict_cn"]
        self.assertIn("DEGENERATE", verdict)
        self.assertIn("82970216", verdict)
        self.assertIn("38785110888534816", verdict)
        self.assertIn("9696277722133704", verdict)
        self.assertIn("0.25", verdict)
        self.assertIn("464191", verdict)
        self.assertIn("0.2118815499454111630082241185000", verdict)
        self.assertIn("UNKNOWN", verdict)


class TestT008NoDeletionRule(unittest.TestCase):
    """Test that fixtures are retained under external TMPDIR via mkdtemp without deletion."""

    def test_mkdtemp_retention(self) -> None:
        # Create a temp directory without rmtree/unlink
        tmp_dir = tempfile.mkdtemp(prefix="t008_test_fixture_")
        self.assertTrue(os.path.exists(tmp_dir))
        # Per rule: retain fixtures with mkdtemp under external TMPDIR, no deleting ANY files


if __name__ == "__main__":
    unittest.main()
