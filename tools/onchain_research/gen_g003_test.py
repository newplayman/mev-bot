#!/usr/bin/env python3
"""
Unit test for G-003 audit functions.
"""

import unittest
import os
import sys
import json
import tempfile
sys.path.insert(0, os.path.dirname(__file__))
from gen_g003_audit import analyze_bounty_mechanics, analyze_oracle_opening_feed, ADDRS, SELECTORS


class TestGenG003(unittest.TestCase):
    def test_bounty_mechanics(self):
        mech = analyze_bounty_mechanics()
        self.assertIn("staking_rebase", mech)
        self.assertIn("distributor_distribute", mech)
        self.assertIn("twap_checkpoint", mech)

        # Check caller reward is explicitly 0 (not fabricated or equated with protocol minting)
        self.assertEqual(mech["staking_rebase"]["caller_reward_amount"], 0)
        self.assertEqual(mech["distributor_distribute"]["caller_reward_amount"], 0)
        self.assertEqual(mech["twap_checkpoint"]["caller_reward_amount"], 0)

        # Staking rebase is anyone callable, Distributor distribute is strictly restricted
        self.assertTrue(mech["staking_rebase"]["anyone_callable"])
        self.assertFalse(mech["distributor_distribute"]["anyone_callable"])
        self.assertTrue(mech["twap_checkpoint"]["anyone_callable"])

    def test_oracle_opening_feed(self):
        # Create temp feed file
        data = [
            {"round": 1, "answer": 23000000000, "updatedAt": 1000},
            {"round": 2, "answer": 23200000000, "updatedAt": 2000},
            {"round": 3, "answer": 23500000000, "updatedAt": 190000} # weekend gap
        ]
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            for item in data:
                tf.write(json.dumps(item) + "\n")
            tf_path = tf.name

        try:
            res = analyze_oracle_opening_feed(tf_path)
            self.assertEqual(res["rounds_count"], 3)
            self.assertEqual(len(res["max_weekend_gaps"]), 2)
            self.assertGreater(res["max_weekend_gaps"][0]["gap_seconds"], 100000)
            self.assertIn("Not found within coverage", res["oracle_amm_verdict"])
        finally:
            if os.path.exists(tf_path):
                os.remove(tf_path)


if __name__ == "__main__":
    unittest.main()
