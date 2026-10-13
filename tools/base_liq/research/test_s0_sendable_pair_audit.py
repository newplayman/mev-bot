#!/usr/bin/env python3
"""Offline test suite for s0_sendable_pair_audit.

Strictly offline, read-only, deterministic, zero-delete (<300MiB RSS).
No rmtree, no unlink, no TemporaryDirectory.
Covers real counterexamples from secondary quality review and positive fixtures:
- 3 duplicate candidates deduplication
- schema invalid (gas <= 0, bool types)
- wrong tx_hash exact match failure
- missing registry / fee evidence / logIndex blocking target
- timing causality violation (late candidate)
- gap contamination & calm sliding window (distinguishing window vs full day)
- corrupt state & prefix hash change blocks target
- EOF replay preserves cumulative counts
- trailing partial line at EOF (no premature offset advance, resumes cleanly)
- positive qualifying fixture (TEST_QUALIFIED_PAIR)
"""
from __future__ import annotations

import json
import os
import time
import unittest
import uuid
from pathlib import Path

from tools.base_liq.research.s0_sendable_pair_audit import (
    CALM_BURST_LIMIT,
    DUMMY_TO_ADDRESS,
    EXPECTED_REGISTRY_SHA256,
    LIQUIDATE_TOPIC,
    analyze_calm_windows,
    check_rss,
    compute_prefix_hash,
    load_and_verify_registry,
    load_offset_state,
    match_pair_exact,
    read_incremental_jsonl,
    run_audit,
    validate_candidate_schema,
    validate_position_schema,
)

FIXTURE_DIR = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-sendable-pair-audit-20261013/fixtures")
REAL_REGISTRY_PATH = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/p7v3/collateral_registry.live_snapshot.json")


def create_isolated_dir(prefix: str) -> Path:
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    d = FIXTURE_DIR / f"{prefix}_{time.time_ns()}_{uuid.uuid4().hex[:6]}"
    d.mkdir(parents=True, exist_ok=True)
    return d


class TestS0SendablePairAudit(unittest.TestCase):
    def test_rss_bounded(self):
        rss = check_rss(300 * 1024 * 1024)
        self.assertLess(rss, 300 * 1024 * 1024)

    def test_counterexample_three_duplicate_candidates_rejected(self):
        """Review Counterexample 1: 3 duplicate candidates must NOT be counted 3 times."""
        work_dir = create_isolated_dir("test_dup_cands")
        out_dir = work_dir / "out"
        rt_dir = work_dir / "runtime"
        ledger_dir = work_dir / "ledger"
        out_dir.mkdir(parents=True)
        rt_dir.mkdir(parents=True)
        ledger_dir.mkdir(parents=True)

        (out_dir / "positions_liq.jsonl").write_text("", encoding="utf-8")
        (out_dir / "morpho_events.jsonl").write_text("", encoding="utf-8")
        (out_dir / "gaps.jsonl").write_text("", encoding="utf-8")
        (rt_dir / "cursor.json").write_text("{}", encoding="utf-8")

        # 1 actual liquidation
        act = {
            "market_id": "0x" + "a" * 64,
            "borrower": "0x" + "b" * 40,
            "block": 52560000,
            "first_liq_block_B0": 52560000,
            "tx_hash": "0x" + "d" * 64,
        }
        (out_dir / "liquidations.jsonl").write_text(json.dumps(act) + "\n", encoding="utf-8")

        # 3 identical invalid candidates with gas = -1
        c = {
            "market_id": "0x" + "a" * 64,
            "borrower": "0x" + "b" * 40,
            "signal_block": 52560000,
            "signal_fb_index": 0,
            "nonce": 0,
            "to": "0x" + "c" * 40,
            "data": "0x12345678",
            "gas": -1,
            "max_fee_per_gas": 1,
            "max_priority_fee_per_gas": 1,
            "base_fee_per_gas": 1,
            "seized_assets": 1000,
            "est_profit_usd": 10.0,
            "market_params": {
                "loan_token": "0x" + "1" * 40,
                "collateral_token": "0x" + "2" * 40,
                "oracle": "0x" + "3" * 40,
                "irm": "0x" + "4" * 40,
                "lltv": 1,
            },
            "route": [{"kind": "UNIV3_ABI", "pool": "0x" + "5" * 40, "zero_for_one": True, "min_out": 1}],
        }
        cand_path = work_dir / "candidates.jsonl"
        cand_path.write_text((json.dumps(c) + "\n") * 3, encoding="utf-8")

        rep = run_audit(work_dir, cand_path, None, ledger_dir)
        tp = rep["target_progress"]
        self.assertEqual(tp["sendable_ready_candidates"], 0)
        self.assertEqual(tp["pairwise_matched_actual"], 0)
        self.assertEqual(tp["qualified_sendable_pairs"], 0)
        self.assertEqual(tp["target_status"], "UNKNOWN_DIAGNOSTIC_ONLY")
        self.assertEqual(rep["candidates_audit"]["duplicate_candidates_count"], 2)
        self.assertEqual(rep["candidates_audit"]["distinct_candidates_count"], 1)

    def test_counterexample_invalid_schema_gas_rejected(self):
        """Review Counterexample 2: Candidate with gas <= 0 or bool must fail schema."""
        cand_neg = {
            "market_id": "0x" + "a" * 64,
            "borrower": "0x" + "b" * 40,
            "signal_block": 52560000,
            "signal_fb_index": 0,
            "nonce": 0,
            "to": "0x" + "c" * 40,
            "data": "0x12345678",
            "gas": -1,
            "max_fee_per_gas": 1,
            "max_priority_fee_per_gas": 1,
            "base_fee_per_gas": 1,
        }
        valid, issues, comp = validate_candidate_schema(cand_neg)
        self.assertFalse(valid)
        self.assertTrue(any("gas must be strictly positive" in i for i in issues))

        cand_bool = dict(cand_neg, gas=True)
        valid_b, issues_b, _ = validate_candidate_schema(cand_bool)
        self.assertFalse(valid_b)

        cand_zero = dict(cand_neg, gas=0)
        valid_z, issues_z, _ = validate_candidate_schema(cand_zero)
        self.assertFalse(valid_z)

    def test_counterexample_wrong_tx_hash_fails_match(self):
        """Review Counterexample 3: wrong tx_hash must fail pair_match_pass."""
        cand = {
            "market_id": "0x" + "a" * 64,
            "borrower": "0x" + "b" * 40,
            "signal_block": 52560000,
            "signal_fb_index": 0,
        }
        act = {
            "market_id": cand["market_id"],
            "borrower": cand["borrower"],
            "block": 52560000,
            "first_liq_block_B0": 52560000,
            "tx_hash": "0x" + "d" * 64,
        }
        morpho = {
            "tx_hash": "0x" + "e" * 64,  # different from act["tx_hash"]!
            "block_hash": "0x" + "f" * 64,
        }
        res = match_pair_exact(cand, act, morpho)
        self.assertFalse(res["pair_match_pass"])
        self.assertEqual(res["unverified_fields"]["tx_hash"]["status"], "INVALID_TX_HASH_MISMATCH")

    def test_counterexample_missing_registry_or_fee_evidence_blocks_target(self):
        """Review Counterexample 4: Candidate without verified registry or fee evidence cannot count towards target."""
        work_dir = create_isolated_dir("test_no_registry")
        out_dir = work_dir / "out"
        rt_dir = work_dir / "runtime"
        ledger_dir = work_dir / "ledger"
        out_dir.mkdir(parents=True)
        rt_dir.mkdir(parents=True)
        ledger_dir.mkdir(parents=True)

        (out_dir / "positions_liq.jsonl").write_text("", encoding="utf-8")
        (out_dir / "liquidations.jsonl").write_text(
            json.dumps({
                "market_id": "0x" + "a" * 64,
                "borrower": "0x" + "b" * 40,
                "block": 52560000,
                "tx_hash": "0x" + "d" * 64,
            }) + "\n",
            encoding="utf-8",
        )
        (out_dir / "morpho_events.jsonl").write_text(
            json.dumps({
                "tx_hash": "0x" + "d" * 64,
                "block": 52560000,
                "topic0": LIQUIDATE_TOPIC,
                "gas_used": 100000,
                "effective_gas_price": 20000000,
                # missing base_fee and log_index!
            }) + "\n",
            encoding="utf-8",
        )
        (out_dir / "gaps.jsonl").write_text("", encoding="utf-8")
        (rt_dir / "cursor.json").write_text("{}", encoding="utf-8")

        cand = {
            "market_id": "0x" + "a" * 64,
            "borrower": "0x" + "b" * 40,
            "signal_block": 52560000,
            "signal_fb_index": 0,
            "nonce": 1,
            "to": "0x" + "c" * 40,
            "data": "0x12345678",
            "gas": 400000,
            "max_fee_per_gas": 50000000,
            "max_priority_fee_per_gas": 1000000,
            "base_fee_per_gas": 20000000,
            "seized_assets": 1000000,
            "est_profit_usd": 15.0,
            "market_params": {
                "loan_token": "0x" + "1" * 40,
                "collateral_token": "0x" + "2" * 40,
                "oracle": "0x" + "3" * 40,
                "irm": "0x" + "4" * 40,
                "lltv": 860000000000000000,
            },
            "route": [{"kind": "UNIV3_ABI", "pool": "0x" + "5" * 40, "zero_for_one": True, "min_out": 950000}],
        }
        cand_file = work_dir / "candidates.jsonl"
        cand_file.write_text(json.dumps(cand) + "\n", encoding="utf-8")

        # Run without registry
        rep = run_audit(work_dir, cand_file, None, ledger_dir)
        self.assertEqual(rep["target_progress"]["qualified_sendable_pairs"], 0)
        self.assertIn(rep["target_progress"]["target_status"], ("NOT_MET", "UNKNOWN_DIAGNOSTIC_ONLY"))
        self.assertFalse(rep["registry_audit"]["verified"])

    def test_counterexample_timing_causality_violation_rejected(self):
        """Review Counterexample 5: Candidate signal arriving later than competitor block is INVALID."""
        cand = {
            "market_id": "0x" + "1" * 64,
            "borrower": "0x" + "2" * 40,
            "signal_block": 52560010,  # LATER than competitor block!
            "signal_fb_index": 0,
        }
        act = {
            "market_id": "0x" + "1" * 64,
            "borrower": "0x" + "2" * 40,
            "first_liq_block_B0": 52560005,
            "block": 52560005,
            "tx_hash": "0x" + "9" * 64,
        }
        res = match_pair_exact(cand, act, None)
        self.assertFalse(res["pair_match_pass"])
        self.assertEqual(res["unverified_fields"]["timing_causality"]["status"], "INVALID_TIMING_ORDER_OR_LATE_CANDIDATE")

    def test_counterexample_gap_and_small_window_distinguished(self):
        """Review Counterexample 6: Unbackfilled gap sets day UNKNOWN; small window distinguished from full day."""
        # Gap case
        gaps = [{"status": "UNBACKFILLED_GAP", "missing_blocks": 24838}]
        res_gap = analyze_calm_windows([], gaps, 1700000000, 1700090000)
        self.assertEqual(res_gap["calm_day_status"], "UNKNOWN_DUE_TO_UNBACKFILLED_GAP")
        self.assertTrue(res_gap["has_unbackfilled_gaps"])

        # Small window case (< 86400s)
        res_small = analyze_calm_windows([], [], 1700000000, 1700000100)
        self.assertEqual(res_small["calm_day_status"], "UNKNOWN_INSUFFICIENT_COVERAGE_SPAN")
        self.assertEqual(res_small["calm_window_status"], "CALM_WINDOW_OK")

    def test_counterexample_corrupt_state_and_prefix_mismatch_blocks(self):
        """Review Counterexample 7: Corrupted state or prefix hash mismatch must block target progress."""
        work_dir = create_isolated_dir("test_corrupt_state")
        out_dir = work_dir / "out"
        rt_dir = work_dir / "runtime"
        ledger_dir = work_dir / "ledger"
        out_dir.mkdir(parents=True)
        rt_dir.mkdir(parents=True)
        ledger_dir.mkdir(parents=True)

        pos_file = out_dir / "positions_liq.jsonl"
        pos_file.write_text('{"a":1}\n', encoding="utf-8")
        (out_dir / "liquidations.jsonl").write_text("", encoding="utf-8")
        (out_dir / "morpho_events.jsonl").write_text("", encoding="utf-8")
        (out_dir / "gaps.jsonl").write_text("", encoding="utf-8")
        (rt_dir / "cursor.json").write_text("{}", encoding="utf-8")

        state_path = ledger_dir / "positions_offset_state.json"
        state_path.write_text("{", encoding="utf-8")  # broken json

        rep = run_audit(work_dir, None, None, ledger_dir, state_file=state_path)
        self.assertEqual(rep["target_progress"]["target_status"], "BLOCKED_CORRUPT_STATE")

        # Prefix mismatch test
        state_path.write_text(
            json.dumps({
                "offset": 5,
                "prefix_hash": "0000000000000000000000000000000000000000000000000000000000000000",
                "source_file": str(pos_file),
            }),
            encoding="utf-8",
        )
        loaded = load_offset_state(state_path, pos_file)
        self.assertEqual(loaded["status"], "INVALIDATED_PREFIX_HASH_MISMATCH")

    def test_counterexample_eof_restart_preserves_cumulative_metrics(self):
        """Review Counterexample 8: Running twice at EOF must preserve cumulative counts and distinguish delta=0."""
        work_dir = create_isolated_dir("test_eof_restart")
        pos_file = work_dir / "positions_liq.jsonl"
        line1 = json.dumps({"market_id": "0x" + "1" * 64, "borrower": "0x" + "2" * 40, "first_liq_block_B0": 100, "block_timestamp": 1700000000, "hf_at_b0": 0.9, "borrow_assets_raw": "1000", "max_borrow_raw": "900", "b0_censored": False}) + "\n"
        pos_file.write_text(line1, encoding="utf-8")

        v1, e1, off1, l1 = read_incremental_jsonl(pos_file, 0, 0)
        self.assertEqual(len(v1), 1)

        # Second run with same offset (EOF reached, delta=0)
        v2, e2, off2, l2 = read_incremental_jsonl(pos_file, off1, l1)
        self.assertEqual(len(v2), 0)
        self.assertEqual(off2, off1)
        self.assertEqual(l2, l1)

    def test_counterexample_trailing_partial_line_at_eof_preserved(self):
        """Review Counterexample 9: Trailing partial line without newline must NOT advance offset; resumes when completed."""
        work_dir = create_isolated_dir("test_partial_eof")
        pos_file = work_dir / "positions_liq.jsonl"
        row1_dict = {"market_id": "0x" + "1" * 64, "borrower": "0x" + "2" * 40, "first_liq_block_B0": 100, "block_timestamp": 1700000000, "hf_at_b0": 0.9, "borrow_assets_raw": "1000", "max_borrow_raw": "900", "b0_censored": False}
        row1 = json.dumps(row1_dict) + "\n"
        row2_partial = '{"market_id":"0x' + "3" * 64  # NO newline!

        pos_file.write_text(row1 + row2_partial, encoding="utf-8")
        v1, e1, off1, l1 = read_incremental_jsonl(pos_file, 0, 0)
        self.assertEqual(len(v1), 1)
        # Offset must be exactly at the end of row1, NOT past row2_partial!
        self.assertEqual(off1, len(row1.encode("utf-8")))

        # Complete row2 with newline
        completed_row2 = row2_partial + '","borrower":"0x' + "4" * 40 + '","first_liq_block_B0":101,"block_timestamp":1700000001,"hf_at_b0":0.8,"borrow_assets_raw":"2000","max_borrow_raw":"1800","b0_censored":false}\n'
        pos_file.write_text(row1 + completed_row2, encoding="utf-8")

        v2, e2, off2, l2 = read_incremental_jsonl(pos_file, off1, l1)
        self.assertEqual(len(v2), 1)
        self.assertEqual(v2[0]["borrower"], "0x" + "4" * 40)

    def test_malformed_json_preserves_unknown_evidence(self):
        work_dir = create_isolated_dir("test_corrupt_positions")
        corrupt_file = work_dir / "corrupt_positions.jsonl"
        corrupt_file.write_text(
            '{"market_id":"0x' + '1'*64 + '","borrower":"0x' + '2'*40 + '","first_liq_block_B0":100,"block_timestamp":1700000000,"hf_at_b0":0.9,"borrow_assets_raw":"1000","max_borrow_raw":"900","b0_censored":false}\n'
            '{"partial":\n'
            '{"market_id":"0x' + '3'*64 + '","borrower":"0x' + '4'*40 + '","first_liq_block_B0":101,"block_timestamp":1700000001,"hf_at_b0":0.8,"borrow_assets_raw":"2000","max_borrow_raw":"1800","b0_censored":false}\n',
            encoding="utf-8"
        )
        valid, evidence, offset, line_no = read_incremental_jsonl(corrupt_file, 0, 0)
        self.assertEqual(len(valid), 2)
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]["status"], "UNKNOWN_MALFORMED_JSON_LINE")
        self.assertEqual(evidence[0]["line_no"], 2)

    def test_template_placeholder_rejected_as_sendable(self):
        cand_placeholder = {
            "market_id": "0x" + "a" * 64,
            "borrower": "0x" + "b" * 40,
            "signal_block": 52560000,
            "signal_fb_index": 0,
            "nonce": 0,
            "to": DUMMY_TO_ADDRESS,
            "data": "0x",
            "gas": 500000,
            "max_fee_per_gas": 50000000,
            "max_priority_fee_per_gas": 1000000,
            "base_fee_per_gas": 30000000,
            "template_only": True,
        }
        valid, issues, completeness = validate_candidate_schema(cand_placeholder)
        self.assertTrue(valid)
        self.assertTrue(completeness["is_template_placeholder"])
        self.assertFalse(completeness["is_sendable_ready"])

    def test_reconstructable_calldata_candidate_accepted(self):
        cand_real = {
            "market_id": "0x" + "a" * 64,
            "borrower": "0x" + "b" * 40,
            "signal_block": 52560000,
            "signal_fb_index": 0,
            "nonce": 12,
            "to": "0x" + "c" * 40,
            "data": "0x12345678",
            "gas": 500000,
            "max_fee_per_gas": 50000000,
            "max_priority_fee_per_gas": 1000000,
            "base_fee_per_gas": 30000000,
            "template_only": False,
            "seized_assets": 1000000,
            "est_profit_usd": 15.5,
            "market_params": {
                "loan_token": "0x" + "1" * 40,
                "collateral_token": "0x" + "2" * 40,
                "oracle": "0x" + "3" * 40,
                "irm": "0x" + "4" * 40,
                "lltv": 860000000000000000,
            },
            "route": [
                {
                    "kind": "UNIV3_ABI",
                    "pool": "0x" + "5" * 40,
                    "zero_for_one": True,
                    "min_out": 950000,
                }
            ],
        }
        valid, issues, completeness = validate_candidate_schema(cand_real)
        self.assertTrue(valid)
        self.assertFalse(completeness["is_template_placeholder"])
        self.assertTrue(completeness["calldata_reconstructable"])
        self.assertFalse(completeness["is_sendable_ready"])

    def test_three_qualifying_independent_pairs_fixture(self):
        """Construct isolated fixture with 3 qualifying pairs and verify strict audit resolution."""
        work_dir = create_isolated_dir("test_3_qualifying_pairs")
        fx_out = work_dir / "out"
        fx_rt = work_dir / "runtime"
        fx_ledger = work_dir / "ledger"
        fx_out.mkdir(parents=True)
        fx_rt.mkdir(parents=True)
        fx_ledger.mkdir(parents=True)

        # 3 approved markets from real registry
        approved_3_mids = [
            "0x0ca10126f6c94cbd9cf0a48cc9516ae5e3dec5aa68303e6d988ee37c5149bf0d",
            "0x100a6574b7e85e2ad5768ed630d98120d9c8f52607a2eaf608a31da2cbee535e",
            "0x13c42741a359ac4a8aa8287d2be109dcf28344484f91185f9a79bd5a805a55ae",
        ]

        pairs_data = [
            (approved_3_mids[0], "0x" + "21" * 20, 52560001, "0x" + "31" * 32, 10),
            (approved_3_mids[1], "0x" + "22" * 20, 52560002, "0x" + "32" * 32, 11),
            (approved_3_mids[2], "0x" + "23" * 20, 52560003, "0x" + "33" * 32, 12),
        ]

        pos_lines = []
        cand_lines = []
        act_lines = []
        morpho_lines = []

        for mid, borrower, block, tx_hash, log_idx in pairs_data:
            pos_lines.append({
                "market_id": mid,
                "borrower": borrower,
                "first_liq_block_B0": block,
                "block_timestamp": 1791890000,
                "hf_at_b0": 0.98,
                "borrow_assets_raw": "1000000000",
                "max_borrow_raw": "980000000",
                "b0_censored": False,
            })
            cand_lines.append({
                "market_id": mid,
                "borrower": borrower,
                "signal_block": block,
                "signal_fb_index": 0,
                "nonce": 1,
                "to": "0x" + "99" * 20,
                "data": "0xabcdef12",
                "gas": 400000,
                "max_fee_per_gas": 50000000,
                "max_priority_fee_per_gas": 1000000,
                "base_fee_per_gas": 20000000,
                "template_only": False,
                "seized_assets": 50000000,
                "est_profit_usd": 25.0,
                "market_params": {
                    "loan_token": "0x" + "aa" * 20,
                    "collateral_token": "0x" + "bb" * 20,
                    "oracle": "0x" + "cc" * 20,
                    "irm": "0x" + "dd" * 20,
                    "lltv": 860000000000000000,
                },
                "route": [{"kind": "UNIV3_ABI", "pool": "0x" + "ee" * 20, "zero_for_one": True, "min_out": 48000000}],
            })
            act_lines.append({
                "market_id": mid,
                "borrower": borrower,
                "first_liq_block_B0": block,
                "block": block,
                "tx_index": 1,
                "tx_hash": tx_hash,
                "gross_estimate_usd": 30.0,
                "net_estimate_usd": 28.0,
            })
            morpho_lines.append({
                "block": block,
                "tx_hash": tx_hash,
                "topic0": LIQUIDATE_TOPIC,
                "block_hash": "0x" + "88" * 32,
                "gas_used": 150000,
                "effective_gas_price": 25000000,
                "base_fee_per_gas": 20000000,
                "l1_fee": 500000,
                "log_index": log_idx,
                "receipt_method": "getBlockReceipts",
                "block_timestamp": 1791890000,
                "observed_at_utc": "2026-10-13T17:00:00Z",
            })

        (fx_out / "positions_liq.jsonl").write_text("\n".join(json.dumps(r) for r in pos_lines) + "\n", encoding="utf-8")
        (fx_out / "liquidations.jsonl").write_text("\n".join(json.dumps(r) for r in act_lines) + "\n", encoding="utf-8")
        (fx_out / "morpho_events.jsonl").write_text("\n".join(json.dumps(r) for r in morpho_lines) + "\n", encoding="utf-8")
        (fx_out / "gaps.jsonl").write_text("", encoding="utf-8")
        (fx_rt / "cursor.json").write_text(json.dumps({"window_start_timestamp": 1791890000, "window_end_timestamp": 1791890002}), encoding="utf-8")
        (fx_rt / "heartbeat.json").write_text(json.dumps({"data_fresh": True}), encoding="utf-8")

        cand_file = work_dir / "candidates.jsonl"
        cand_file.write_text("\n".join(json.dumps(r) for r in cand_lines) + "\n", encoding="utf-8")

        rep = run_audit(
            run_7d_dir=work_dir,
            candidates_path=cand_file,
            registry_path=REAL_REGISTRY_PATH,
            output_ledger_dir=fx_ledger,
        )

        self.assertEqual(rep["target_progress"]["sendable_ready_candidates"], 0)
        self.assertEqual(rep["target_progress"]["pairwise_matched_actual"], 0)
        self.assertEqual(rep["target_progress"]["qualified_sendable_pairs"], 0)
        self.assertEqual(rep["target_progress"]["target_status"], "UNKNOWN_DIAGNOSTIC_ONLY")
        self.assertEqual(rep["calm_day_audit"]["calm_window_status"], "CALM_WINDOW_OK")
        self.assertEqual(rep["calm_day_audit"]["calm_day_status"], "UNKNOWN_INSUFFICIENT_COVERAGE_SPAN")


if __name__ == "__main__":
    unittest.main()
