#!/usr/bin/env python3
"""
Unit and integration tests for T007 immutable shadow inputs tool.
Tests conform strictly to offline zero-network / non-destructive requirements.
Covers:
- test_malformed_type
- test_duplicate_conflict
- test_rebuild_pair_index
- test_unchanged_baseline_bytes
- test_counts_consistency_against_artifacts
"""

import os
import sys
import json
import tempfile
import unittest

# Ensure repo root is on sys.path
REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from tools.chain_census.t007_shadow_inputs import (
    compute_sha256,
    validate_address,
    validate_pool_id,
    normalize_token,
    canonical_pair_tuple,
    analyze_inventory,
    discover_missing_metadata,
    rebuild_pair_index,
    build_baseline_variant,
    build_extended_variant,
    run_full_pipeline,
    CANONICAL_WETH,
    ZERO_ADDRESS,
    T018_BASELINE_WATCHLIST_SHA256,
    T018_BASELINE_WHITELIST_SHA256,
)


class TestT007ShadowInputs(unittest.TestCase):
    def setUp(self):
        # Retain fixtures with mkdtemp under external TMPDIR or fallback, no deletion
        tmp_dir = os.environ.get("TMPDIR", "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs")
        os.makedirs(tmp_dir, exist_ok=True)
        self.fixture_dir = tempfile.mkdtemp(prefix="t007_fixture_", dir=tmp_dir)

    def test_malformed_type(self):
        """Test strict rejection of malformed addresses and pool IDs."""
        print("\nRUNNING TEST: test_malformed_type", flush=True)

        # 1. Invalid addresses
        self.assertFalse(validate_address("0x123"))
        self.assertFalse(validate_address("not_an_address"))
        self.assertFalse(validate_address(12345))
        self.assertFalse(validate_address(None))
        # 42 chars but invalid hex
        self.assertFalse(validate_address("0x" + "z" * 40))
        # valid address
        valid_addr = "0x" + "a" * 40
        self.assertTrue(validate_address(valid_addr))

        # 2. Invalid pool IDs
        # Neither 40 hex nor 64 hex
        valid, ptype = validate_pool_id("0x1234")
        self.assertFalse(valid)
        self.assertIsNone(ptype)

        # 40 hex (20-byte V2/V3)
        valid, ptype = validate_pool_id("0x" + "1" * 40)
        self.assertTrue(valid)
        self.assertEqual(ptype, "V2_V3")

        # 64 hex (32-byte V4)
        valid, ptype = validate_pool_id("0x" + "2" * 64)
        self.assertTrue(valid)
        self.assertEqual(ptype, "V4")

        # 40 chars but invalid hex chars
        valid, ptype = validate_pool_id("0x" + "g" * 40)
        self.assertFalse(valid)
        self.assertIsNone(ptype)

        # 64 chars but invalid hex chars
        valid, ptype = validate_pool_id("0x" + "g" * 64)
        self.assertFalse(valid)
        self.assertIsNone(ptype)

        # 3. Test inventory rejection of malformed pools
        malformed_pw = ["0x" + "a" * 40, "0xbadpool", "0x" + "b" * 64]
        mock_wl = {
            "pools": {
                "0x" + "a" * 40: {"token0": "0x" + "1" * 40, "token1": "0x" + "2" * 40},
                "0xmalformed": {"token0": "0x" + "1" * 40, "token1": "0x" + "2" * 40},
                "0x" + "b" * 64: {"token0": "invalid_token", "token1": "0x" + "2" * 40}
            }
        }
        inv = analyze_inventory(mock_wl, malformed_pw)
        self.assertEqual(inv["pool_whitelist_malformed_count"], 1)
        self.assertEqual(inv["baseline_watchlist_malformed_count"], 1)
        self.assertEqual(inv["baseline_watchlist_token_conflicts_count"], 1)

    def test_duplicate_conflict(self):
        """Test duplicate detection and token conflict reporting in inventory."""
        print("\nRUNNING TEST: test_duplicate_conflict", flush=True)

        pool_a = "0x" + "a" * 40
        pool_a_upper = "0x" + "A" * 40
        pool_b = "0x" + "b" * 40

        # Whitelist with case-insensitive duplicate
        pw_list = [pool_a, pool_b, pool_a_upper]
        mock_wl = {
            "pools": {
                pool_a: {"token0": "0x" + "1" * 40, "token1": "0x" + "2" * 40},
                pool_b: {"token0": "0x" + "1" * 40, "token1": "0x" + "3" * 40}
            }
        }
        inv = analyze_inventory(mock_wl, pw_list)
        self.assertEqual(inv["pool_whitelist_duplicates_count"], 1)
        self.assertEqual(inv["pool_whitelist_unique_lower"], 2)
        self.assertEqual(inv["intersection_count"], 2)
        self.assertEqual(inv["whitelist_only_count"], 0)
        self.assertEqual(inv["watchlist_only_count"], 0)

    def test_rebuild_pair_index(self):
        """Test rebuilding pair_index with canonical zero->WETH and arb-pairs filter."""
        print("\nRUNNING TEST: test_rebuild_pair_index", flush=True)

        token_x = "0x" + "11" * 20
        token_y = "0x" + "22" * 20
        token_z = "0x" + "33" * 20

        # Pool 1 and Pool 2 share (token_x, token_y)
        # Pool 3 has (token_x, ZERO_ADDRESS) -> maps to (token_x, CANONICAL_WETH)
        # Pool 4 has (token_x, CANONICAL_WETH) -> shares pair with Pool 3!
        # Pool 5 has (token_x, token_z) -> only 1 pool (single-pool pair)

        pools = {
            "0x" + "aa" * 20: {"token0": token_x, "token1": token_y},
            "0x" + "bb" * 20: {"token0": token_y, "token1": token_x},
            "0x" + "cc" * 20: {"token0": token_x, "token1": ZERO_ADDRESS},
            "0x" + "dd" * 20: {"token0": CANONICAL_WETH, "token1": token_x},
            "0x" + "ee" * 20: {"token0": token_x, "token1": token_z},
        }

        # Test with min_pools_per_pair = 2 (arb-pairs mode)
        pi_arb, stats_arb = rebuild_pair_index(pools, min_pools_per_pair=2)
        self.assertEqual(stats_arb["total_unique_pairs"], 3)
        self.assertEqual(stats_arb["pairs_with_ge_2_pools"], 2)
        self.assertEqual(stats_arb["pairs_with_1_pool"], 1)
        self.assertEqual(len(pi_arb), 2)

        # Check pair keys in arb-pairs
        pairs = [e["pair"] for e in pi_arb]
        for p in pairs:
            # Must be sorted lexicographically
            self.assertLess(p[0].lower(), p[1].lower())

        # Test with min_pools_per_pair = 1 (all pairs mode)
        pi_all, stats_all = rebuild_pair_index(pools, min_pools_per_pair=1)
        self.assertEqual(len(pi_all), 3)

    def test_unchanged_baseline_bytes(self):
        """Test that BASELINE variant preserves exact T018 bytes and SHA256."""
        print("\nRUNNING TEST: test_unchanged_baseline_bytes", flush=True)

        assembled_dir = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled"
        if not os.path.exists(assembled_dir):
            self.skipTest(f"Assembled dir {assembled_dir} not available on this system")

        raw_bytes, meta = build_baseline_variant(assembled_dir)
        self.assertEqual(len(raw_bytes), 2421585)
        self.assertEqual(meta["sha256"], T018_BASELINE_WATCHLIST_SHA256)
        self.assertTrue(meta["sha_matches_contract"])
        self.assertEqual(meta["delta_bytes_vs_contract"], 0)
        self.assertEqual(meta["pools_count"], 3023)

    def test_counts_consistency_against_artifacts(self):
        """Test exact mathematical decomposition of 736 difference and 3101 union."""
        print("\nRUNNING TEST: test_counts_consistency_against_artifacts", flush=True)

        assembled_dir = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled"
        focus_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"

        if not os.path.exists(assembled_dir) or not os.path.exists(focus_path):
            self.skipTest("Required artifacts not available")

        wl_path = os.path.join(assembled_dir, "watchlist.json")
        pw_path = os.path.join(assembled_dir, "pool_whitelist.json")

        with open(wl_path) as f:
            wl_raw = json.load(f)
        with open(pw_path) as f:
            pw_raw = json.load(f)
        with open(focus_path) as f:
            focus_raw = json.load(f)

        inv = analyze_inventory(wl_raw, pw_raw)

        # 1. Whitelist count = 3674
        self.assertEqual(inv["pool_whitelist_total_raw"], 3674)
        self.assertEqual(inv["pool_whitelist_unique_lower"], 3674)

        # 2. Baseline watchlist count = 3023
        self.assertEqual(inv["baseline_watchlist_pools_total"], 3023)

        # 3. Intersection = 2938
        self.assertEqual(inv["intersection_count"], 2938)

        # 4. Whitelist only difference = 736
        self.assertEqual(inv["whitelist_only_count"], 736)
        self.assertEqual(inv["whitelist_only_v2_v3_count"], 212)
        self.assertEqual(inv["whitelist_only_v4_count"], 524)

        # 5. Watchlist only = 85
        self.assertEqual(inv["watchlist_only_count"], 85)

        # Mathematical identity checks
        self.assertEqual(inv["intersection_count"] + inv["whitelist_only_count"], 3674)
        self.assertEqual(inv["intersection_count"] + inv["watchlist_only_count"], 3023)

        # 6. Discover missing metadata
        missing_736 = set(p.lower() for p in pw_raw) - set(p.lower() for p in wl_raw["pools"].keys())
        resolved_78, unresolved_658 = discover_missing_metadata(missing_736, focus_raw)

        self.assertEqual(len(resolved_78), 78)
        self.assertEqual(len(unresolved_658), 658)
        self.assertEqual(len(resolved_78) + len(unresolved_658), 736)

        # 7. Extended variant counts
        ext_obj, ext_bytes, ext_meta = build_extended_variant(wl_raw, resolved_78)
        self.assertEqual(ext_meta["total_pools"], 3101)
        self.assertEqual(ext_meta["added_resolved_pools"], 78)
        self.assertEqual(ext_meta["rebuilt_pairs_count"], 628)


if __name__ == "__main__":
    unittest.main(verbosity=2)
