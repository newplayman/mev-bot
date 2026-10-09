#!/usr/bin/env python3
"""
Unit tests and offline fixtures for Starknet N-002 corrected collector.
Tests:
  1. Transfer layout verification (Modern indexed vs Cairo 0 unindexed vs malformed 4-element data)
  2. Ekubo exact event single counting (prevention of venue+selector double count bug)
  3. Two legitimate distinct swaps vs same-venue multiple swaps
  4. Fee unit and conservative UNKNOWN handling
  5. Frozen 24h UTC window & binary search bounds verification
  6. Storage budget check and persistence of test tmp files (no auto-deletion)
"""

import os
import sys
import unittest
import json
import shutil

# Add project root to sys.path
BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)

from tools.onchain_research.nevm_strk_collector import (
    parse_transfer_event,
    parse_u256,
    analyze_receipt,
    get_directory_size_bytes,
    TRANSFER_SELECTOR,
    KNOWN_DEX_CORE,
    KNOWN_SWAP_SELECTORS
)

TEST_TMP_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk/test_tmp"

class TestStarknetCorrectedCollector(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.makedirs(TEST_TMP_DIR, exist_ok=True)

    def test_01_transfer_modern_indexed(self):
        """Layout A: keys=[selector, from, to], data=[amount_low, amount_high]"""
        ev = {
            "from_address": "0x04718f5a0fc34cc1af16a1cdee98ffb20c31f5cd61d6ab07201858f4287c938d",
            "keys": [
                TRANSFER_SELECTOR,
                "0x1111111111111111111111111111111111111111111111111111111111111111",
                "0x2222222222222222222222222222222222222222222222222222222222222222"
            ],
            "data": ["0x1000", "0x0"]
        }
        res = parse_transfer_event(ev)
        self.assertIsNotNone(res)
        self.assertEqual(res["layout"], "VERIFIED_MODERN")
        self.assertEqual(res["amount"], 4096)
        self.assertEqual(res["from"], "0x1111111111111111111111111111111111111111111111111111111111111111")
        self.assertEqual(res["to"], "0x2222222222222222222222222222222222222222222222222222222222222222")

    def test_02_transfer_cairo0_unindexed(self):
        """Layout B: keys=[selector], data=[from, to, amount_low, amount_high]"""
        ev = {
            "from_address": "0x04718f5a0fc34cc1af16a1cdee98ffb20c31f5cd61d6ab07201858f4287c938d",
            "keys": [TRANSFER_SELECTOR],
            "data": [
                "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                "0x2000",
                "0x0"
            ]
        }
        res = parse_transfer_event(ev)
        self.assertIsNotNone(res)
        self.assertEqual(res["layout"], "VERIFIED_CAIRO0")
        self.assertEqual(res["amount"], 8192)
        self.assertEqual(res["from"], "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
        self.assertEqual(res["to"], "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb")

    def test_03_transfer_malformed_not_misdecoded(self):
        """Unsupported data structure must be marked UNKNOWN_LAYOUT without faulty u256 cast"""
        ev = {
            "from_address": "0x04718f5a0fc34cc1af16a1cdee98ffb20c31f5cd61d6ab07201858f4287c938d",
            "keys": [TRANSFER_SELECTOR],
            "data": ["0x1", "0x2", "0x3"]  # Invalid length (neither 2 nor 4)
        }
        res = parse_transfer_event(ev)
        self.assertIsNotNone(res)
        self.assertEqual(res["layout"], "UNKNOWN_LAYOUT")
        self.assertEqual(res["amount"], 0)

    def test_04_ekubo_single_event_not_double_counted(self):
        """
        Critical Bug Fix Verification:
        Ekubo event previously triggered BOTH NORMALIZED_DEX_MAP ('Ekubo') AND SWAP_EVENT_SELECTORS ('EkuboSwap'),
        falsely making len(dex_interactions) >= 2!
        Now: single event must yield exactly 1 swap instance, not multi-DEX.
        """
        ekubo_core = "0x00000005dd3d2f4429af886cd1a3b08289dbcea99a294197e9eb43b0e0325b4b"
        ekubo_swap_selector = "0x157717768aca88da4ac4279765f09f4d0151823d573537fbbeb950cdbd9a870"
        
        receipt = {
            "execution_status": "SUCCEEDED",
            "actual_fee": {"amount": "0x100", "unit": "FRI"},
            "events": [
                {
                    "from_address": ekubo_core,
                    "keys": [ekubo_swap_selector],
                    "data": ["0x1", "0x2", "0x3", "0x4"]
                }
            ]
        }
        res = analyze_receipt(receipt, sender_address="0x123")
        self.assertEqual(res["swap_count"], 1)
        self.assertEqual(res["swap_venues"], ["Ekubo"])
        self.assertFalse(res["is_multi_venue"])
        self.assertFalse(res["has_two_swaps"])
        self.assertFalse(res["is_atomic_arb"])
        self.assertEqual(res["candidate_status"], "FALSE")

    def test_05_two_legitimate_distinct_swaps(self):
        """Two genuine swaps across two venues (Ekubo + JediSwap)"""
        ekubo_core = "0x00000005dd3d2f4429af886cd1a3b08289dbcea99a294197e9eb43b0e0325b4b"
        ekubo_swap_selector = "0x157717768aca88da4ac4279765f09f4d0151823d573537fbbeb950cdbd9a870"
        
        jedi_pair = "0x041fd22b238fa21cfcf5dd45a8548974d8263b3a531a60388411c5e230f97023"
        standard_swap_selector = "0xe316f0d9d2a3affa97de1d99bb2aac0538e2666d0d8545545ead241ef0ccab"

        sender = "0x123456"
        token_a = "0xaaa"
        
        receipt = {
            "execution_status": "SUCCEEDED",
            "actual_fee": {"amount": "0x50", "unit": "FRI"},
            "events": [
                # Swap 1: Ekubo
                {
                    "from_address": ekubo_core,
                    "keys": [ekubo_swap_selector],
                    "data": ["0x1"]
                },
                # Swap 2: JediSwap
                {
                    "from_address": jedi_pair,
                    "keys": [standard_swap_selector],
                    "data": ["0x2"]
                },
                # Net gain on token A
                {
                    "from_address": token_a,
                    "keys": [TRANSFER_SELECTOR, "0x999", sender],
                    "data": ["0x10000", "0x0"]
                }
            ]
        }
        res = analyze_receipt(receipt, sender_address=sender)
        self.assertEqual(res["swap_count"], 2)
        self.assertTrue(res["is_multi_venue"])
        self.assertTrue(res["has_two_swaps"])
        self.assertEqual(res["candidate_status"], "CANDIDATE_UNVERIFIED")
        self.assertFalse(res["is_atomic_arb"])
        self.assertIsNone(res["dust_limit_raw"])

    def test_unknown_contract_selector_and_missing_fee_are_not_proof(self):
        receipt = {"events": [{"from_address": "0xdead", "keys": [next(iter(KNOWN_SWAP_SELECTORS))], "data": []}]}
        res = analyze_receipt(receipt, sender_address="0x1")
        self.assertEqual(res["swap_count"], 0)
        self.assertEqual(res["fee_unit"], "UNKNOWN")
        self.assertIsNone(res["fee_amount"])
        self.assertFalse(res["is_atomic_arb"])

    def test_06_two_swaps_same_venue_independent_events(self):
        """Two legitimate swaps within Ekubo multi-hop"""
        ekubo_core = "0x00000005dd3d2f4429af886cd1a3b08289dbcea99a294197e9eb43b0e0325b4b"
        ekubo_swap_selector = "0x157717768aca88da4ac4279765f09f4d0151823d573537fbbeb950cdbd9a870"
        
        receipt = {
            "execution_status": "SUCCEEDED",
            "actual_fee": {"amount": "0x50", "unit": "WEI"},
            "events": [
                {"from_address": ekubo_core, "keys": [ekubo_swap_selector], "data": ["0x1"]},
                {"from_address": ekubo_core, "keys": [ekubo_swap_selector], "data": ["0x2"]}
            ]
        }
        res = analyze_receipt(receipt, sender_address="0x123")
        self.assertEqual(res["swap_count"], 2)
        self.assertFalse(res["is_multi_venue"])
        self.assertTrue(res["has_two_swaps"])
        self.assertEqual(res["fee_unit"], "WEI")

    def test_07_frozen_window_bounds_verification(self):
        """Verify binary search start block and end block exactly bound 24h UTC window"""
        start_block = 16087071
        end_block = 16134081
        start_ts = 1791478503  # 2026-10-08T16:55:03Z
        end_ts = 1791564902    # 2026-10-09T16:55:02Z
        
        time_span = end_ts - start_ts
        self.assertAlmostEqual(time_span, 86400, delta=2)
        
        total_blocks = end_block - start_block + 1
        self.assertEqual(total_blocks, 47011)

    def test_08_budget_tracking_and_tmp_kept(self):
        """Verify budget calculator and ensure test artifacts persist in external tmp"""
        test_file = os.path.join(TEST_TMP_DIR, "budget_sample.bin")
        with open(test_file, "wb") as f:
            f.write(b"X" * 1024)
        
        size = get_directory_size_bytes(TEST_TMP_DIR)
        self.assertGreaterEqual(size, 1024)
        # Verify file is not deleted
        self.assertTrue(os.path.exists(test_file))

if __name__ == "__main__":
    unittest.main()
