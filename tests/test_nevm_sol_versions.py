#!/usr/bin/env python3
"""
tests/test_nevm_sol_versions.py
Offline Test Suite for N-004 Solana Transaction Version Reconstruction & Enrichment (Corrected).

Validates:
1. Exhaustive version classification: missing/None/bool/invalid -> UNKNOWN, legacy -> legacy, 0/1 -> 0/1.
2. extract_slot_transactions consistency with version classification.
3. Fail-closed behavior on missing, corrupted, or invalid sampling plan.
4. Strict filtering of unplanned slots and blocks outside plan blockTime bounds.
5. Incomplete/corrupted gzip skipping without crash.
6. Tight output budget behavior: stops cleanly on budget with zero count drift (written == tallied) and PARTIAL status.
7. Real cached block agreement against filesystem gzip raw data.
"""

import os
import sys
import glob
import json
import gzip
import unittest
import tempfile

# Add project root to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from tools.onchain_research.nevm_sol_versions import (
    classify_transaction_version,
    is_valid_closed_gzip,
    load_slot_from_gz,
    validate_frozen_plan,
    process_offline_versions
)
from tools.onchain_research.nevm_sol_collector import extract_slot_transactions

class TestSolanaVersionEnrichmentCorrected(unittest.TestCase):

    def test_01_version_classification_exhaustive(self):
        """Test exhaustive version mapping: missing, None, bool, legacy, 0, 1, invalid."""
        # 1. Missing version key
        self.assertEqual(classify_transaction_version({}), "UNKNOWN")
        self.assertEqual(classify_transaction_version({"transaction": {}}), "UNKNOWN")

        # 2. None
        self.assertEqual(classify_transaction_version({"version": None}), "UNKNOWN")
        self.assertEqual(classify_transaction_version({"transaction": {"version": None}}), "UNKNOWN")

        # 3. Boolean values (must not be treated as int 0 or 1!)
        self.assertEqual(classify_transaction_version({"version": True}), "UNKNOWN")
        self.assertEqual(classify_transaction_version({"version": False}), "UNKNOWN")
        self.assertEqual(classify_transaction_version({"transaction": {"version": True}}), "UNKNOWN")
        self.assertEqual(classify_transaction_version({"transaction": {"version": False}}), "UNKNOWN")

        # 4. Explicit legacy tag string
        self.assertEqual(classify_transaction_version({"version": "legacy"}), "legacy")
        self.assertEqual(classify_transaction_version({"transaction": {"version": "legacy"}}), "legacy")

        # 5. Typed 0 (int or str)
        self.assertEqual(classify_transaction_version({"version": 0}), "0")
        self.assertEqual(classify_transaction_version({"version": "0"}), "0")
        self.assertEqual(classify_transaction_version({"transaction": {"version": 0}}), "0")
        self.assertEqual(classify_transaction_version({"transaction": {"version": "0"}}), "0")

        # 6. Typed 1 (int or str)
        self.assertEqual(classify_transaction_version({"version": 1}), "1")
        self.assertEqual(classify_transaction_version({"version": "1"}), "1")
        self.assertEqual(classify_transaction_version({"transaction": {"version": 1}}), "1")
        self.assertEqual(classify_transaction_version({"transaction": {"version": "1"}}), "1")

        # 7. Other invalid versions
        self.assertEqual(classify_transaction_version({"version": 2}), "UNKNOWN")
        self.assertEqual(classify_transaction_version({"version": "v2"}), "UNKNOWN")
        self.assertEqual(classify_transaction_version({"version": {"nested": 1}}), "UNKNOWN")

    def test_02_extract_slot_transactions_consistency(self):
        """Verify extract_slot_transactions adheres to the exact same version taxonomy."""
        mock_block = {
            "blockTime": 1791476326,
            "transactions": [
                {
                    "version": "legacy",
                    "transaction": {
                        "signatures": ["sigLegacy111111111111111111111111111111111111111111111111111111111111111111111111111111111"],
                        "message": {"accountKeys": ["Signer1"], "instructions": []}
                    },
                    "meta": {"err": None, "fee": 5000, "preBalances": [1000], "postBalances": [995]}
                },
                {
                    "version": 0,
                    "transaction": {
                        "signatures": ["sigV0111111111111111111111111111111111111111111111111111111111111111111111111111111111111"],
                        "message": {"accountKeys": ["Signer2"], "instructions": []}
                    },
                    "meta": {"err": None, "fee": 5000, "preBalances": [1000], "postBalances": [995]}
                },
                {
                    "version": 1,
                    "transaction": {
                        "signatures": ["sigV1111111111111111111111111111111111111111111111111111111111111111111111111111111111111"],
                        "message": {"accountKeys": ["Signer3"], "instructions": []}
                    },
                    "meta": {"err": None, "fee": 5000, "preBalances": [1000], "postBalances": [995]}
                },
                {
                    "version": None,  # Missing/None -> UNKNOWN
                    "transaction": {
                        "signatures": ["sigNone1111111111111111111111111111111111111111111111111111111111111111111111111111111111"],
                        "message": {"accountKeys": ["Signer4"], "instructions": []}
                    },
                    "meta": {"err": None, "fee": 5000, "preBalances": [1000], "postBalances": [995]}
                },
                {
                    "version": True,  # Bool -> UNKNOWN
                    "transaction": {
                        "signatures": ["sigBool1111111111111111111111111111111111111111111111111111111111111111111111111111111111"],
                        "message": {"accountKeys": ["Signer5"], "instructions": []}
                    },
                    "meta": {"err": None, "fee": 5000, "preBalances": [1000], "postBalances": [995]}
                }
            ]
        }
        records = extract_slot_transactions(123456, mock_block)
        self.assertEqual(len(records), 5)
        self.assertEqual(records[0]["version"], "legacy")
        self.assertEqual(records[1]["version"], "0")
        self.assertEqual(records[2]["version"], "1")
        self.assertEqual(records[3]["version"], "UNKNOWN")
        self.assertEqual(records[4]["version"], "UNKNOWN")

    def test_03_missing_or_invalid_plan_fails_closed(self):
        """Missing or invalid plan must fail closed with INVALID_OR_MISSING_PLAN and not claim COMPLETE."""
        with tempfile.TemporaryDirectory() as tmpdir:
            # 1. Missing plan
            res_missing = process_offline_versions(
                data_dir=tmpdir,
                plan_file=os.path.join(tmpdir, "nonexistent_plan.json"),
                output_subdir="out_missing"
            )
            self.assertEqual(res_missing["status"], "INVALID_OR_MISSING_PLAN")
            self.assertTrue(res_missing["is_partial"])
            self.assertEqual(res_missing["processed_slots"], 0)
            self.assertEqual(res_missing["total_transactions"], 0)

            # 2. Corrupted JSON plan
            bad_json_plan = os.path.join(tmpdir, "corrupt_plan.json")
            with open(bad_json_plan, "w") as f:
                f.write("{ bad json ")
            res_corrupt = process_offline_versions(
                data_dir=tmpdir,
                plan_file=bad_json_plan,
                output_subdir="out_corrupt"
            )
            self.assertEqual(res_corrupt["status"], "INVALID_OR_MISSING_PLAN")

            # 3. Missing sampled_slots list
            empty_plan = os.path.join(tmpdir, "empty_plan.json")
            with open(empty_plan, "w") as f:
                json.dump({"target_slots": 600, "sampled_slots": []}, f)
            res_empty = process_offline_versions(
                data_dir=tmpdir,
                plan_file=empty_plan,
                output_subdir="out_empty"
            )
            self.assertEqual(res_empty["status"], "INVALID_OR_MISSING_PLAN")

    def test_04_strict_frozen_plan_and_bounds_filtering(self):
        """Verify candidate files NOT in frozen plan or outside blockTime bounds are strictly excluded."""
        with tempfile.TemporaryDirectory() as tmpdir:
            raw_dir = os.path.join(tmpdir, "run2", "raw")
            os.makedirs(raw_dir, exist_ok=True)

            # Create a valid plan with slots [100, 200] and blockTime bounds [1000, 2000]
            plan_file = os.path.join(tmpdir, "plan.json")
            with open(plan_file, "w") as f:
                json.dump({
                    "target_slots": 2,
                    "slot_start": 100,
                    "slot_end": 200,
                    "block_time_start": 1000,
                    "block_time_end": 2000,
                    "sampled_slots": [100, 200]
                }, f)

            def write_slot_gz(s_num, b_time):
                p = os.path.join(raw_dir, f"slot_{s_num}.json.gz")
                block_content = {
                    "result": {
                        "blockTime": b_time,
                        "transactions": [
                            {
                                "version": "legacy",
                                "transaction": {
                                    "signatures": [f"sig_{s_num}_1"],
                                    "message": {"accountKeys": ["key1"], "instructions": []}
                                },
                                "meta": {"err": None, "fee": 5000}
                            }
                        ]
                    }
                }
                with gzip.open(p, "wt", encoding="utf-8") as gf:
                    json.dump(block_content, gf)

            # Slot 100: planned and in bounds (valid)
            write_slot_gz(100, 1500)
            # Slot 200: planned but outside bounds (2500 > 2000) -> must be excluded!
            write_slot_gz(200, 2500)
            # Slot 999: unplanned smoke file -> must be excluded!
            write_slot_gz(999, 1500)

            summary = process_offline_versions(
                data_dir=tmpdir,
                raw_dirs=[raw_dir],
                plan_file=plan_file,
                output_subdir="out_test"
            )

            # Only slot 100 must be processed
            self.assertEqual(summary["processed_slots"], 1)
            self.assertEqual(summary["total_transactions"], 1)
            self.assertEqual(summary["skipped_unplanned_raw_slots"], 1)
            self.assertEqual(summary["skipped_outside_bounds_slots"], 1)
            self.assertTrue(summary["is_partial"])

    def test_05_incomplete_or_corrupt_gzip_skipped(self):
        """Incomplete / unclosed gzip files must be safely skipped without process crash."""
        with tempfile.TemporaryDirectory() as tmpdir:
            raw_dir = os.path.join(tmpdir, "raw")
            os.makedirs(raw_dir, exist_ok=True)

            plan_file = os.path.join(tmpdir, "plan.json")
            with open(plan_file, "w") as f:
                json.dump({
                    "target_slots": 1,
                    "block_time_start": 1000,
                    "block_time_end": 2000,
                    "sampled_slots": [101]
                }, f)

            # Write incomplete gzip (truncated bytes)
            bad_gz = os.path.join(raw_dir, "slot_101.json.gz")
            with open(bad_gz, "wb") as bf:
                bf.write(b"\x1f\x8b\x08\x00corrupted truncated data that is not closed")

            self.assertFalse(is_valid_closed_gzip(bad_gz))

            summary = process_offline_versions(
                data_dir=tmpdir,
                raw_dirs=[raw_dir],
                plan_file=plan_file,
                output_subdir="out_test_bad_gz"
            )
            self.assertEqual(summary["processed_slots"], 0)
            self.assertEqual(summary["skipped_or_unclosed_slots"], 1)

    def test_06_tight_budget_stops_cleanly_zero_drift(self):
        """When budget is reached, stops writing immediately with zero drift between written records and histogram."""
        with tempfile.TemporaryDirectory() as tmpdir:
            raw_dir = os.path.join(tmpdir, "raw")
            os.makedirs(raw_dir, exist_ok=True)

            plan_file = os.path.join(tmpdir, "plan.json")
            with open(plan_file, "w") as f:
                json.dump({
                    "target_slots": 10,
                    "block_time_start": 1000,
                    "block_time_end": 2000,
                    "sampled_slots": list(range(100, 110))
                }, f)

            # Create multiple slots with valid transactions
            for s in range(100, 110):
                p = os.path.join(raw_dir, f"slot_{s}.json.gz")
                block_content = {
                    "result": {
                        "blockTime": 1500,
                        "transactions": [
                            {
                                "version": 0,
                                "transaction": {
                                    "signatures": [f"sig_{s}_{i}" + "x"*50],
                                    "message": {"accountKeys": ["key1"], "instructions": []}
                                },
                                "meta": {"err": None, "fee": 5000}
                            }
                            for i in range(10)
                        ]
                    }
                }
                with gzip.open(p, "wt", encoding="utf-8") as gf:
                    json.dump(block_content, gf)

            # Enforce tiny budget: 0.001 MB (~1KB), which will fit only 1-2 slots
            summary = process_offline_versions(
                data_dir=tmpdir,
                raw_dirs=[raw_dir],
                plan_file=plan_file,
                output_subdir="out_budget_test",
                max_output_mb=0.001
            )

            self.assertTrue(summary["is_partial"])
            self.assertIn("Budget limit reached", summary["status"])
            # ZERO DRIFT CHECK: total_transactions MUST strictly match written_records_count and histogram sum
            hist_sum = sum(summary["version_histogram"]["counts"].values())
            self.assertEqual(summary["total_transactions"], summary["written_records_count"])
            self.assertEqual(summary["total_transactions"], hist_sum)

            # Check that enriched_records.jsonl.gz has exactly the reported lines
            rec_file = summary["output_artifacts"]["records_file"]
            line_count = 0
            with gzip.open(rec_file, "rt") as f:
                for line in f:
                    if line.strip():
                        line_count += 1
            self.assertEqual(line_count, summary["written_records_count"])

    def test_07_real_cached_block_agreement(self):
        """Verify real cached block raw gzip data parses faithfully without version distortion."""
        raw_candidates = sorted(glob.glob("/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol/run2/raw/*.json.gz"))
        if not raw_candidates:
            self.skipTest("No run2 cached blocks found on filesystem")

        sample_path = raw_candidates[0]
        loaded = load_slot_from_gz(sample_path)
        self.assertIsNotNone(loaded)
        slot_num, block = loaded
        raw_txs = block.get("transactions", [])
        self.assertTrue(len(raw_txs) > 0)

        # Count deduplicated versions directly
        seen_sig = set()
        expected_counts = {"legacy": 0, "0": 0, "1": 0, "UNKNOWN": 0}
        for tx in raw_txs:
            v_cat = classify_transaction_version(tx)
            sigs = tx.get("transaction", {}).get("signatures", [])
            if sigs:
                s0 = sigs[0]
                if s0 not in seen_sig:
                    seen_sig.add(s0)
                    expected_counts[v_cat] += 1

        extracted_records = extract_slot_transactions(slot_num, block)
        self.assertEqual(len(extracted_records), len(seen_sig))

        actual_counts = {"legacy": 0, "0": 0, "1": 0, "UNKNOWN": 0}
        for rec in extracted_records:
            v = rec.get("version", "UNKNOWN")
            self.assertIn(v, actual_counts)
            actual_counts[v] += 1

        self.assertEqual(actual_counts, expected_counts)

if __name__ == "__main__":
    unittest.main()
