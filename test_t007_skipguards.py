#!/usr/bin/env python3
"""Comprehensive test suite for T007l SkipGuards Census and ABI Analysis.

Covers:
- Strict ABI decoding against 9c Rust source layout
- Malformed calldata (selector, padding, dirty bits, truncated)
- Forgedgas detection
- Tracegas / Fillsim conflict handling
- Absent offset and partial coverage fixtures
- Missing observer footer certification logic
- End-to-end all-rows analysis on real baseline_partial_0243
"""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.chain_census.t007_skipguards import (
    ARB_EXECUTED_TOPIC0,
    ARB_SKIPPED_TOPIC0,
    EXECUTE_ARB_GUARDED_SELECTOR,
    analyze_baseline,
    check_forged_gas,
    decode_arb_executed_log,
    decode_arb_skipped_log,
    decode_execute_arb_guarded,
)

REAL_BASELINE_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_partial_0243"
)
REAL_PLAN_CONFIG = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json"
)


class TestT007SkipGuards(unittest.TestCase):
    def setUp(self):
        # Read a valid calldata and event logs from real baseline for fixture generation
        fillsim_file = REAL_BASELINE_DIR / "results/fillsim.jsonl"
        with fillsim_file.open("r", encoding="utf-8") as f:
            self.sample_rows = [json.loads(f.readline()) for _ in range(5)]
        self.valid_calldata = self.sample_rows[0]["calldata"]

    # 1. ABI Decoding Tests
    def test_calldata_decoding_clean(self):
        res = decode_execute_arb_guarded(self.valid_calldata)
        self.assertTrue(res["ok"])
        self.assertEqual(res["selector"], EXECUTE_ARB_GUARDED_SELECTOR)
        self.assertIn("plan", res)
        self.assertIn("guards", res)
        self.assertGreater(res["guard_count"], 0)
        self.assertEqual(len(res["guards"]), res["guard_count"])

        g0 = res["guards"][0]
        self.assertIn("kind", g0)
        self.assertIn("target", g0)
        self.assertIn("pool_id", g0)
        self.assertIn("lo", g0)
        self.assertIn("hi", g0)
        self.assertIn("which", g0)

    def test_malformed_calldata_selector(self):
        # Corrupt selector
        bad_calldata = "0xdeadbeef" + self.valid_calldata[10:]
        res = decode_execute_arb_guarded(bad_calldata)
        self.assertFalse(res["ok"])
        self.assertIn("Selector mismatch", res["error"])

    def test_malformed_calldata_padding(self):
        # Non-32-byte aligned length
        bad_calldata = self.valid_calldata + "aa"
        res = decode_execute_arb_guarded(bad_calldata)
        self.assertFalse(res["ok"])
        self.assertIn("not 32-byte aligned", res["error"])

    def test_malformed_calldata_dirty_upper_address(self):
        # In plan head, token_quote is word 2 (offset 64..96 in plan body)
        # We find plan offset, then dirty the address upper bits
        body = self.valid_calldata[10:]
        plan_off = int(body[:64], 16)
        plan_start = plan_off * 2
        addr_word_start = plan_start + 2 * 64
        # Put 0x01 in upper byte of address word
        dirty_body = body[:addr_word_start] + "000000000001" + body[addr_word_start + 12 :]
        res = decode_execute_arb_guarded("0x38c73b70" + dirty_body)
        self.assertFalse(res["ok"])
        self.assertIn("Dirty upper bits", res["error"])

    def test_malformed_calldata_truncated_guards(self):
        # Set guard_count to 100 while keeping calldata short
        body = self.valid_calldata[10:]
        guards_off = int(body[64:128], 16)
        guards_len_start = guards_off * 2
        large_count_word = "0000000000000000000000000000000000000000000000000000000000000064"
        corrupted_body = body[:guards_len_start] + large_count_word + body[guards_len_start + 64 :]
        res = decode_execute_arb_guarded("0x38c73b70" + corrupted_body)
        self.assertFalse(res["ok"])
        self.assertIn("exceeds calldata body length", res["error"])

    # 2. Event Log Decoding Tests
    def test_arb_skipped_log_clean(self):
        log = {
            "topics": [ARB_SKIPPED_TOPIC0],
            "data": "0x" + "0" * 62 + "01" + "0" * 60 + "ffff",
        }
        res = decode_arb_skipped_log(log)
        self.assertTrue(res["ok"])
        self.assertEqual(res["guard_index"], 1)
        self.assertEqual(res["observed"], 65535)

    def test_arb_skipped_log_mismatched_length(self):
        log = {
            "topics": [ARB_SKIPPED_TOPIC0],
            "data": "0x" + "0" * 64,  # Only 32 bytes instead of 64 bytes
        }
        res = decode_arb_skipped_log(log)
        self.assertFalse(res["ok"])
        self.assertIn("!= 128", res["error"])

    def test_arb_executed_log_clean(self):
        log = {
            "topics": [
                ARB_EXECUTED_TOPIC0,
                "0x" + "0" * 24 + "1111111111111111111111111111111111111111",
                "0x" + "0" * 24 + "2222222222222222222222222222222222222222",
            ],
            "data": "0x" + ("0" * 63 + "1") * 4,
        }
        res = decode_arb_executed_log(log)
        self.assertTrue(res["ok"])
        self.assertEqual(res["direction"], 1)
        self.assertEqual(res["amount_in"], 1)
        self.assertEqual(res["min_profit"], 1)
        self.assertEqual(res["realized_profit_raw"], 1)

    # 3. Forgedgas and Conflict Tests
    def test_forgedgas_detection(self):
        # Valid row
        valid_row = {
            "gas_limit_int": 700000,
            "root_gas_used_int": 50000,
            "gas_status": "OK",
            "rpc_ok": True,
        }
        is_forged, reason = check_forged_gas(valid_row)
        self.assertFalse(is_forged)
        self.assertEqual(reason, "VALID")

        # Forged cases
        bad_limit = copy.deepcopy(valid_row)
        bad_limit["gas_limit_int"] = 0
        self.assertTrue(check_forged_gas(bad_limit)[0])

        exceeds_limit = copy.deepcopy(valid_row)
        exceeds_limit["root_gas_used_int"] = 800000
        self.assertTrue(check_forged_gas(exceeds_limit)[0])

        bad_status = copy.deepcopy(valid_row)
        bad_status["gas_status"] = "FORGED_REVERT"
        self.assertTrue(check_forged_gas(bad_status)[0])

        bad_rpc = copy.deepcopy(valid_row)
        bad_rpc["rpc_ok"] = False
        self.assertTrue(check_forged_gas(bad_rpc)[0])

    # 4. Injected Fixtures: Absent Offset, Partial Coverage, Missing Footer
    def test_absent_offset_and_partial_fixture(self):
        # Retain fixture in external tmpdir without cleanup as requested by user rule
        tmp_dir = Path(tempfile.mkdtemp(prefix="t007_test_partial_"))
        res_dir = tmp_dir / "results"
        diag_dir = res_dir / "block-final" / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)

        # Write only offset=1 fillsim rows (remove all offset=2 rows)
        fillsim_src = REAL_BASELINE_DIR / "results/fillsim.jsonl"
        partial_fillsims = []
        with fillsim_src.open("r", encoding="utf-8") as f:
            for line in f:
                row = json.loads(line)
                if row["target_block"] - row["quote_block"] == 1:
                    partial_fillsims.append(row)

        (res_dir / "fillsim.jsonl").write_text("\n".join(json.dumps(r) for r in partial_fillsims) + "\n")

        # Copy matching tracegas
        tracegas_src = REAL_BASELINE_DIR / "results/tracegas.jsonl"
        with tracegas_src.open("r", encoding="utf-8") as f:
            trows = [f.readline() for _ in range(len(partial_fillsims))]
        (res_dir / "tracegas.jsonl").write_text("".join(trows))

        # Copy candidates
        candidates_src = REAL_BASELINE_DIR / "results/block-final/diag/shadow_candidates.jsonl"
        (diag_dir / "shadow_candidates.jsonl").write_text(candidates_src.read_text())

        # Analyze partial fixture
        result = analyze_baseline(tmp_dir, REAL_PLAN_CONFIG)
        self.assertEqual(result["counts"]["total_fillsim_rows"], len(partial_fillsims))
        self.assertEqual(result["offsets"]["offset_1_total"], len(partial_fillsims))
        self.assertEqual(result["offsets"]["offset_2_total"], 0)
        self.assertFalse(result["criteria"]["coverage_certified"])

    def test_observer_footer_detection(self):
        tmp_dir = Path(tempfile.mkdtemp(prefix="t007_test_footer_"))
        res_dir = tmp_dir / "results"
        diag_dir = res_dir / "block-final" / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)

        # Copy files
        for fn in ["fillsim.jsonl", "tracegas.jsonl"]:
            (res_dir / fn).write_text((REAL_BASELINE_DIR / "results" / fn).read_text())

        # Inject footer into candidates file
        cand_text = (REAL_BASELINE_DIR / "results/block-final/diag/shadow_candidates.jsonl").read_text()
        footer_line = "\n[shadow-candidates] records_written=52 records_dropped=0 incomplete=false\n"
        (diag_dir / "shadow_candidates.jsonl").write_text(cand_text + footer_line)

        result = analyze_baseline(tmp_dir, REAL_PLAN_CONFIG)
        self.assertTrue(result["criteria"]["footer_present"])
        self.assertTrue(result["criteria"]["coverage_certified"])

    # 5. Real Baseline All Rows Analysis
    def test_real_all_rows_analysis(self):
        result = analyze_baseline(REAL_BASELINE_DIR, REAL_PLAN_CONFIG)

        # Candidate counts
        counts = result["counts"]
        self.assertEqual(counts["total_candidates_seen"], 52)
        self.assertEqual(counts["total_plans_built"], 52)
        self.assertEqual(counts["total_gate_results"], 52)
        self.assertEqual(counts["total_fillsim_rows"], 104)
        self.assertEqual(counts["total_tracegas_rows"], 104)

        # Outcome breakdown
        self.assertEqual(counts["arb_executed"], 71)
        self.assertEqual(counts["arb_skipped"], 33)
        self.assertEqual(counts["unknown_outcomes"], 0)
        self.assertEqual(counts["forged_gas_events"], 0)
        self.assertEqual(counts["calldata_decode_errors"], 0)

        # Offsets
        offsets = result["offsets"]
        self.assertEqual(offsets["offset_1_total"], 52)
        self.assertEqual(offsets["offset_1_executed"], 40)
        self.assertEqual(offsets["offset_1_skipped"], 12)
        self.assertEqual(offsets["offset_2_total"], 52)
        self.assertEqual(offsets["offset_2_executed"], 31)
        self.assertEqual(offsets["offset_2_skipped"], 21)

        # Gas protection effect
        gas = result["gas_metrics"]
        self.assertLess(gas["skipped_gas_avg"], gas["executed_gas_avg"])
        self.assertGreater(gas["gas_saved_avg"], 300000.0)

        # Skipped breaches
        for s in result["skipped_details"]:
            self.assertIn(s["breach_direction"], ("ABOVE_HI", "BELOW_LO"))
            self.assertGreater(s["abs_diff"], 0)
            self.assertIsNotNone(s["rel_bps"])

        # Executed profitability
        for e in result["executed_details"]:
            self.assertTrue(e["is_net_positive"])
            self.assertGreater(e["net_usd"], 0)

        # Criteria consistency
        crit = result["criteria"]
        self.assertTrue(crit["all_seen_have_plans"])
        self.assertTrue(crit["zero_unknown"])
        self.assertTrue(crit["calldata_decodes_clean"])
        self.assertTrue(crit["all_skipped_breached"])
        self.assertTrue(crit["executed_all_net_positive"])
        self.assertTrue(crit["skipped_gas_cheaper"])
        self.assertFalse(crit["footer_present"])  # Missing in real baseline
        self.assertFalse(crit["coverage_certified"])  # Uncertified because missing footer

        # Degenerate strata
        strata = result["strata"]
        degen_count = sum(1 for st in strata.values() if st["is_degenerate"])
        self.assertGreater(degen_count, 0)

        # Sentence assembly
        self.assertGreaterEqual(len(result["assembled_sentences"]), 8)


if __name__ == "__main__":
    unittest.main()
