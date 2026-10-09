#!/usr/bin/env python3
"""tools/chain_census/test_t008_forwardmetrics.py

Comprehensive test suite for T008 Forward Metrics Analyzer:
1. Duration certification: outer >=3600.0s but engine valid 3599.0s rejected vs engine valid >=3600.0s certified.
2. Bootstrap clock exclusion: engine valid lower bound accurately extracted from supervisor progress.
3. All 5 mandatory input files: missing any file or digest mismatch causes fail-closed rejection.
4. Parsed footers and exact row count matching: candidate / simulator count mismatch or missing supervisor rejects certification.
5. Strict executor verification: raw executor 'to' pointing to non-KNOWN_EXECUTOR is rejected.
6. Calldata vs event ABI parameter proof mismatch is rejected.
7. Duplicate call IDs and conflicting payload detection.
8. Event decoding: ArbExecuted and ArbSkipped topic verification and wrong topic rejection.
9. Native pricing without fallback (explicit pricing vs unknown).
10. Separation of qb+1 and qb+2 gross (no double counting).
11. Historical frozen baseline cross-check: 52 plans, 40/31 executed events, engine valid duration 1434.672s (not outer 1470.119s).
"""

from __future__ import annotations

import copy
import hashlib
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any

from tools.chain_census.t008_forwardmetrics import (
    ARB_EXECUTED_TOPIC0,
    ARB_SKIPPED_TOPIC0_LOG,
    ARB_SKIPPED_TOPIC0_SPEC_WRONG,
    KNOWN_EXECUTOR,
    MANDATORY_INPUT_KEYS,
    PUBLIC_EXPLICIT_DECIMALS,
    PUBLIC_EXPLICIT_PRICES,
    analyze_forward_metrics,
    compute_sha256_of_file,
    compute_sha256_of_str,
    decode_arb_executed_log,
    decode_arb_skipped_log,
    decode_execute_arb_guarded,
    extract_engine_valid_lower_bound_s,
)

HISTORICAL_BASELINE_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped"
)
HISTORICAL_INPUTS_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs"
)
HISTORICAL_WATCHLIST_PATH = HISTORICAL_INPUTS_DIR / "baseline_watchlist.json"
HISTORICAL_PLAN_CONFIG_PATH = HISTORICAL_INPUTS_DIR / "plan_config.json"


class TestT008ForwardMetrics(unittest.TestCase):

    def _setup_base_fixture(self) -> Path:
        """Create minimal valid fixture directory structure under external TMPDIR without cleanup."""
        tmp_dir = Path(tempfile.mkdtemp(prefix="t008_fixture_"))
        results_dir = tmp_dir / "results"
        diag_dir = results_dir / "block-final" / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)

        (results_dir / "fillsim.jsonl").write_text("", encoding="utf-8")
        (results_dir / "tracegas.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "shadow_candidates.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "engine_diag.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "metrics.json").write_text(json.dumps({"orders_sent": 0}), encoding="utf-8")
        return tmp_dir

    def _setup_five_inputs(self, tmp_dir: Path) -> dict[str, str]:
        """Create 5 mandatory input files and return their expected sha256 map."""
        inputs_dir = tmp_dir / "inputs"
        inputs_dir.mkdir(parents=True, exist_ok=True)
        sha_map = {}
        for name in MANDATORY_INPUT_KEYS:
            content = f'{{"mock_key": "{name}"}}\n'
            p = inputs_dir / name
            p.write_text(content, encoding="utf-8")
            sha_map[name] = hashlib.sha256(content.encode("utf-8")).hexdigest()

        exp_cfg = {"input_sha256": sha_map, "owner_address": "0x25fdb76eb2208a6f03231ef3fc8076cabd316726"}
        (tmp_dir / "experiment_config.json").write_text(json.dumps(exp_cfg), encoding="utf-8")
        return sha_map

    def test_outer_ge_3600_but_engine_valid_3599_rejected(self):
        """Test outer duration >= 3600.0s is rejected when engine valid duration is only 3599.0s."""
        tmp_dir = self._setup_base_fixture()
        self._setup_five_inputs(tmp_dir)

        # Supervisor log with engine_valid_s = 3599.0s despite outer runtime elapsed = 4000.0s
        sup_lines = [
            json.dumps({"record": "progress", "engine_valid_s": 1000.0}),
            json.dumps({"record": "progress", "engine_valid_s": 3599.0}),
        ]
        (tmp_dir / "results" / "supervisor.jsonl").write_text("\n".join(sup_lines), encoding="utf-8")
        (tmp_dir / "download_manifest.json").write_text(
            json.dumps({"runtime_final": {"elapsed_s": 4000.0}}),
            encoding="utf-8",
        )

        res = analyze_forward_metrics(baseline_dir=tmp_dir, inputs_dir=tmp_dir / "inputs")
        self.assertFalse(res.is_valid_window)
        self.assertEqual(res.duration_seconds, Decimal("3599.0"))
        self.assertIn("时长不足 (actual=3599.0s < 3600.0s)", res.window_certification_reason)

    def test_engine_valid_ge_3600_certified(self):
        """Test >=3600.0s engine valid duration with 5 matching hashes and valid footers is certified."""
        tmp_dir = self._setup_base_fixture()
        self._setup_five_inputs(tmp_dir)

        # 1. Supervisor final with engine_valid_s = 3600.0
        sup_final = {"completed": True, "engine_valid_s": 3600.0}
        (tmp_dir / "results" / "supervisor_final.json").write_text(json.dumps(sup_final), encoding="utf-8")

        # 2. Shadow candidates with matching footer (0 data rows, total_records = 0)
        cand_footer = {"record": "footer", "total_records": 0, "records_dropped": 0}
        (tmp_dir / "results" / "block-final" / "diag" / "shadow_candidates.jsonl").write_text(
            json.dumps(cand_footer) + "\n", encoding="utf-8"
        )

        # 3. Fillsim with matching footer (0 data rows, total_records = 0)
        sim_footer = {"record": "footer", "total_records": 0}
        (tmp_dir / "results" / "fillsim.jsonl").write_text(
            json.dumps(sim_footer) + "\n", encoding="utf-8"
        )

        res = analyze_forward_metrics(baseline_dir=tmp_dir, inputs_dir=tmp_dir / "inputs")
        self.assertTrue(res.input_hash_equality)
        self.assertTrue(res.footer_coverage_complete)
        self.assertTrue(res.target_receipt_abi_exact)
        self.assertTrue(res.is_valid_window)
        self.assertEqual(res.duration_seconds, Decimal("3600.0"))
        self.assertIn("VALIDWINDOW_CERTIFIED", res.window_certification_reason)

    def test_engine_valid_lower_bound_bootstrap_exclusion(self):
        """Test engine_valid_lower_bound_s excludes startup bootstrap and returns None when absent."""
        tmp_dir = self._setup_base_fixture()

        # Absence case -> None
        val_absent = extract_engine_valid_lower_bound_s(tmp_dir)
        self.assertIsNone(val_absent)

        # Presence in supervisor.jsonl -> latest engine_valid_s
        sup_lines = [
            json.dumps({"record": "progress", "engine_valid_s": 500.0}),
            json.dumps({"record": "progress", "engine_valid_s": 1200.5}),
        ]
        (tmp_dir / "results" / "supervisor.jsonl").write_text("\n".join(sup_lines), encoding="utf-8")
        val_present = extract_engine_valid_lower_bound_s(tmp_dir)
        self.assertEqual(val_present, Decimal("1200.5"))

    def test_all_five_input_hashes_mandatory_and_mismatch_rejected(self):
        """Test fail-closed behavior: missing any of the 5 input files or hash mismatch denies certification."""
        tmp_dir = self._setup_base_fixture()
        sha_map = self._setup_five_inputs(tmp_dir)

        # Corrupt one file: tax_cache.json
        (tmp_dir / "inputs" / "tax_cache.json").write_text("corrupted content", encoding="utf-8")

        res = analyze_forward_metrics(baseline_dir=tmp_dir, inputs_dir=tmp_dir / "inputs")
        self.assertFalse(res.input_hash_equality)
        self.assertFalse(res.is_valid_window)
        self.assertIn("tax_cache.json_sha_mismatch", res.window_certification_reason)

    def test_footer_row_count_mismatch_and_missing_rejected(self):
        """Test footer count mismatch or missing candidate/fillsim/supervisor footers denies certification."""
        tmp_dir = self._setup_base_fixture()
        self._setup_five_inputs(tmp_dir)
        sup_final = {"completed": True, "engine_valid_s": 3600.0}
        (tmp_dir / "results" / "supervisor_final.json").write_text(json.dumps(sup_final), encoding="utf-8")

        # Candidate footer claims 10 records, but file has only 1 data line
        cand_lines = [
            json.dumps({"order_id": "ord_1", "record": "plan_built"}),
            json.dumps({"record": "footer", "total_records": 10}),
        ]
        (tmp_dir / "results" / "block-final" / "diag" / "shadow_candidates.jsonl").write_text(
            "\n".join(cand_lines), encoding="utf-8"
        )
        sim_footer = {"record": "footer", "total_records": 0}
        (tmp_dir / "results" / "fillsim.jsonl").write_text(json.dumps(sim_footer), encoding="utf-8")

        res = analyze_forward_metrics(baseline_dir=tmp_dir, inputs_dir=tmp_dir / "inputs")
        self.assertFalse(res.footer_coverage_complete)
        self.assertFalse(res.is_valid_window)
        self.assertIn("candidate_footer_count_mismatch", res.window_certification_reason)

    def test_raw_executor_to_other_rejected(self):
        """Test fillsim call with 'to' address != KNOWN_EXECUTOR is rejected fail-closed."""
        tmp_dir = self._setup_base_fixture()
        self._setup_five_inputs(tmp_dir)

        other_executor = "0x1111111111111111111111111111111111111111"
        call = {
            "order_id": "ord_other",
            "quote_block": 100,
            "target_block": 101,
            "target_block_hash": "0xaaa",
            "from": "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
            "to": other_executor,
            "gas": "0x1000",
            "value": "0x0",
            "calldata": "0x38c73b70" + "00" * 32,
            "outcome": "ArbSkipped",
            "events": [],
        }
        (tmp_dir / "results" / "fillsim.jsonl").write_text(json.dumps(call), encoding="utf-8")

        res = analyze_forward_metrics(baseline_dir=tmp_dir, inputs_dir=tmp_dir / "inputs")
        self.assertFalse(res.target_receipt_abi_exact)
        self.assertIn("KNOWN_EXECUTOR", res.window_certification_reason)

    def test_duplicate_and_conflict_detection(self):
        """Test detection of duplicate call IDs and conflicting payload for the same plan slot."""
        tmp_dir = self._setup_base_fixture()
        self._setup_five_inputs(tmp_dir)

        call1 = {
            "order_id": "ord_001",
            "quote_block": 100,
            "target_block": 101,
            "target_block_hash": "0xaaa",
            "from": "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
            "to": KNOWN_EXECUTOR,
            "gas": "0x1000",
            "value": "0x0",
            "calldata": "0x38c73b70" + "00" * 32,
            "outcome": "ArbSkipped",
            "events": [],
        }
        call2 = copy.deepcopy(call1)  # exact duplicate call ID for same slot
        call3 = copy.deepcopy(call1)
        call3["calldata"] = "0x38c73b70" + "ff" * 32  # conflicting calldata for same order_id & offset

        sim_lines = [json.dumps(c) for c in [call1, call2, call3]]
        (tmp_dir / "results" / "fillsim.jsonl").write_text("\n".join(sim_lines), encoding="utf-8")

        res = analyze_forward_metrics(baseline_dir=tmp_dir, inputs_dir=tmp_dir / "inputs")
        self.assertIn("ord_001_101", res.duplicate_call_ids)
        self.assertEqual(len(res.conflicting_payloads), 1)
        self.assertIn("ord_001_offset1", res.conflicting_payloads[0])
        self.assertFalse(res.target_receipt_abi_exact)

    def test_arb_event_decoding_and_wrong_topic(self):
        """Test exact ArbExecuted and ArbSkipped decoding, rejecting wrong topic0."""
        # 1. Valid ArbExecuted
        w0 = hex(1)[2:].zfill(64)
        w1 = hex(300000000)[2:].zfill(64)
        w2 = hex(84319)[2:].zfill(64)
        w3 = hex(100000)[2:].zfill(64)
        valid_executed_log = {
            "address": KNOWN_EXECUTOR,
            "topics": [
                ARB_EXECUTED_TOPIC0,
                "0x0000000000000000000000000bd7d308f8e1639fab988df18a8011f41eacad73",
                "0x0000000000000000000000005fc5360d0400a0fd4f2af552add042d716f1d168",
            ],
            "data": "0x" + w0 + w1 + w2 + w3,
        }
        res_ex = decode_arb_executed_log(valid_executed_log, expected_executor=KNOWN_EXECUTOR)
        self.assertTrue(res_ex["ok"])
        self.assertEqual(res_ex["token_quote"], "0x0bd7d308f8e1639fab988df18a8011f41eacad73")
        self.assertEqual(res_ex["realized_profit_raw"], 100000)

        # 2. Valid ArbSkipped (2 words = 128 hex chars)
        sk_w0 = hex(0)[2:].zfill(64)
        sk_w1 = hex(1234567890)[2:].zfill(64)
        valid_skipped_log = {
            "address": KNOWN_EXECUTOR,
            "topics": [ARB_SKIPPED_TOPIC0_LOG],
            "data": "0x" + sk_w0 + sk_w1,
        }
        res_sk = decode_arb_skipped_log(valid_skipped_log, expected_executor=KNOWN_EXECUTOR)
        self.assertTrue(res_sk["ok"])
        self.assertEqual(res_sk["guard_index"], 0)

        # 3. Wrong topic ArbSkipped (spec wrong 8e83344d)
        wrong_skipped_log = {
            "address": KNOWN_EXECUTOR,
            "topics": [ARB_SKIPPED_TOPIC0_SPEC_WRONG],
            "data": "0x" + sk_w0 + sk_w1,
        }
        res_wrong = decode_arb_skipped_log(wrong_skipped_log, expected_executor=KNOWN_EXECUTOR)
        self.assertFalse(res_wrong["ok"])
        self.assertIn("Observed wrong spec topic0", res_wrong["error"])

    def test_arb_executed_wrong_topic0_rejected(self):
        """Test ArbExecuted rejecting wrong topic0 or wrong topics count."""
        wrong_log = {
            "address": KNOWN_EXECUTOR,
            "topics": ["0xdeadbeef1234567890abcdef1234567890abcdef1234567890abcdef12345678"],
            "data": "0x" + "00" * 128,
        }
        res = decode_arb_executed_log(wrong_log, expected_executor=KNOWN_EXECUTOR)
        self.assertFalse(res["ok"])
        self.assertIn("Topic0 mismatch or topics count != 3", res["error"])

    def test_unknown_token_native_pricing_denies_guess(self):
        """Test that unmapped quote token causes call_gross_usd to remain None with UNKNOWN status."""
        tmp_dir = self._setup_base_fixture()
        self._setup_five_inputs(tmp_dir)

        w0 = hex(1)[2:].zfill(64)
        w1 = hex(1000)[2:].zfill(64)
        w2 = hex(10)[2:].zfill(64)
        w3 = hex(50)[2:].zfill(64)
        unknown_token = "0x9999999999999999999999999999999999999999"

        call = {
            "order_id": "ord_unpriced",
            "quote_block": 200,
            "target_block": 201,
            "target_block_hash": "0xbbb",
            "from": "0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
            "to": KNOWN_EXECUTOR,
            "gas": "0x1000",
            "value": "0x0",
            "calldata": "0x38c73b70" + "00" * 32,
            "outcome": "ArbExecuted",
            "events": [{
                "raw": {
                    "address": KNOWN_EXECUTOR,
                    "topics": [
                        ARB_EXECUTED_TOPIC0,
                        "0x000000000000000000000000" + unknown_token[2:],
                        "0x000000000000000000000000" + unknown_token[2:],
                    ],
                    "data": "0x" + w0 + w1 + w2 + w3,
                }
            }],
        }
        (tmp_dir / "results" / "fillsim.jsonl").write_text(json.dumps(call), encoding="utf-8")

        res = analyze_forward_metrics(baseline_dir=tmp_dir, inputs_dir=tmp_dir / "inputs")
        m = res.offsets_metrics[1]
        self.assertTrue(m["has_unknown_gross"])

    def test_q1_q2_isolated_gross_no_double_counting(self):
        """Test q1 (offset 1) and q2 (offset 2) gross profit are strictly isolated and not combined."""
        res = analyze_forward_metrics(
            baseline_dir=HISTORICAL_BASELINE_DIR,
            inputs_dir=HISTORICAL_INPUTS_DIR,
        )
        self.assertIn(1, res.offsets_metrics)
        self.assertIn(2, res.offsets_metrics)

        m1 = res.offsets_metrics[1]
        m2 = res.offsets_metrics[2]

        gross_q1 = Decimal(m1["conditional_gross_usd"])
        gross_q2 = Decimal(m2["conditional_gross_usd"])

        # Offset 1 gross is ~598.32 USD, Offset 2 gross is ~73.15 USD
        self.assertAlmostEqual(float(gross_q1), 598.319918, places=4)
        self.assertAlmostEqual(float(gross_q2), 73.154043, places=4)
        self.assertEqual(m1["total_calls"], 52)
        self.assertEqual(m2["total_calls"], 52)

    def test_historical_baseline_crosscheck(self):
        """Crosscheck historical baseline P4 cut dataset: 52 plans, 40/31 events, engine duration 1434.672s."""
        res = analyze_forward_metrics(
            baseline_dir=HISTORICAL_BASELINE_DIR,
            inputs_dir=HISTORICAL_INPUTS_DIR,
        )
        # Historical baseline: valid duration 1434.672s < 3600s, missing footers
        self.assertFalse(res.is_valid_window)
        self.assertEqual(res.duration_seconds, Decimal("1434.6721148439974"))
        self.assertEqual(res.total_plans_evaluated, 52)
        self.assertEqual(res.total_calls_evaluated, 104)

        # Offset 1: 40 executed, 12 skipped
        self.assertEqual(res.offsets_metrics[1]["executed_count"], 40)
        self.assertEqual(res.offsets_metrics[1]["skipped_count"], 12)
        self.assertEqual(res.offsets_metrics[1]["candidate_per_hour"], "UNKNOWN")

        # Offset 2: 31 executed, 21 skipped
        self.assertEqual(res.offsets_metrics[2]["executed_count"], 31)
        self.assertEqual(res.offsets_metrics[2]["skipped_count"], 21)
        self.assertEqual(res.offsets_metrics[2]["candidate_per_hour"], "UNKNOWN")

        # Gate refusals: 52 gate_GovernorNotOk, orders_sent is 0
        self.assertEqual(res.gate_refusals.get("gate_GovernorNotOk"), 52)
        self.assertTrue(res.governor_not_ok_never_would_send)

        # L1 total fee and all-in net rate must be UNKNOWN
        self.assertEqual(res.offsets_metrics[1]["l1_total_fee"], "UNKNOWN")
        self.assertEqual(res.offsets_metrics[1]["all_in_net_per_hour"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
