#!/usr/bin/env python3
"""Comprehensive test suite for T007l SkipGuards Census and ABI Analysis.

Covers:
- Strict ABI decoding against 9c Rust source layout (uint8 word padding, uint256 fields)
- Malformed calldata (selector, padding, dirty bits, truncated)
- Forgedgas detection with strict boolean and hex validation
- Tracegas / Fillsim exact UTF-8 SHA256 join without zip fallback
- Meaningful fake executor rejection (row executor and event address)
- Missing / failed RPC detection
- Candidate duplicate conflict handling (NO last-wins)
- Typed boolean validation (rpc_ok, require_canonical)
- Stop facts integration (1434.672s survival lower bound, partial observation scope)
- Absent offset and partial coverage fixtures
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
    DEFAULT_KNOWN_EXECUTOR,
    EXECUTE_ARB_GUARDED_SELECTOR,
    analyze_baseline,
    check_forged_gas,
    decode_arb_executed_log,
    decode_arb_skipped_log,
    decode_execute_arb_guarded,
    parse_address_word,
    parse_u8_word,
    parse_u256_word,
)

REAL_BASELINE_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_partial_0243"
)
REAL_PLAN_CONFIG = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json"
)
REAL_STOP_FACTS = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007l_skipguards/NEW_PRIMARY_STOP_FACTS.json"
)


class TestT007SkipGuards(unittest.TestCase):
    def setUp(self):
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

        plan = res["plan"]
        self.assertIn("direction", plan)
        self.assertIsInstance(plan["direction"], int)
        self.assertIn("amount_in", plan)
        self.assertIn("min_profit", plan)
        self.assertIn("deadline", plan)
        self.assertIn("max_block_number", plan)

        g0 = res["guards"][0]
        self.assertIn("kind", g0)
        self.assertIsInstance(g0["kind"], int)
        self.assertIn("target", g0)
        self.assertIn("pool_id", g0)
        self.assertIn("lo", g0)
        self.assertIn("hi", g0)
        self.assertIn("which", g0)
        self.assertIsInstance(g0["which"], int)

    def test_malformed_calldata_selector(self):
        bad_calldata = "0xdeadbeef" + self.valid_calldata[10:]
        res = decode_execute_arb_guarded(bad_calldata)
        self.assertFalse(res["ok"])
        self.assertIn("Selector mismatch", res["error"])

    def test_malformed_calldata_padding(self):
        bad_calldata = self.valid_calldata + "aa"
        res = decode_execute_arb_guarded(bad_calldata)
        self.assertFalse(res["ok"])
        self.assertIn("not 32-byte aligned", res["error"])

    def test_malformed_calldata_dirty_upper_address(self):
        body = self.valid_calldata[10:]
        plan_off = int(body[:64], 16)
        plan_start = plan_off * 2
        addr_word_start = plan_start + 2 * 64
        dirty_body = body[:addr_word_start] + "000000000001" + body[addr_word_start + 12 :]
        res = decode_execute_arb_guarded("0x38c73b70" + dirty_body)
        self.assertFalse(res["ok"])
        self.assertIn("Dirty upper bits", res["error"])

    def test_malformed_calldata_dirty_upper_uint8(self):
        body = self.valid_calldata[10:]
        plan_off = int(body[:64], 16)
        plan_start = plan_off * 2
        # direction is word index 4 in plan head (after offset_a, offset_b, tokenQuote, tokenBase)
        dir_word_start = plan_start + 4 * 64
        # Inject 1 at byte 30 (offset dir_word_start + 60)
        dirty_body = body[:dir_word_start] + "0" * 60 + "0101" + body[dir_word_start + 64 :]
        res = decode_execute_arb_guarded("0x38c73b70" + dirty_body)
        self.assertFalse(res["ok"])
        self.assertIn("Dirty upper bits in uint8 word", res["error"])

    def test_malformed_calldata_truncated_guards(self):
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
            "address": DEFAULT_KNOWN_EXECUTOR,
            "topics": [ARB_SKIPPED_TOPIC0],
            "data": "0x" + "0" * 62 + "01" + "0" * 60 + "ffff",
        }
        res = decode_arb_skipped_log(log, expected_address=DEFAULT_KNOWN_EXECUTOR)
        self.assertTrue(res["ok"])
        self.assertEqual(res["guard_index"], 1)
        self.assertEqual(res["observed"], 65535)

    def test_arb_skipped_log_mismatched_length(self):
        log = {
            "address": DEFAULT_KNOWN_EXECUTOR,
            "topics": [ARB_SKIPPED_TOPIC0],
            "data": "0x" + "0" * 64,
        }
        res = decode_arb_skipped_log(log, expected_address=DEFAULT_KNOWN_EXECUTOR)
        self.assertFalse(res["ok"])
        self.assertIn("!= 128", res["error"])

    def test_arb_executed_log_clean(self):
        log = {
            "address": DEFAULT_KNOWN_EXECUTOR,
            "topics": [
                ARB_EXECUTED_TOPIC0,
                "0x" + "0" * 24 + "1111111111111111111111111111111111111111",
                "0x" + "0" * 24 + "2222222222222222222222222222222222222222",
            ],
            "data": "0x" + ("0" * 62 + "01") + ("0" * 63 + "1") * 3,
        }
        res = decode_arb_executed_log(log, expected_address=DEFAULT_KNOWN_EXECUTOR)
        self.assertTrue(res["ok"])
        self.assertEqual(res["direction"], 1)
        self.assertEqual(res["amount_in"], 1)
        self.assertEqual(res["min_profit"], 1)
        self.assertEqual(res["realized_profit_raw"], 1)

    # 3. Forgedgas and Typed Validation Tests
    def test_forgedgas_detection(self):
        valid_row = {
            "gas_limit_int": 700000,
            "root_gas_used_int": 50000,
            "root_gas_used_raw": "0xc350",
            "gas_status": "OK",
            "rpc_ok": True,
            "require_canonical": True,
        }
        is_forged, reason = check_forged_gas(valid_row)
        self.assertFalse(is_forged)
        self.assertEqual(reason, "VALID")

        bad_limit = copy.deepcopy(valid_row)
        bad_limit["gas_limit_int"] = 0
        self.assertTrue(check_forged_gas(bad_limit)[0])

        exceeds_limit = copy.deepcopy(valid_row)
        exceeds_limit["root_gas_used_int"] = 800000
        exceeds_limit["root_gas_used_raw"] = "0xc3500"
        self.assertTrue(check_forged_gas(exceeds_limit)[0])

        bad_status = copy.deepcopy(valid_row)
        bad_status["gas_status"] = "FORGED_REVERT"
        self.assertTrue(check_forged_gas(bad_status)[0])

        bad_rpc = copy.deepcopy(valid_row)
        bad_rpc["rpc_ok"] = False
        self.assertTrue(check_forged_gas(bad_rpc)[0])

        bad_raw_hex = copy.deepcopy(valid_row)
        bad_raw_hex["root_gas_used_raw"] = "0xdead"
        self.assertTrue(check_forged_gas(bad_raw_hex)[0])

    def test_typed_bool_validation(self):
        row = {
            "gas_limit_int": 700000,
            "root_gas_used_int": 50000,
            "root_gas_used_raw": "0xc350",
            "gas_status": "OK",
            "rpc_ok": 1,  # int 1 instead of bool True
            "require_canonical": True,
        }
        is_forged, reason = check_forged_gas(row)
        self.assertTrue(is_forged)
        self.assertEqual(reason, "RPC_NOT_OK")

        row2 = copy.deepcopy(row)
        row2["rpc_ok"] = True
        row2["require_canonical"] = "true"  # str instead of bool
        is_forged2, reason2 = check_forged_gas(row2)
        self.assertTrue(is_forged2)
        self.assertEqual(reason2, "REQUIRE_CANONICAL_NOT_TRUE")

    # 4. Regressions: Meaningful Fake Executor, Missing TraceGas No Zip, Duplicate Conflicts
    def test_fake_executor_rejected(self):
        tmp_dir = Path(tempfile.mkdtemp(prefix="t007_test_fake_exec_"))
        res_dir = tmp_dir / "results"
        diag_dir = res_dir / "block-final" / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)

        for fn in ["fillsim.jsonl", "tracegas.jsonl"]:
            (res_dir / fn).write_text((REAL_BASELINE_DIR / "results" / fn).read_text())
        (diag_dir / "shadow_candidates.jsonl").write_text(
            (REAL_BASELINE_DIR / "results/block-final/diag/shadow_candidates.jsonl").read_text()
        )

        # Corrupt the executor address in the first fillsim row
        lines = (res_dir / "fillsim.jsonl").read_text().splitlines()
        first_row = json.loads(lines[0])
        first_row["executor"] = "0x1111111111111111111111111111111111111111"
        lines[0] = json.dumps(first_row)
        (res_dir / "fillsim.jsonl").write_text("\n".join(lines) + "\n")

        result = analyze_baseline(tmp_dir, REAL_PLAN_CONFIG, REAL_STOP_FACTS)
        self.assertEqual(result["counts"]["unknown_outcomes"], 1)
        self.assertIn("INVALID_EXECUTOR_ADDRESS", result["unknown_details"][0]["reason"])

    def test_sha_convention_no_zip_fallback(self):
        tmp_dir = Path(tempfile.mkdtemp(prefix="t007_test_nozip_"))
        res_dir = tmp_dir / "results"
        diag_dir = res_dir / "block-final" / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)

        (res_dir / "fillsim.jsonl").write_text((REAL_BASELINE_DIR / "results/fillsim.jsonl").read_text())
        (diag_dir / "shadow_candidates.jsonl").write_text(
            (REAL_BASELINE_DIR / "results/block-final/diag/shadow_candidates.jsonl").read_text()
        )

        # Corrupt call_data_sha256 in tracegas row 0
        t_lines = (REAL_BASELINE_DIR / "results/tracegas.jsonl").read_text().splitlines()
        t0 = json.loads(t_lines[0])
        t0["call_data_sha256"] = "0" * 64
        t_lines[0] = json.dumps(t0)
        (res_dir / "tracegas.jsonl").write_text("\n".join(t_lines) + "\n")

        result = analyze_baseline(tmp_dir, REAL_PLAN_CONFIG, REAL_STOP_FACTS)
        # Without zip fallback, row 0 cannot find matching tracegas and is marked UNKNOWN
        self.assertEqual(result["counts"]["unknown_outcomes"], 1)
        self.assertIn("MISSING_TRACEGAS_RECORD_NO_ZIP_FALLBACK", result["unknown_details"][0]["reason"])

    def test_duplicate_candidate_conflict_no_last_wins(self):
        tmp_dir = Path(tempfile.mkdtemp(prefix="t007_test_dupe_conflict_"))
        res_dir = tmp_dir / "results"
        diag_dir = res_dir / "block-final" / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)

        for fn in ["fillsim.jsonl", "tracegas.jsonl"]:
            (res_dir / fn).write_text((REAL_BASELINE_DIR / "results" / fn).read_text())

        # Duplicate candidate_seen for first candidate with conflicting amount
        cand_lines = (REAL_BASELINE_DIR / "results/block-final/diag/shadow_candidates.jsonl").read_text().splitlines()
        cand0 = json.loads(cand_lines[0])
        dupe_cand = copy.deepcopy(cand0)
        dupe_cand["candidate_order"]["gross_profit_usd"] = 999999.0  # conflicting data
        cand_lines.append(json.dumps(dupe_cand))
        (diag_dir / "shadow_candidates.jsonl").write_text("\n".join(cand_lines) + "\n")

        result = analyze_baseline(tmp_dir, REAL_PLAN_CONFIG, REAL_STOP_FACTS)
        # 2 fillsim rows (offset=1 and offset=2) belong to this candidate -> both must be UNKNOWN
        self.assertGreaterEqual(result["counts"]["unknown_outcomes"], 2)
        reasons = [u["reason"] for u in result["unknown_details"]]
        self.assertTrue(any("CANDIDATE_DUPLICATE_CONFLICT" in r for r in reasons))

    # 5. Injected Fixtures: Absent Offset, Partial Coverage, Stop Facts
    def test_absent_offset_and_partial_fixture(self):
        tmp_dir = Path(tempfile.mkdtemp(prefix="t007_test_partial_"))
        res_dir = tmp_dir / "results"
        diag_dir = res_dir / "block-final" / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)

        # Write only offset=1 fillsim rows
        fillsim_src = REAL_BASELINE_DIR / "results/fillsim.jsonl"
        partial_fillsims = []
        target_hashes = set()
        with fillsim_src.open("r", encoding="utf-8") as f:
            for line in f:
                row = json.loads(line)
                if row["target_block"] - row["quote_block"] == 1:
                    partial_fillsims.append(row)
                    target_hashes.add(row["target_block_hash"].lower())

        (res_dir / "fillsim.jsonl").write_text("\n".join(json.dumps(r) for r in partial_fillsims) + "\n")

        # Copy matching tracegas rows for target_hashes
        tracegas_src = REAL_BASELINE_DIR / "results/tracegas.jsonl"
        matching_trows = []
        with tracegas_src.open("r", encoding="utf-8") as f:
            for line in f:
                trow = json.loads(line)
                if trow.get("block_hash", "").lower() in target_hashes:
                    matching_trows.append(json.dumps(trow))
        (res_dir / "tracegas.jsonl").write_text("\n".join(matching_trows) + "\n")

        # Copy candidates
        candidates_src = REAL_BASELINE_DIR / "results/block-final/diag/shadow_candidates.jsonl"
        (diag_dir / "shadow_candidates.jsonl").write_text(candidates_src.read_text())

        result = analyze_baseline(tmp_dir, REAL_PLAN_CONFIG, REAL_STOP_FACTS)
        self.assertEqual(result["counts"]["total_fillsim_rows"], len(partial_fillsims))
        self.assertEqual(result["offsets"]["offset_1_total"], len(partial_fillsims))
        self.assertEqual(result["offsets"]["offset_2_total"], 0)
        self.assertFalse(result["criteria"]["coverage_certified"])

    def test_observer_footer_detection(self):
        tmp_dir = Path(tempfile.mkdtemp(prefix="t007_test_footer_"))
        res_dir = tmp_dir / "results"
        diag_dir = res_dir / "block-final" / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)

        for fn in ["fillsim.jsonl", "tracegas.jsonl"]:
            (res_dir / fn).write_text((REAL_BASELINE_DIR / "results" / fn).read_text())

        # Inject footer into candidates file
        cand_text = (REAL_BASELINE_DIR / "results/block-final/diag/shadow_candidates.jsonl").read_text()
        footer_line = "\n[shadow-candidates] records_written=52 records_dropped=0 incomplete=false\n"
        (diag_dir / "shadow_candidates.jsonl").write_text(cand_text + footer_line)

        # With real stop facts (1434.672s < 3600.0s), snapshot_ready is False, so coverage_certified is False
        result = analyze_baseline(tmp_dir, REAL_PLAN_CONFIG, REAL_STOP_FACTS)
        self.assertTrue(result["criteria"]["footer_present"])
        self.assertFalse(result["criteria"]["snapshot_ready"])
        self.assertFalse(result["criteria"]["coverage_certified"])

        # With mock certified stop facts (engine_valid_s >= 3600), coverage_certified becomes True
        mock_facts_file = tmp_dir / "mock_stop_facts.json"
        mock_facts = {
            "ready": {"required_valid_seconds": 3600.0},
            "last_progress": {"engine_valid_s": 3600.0},
            "inner_final_missing": False,
            "fillsim_footer_missing": False,
            "outer_final": {"p4_window_present": True},
        }
        mock_facts_file.write_text(json.dumps(mock_facts))
        res_cert = analyze_baseline(tmp_dir, REAL_PLAN_CONFIG, mock_facts_file)
        self.assertTrue(res_cert["criteria"]["footer_present"])
        self.assertTrue(res_cert["criteria"]["snapshot_ready"])
        self.assertTrue(res_cert["criteria"]["coverage_certified"])

    # 6. Real Baseline All Rows Analysis and Digital Reconciliation
    def test_real_all_rows_analysis(self):
        result = analyze_baseline(REAL_BASELINE_DIR, REAL_PLAN_CONFIG, REAL_STOP_FACTS)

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

        # Gas metrics: empirical cohort difference
        gas = result["gas_metrics"]
        self.assertLess(gas["skipped_gas_avg"], gas["executed_gas_avg"])
        self.assertGreater(gas["sample_group_gas_diff"], 300000.0)

        # Skipped breaches
        for s in result["skipped_details"]:
            self.assertIn(s["breach_direction"], ("ABOVE_HI", "BELOW_LO"))
            self.assertGreater(s["abs_diff"], 0)
            self.assertIsNotNone(s["rel_bps"])
            if s["guard_kind"] in (2, 3):
                self.assertIn("sqrtPriceX96", s["observed_meaning"])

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
        self.assertFalse(crit["footer_present"])
        self.assertFalse(crit["snapshot_ready"])
        self.assertFalse(crit["coverage_certified"])

        # Stop facts check
        sf = result["stop_facts"]
        self.assertAlmostEqual(sf["engine_valid_s"], 1434.672, places=2)
        self.assertTrue(sf["inner_final_missing"])
        self.assertTrue(sf["fillsim_footer_missing"])
        self.assertTrue(sf["p4_window_present"])

        # Degenerate strata
        strata = result["strata"]
        degen_count = sum(1 for st in strata.values() if st["is_degenerate"])
        self.assertGreater(degen_count, 0)

        # Assembled sentences
        self.assertGreaterEqual(len(result["assembled_sentences"]), 8)


if __name__ == "__main__":
    unittest.main()
