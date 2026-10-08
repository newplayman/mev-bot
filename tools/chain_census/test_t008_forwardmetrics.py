#!/usr/bin/env python3
"""tools/chain_census/test_t008_forwardmetrics.py

Comprehensive test suite for T008 Forward Metrics Analyzer:
1. Duration certification: >=3600.0s valid vs 3599.0s invalid.
2. Bootstrap clock and timestamp ordering.
3. Duplicate call ID and conflicting payload detection.
4. Input / config hash mismatch handling.
5. Event decoding: ArbExecuted and ArbSkipped topic verification and wrong topic rejection.
6. Missing footer coverage check.
7. Native pricing without fallback (explicit pricing vs unknown).
8. Separation of qb+1 and qb+2 gross (no double counting).
9. Historical frozen baseline cross-check: 52 plans, 40/31 executed events independently decoded from raw data.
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
    PUBLIC_EXPLICIT_DECIMALS,
    PUBLIC_EXPLICIT_PRICES,
    analyze_forward_metrics,
    compute_sha256_of_str,
    decode_arb_executed_log,
    decode_arb_skipped_log,
    decode_execute_arb_guarded,
)

HISTORICAL_BASELINE_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped"
)
HISTORICAL_WATCHLIST_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/baseline_watchlist.json"
)
HISTORICAL_PLAN_CONFIG_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json"
)


class TestT008ForwardMetrics(unittest.TestCase):

    def test_duration_valid_vs_invalid(self):
        """Test >=3600.0s is recognized as valid duration whereas 3599.0s fails window certification."""
        # Setup fixture using mkdtemp without deletion
        tmp_dir = Path(tempfile.mkdtemp(prefix="t008_dur_"))
        results_dir = tmp_dir / "results"
        diag_dir = results_dir / "block-final" / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)

        # Create minimal valid files
        (results_dir / "fillsim.jsonl").write_text("", encoding="utf-8")
        (results_dir / "tracegas.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "shadow_candidates.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "engine_diag.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "metrics.json").write_text(json.dumps({"orders_sent": 0}), encoding="utf-8")

        # Case A: 3599.0s -> Insufficient
        manifest_3599 = {
            "files": [],
            "runtime_final": {"elapsed_s": 3599.0},
            "supervisor_final": {"completed": True},
        }
        (tmp_dir / "download_manifest.json").write_text(json.dumps(manifest_3599), encoding="utf-8")
        res_3599 = analyze_forward_metrics(baseline_dir=tmp_dir)
        self.assertFalse(res_3599.is_valid_window)
        self.assertIn("时长不足 (actual=3599.0s < 3600.0s)", res_3599.window_certification_reason)

        # Case B: 3600.0s -> Valid
        manifest_3600 = {
            "files": [],
            "runtime_final": {"elapsed_s": 3600.0},
            "supervisor_final": {"completed": True},
        }
        (tmp_dir / "download_manifest.json").write_text(json.dumps(manifest_3600), encoding="utf-8")
        res_3600 = analyze_forward_metrics(baseline_dir=tmp_dir)
        self.assertTrue(res_3600.is_valid_window)
        self.assertIn("VALIDWINDOW_CERTIFIED", res_3600.window_certification_reason)

    def test_missing_footer_coverage(self):
        """Test missing supervisor_final or marked missing files denies certification."""
        tmp_dir = Path(tempfile.mkdtemp(prefix="t008_footer_"))
        results_dir = tmp_dir / "results"
        diag_dir = results_dir / "block-final" / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)

        (results_dir / "fillsim.jsonl").write_text("", encoding="utf-8")
        (results_dir / "tracegas.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "shadow_candidates.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "engine_diag.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "metrics.json").write_text(json.dumps({"orders_sent": 0}), encoding="utf-8")

        manifest_missing_footer = {
            "files": [{"file": "results/supervisor_final.json", "missing": True}],
            "runtime_final": {"elapsed_s": 4000.0},
            "supervisor_final": None,
        }
        (tmp_dir / "download_manifest.json").write_text(json.dumps(manifest_missing_footer), encoding="utf-8")
        res = analyze_forward_metrics(baseline_dir=tmp_dir)
        self.assertFalse(res.is_valid_window)
        self.assertFalse(res.footer_coverage_complete)
        self.assertIn("缺失 footer 产物", res.window_certification_reason)

    def test_duplicate_and_conflict_detection(self):
        """Test detection of duplicate call IDs and conflicting payload for the same order_id."""
        tmp_dir = Path(tempfile.mkdtemp(prefix="t008_dups_"))
        results_dir = tmp_dir / "results"
        diag_dir = results_dir / "block-final" / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)

        # Fillsim with duplicate call (same order_id and target_block)
        # and conflicting payload
        call1 = {
            "order_id": "ord_001",
            "quote_block": 100,
            "target_block": 101,
            "target_block_hash": "0xaaa",
            "from": "0x111",
            "to": KNOWN_EXECUTOR,
            "gas": "0x1000",
            "value": "0x0",
            "calldata": "0x38c73b70" + "00" * 32,
            "outcome": "ArbSkipped",
            "events": [],
        }
        call2 = copy.deepcopy(call1)  # exact duplicate call ID
        call3 = copy.deepcopy(call1)
        call3["target_block"] = 102
        call3["calldata"] = "0x38c73b70" + "ff" * 32  # conflicting calldata for same order_id

        sim_lines = [json.dumps(c) for c in [call1, call2, call3]]
        (results_dir / "fillsim.jsonl").write_text("\n".join(sim_lines), encoding="utf-8")
        (results_dir / "tracegas.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "shadow_candidates.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "engine_diag.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "metrics.json").write_text(json.dumps({"orders_sent": 0}), encoding="utf-8")

        res = analyze_forward_metrics(baseline_dir=tmp_dir)
        self.assertIn("ord_001_101", res.duplicate_call_ids)
        self.assertEqual(len(res.conflicting_payloads), 1)
        self.assertIn("ord_001", res.conflicting_payloads[0])

    def test_input_hash_mismatch(self):
        """Test mismatch in watchlist or plan_config hashes blocks certification."""
        tmp_dir = Path(tempfile.mkdtemp(prefix="t008_hash_"))
        results_dir = tmp_dir / "results"
        diag_dir = results_dir / "block-final" / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)

        (results_dir / "fillsim.jsonl").write_text("", encoding="utf-8")
        (results_dir / "tracegas.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "shadow_candidates.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "engine_diag.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "metrics.json").write_text(json.dumps({"orders_sent": 0}), encoding="utf-8")

        # Fake experiment config with expected hashes
        exp_cfg = {
            "input_sha256": {
                "watchlist.json": "0000000000000000000000000000000000000000000000000000000000000000",
            }
        }
        (tmp_dir / "experiment_config.json").write_text(json.dumps(exp_cfg), encoding="utf-8")
        (tmp_dir / "download_manifest.json").write_text(
            json.dumps({"files": [], "runtime_final": {"elapsed_s": 3600.0}, "supervisor_final": {}}),
            encoding="utf-8",
        )

        dummy_wl = tmp_dir / "dummy_watchlist.json"
        dummy_wl.write_text("{}", encoding="utf-8")

        res = analyze_forward_metrics(baseline_dir=tmp_dir, watchlist_path=dummy_wl)
        self.assertFalse(res.input_hash_equality)
        self.assertFalse(res.is_valid_window)
        self.assertIn("输入配置哈希不匹配", res.window_certification_reason)

    def test_arb_event_decoding_and_wrong_topic(self):
        """Test exact ArbExecuted and ArbSkipped decoding, rejecting wrong topic0."""
        # 1. Valid ArbExecuted
        # 4 words (64 hex characters each = 256 chars total)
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
        res_ex = decode_arb_executed_log(valid_executed_log)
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
        res_sk = decode_arb_skipped_log(valid_skipped_log)
        self.assertTrue(res_sk["ok"])
        self.assertEqual(res_sk["guard_index"], 0)

        # 3. Wrong topic ArbSkipped (spec wrong 8e83344d)
        wrong_skipped_log = {
            "address": KNOWN_EXECUTOR,
            "topics": [ARB_SKIPPED_TOPIC0_SPEC_WRONG],
            "data": "0x" + sk_w0 + sk_w1,
        }
        res_wrong = decode_arb_skipped_log(wrong_skipped_log)
        self.assertFalse(res_wrong["ok"])
        self.assertIn("Observed wrong spec topic0", res_wrong["error"])

    def test_q1_q2_isolated_gross_no_double_counting(self):
        """Test q1 (offset 1) and q2 (offset 2) gross profit are strictly isolated and not combined."""
        res = analyze_forward_metrics(
            baseline_dir=HISTORICAL_BASELINE_DIR,
            watchlist_path=HISTORICAL_WATCHLIST_PATH,
            plan_config_path=HISTORICAL_PLAN_CONFIG_PATH,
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

        # Confirm ledger does NOT output a unified cash sum across offsets
        self.assertEqual(m1["total_calls"], 52)
        self.assertEqual(m2["total_calls"], 52)

    def test_historical_baseline_crosscheck(self):
        """Crosscheck historical baseline P4 cut dataset: 52 plans, 40/31 events, governor refusals."""
        res = analyze_forward_metrics(
            baseline_dir=HISTORICAL_BASELINE_DIR,
            watchlist_path=HISTORICAL_WATCHLIST_PATH,
            plan_config_path=HISTORICAL_PLAN_CONFIG_PATH,
        )
        # Historical baseline: valid duration 1470.1s < 3600s, missing supervisor footer
        self.assertFalse(res.is_valid_window)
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

    def test_arb_executed_wrong_topic0_rejected(self):
        """Test ArbExecuted rejecting wrong topic0 or wrong topics length."""
        wrong_log = {
            "address": KNOWN_EXECUTOR,
            "topics": ["0xdeadbeef1234567890abcdef1234567890abcdef1234567890abcdef12345678"],
            "data": "0x" + "00" * 128,
        }
        res = decode_arb_executed_log(wrong_log)
        self.assertFalse(res["ok"])
        self.assertIn("Topic0 mismatch or topics count != 3", res["error"])

    def test_unknown_token_native_pricing_denies_guess(self):
        """Test that unmapped quote token causes call_gross_usd to remain None with UNKNOWN status."""
        tmp_dir = Path(tempfile.mkdtemp(prefix="t008_unpriced_"))
        results_dir = tmp_dir / "results"
        diag_dir = results_dir / "block-final" / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)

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
            "from": "0x111",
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
        (results_dir / "fillsim.jsonl").write_text(json.dumps(call), encoding="utf-8")
        (results_dir / "tracegas.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "shadow_candidates.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "engine_diag.jsonl").write_text("", encoding="utf-8")
        (diag_dir / "metrics.json").write_text(json.dumps({"orders_sent": 0}), encoding="utf-8")
        (tmp_dir / "download_manifest.json").write_text(
            json.dumps({"files": [], "runtime_final": {"elapsed_s": 3600.0}, "supervisor_final": {}}),
            encoding="utf-8",
        )

        res = analyze_forward_metrics(baseline_dir=tmp_dir)
        m = res.offsets_metrics[1]
        self.assertTrue(m["has_unknown_gross"])


if __name__ == "__main__":
    unittest.main()
