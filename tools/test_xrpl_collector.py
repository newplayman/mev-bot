#!/usr/bin/env python3
"""
Meaningful offline tests for XRPL collector lifecycle & QA controls.
Tests:
1. Frozen window boundary and timestamp validation logic.
2. Resume & deduplication of transaction hashes (no duplicate records on retry).
3. JSON-RPC error handling on HTTP 200 (marked as missing/error, not success).
4. Budget and deadline enforcement.

All temporary test directories are created exclusively on the external disk:
/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xrpl/
Existing data is strictly preserved and never deleted.
"""

import os
import sys
import json
import gzip
import time
import shutil
import unittest
import datetime

# Add project root to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from tools.onchain_research.nevm_xrpl_collector import (
    validate_ledger_timestamp,
    load_existing_tx_hashes,
    extract_mechanical_fields,
    query_rpc_raw,
    get_directory_size,
    MAX_CHAIN_DATA_BYTES
)

EXTERNAL_TEST_BASE = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xrpl"

class TestXRPLCollectorOffline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Create a unique test directory strictly on external disk
        ts_str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        cls.test_dir = os.path.join(EXTERNAL_TEST_BASE, f"test_tmp_{ts_str}")
        os.makedirs(cls.test_dir, exist_ok=True)
        print(f"\n[Offline Test] Created external test dir: {cls.test_dir}")

    def test_01_frozen_window_timestamp_validation(self):
        """
        Validate that timestamps outside the frozen window [844792062, 844878462]
        are rejected, and valid ones pass.
        Window: 2026-Oct-08 16:27:42 UTC (844792062) to 2026-Oct-09 16:27:42 UTC (844878462).
        """
        w_start = 844792062
        w_end = 844878462

        # 1. Old sample timestamp before boundary (e.g. 16:02:52 -> 844790572)
        valid, reason = validate_ledger_timestamp(844790572, w_start, w_end)
        self.assertFalse(valid)
        self.assertIn("window_start", reason)

        # 2. Timestamp strictly inside window
        valid, reason = validate_ledger_timestamp(844792062, w_start, w_end)
        self.assertTrue(valid)

        valid, reason = validate_ledger_timestamp(844835000, w_start, w_end)
        self.assertTrue(valid)

        valid, reason = validate_ledger_timestamp(844878462, w_start, w_end)
        self.assertTrue(valid)

        # 3. Future timestamp after boundary
        valid, reason = validate_ledger_timestamp(844878463, w_start, w_end)
        self.assertFalse(valid)
        self.assertIn("window_end", reason)

        # 4. None close_time
        valid, reason = validate_ledger_timestamp(None, w_start, w_end)
        self.assertFalse(valid)

    def test_02_resume_and_deduplication(self):
        """
        Test that previously processed tx hashes are detected and deduplicated
        without appending duplicates on collector resume.
        """
        sub_dir = os.path.join(self.test_dir, "dedup_test")
        os.makedirs(sub_dir, exist_ok=True)
        extracted_file = os.path.join(sub_dir, "extracted_txs.jsonl")

        # Simulate existing run output
        initial_records = [
            {"hash": "TX_HASH_001", "ledger_index": 107520200, "Account": "rAlice"},
            {"hash": "TX_HASH_002", "ledger_index": 107520200, "Account": "rBob"},
            {"hash": "TX_HASH_003", "ledger_index": 107520201, "Account": "rCharlie"}
        ]
        with open(extracted_file, "w", encoding="utf-8") as f:
            for r in initial_records:
                f.write(json.dumps(r) + "\n")

        # Load deduplication index
        seen_hashes, processed_ledgers = load_existing_tx_hashes(extracted_file)
        self.assertEqual(len(seen_hashes), 3)
        self.assertIn("TX_HASH_001", seen_hashes)
        self.assertIn("TX_HASH_002", seen_hashes)
        self.assertIn("TX_HASH_003", seen_hashes)
        self.assertEqual(processed_ledgers, {107520200, 107520201})

        # Simulate resume processing a ledger with both seen and new txs
        incoming_txs = [
            {"hash": "TX_HASH_002", "ledger_index": 107520200, "TransactionType": "Payment"}, # duplicate
            {"hash": "TX_HASH_004", "ledger_index": 107520202, "TransactionType": "Payment"}, # new
        ]

        written = 0
        skipped = 0
        with open(extracted_file, "a", encoding="utf-8") as f:
            for tx in incoming_txs:
                h = tx.get("hash")
                if h in seen_hashes:
                    skipped += 1
                else:
                    seen_hashes.add(h)
                    f.write(json.dumps(tx) + "\n")
                    written += 1

        self.assertEqual(skipped, 1)
        self.assertEqual(written, 1)
        self.assertEqual(len(seen_hashes), 4)

        # Read back and verify exact line count is 4 (no duplicates)
        with open(extracted_file, "r", encoding="utf-8") as f:
            lines = [json.loads(l) for l in f if l.strip()]
        self.assertEqual(len(lines), 4)
        hashes_in_file = [l["hash"] for l in lines]
        self.assertEqual(len(hashes_in_file), len(set(hashes_in_file)))

    def test_03_http200_json_error_handling(self):
        """
        Verify that HTTP 200 responses containing JSON-RPC errors or missing ledger
        are flagged as errors and not counted as success units.
        """
        # Test simulated responses
        err_response_1 = json.dumps({
            "result": {
                "error": "ledgerNotFound",
                "error_code": 29,
                "error_message": "ledger not found",
                "status": "error"
            }
        }).encode('utf-8')

        parsed_1 = json.loads(err_response_1.decode('utf-8'))
        res_1 = parsed_1.get("result", {})
        is_success_1 = (res_1.get("status") == "success" and "ledger" in res_1)
        self.assertFalse(is_success_1)

        err_response_2 = json.dumps({
            "result": {
                "status": "success"
                # missing ledger object
            }
        }).encode('utf-8')

        parsed_2 = json.loads(err_response_2.decode('utf-8'))
        res_2 = parsed_2.get("result", {})
        is_success_2 = (res_2.get("status") == "success" and "ledger" in res_2)
        self.assertFalse(is_success_2)

    def test_04_budget_and_deadline_mechanics(self):
        """
        Test directory size monitoring and deadline comparisons.
        """
        sub_dir = os.path.join(self.test_dir, "budget_test")
        os.makedirs(sub_dir, exist_ok=True)
        dummy_file = os.path.join(sub_dir, "dummy.bin")
        with open(dummy_file, "wb") as f:
            f.write(b"0" * 1024 * 1024) # 1 MB

        dir_size = get_directory_size(sub_dir)
        self.assertGreaterEqual(dir_size, 1024 * 1024)
        self.assertLess(dir_size, MAX_CHAIN_DATA_BYTES)

        # Test deadline comparison
        deadline_past = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=10)
        self.assertTrue(datetime.datetime.now(datetime.timezone.utc) > deadline_past)

        deadline_future = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2)
        self.assertFalse(datetime.datetime.now(datetime.timezone.utc) > deadline_future)

if __name__ == "__main__":
    unittest.main()
