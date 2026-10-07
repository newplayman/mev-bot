#!/usr/bin/env python3
"""
test_t006e_identity.py

Unit tests for tools/chain_census/t006e_identity.py:
  1. dedup: duplicate pairs deduplication
  2. common-bound filter: inclusion within bounds, exclusion outside bounds
  3. case: address/hash case normalization
  4. missing: missing/unrecovered identities handled cleanly
  5. identicalto differentfrom notidentity: same router/to alone does NOT imply same identity
  6. degenerate: small n (< 30) triggers DEGENERATE flag
"""

import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.chain_census.t006e_identity import (
    analyze_identities,
    build_dynamic_verdict,
    is_in_common_bounds,
    load_and_filter_pairs,
)


class TestT006eIdentity(unittest.TestCase):
    def setUp(self):
        # Retain fixtures with mkdtemp under external TMPDIR; NO cleanup/unlink/rmtree
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="t006e_fixture_"))
        self.bounds = [
            {
                "prefix": "test_window_1",
                "ready_mono_ns": 1000,
                "common_observed_end_mono_ns": 2000,
            },
            {
                "prefix": "test_window_2",
                "ready_mono_ns": 3000,
                "common_observed_end_mono_ns": 4000,
            },
        ]

    def test_common_bound_filter(self):
        """Test timestamp filtering inside and outside window boundaries."""
        # Inside window 1
        self.assertTrue(is_in_common_bounds(1500, self.bounds))
        # Exact bounds window 1
        self.assertTrue(is_in_common_bounds(1000, self.bounds))
        self.assertTrue(is_in_common_bounds(2000, self.bounds))
        # Inside window 2
        self.assertTrue(is_in_common_bounds(3500, self.bounds))
        # Between windows
        self.assertFalse(is_in_common_bounds(2500, self.bounds))
        # Before window 1
        self.assertFalse(is_in_common_bounds(500, self.bounds))
        # After window 2
        self.assertFalse(is_in_common_bounds(5000, self.bounds))

    def test_dedup_and_bounds_filtering(self):
        """Test pair loading with deduplication and common bounds filtering."""
        f1 = self.tmp_dir / "pairs1.jsonl"
        rows = [
            # Valid pair 1
            {
                "scope": "full_whitelist",
                "overlap_required": True,
                "mode": "immediate_next_transaction",
                "block": 100,
                "trigger_hash": "0xaaa",
                "candidate_hash": "0xbbb",
                "trigger_feed": {"mono_ns": 1500},
                "candidate_feed": {"mono_ns": 1600},
            },
            # Duplicate of pair 1
            {
                "scope": "full_whitelist",
                "overlap_required": True,
                "mode": "immediate_next_transaction",
                "block": 100,
                "trigger_hash": "0xAAA",
                "candidate_hash": "0xBBB",
                "trigger_feed": {"mono_ns": 1500},
                "candidate_feed": {"mono_ns": 1600},
            },
            # Outside bounds (trigger mono < 1000)
            {
                "scope": "full_whitelist",
                "overlap_required": True,
                "mode": "immediate_next_transaction",
                "block": 101,
                "trigger_hash": "0xccc",
                "candidate_hash": "0xddd",
                "trigger_feed": {"mono_ns": 500},
                "candidate_feed": {"mono_ns": 1500},
            },
            # Invalid scope
            {
                "scope": "wrong_scope",
                "overlap_required": True,
                "mode": "immediate_next_transaction",
                "block": 102,
                "trigger_hash": "0xeee",
                "candidate_hash": "0xfff",
                "trigger_feed": {"mono_ns": 1500},
                "candidate_feed": {"mono_ns": 1600},
            },
            # overlap_required is False
            {
                "scope": "full_whitelist",
                "overlap_required": False,
                "mode": "immediate_next_transaction",
                "block": 103,
                "trigger_hash": "0x111",
                "candidate_hash": "0x222",
                "trigger_feed": {"mono_ns": 1500},
                "candidate_feed": {"mono_ns": 1600},
            },
        ]
        with f1.open("w") as out:
            for r in rows:
                out.write(json.dumps(r) + "\n")

        pairs, target_hashes, stats = load_and_filter_pairs([f1], self.bounds)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(len(target_hashes), 2)
        self.assertIn("0xaaa", target_hashes)
        self.assertIn("0xbbb", target_hashes)

    def test_case_normalization(self):
        """Test case normalization in pair hashes and recovered address comparisons."""
        pairs = [
            {
                "block": 200,
                "trigger_hash": "0xABCDEF",
                "candidate_hash": "0x123456",
            }
        ]
        recovered = {
            "0xabcdef": {
                "hash": "0xabcdef",
                "from": "0xuser1",
                "to": "0xrouter1",
                "nonce": 1,
            },
            "0x123456": {
                "hash": "0x123456",
                "from": "0xuser1",
                "to": "0xrouter1",
                "nonce": 2,
            },
        }
        res = analyze_identities(pairs, recovered)
        self.assertEqual(res["pairs_count"], 1)
        self.assertEqual(res["both_same"], 1)
        self.assertEqual(res["same_from"], 1)
        self.assertEqual(res["same_to"], 1)

    def test_identical_to_different_from_not_identity(self):
        """
        Verify First Principle:
        Common router / to address alone CANNOT identify same party.
        identical to + different from must be counted as diff_from_same_to and NOT same_from!
        """
        pairs = [
            {
                "block": 300,
                "trigger_hash": "0xtx1",
                "candidate_hash": "0xtx2",
            }
        ]
        recovered = {
            "0xtx1": {
                "hash": "0xtx1",
                "from": "0xvictim_alice",
                "to": "0xuniswap_router",
                "nonce": 10,
            },
            "0xtx2": {
                "hash": "0xtx2",
                "from": "0xbot_bob",
                "to": "0xuniswap_router",
                "nonce": 20,
            },
        }
        res = analyze_identities(pairs, recovered)
        self.assertEqual(res["pairs_count"], 1)
        self.assertEqual(res["same_from"], 0, "different from must NOT count as same_from")
        self.assertEqual(res["same_to"], 1, "identical to must count as same_to")
        self.assertEqual(res["both_same"], 0, "cannot be both same")
        self.assertEqual(res["diff_from_same_to"], 1)
        self.assertEqual(res["pair_details"][0]["relationship"], "DIFF_FROM_SAME_TO")

    def test_missing_and_unknown_handling(self):
        """Test missing transaction or recovered identity separation."""
        pairs = [
            {
                "block": 400,
                "trigger_hash": "0xknown",
                "candidate_hash": "0xunrecovered",
            }
        ]
        recovered = {
            "0xknown": {
                "hash": "0xknown",
                "from": "0xalice",
                "to": "0xtarget",
                "nonce": 5,
            }
        }
        res = analyze_identities(pairs, recovered)
        self.assertEqual(res["unknown_or_missing"], 1)
        self.assertEqual(res["same_from"], 0)
        self.assertEqual(res["same_to"], 0)
        self.assertEqual(res["pair_details"][0]["relationship"], "UNKNOWN")

    def test_degeneracy_reporting(self):
        """Test that n < 30 triggers DEGENERATE flag and does not produce conclusive verdict."""
        verdict = build_dynamic_verdict(
            total_pairs=10,
            same_from=0,
            same_to=5,
            both_same=0,
            diff_from_same_to=5,
            diff_from_diff_to=5,
            same_from_diff_to=0,
            unknown=0,
        )
        self.assertTrue(verdict["degenerate"])
        self.assertIn("DEGENERATE", verdict["verdict_assembled"]["same_party_hypothesis"])

        # n >= 30 is not degenerate
        verdict_large = build_dynamic_verdict(
            total_pairs=821,
            same_from=1,
            same_to=281,
            both_same=0,
            diff_from_same_to=281,
            diff_from_diff_to=539,
            same_from_diff_to=1,
            unknown=0,
        )
        self.assertFalse(verdict_large["degenerate"])
        self.assertNotIn("DEGENERATE", verdict_large["verdict_assembled"]["same_party_hypothesis"])
        self.assertIn("821", verdict_large["verdict_assembled"]["same_party_hypothesis"])


if __name__ == "__main__":
    unittest.main()
