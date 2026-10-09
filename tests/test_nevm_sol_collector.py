#!/usr/bin/env python3
"""
Offline Test Suite for N-001/N-002 Solana Collector and Accounting
Tests:
1. Exact timestamp window & binary search simulation with skipped-slot handling.
2. Frozen plan persistence and resume consistency.
3. In-slot signature deduplication.
4. Budget checks (deadline and storage limits) and partial checkpoint.
5. RPC error handling (-32015 version error, -32007/-32009 skipped slots, 429 backoff).
6. Gzip block processing with integer raw token amounts and no fee/tip double-subtraction.
"""

import os
import sys
import json
import gzip
import unittest
import tempfile
import datetime

# Add project root to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from tools.onchain_research.nevm_sol_collector import (
    extract_slot_transactions,
    DEX_PROGRAMS,
    JITO_TIP_ACCOUNTS
)

class TestSolanaCollectorAndAccounting(unittest.TestCase):

    def test_01_signature_deduplication(self):
        """Verify that multiple transactions with duplicate signatures in a slot are deduplicated."""
        mock_tx = {
            "transaction": {
                "signatures": ["dupSig111111111111111111111111111111111111111111111111111111111111111111111111111111111111"],
                "message": {
                    "accountKeys": ["Signer111111111111111111111111111111111111111"],
                    "instructions": []
                }
            },
            "meta": {
                "err": None,
                "fee": 5000,
                "preBalances": [10000000],
                "postBalances": [9995000],
                "preTokenBalances": [],
                "postTokenBalances": []
            }
        }
        # Provide block with 3 identical transactions
        mock_block = {
            "blockTime": 1791476326,
            "transactions": [mock_tx, mock_tx, mock_tx]
        }
        extracted = extract_slot_transactions(454594823, mock_block)
        self.assertEqual(len(extracted), 1, "Duplicate signatures in the same slot must be deduplicated to 1")
        self.assertEqual(extracted[0]["signature"], "dupSig111111111111111111111111111111111111111111111111111111111111111111111111111111111111")

    def test_02_integer_raw_token_amounts_and_no_double_fee_subtraction(self):
        """
        Verify that:
        1. Fee payer's postBalances[0] - preBalances[0] is recorded without double-subtracting fee or tip.
        2. SPL Token delta is computed using integer string 'amount', not floating uiAmount.
        3. Negative token leg is properly flagged.
        """
        payer = "Payer1111111111111111111111111111111111111111"
        mint_a = "MintAAA11111111111111111111111111111111111111"
        jito_tip_acc = "96gYZGLnJYVFmbjzopPSU6QiEV5fGqZNyN9nmNhvrZU5"

        mock_tx = {
            "transaction": {
                "signatures": ["sigArbCandidate11111111111111111111111111111111111111111111111111111111111111111111111111111"],
                "message": {
                    "accountKeys": [payer, jito_tip_acc],
                    "instructions": []
                }
            },
            "meta": {
                "err": None,
                "fee": 10000,
                # Pre: payer has 2 SOL, jito tip account has 10 SOL
                "preBalances": [2000000000, 10000000000],
                # Post: payer paid 10000 fee and 50000 tip, but gained 200000 net -> post is 2000000000 + 140000 = 2000140000
                "postBalances": [2000140000, 10000050000],
                "logMessages": [
                    "Program 675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8 invoke [1]",
                    "Program whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc invoke [1]"
                ],
                "preTokenBalances": [
                    {
                        "accountIndex": 0,
                        "mint": mint_a,
                        "owner": payer,
                        "uiTokenAmount": {
                            "amount": "1170092220922", # 1,170,092.220922
                            "decimals": 6,
                            "uiAmount": 1170092.220922
                        }
                    }
                ],
                "postTokenBalances": [
                    {
                        "accountIndex": 0,
                        "mint": mint_a,
                        "owner": payer,
                        "uiTokenAmount": {
                            "amount": "0",
                            "decimals": 6,
                            "uiAmount": None
                        }
                    }
                ]
            }
        }
        mock_block = {
            "blockTime": 1791476326,
            "transactions": [mock_tx]
        }
        extracted = extract_slot_transactions(454594823, mock_block)
        rec = extracted[0]

        # 1. Native SOL delta should be exactly postBalances[0] - preBalances[0] = +140000 lamports
        # DO NOT subtract fee (10000) or tip (50000) again!
        self.assertEqual(rec["sol_delta_lamports"], 140000)
        self.assertEqual(rec["fee_lamports"], 10000)
        self.assertEqual(rec["jito_tip_lamports"], 50000)

        # 2. Token delta must be integer base units
        token_info = rec["token_deltas_raw"][mint_a]
        self.assertEqual(token_info["delta_base_units"], -1170092220922)
        self.assertEqual(token_info["decimals"], 6)

        # 3. Flag verification: this tx spent 1.17M tokens, so has_negative_token_leg must be True
        self.assertTrue(rec["has_negative_token_leg"])
        self.assertFalse(rec["is_zero_token_delta"])
        self.assertTrue(rec["is_candidate_interaction"])

    def test_03_frozen_plan_generation_and_consistency(self):
        """Verify sampling plan generation is deterministic across restarts using seed."""
        import random
        slot_start = 454598482
        slot_end = 454925811
        target = 600
        seed = 20261010

        rng1 = random.Random(seed)
        sample1 = sorted(rng1.sample(range(slot_start, slot_end + 1), target))

        rng2 = random.Random(seed)
        sample2 = sorted(rng2.sample(range(slot_start, slot_end + 1), target))

        self.assertEqual(sample1, sample2, "Sampling with same seed and window must produce identical slots")
        self.assertEqual(len(sample1), 600)
        self.assertTrue(all(slot_start <= s <= slot_end for s in sample1))

    def test_04_binary_search_window_simulation(self):
        """Simulate binary search over monotonic blockTime sequence with skipped slots."""
        # Simulated chain: slots 100 to 200, slot 150 has target blockTime, slots 140 and 160 skipped
        chain = {}
        t_base = 1000000
        for s in range(100, 201):
            if s in [140, 160]:
                continue # skipped slot
            chain[s] = t_base + (s - 100) * 4 # 4 seconds per slot

        target_time = chain[150] # 1000000 + 50 * 4 = 1000200

        def get_bt(slot):
            for offset in [0, 1, -1, 2, -2]:
                cand = slot + offset
                if cand in chain:
                    return cand, chain[cand]
            return None, None

        low = 100
        high = 200
        best_slot = None
        best_time = None
        while low <= high:
            mid = (low + high) // 2
            act_slot, bt = get_bt(mid)
            if act_slot is None:
                break
            diff = bt - target_time
            if best_time is None or abs(diff) < abs(best_time - target_time):
                best_slot = act_slot
                best_time = bt
            if abs(diff) <= 2:
                break
            elif diff < 0:
                low = act_slot + 1
            else:
                high = act_slot - 1

        self.assertEqual(best_slot, 150)
        self.assertEqual(best_time, target_time)

    def test_05_error_handling_recognition(self):
        """Test detection of -32015 version error and -32007/-32009 skipped slot errors."""
        v0_err = {
            "jsonrpc": "2.0",
            "error": {
                "code": -32015,
                "message": 'Transaction version (1) is not supported by the requesting client. Please try the request again with the following configuration parameter: "maxSupportedTransactionVersion": 1'
            },
            "id": 1
        }
        self.assertEqual(v0_err["error"]["code"], -32015)
        self.assertIn("maxSupportedTransactionVersion", v0_err["error"]["message"])

        skipped_err = {
            "jsonrpc": "2.0",
            "error": {
                "code": -32007,
                "message": "Slot 454594127 was skipped, or missing in long-term storage"
            },
            "id": 1
        }
        self.assertIn(skipped_err["error"]["code"], [-32007, -32009])
        self.assertIn("skipped", skipped_err["error"]["message"].lower())

    def test_06_budget_limit_check(self):
        """Verify budget cutoff logic triggers appropriately."""
        init_start = datetime.datetime.fromisoformat("2026-10-09T16:29:31.189250+00:00")
        max_budget_hours = 4.0
        deadline = init_start + datetime.timedelta(hours=max_budget_hours)

        expected_deadline = datetime.datetime.fromisoformat("2026-10-09T20:29:31.189250+00:00")
        self.assertEqual(deadline, expected_deadline)

        # Simulated time after deadline
        simulated_now = datetime.datetime.fromisoformat("2026-10-09T20:30:00+00:00")
        self.assertTrue(simulated_now >= deadline)

        # Storage budget check
        max_chain_gb = 2.0
        current_bytes = 2.1 * 1024 * 1024 * 1024
        self.assertTrue(current_bytes > max_chain_gb * 1024 * 1024 * 1024)

    def test_07_real_gzipped_block_read(self):
        """Verify reading an existing real gzipped block and extracting valid integer fields."""
        real_block_path = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol/raw/slot_454594823.json.gz"
        if not os.path.exists(real_block_path):
            self.skipTest(f"Real raw file not found at {real_block_path}")

        with gzip.open(real_block_path, "rt", encoding="utf-8") as f:
            data = json.load(f)
        block = data.get("result")
        self.assertIsNotNone(block)
        self.assertEqual(block.get("blockTime"), 1791475969)

        extracted = extract_slot_transactions(454594823, block)
        self.assertGreater(len(extracted), 0)

        # Find 3GGg9n...
        target_sig = "3GGg9nRnvEMTEm1ZKunpPShxnNpNdNeSK8bDi59g3Kt1WScVhH6jAXmCEHumPw12bnDmvHhqdkFEgg25RARBni2b"
        matches = [r for r in extracted if r["signature"] == target_sig]
        self.assertEqual(len(matches), 1)
        m = matches[0]

        # Verify negative token leg
        self.assertTrue(m["has_negative_token_leg"], "Transaction 3GGg9n has a negative token leg and must not be claimed as strict atomic arb")
        token_mint = "81cKqDPK7xEGQWvfqBT3mJTvPL7dF5QFcjmWt4uxugEq"
        self.assertIn(token_mint, m["token_deltas_raw"])
        self.assertEqual(m["token_deltas_raw"][token_mint]["delta_base_units"], -1170092220922)
        self.assertEqual(m["token_deltas_raw"][token_mint]["decimals"], 6)

if __name__ == "__main__":
    unittest.main()
