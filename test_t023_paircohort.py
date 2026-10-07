#!/usr/bin/env python3
"""
test_t023_paircohort.py

Unit and integration tests for t023_paircohort.py.
Covers:
  - duplicate pairs dedup
  - outside window filtering
  - wrong scope filtering
  - missing receipt handling
  - different froms not proof of controller (same_controller remains UNKNOWN)
  - candidate failure & swap accounting
  - degeneracy handling on small n / zero denominators
  - exact reconciliation with supplied artifacts (if present)

Rules:
  - No file deletions (mkdtemp without cleanup).
  - Primary foreground test runner.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.chain_census.t023_paircohort import (
    SWAP_TOPICS,
    TRANSFER_TOPIC,
    load_boundaries,
    is_in_common_segments,
    load_pairs_data,
    load_receipts_from_sources,
    run_cohort_analysis,
)


class TestPairCohort(unittest.TestCase):
    def setUp(self):
        # Create persistent temporary fixture directory without cleanup
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="t023_fixtures_"))

    def test_duplicate_pairs_dedup(self):
        """Duplicate pairs on (block, trigger_hash, candidate_hash) must be deduplicated."""
        pairs_file = self.tmp_dir / "pairs_dup.jsonl"
        pair_rec = {
            "scope": "full_whitelist",
            "overlap_required": True,
            "mode": "immediate_next_transaction",
            "block": 100,
            "trigger_hash": "0xaaa",
            "candidate_hash": "0xbbb",
            "candidate_feed": {"mono_ns": 1000},
            "trigger_feed": {"mono_ns": 1000},
        }
        with open(pairs_file, "w") as f:
            f.write(json.dumps(pair_rec) + "\n")
            f.write(json.dumps(pair_rec) + "\n")  # duplicate

        bounds = [{"ready_mono_ns": 500, "common_observed_end_mono_ns": 1500}]
        loaded = load_pairs_data(pairs_file, bounds)
        reconcile = loaded["reconciliation"]
        self.assertEqual(reconcile["total_raw"], 2)
        self.assertEqual(reconcile["accepted_count"], 1)
        self.assertEqual(reconcile["duplicate_rejected"], 1)

    def test_outside_window_filtered(self):
        """Pairs outside window boundaries must be rejected."""
        pairs_file = self.tmp_dir / "pairs_window.jsonl"
        p_in = {
            "scope": "full_whitelist",
            "overlap_required": True,
            "mode": "immediate_next_transaction",
            "block": 100,
            "trigger_hash": "0x111",
            "candidate_hash": "0x222",
            "candidate_feed": {"mono_ns": 1000},
            "trigger_feed": {"mono_ns": 1000},
        }
        p_out = {
            "scope": "full_whitelist",
            "overlap_required": True,
            "mode": "immediate_next_transaction",
            "block": 101,
            "trigger_hash": "0x333",
            "candidate_hash": "0x444",
            "candidate_feed": {"mono_ns": 2500},
            "trigger_feed": {"mono_ns": 2500},
        }
        with open(pairs_file, "w") as f:
            f.write(json.dumps(p_in) + "\n")
            f.write(json.dumps(p_out) + "\n")

        bounds = [{"ready_mono_ns": 500, "common_observed_end_mono_ns": 1500}]
        loaded = load_pairs_data(pairs_file, bounds)
        reconcile = loaded["reconciliation"]
        self.assertEqual(reconcile["total_raw"], 2)
        self.assertEqual(reconcile["accepted_count"], 1)
        self.assertEqual(reconcile["window_rejected"], 1)

    def test_wrong_scope_and_mode_filtered(self):
        """Non-full_whitelist, overlap_required False, or wrong mode must be filtered."""
        pairs_file = self.tmp_dir / "pairs_scope.jsonl"
        recs = [
            {"scope": "partial_whitelist", "overlap_required": True, "mode": "immediate_next_transaction"},
            {"scope": "full_whitelist", "overlap_required": False, "mode": "immediate_next_transaction"},
            {"scope": "full_whitelist", "overlap_required": True, "mode": "delayed_transaction"},
            {"scope": "full_whitelist", "overlap_required": True, "mode": "immediate_next_transaction", "candidate_feed": {"mono_ns": 100}, "trigger_feed": {"mono_ns": 100}},
        ]
        with open(pairs_file, "w") as f:
            for r in recs:
                f.write(json.dumps(r) + "\n")

        bounds = [{"ready_mono_ns": 0, "common_observed_end_mono_ns": 200}]
        loaded = load_pairs_data(pairs_file, bounds)
        reconcile = loaded["reconciliation"]
        self.assertEqual(reconcile["scope_rejected"], 1)
        self.assertEqual(reconcile["overlap_rejected"], 1)
        self.assertEqual(reconcile["mode_rejected"], 1)
        self.assertEqual(reconcile["accepted_count"], 1)

    def test_missing_receipt_handled(self):
        """Missing receipts must be reported in missing counts and not crash analysis."""
        pairs_file = self.tmp_dir / "pairs_missing.jsonl"
        pair_rec = {
            "scope": "full_whitelist",
            "overlap_required": True,
            "mode": "immediate_next_transaction",
            "block": 100,
            "trigger_hash": "0xtrig1",
            "candidate_hash": "0xcand1",
            "candidate_feed": {"mono_ns": 100},
            "trigger_feed": {"mono_ns": 100},
        }
        with open(pairs_file, "w") as f:
            f.write(json.dumps(pair_rec) + "\n")

        spray_file = self.tmp_dir / "spray_empty.jsonl"
        with open(spray_file, "w") as f:
            json.dump({"top10_by_revert": []}, f)

        bound_file = self.tmp_dir / "bounds.json"
        with open(bound_file, "w") as f:
            json.dump([{"ready_mono_ns": 0, "common_observed_end_mono_ns": 200}], f)

        res = run_cohort_analysis(
            pairs_path=pairs_file,
            spray_accounting_path=spray_file,
            pairs_receipts_path=None,
            heads_signed_path=None,
            boundaries_path=bound_file,
            funding_relations_path=None,
            additional_receipt_paths=[],
        )
        self.assertEqual(res["missing_receipts"]["candidate"], 1)
        self.assertEqual(res["missing_receipts"]["trigger"], 1)

    def test_different_froms_not_proof_controller_and_unobservables(self):
        """Different froms must NOT prove different controller; unobservables must be UNKNOWN."""
        pairs_file = self.tmp_dir / "pairs_diff.jsonl"
        pair_rec = {
            "scope": "full_whitelist",
            "overlap_required": True,
            "mode": "immediate_next_transaction",
            "block": 100,
            "trigger_hash": "0xtrig_diff",
            "candidate_hash": "0xcand_diff",
            "candidate_feed": {"mono_ns": 100},
            "trigger_feed": {"mono_ns": 100},
        }
        with open(pairs_file, "w") as f:
            f.write(json.dumps(pair_rec) + "\n")

        receipts_file = self.tmp_dir / "receipts_diff.jsonl"
        with open(receipts_file, "w") as f:
            f.write(json.dumps({
                "tx_hash": "0xtrig_diff",
                "receipt": {"from": "0xuserA", "to": "0xrouter", "status": "0x1", "logs": []}
            }) + "\n")
            f.write(json.dumps({
                "tx_hash": "0xcand_diff",
                "receipt": {"from": "0xuserB", "to": "0xrouter", "status": "0x1", "logs": []}
            }) + "\n")

        spray_file = self.tmp_dir / "spray_diff.json"
        with open(spray_file, "w") as f:
            json.dump({
                "top10_by_revert": [
                    {"from": "0xuserB", "to": "0xrouter", "n": 50, "revert": 40, "status1": 10}
                ]
            }, f)

        bound_file = self.tmp_dir / "bounds_diff.json"
        with open(bound_file, "w") as f:
            json.dump([{"ready_mono_ns": 0, "common_observed_end_mono_ns": 200}], f)

        res = run_cohort_analysis(
            pairs_path=pairs_file,
            spray_accounting_path=spray_file,
            pairs_receipts_path=receipts_file,
            heads_signed_path=None,
            boundaries_path=bound_file,
            funding_relations_path=None,
            additional_receipt_paths=[],
        )

        trig_rel = res["trigger_candidate_relations"]
        self.assertEqual(trig_rel["same_from_pairs_count"], 0)
        self.assertEqual(trig_rel["same_to_pairs_count"], 1)
        self.assertEqual(trig_rel["same_controller"], "UNKNOWN")
        self.assertEqual(trig_rel["causal_trigger"], "UNKNOWN")
        self.assertEqual(trig_rel["blind"], "UNKNOWN")
        self.assertEqual(trig_rel["private_channel"], "UNKNOWN")

    def test_candidate_failure_and_swap_accounting(self):
        """Distinguish status0 (revert) vs status1 with Swap vs status1 without Swap."""
        pairs_file = self.tmp_dir / "pairs_status.jsonl"
        pair1 = {
            "scope": "full_whitelist",
            "overlap_required": True,
            "mode": "immediate_next_transaction",
            "block": 100,
            "trigger_hash": "0xtrig_1",
            "candidate_hash": "0xcand_rev",
            "candidate_feed": {"mono_ns": 100},
            "trigger_feed": {"mono_ns": 100},
        }
        pair2 = {
            "scope": "full_whitelist",
            "overlap_required": True,
            "mode": "immediate_next_transaction",
            "block": 101,
            "trigger_hash": "0xtrig_2",
            "candidate_hash": "0xcand_succ",
            "candidate_feed": {"mono_ns": 101},
            "trigger_feed": {"mono_ns": 101},
        }
        with open(pairs_file, "w") as f:
            f.write(json.dumps(pair1) + "\n")
            f.write(json.dumps(pair2) + "\n")

        v2_swap_topic = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
        receipts_file = self.tmp_dir / "receipts_status.jsonl"
        with open(receipts_file, "w") as f:
            f.write(json.dumps({
                "tx_hash": "0xtrig_1",
                "receipt": {"from": "0xuser0", "to": "0xpool", "status": "0x1", "logs": []}
            }) + "\n")
            f.write(json.dumps({
                "tx_hash": "0xcand_rev",
                "receipt": {"from": "0xbotA", "to": "0xpool", "status": "0x0", "logs": []}
            }) + "\n")
            f.write(json.dumps({
                "tx_hash": "0xtrig_2",
                "receipt": {"from": "0xuser0", "to": "0xpool", "status": "0x1", "logs": []}
            }) + "\n")
            f.write(json.dumps({
                "tx_hash": "0xcand_succ",
                "receipt": {
                    "from": "0xbotA",
                    "to": "0xpool",
                    "status": "0x1",
                    "logs": [{"topics": [v2_swap_topic]}],
                }
            }) + "\n")

        spray_file = self.tmp_dir / "spray_status.json"
        with open(spray_file, "w") as f:
            json.dump({
                "top10_by_revert": [
                    {"from": "0xbotA", "to": "0xpool", "n": 100, "revert": 80, "status1": 20}
                ]
            }, f)

        bound_file = self.tmp_dir / "bounds_status.json"
        with open(bound_file, "w") as f:
            json.dump([{"ready_mono_ns": 0, "common_observed_end_mono_ns": 200}], f)

        res = run_cohort_analysis(
            pairs_path=pairs_file,
            spray_accounting_path=spray_file,
            pairs_receipts_path=receipts_file,
            heads_signed_path=None,
            boundaries_path=bound_file,
            funding_relations_path=None,
            additional_receipt_paths=[],
        )

        eoa_eval = res["top4_eoa_conditioning"]["per_eoa_evaluations"][0]
        self.assertEqual(eoa_eval["counts"]["cohort_candidate_matched_n"], 2)
        self.assertEqual(eoa_eval["counts"]["cohort_candidate_status0_revert_n"], 1)
        self.assertEqual(eoa_eval["counts"]["cohort_candidate_status1_with_swap_n"], 1)
        self.assertEqual(eoa_eval["counts"]["cohort_candidate_status1_no_swap_n"], 0)

    def test_degeneracy_handling(self):
        """Check that small n (< 30) or n=0 is marked DEGENERATE and excluded from primary verdicts."""
        pairs_file = self.tmp_dir / "pairs_degen.jsonl"
        pair_rec = {
            "scope": "full_whitelist",
            "overlap_required": True,
            "mode": "immediate_next_transaction",
            "block": 100,
            "trigger_hash": "0xt1",
            "candidate_hash": "0xc1",
            "candidate_feed": {"mono_ns": 100},
            "trigger_feed": {"mono_ns": 100},
        }
        with open(pairs_file, "w") as f:
            f.write(json.dumps(pair_rec) + "\n")

        receipts_file = self.tmp_dir / "receipts_degen.jsonl"
        with open(receipts_file, "w") as f:
            f.write(json.dumps({
                "tx_hash": "0xt1",
                "receipt": {"from": "0xuser", "to": "0xpool", "status": "0x1", "logs": []}
            }) + "\n")
            f.write(json.dumps({
                "tx_hash": "0xc1",
                "receipt": {"from": "0xbot_small", "to": "0xpool", "status": "0x1", "logs": []}
            }) + "\n")

        spray_file = self.tmp_dir / "spray_degen.json"
        with open(spray_file, "w") as f:
            json.dump({
                "top10_by_revert": [
                    {"from": "0xbot_small", "to": "0xpool", "n": 50, "revert": 40, "status1": 10},
                    {"from": "0xbot_zero", "to": "0xpool", "n": 100, "revert": 90, "status1": 10},
                ]
            }, f)

        bound_file = self.tmp_dir / "bounds_degen.json"
        with open(bound_file, "w") as f:
            json.dump([{"ready_mono_ns": 0, "common_observed_end_mono_ns": 200}], f)

        res = run_cohort_analysis(
            pairs_path=pairs_file,
            spray_accounting_path=spray_file,
            pairs_receipts_path=receipts_file,
            heads_signed_path=None,
            boundaries_path=bound_file,
            funding_relations_path=None,
            additional_receipt_paths=[],
        )

        evals = res["top4_eoa_conditioning"]["per_eoa_evaluations"]
        self.assertEqual(len(evals), 2)
        # bot_small has matched n=1 < 30 -> DEGENERATE
        self.assertFalse(evals[0]["degeneracy"]["usable_for_primary_verdict"])
        self.assertTrue("DEGENERATE_SMALL_SAMPLE" in evals[0]["degeneracy"]["status"])
        # bot_zero has matched n=0 -> DEGENERATE
        self.assertFalse(evals[1]["degeneracy"]["usable_for_primary_verdict"])
        self.assertEqual(evals[1]["degeneracy"]["status"], "DEGENERATE_ZERO_COHORT_MATCHES")

    def test_reconciliation_exact_821_integration(self):
        """Integration test with actual primary artifacts to reconcile exactly 821 pairs."""
        pairs_path = Path("../mev-bot-artifacts/ops/t2/census/T006e_primary/pairs.jsonl")
        spray_path = Path("../mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json")
        receipts_path = Path("../mev-bot-artifacts/ops/t2/census/T006e_primary/pairs_receipts.jsonl")
        bounds_path = Path("../mev-bot-artifacts/ops/t2/feed/T002-logs/segmented-window-boundaries.json")

        if not (pairs_path.exists() and spray_path.exists() and bounds_path.exists()):
            self.skipTest("Integration primary artifacts not found in parent path.")

        res = run_cohort_analysis(
            pairs_path=pairs_path,
            spray_accounting_path=spray_path,
            pairs_receipts_path=receipts_path,
            heads_signed_path=None,
            boundaries_path=bounds_path,
            funding_relations_path=None,
            additional_receipt_paths=[],
        )

        reconcile = res["reconciliation"]
        self.assertTrue(reconcile["reconciled"])
        self.assertEqual(reconcile["accepted_count"], 821)
        self.assertEqual(reconcile["delta"], 0)
        self.assertEqual(reconcile["status"], "EXACT_RECONCILED")

        # Top 4 conditioning checks
        top4_summary = res["top4_eoa_conditioning"]["denominators_summary"]
        self.assertEqual(top4_summary["cohort_denominator_total"], 821)
        self.assertEqual(top4_summary["top4_cohort_matched_total"], 16)
        self.assertAlmostEqual(top4_summary["top4_cohort_share_rate"], 16 / 821, places=5)
        self.assertEqual(top4_summary["top4_all_attempts_sum"], 2866)
        self.assertAlmostEqual(top4_summary["top4_attempts_capture_rate"], 16 / 2866, places=5)


if __name__ == "__main__":
    unittest.main()
