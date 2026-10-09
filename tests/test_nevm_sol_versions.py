#!/usr/bin/env python3
"""
tests/test_nevm_sol_versions.py
Offline Test Suite for N-004 Solana Transaction Version Reconstruction & Enrichment.

Validates:
1. Classification of 'legacy', '0', '1', and 'UNKNOWN' transaction versions.
2. extract_slot_transactions version extraction and signature deduplication.
3. Agreement between real cached block raw gzip data and extracted records.
4. process_offline_versions streaming generation, storage boundedness, and PARTIAL status reporting.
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
    process_offline_versions
)
from tools.onchain_research.nevm_sol_collector import extract_slot_transactions

class TestSolanaVersionEnrichment(unittest.TestCase):

    def test_01_version_classification_fixtures(self):
        """Test classification of legacy, 0, 1, and unknown versions from mock fixtures."""
        tx_legacy_explicit = {"version": "legacy", "transaction": {"signatures": ["sig1"]}}
        tx_legacy_implicit = {"transaction": {"signatures": ["sig2"]}}
        tx_v0_int = {"version": 0, "transaction": {"signatures": ["sig3"]}}
        tx_v0_str = {"version": "0", "transaction": {"signatures": ["sig4"]}}
        tx_v1_int = {"version": 1, "transaction": {"signatures": ["sig5"]}}
        tx_v1_str = {"version": "1", "transaction": {"signatures": ["sig6"]}}
        tx_unknown = {"version": 99, "transaction": {"signatures": ["sig7"]}}

        self.assertEqual(classify_transaction_version(tx_legacy_explicit), "legacy")
        self.assertEqual(classify_transaction_version(tx_legacy_implicit), "legacy")
        self.assertEqual(classify_transaction_version(tx_v0_int), "0")
        self.assertEqual(classify_transaction_version(tx_v0_str), "0")
        self.assertEqual(classify_transaction_version(tx_v1_int), "1")
        self.assertEqual(classify_transaction_version(tx_v1_str), "1")
        self.assertEqual(classify_transaction_version(tx_unknown), "UNKNOWN")

    def test_02_extract_slot_transactions_with_versions(self):
        """Verify extract_slot_transactions populates 'version' field matching input."""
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
                }
            ]
        }
        records = extract_slot_transactions(123456, mock_block)
        self.assertEqual(len(records), 3)
        self.assertEqual(records[0]["version"], "legacy")
        self.assertEqual(records[1]["version"], "0")
        self.assertEqual(records[2]["version"], "1")
        # Ensure we never assume 1 for all transactions
        self.assertNotEqual(records[0]["version"], "1")
        self.assertNotEqual(records[1]["version"], "1")

    def test_03_real_cached_block_agreement(self):
        """
        Verify that extracting transactions from an actual saved raw gz file
        accurately preserves signatures and versions without discrepancies.
        """
        raw_candidates = glob.glob("/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol/run2/raw/*.json.gz")
        if not raw_candidates:
            raw_candidates = glob.glob("/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol/raw/*.json.gz")

        self.assertTrue(len(raw_candidates) > 0, "At least one cached raw block must exist for offline check")
        sample_path = raw_candidates[0]

        loaded = load_slot_from_gz(sample_path)
        self.assertIsNotNone(loaded)
        slot_num, block = loaded
        raw_txs = block.get("transactions", [])
        self.assertTrue(len(raw_txs) > 0)

        # Count raw occurrences
        raw_counts = {"legacy": 0, "0": 0, "1": 0, "UNKNOWN": 0}
        seen_sig = set()
        dedup_raw_counts = {"legacy": 0, "0": 0, "1": 0, "UNKNOWN": 0}

        for tx in raw_txs:
            v_cat = classify_transaction_version(tx)
            raw_counts[v_cat] += 1
            sigs = tx.get("transaction", {}).get("signatures", [])
            if sigs:
                s0 = sigs[0]
                if s0 not in seen_sig:
                    seen_sig.add(s0)
                    dedup_raw_counts[v_cat] += 1

        extracted_records = extract_slot_transactions(slot_num, block)
        self.assertEqual(len(extracted_records), len(seen_sig), "Record count must match deduplicated signatures")

        extracted_counts = {"legacy": 0, "0": 0, "1": 0, "UNKNOWN": 0}
        for rec in extracted_records:
            v = rec.get("version")
            self.assertIn(v, extracted_counts)
            extracted_counts[v] += 1

        self.assertEqual(extracted_counts, dedup_raw_counts, "Extracted version counts must strictly match raw deduplicated counts")

    def test_04_offline_partial_enrichment_run(self):
        """Test bounded process_offline_versions on sample slots producing valid summary and markdown."""
        data_dir = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol"
        test_out_subdir = "test_enriched_qa"
        
        # Run bounded offline enrichment with max 2 slots
        summary = process_offline_versions(
            data_dir=data_dir,
            output_subdir=test_out_subdir,
            max_slots=2,
            target_slots_override=600
        )

        self.assertEqual(summary["directive"], "SOL N-004")
        self.assertTrue(summary["is_partial"])
        self.assertEqual(summary["status"], "PARTIAL (Collection in progress)")
        self.assertLessEqual(summary["processed_slots"], 2)
        self.assertEqual(summary["target_slots"], 600)
        self.assertIn("version_histogram", summary)
        
        hist = summary["version_histogram"]["counts"]
        self.assertIn("legacy", hist)
        self.assertIn("0", hist)
        self.assertIn("1", hist)
        self.assertIn("UNKNOWN", hist)
        # Sum of versions must match total transactions
        self.assertEqual(sum(hist.values()), summary["total_transactions"])

        # Check generated artifacts exist
        out_path = os.path.join(data_dir, test_out_subdir)
        summary_file = os.path.join(out_path, "summary.json")
        md_file = os.path.join(out_path, "VERSION_HISTOGRAM.md")
        rec_file = os.path.join(out_path, "enriched_records.jsonl.gz")

        self.assertTrue(os.path.exists(summary_file))
        self.assertTrue(os.path.exists(md_file))
        self.assertTrue(os.path.exists(rec_file))

if __name__ == "__main__":
    unittest.main()
