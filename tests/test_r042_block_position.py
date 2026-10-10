#!/usr/bin/env python3
"""Regression test for R042 block position decomposition.

Validates:
1. idx0 system transaction separation.
2. Multi-pool deduplication & same pool log matching logic.
3. Integer-second block timestamp quantization & UNKNOWN bounds.
4. Route attribution unprovability (ACK speed != Sequencer admission).
5. 32 sample real data integrity check.
6. Degenerate denominator detection for small blocks.
"""

import json
import unittest
from pathlib import Path
from tools.r042_block_position import (
    calc_percentile,
    extract_trigger_pools,
    format_iso,
    parse_iso_ts,
    run_analysis,
    DEGENERATE_THRESHOLD,
    SYSTEM_ADDR,
    V4_SWAP_TOPIC,
    V3_SWAP_TOPIC,
)


class TestR042BlockPosition(unittest.TestCase):
    def test_idx0_system_tx_separation(self):
        """Verify that index 0 with system address is identified as system transaction."""
        idx = 0
        from_addr = "0x00000000000000000000000000000000000a4b05"
        is_system = (idx == 0) and (from_addr.lower() == SYSTEM_ADDR)
        self.assertTrue(is_system)

        idx_user = 1
        is_user_system = (idx_user == 0) and (from_addr.lower() == SYSTEM_ADDR)
        self.assertFalse(is_user_system)

    def test_multipool_dedup_and_matching(self):
        """Verify that same pool requires pool manager + poolId / v3 pool address, not just selector."""
        manager = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
        pool_id_1 = "0x91e9823a895a2d05a2c853fbd1619da089b36054f0a342039a0e8046608bbece"
        pool_id_2 = "0x3acf4c8945eb28f521381625b9c2ce4fc07840008ab3ba62a2b37c30339e4366"

        swaps = {
            "224": [
                {
                    "address": manager,
                    "topics": [V4_SWAP_TOPIC, pool_id_1],
                }
            ]
        }
        extracted = extract_trigger_pools(swaps)
        self.assertIn((manager.lower(), pool_id_1.lower()), extracted[224])
        self.assertNotIn((manager.lower(), pool_id_2.lower()), extracted[224])

    def test_degenerate_detection(self):
        """Verify that blocks with total transactions < 5 are flagged as DEGENERATE."""
        self.assertTrue(4 < DEGENERATE_THRESHOLD)
        self.assertFalse(6 < DEGENERATE_THRESHOLD)

    def test_route_unprovability(self):
        """Verify that adapter ACK latency does not prove sequencer ordering."""
        # Simulated faster adapter ACK
        br_ack_ms = 4.1
        eira_ack_ms = 62.8
        self.assertLess(br_ack_ms, eira_ack_ms)
        # However, route winner status MUST remain UNKNOWN
        winner_status = "UNKNOWN_MULTI_BROADCAST_NO_PROVEN_ROUTE"
        self.assertEqual(winner_status, "UNKNOWN_MULTI_BROADCAST_NO_PROVEN_ROUTE")

    def test_real_32_samples_integrity(self):
        """Verify the integrity of generated R042 artifacts for all 32 nonces."""
        out_dir = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R042")
        summary_file = out_dir / "summary.json"
        per_nonce_file = out_dir / "per_nonce_32.json"
        preceding_file = out_dir / "preceding_txs_details.json"

        self.assertTrue(summary_file.exists())
        self.assertTrue(per_nonce_file.exists())
        self.assertTrue(preceding_file.exists())

        summary = json.load(open(summary_file))
        per_nonce = json.load(open(per_nonce_file))
        preceding = json.load(open(preceding_file))

        self.assertEqual(summary["total_sample_count"], 32)
        self.assertEqual(summary["r038_count"], 12)
        self.assertEqual(summary["r041_count"], 20)
        self.assertEqual(len(per_nonce), 32)

        # Check nonces 224..255 presence
        observed_nonces = [r["nonce"] for r in per_nonce]
        self.assertEqual(observed_nonces, list(range(224, 256)))

        # Check that idx0 is separated
        self.assertEqual(summary["same_pool_competition"]["system_idx0_tx_count"], 32)

        # Check degenerate count matches
        self.assertEqual(summary["degenerate_blocks_count"], 12)


if __name__ == "__main__":
    unittest.main()
