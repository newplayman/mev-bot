#!/usr/bin/env python3
"""
Unit and integration tests for T007 immutable shadow inputs tool.
Tests conform strictly to offline zero-network / non-destructive requirements.
Covers:
- test_malformed_type
- test_duplicate_conflict
- test_counterexample_discover_missing_metadata_strict_schema
- test_native_pair_index_baseline_preservation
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
    validate_pool_metadata,
    normalize_token,
    canonical_pair_tuple,
    raw_pair_tuple,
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
        self.assertFalse(validate_address("0x" + "z" * 40))
        valid_addr = "0x" + "a" * 40
        self.assertTrue(validate_address(valid_addr))

        # 2. Invalid pool IDs
        valid, ptype = validate_pool_id("0x1234")
        self.assertFalse(valid)
        self.assertIsNone(ptype)

        valid, ptype = validate_pool_id("0x" + "1" * 40)
        self.assertTrue(valid)
        self.assertEqual(ptype, "V2_V3")

        valid, ptype = validate_pool_id("0x" + "2" * 64)
        self.assertTrue(valid)
        self.assertEqual(ptype, "V4")

        valid, ptype = validate_pool_id("0x" + "g" * 40)
        self.assertFalse(valid)
        self.assertIsNone(ptype)

        valid, ptype = validate_pool_id("0x" + "g" * 64)
        self.assertFalse(valid)
        self.assertIsNone(ptype)

        # 3. Inventory rejection of malformed pools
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

    def test_counterexample_discover_missing_metadata_strict_schema(self):
        """
        Test primary counterexample:
        A row with only token0/token1/fee_bps=False/venue='unknown' (missing mandatory pool,
        is_v3, is_v4, fee_ok, etc.) MUST be strictly rejected as unresolved!
        """
        print("\nRUNNING TEST: test_counterexample_discover_missing_metadata_strict_schema", flush=True)

        pool_id = "0x" + "1" * 40
        t0 = "0x" + "a" * 40
        t1 = "0x" + "b" * 40

        # 1. Primary counterexample row
        counterexample_row = {
            "token0": t0,
            "token1": t1,
            "fee_bps": False,
            "venue": "unknown"
        }
        is_valid, reason = validate_pool_metadata(pool_id, counterexample_row)
        self.assertFalse(is_valid)
        self.assertEqual(reason, "missing_mandatory_pool")

        # Even if pool field is added, fee_bps=False must be rejected
        row_with_bool_fee = dict(counterexample_row)
        row_with_bool_fee["pool"] = pool_id
        is_valid, reason = validate_pool_metadata(pool_id, row_with_bool_fee)
        self.assertFalse(is_valid)
        self.assertEqual(reason, "missing_or_non_bool_is_v3")

        # 2. Test through discover_missing_metadata
        mock_focus = {
            "pools": {
                pool_id: counterexample_row
            }
        }
        resolved, unresolved, reasons = discover_missing_metadata({pool_id}, mock_focus)
        self.assertEqual(len(resolved), 0)
        self.assertEqual(len(unresolved), 1)
        self.assertEqual(unresolved[0], pool_id)
        self.assertIn("missing_mandatory_pool", reasons)

        # 3. Test various specific schema violations
        # Incompatible physical kind: 20-byte pool id with is_v4=True
        bad_kind_row = {
            "pool": pool_id,
            "token0": t0,
            "token1": t1,
            "is_v3": False,
            "is_v4": True,
            "fee_bps": 30.0,
            "fee_ok": True
        }
        is_valid, reason = validate_pool_metadata(pool_id, bad_kind_row)
        self.assertFalse(is_valid)
        self.assertEqual(reason, "incompatible_v2_v3_id_with_is_v4_true")

        # Incompatible physical kind: 32-byte pool id with is_v4=False
        v4_pool_id = "0x" + "2" * 64
        bad_v4_kind_row = {
            "pool": v4_pool_id,
            "token0": t0,
            "token1": t1,
            "is_v3": True,
            "is_v4": False,
            "fee_bps": 30.0,
            "fee_ok": True
        }
        is_valid, reason = validate_pool_metadata(v4_pool_id, bad_v4_kind_row)
        self.assertFalse(is_valid)
        self.assertEqual(reason, "incompatible_v4_id_must_have_is_v4_true_and_is_v3_false")

        # Non-numeric fee_bps
        bad_fee_bps_row = {
            "pool": pool_id,
            "token0": t0,
            "token1": t1,
            "is_v3": True,
            "is_v4": False,
            "fee_bps": "30.0",
            "fee_ok": True
        }
        is_valid, reason = validate_pool_metadata(pool_id, bad_fee_bps_row)
        self.assertFalse(is_valid)
        self.assertEqual(reason, "fee_bps_not_numeric_finite")

        # fee_ok not bool
        bad_fee_ok_row = {
            "pool": pool_id,
            "token0": t0,
            "token1": t1,
            "is_v3": True,
            "is_v4": False,
            "fee_bps": 30.0,
            "fee_ok": 1
        }
        is_valid, reason = validate_pool_metadata(pool_id, bad_fee_ok_row)
        self.assertFalse(is_valid)
        self.assertEqual(reason, "missing_or_non_bool_fee_ok")

        # Fully valid row passes
        valid_row = {
            "pool": pool_id,
            "token0": t0,
            "token1": t1,
            "is_v3": True,
            "is_v4": False,
            "fee_bps": 30.0,
            "fee_ok": True,
            "fee": 3000,
            "tick_spacing": 60,
            "hooks": None,
            "factory": "0x" + "f" * 40,
            "usd_volume": 12345.67,
            "fee_status": "VERIFIED",
            "venue": "uniswap_v3"
        }
        is_valid, reason = validate_pool_metadata(pool_id, valid_row)
        self.assertTrue(is_valid)
        self.assertIsNone(reason)

    def test_native_pair_index_baseline_preservation(self):
        """
        Test that build_extended_variant preserves baseline pair_index entries/order/group semantics,
        extends existing raw token pair groups, appends new groups with raw zero,
        and does NOT silently swap zero->WETH.
        """
        print("\nRUNNING TEST: test_native_pair_index_baseline_preservation", flush=True)

        token_a = "0x" + "11" * 20
        token_b = "0x" + "22" * 20
        token_c = "0x" + "33" * 20
        raw_zero = ZERO_ADDRESS

        # Baseline watchlist with 2 pair_index entries
        baseline_wl = {
            "_meta": {"total_pools": 4, "total_pairs": 2},
            "pair_index": [
                {"pair": [token_a, token_b], "pools": ["0xpool1", "0xpool2"]},
                {"pair": [token_b, token_c], "pools": ["0xpool3", "0xpool4"]}
            ],
            "pools": {
                "0xpool1": {"pool": "0xpool1", "token0": token_a, "token1": token_b},
                "0xpool2": {"pool": "0xpool2", "token0": token_a, "token1": token_b},
                "0xpool3": {"pool": "0xpool3", "token0": token_b, "token1": token_c},
                "0xpool4": {"pool": "0xpool4", "token0": token_b, "token1": token_c},
            },
            "v3_onchain_fee_venues": []
        }

        # Resolved pools to add:
        # pool5 matches existing pair (token_a, token_b) -> should extend existing group 0
        # pool6 & pool7 have raw_zero and token_c -> should form a NEW group with raw_zero!
        # pool8 has token_a and token_c -> only 1 pool, should NOT be in arb-pairs (>=2)
        resolved_new = {
            "0xpool5": {"pool": "0xpool5", "token0": token_b, "token1": token_a},
            "0xpool6": {"pool": "0xpool6", "token0": raw_zero, "token1": token_c},
            "0xpool7": {"pool": "0xpool7", "token0": token_c, "token1": raw_zero},
            "0xpool8": {"pool": "0xpool8", "token0": token_a, "token1": token_c},
        }

        ext_obj, ext_bytes, meta = build_extended_variant(baseline_wl, resolved_new, min_pools_per_pair=2)

        # Baseline pair_index entries 0 and 1 must preserve their original pair identities
        ext_pi = ext_obj["pair_index"]
        self.assertEqual(len(ext_pi), 3)  # 2 baseline + 1 new pair with 2 pools

        # Group 0 preserved identity and extended with 0xpool5
        self.assertEqual(ext_pi[0]["pair"], [token_a, token_b])
        self.assertIn("0xpool5", ext_pi[0]["pools"])
        self.assertEqual(len(ext_pi[0]["pools"]), 3)

        # Group 1 preserved identity and pools
        self.assertEqual(ext_pi[1]["pair"], [token_b, token_c])
        self.assertEqual(ext_pi[1]["pools"], ["0xpool3", "0xpool4"])

        # Group 2 is the new appended group: contains raw_zero and token_c!
        new_pair = ext_pi[2]["pair"]
        self.assertIn(raw_zero, new_pair)
        self.assertNotIn(CANONICAL_WETH, new_pair)  # MUST NOT be swapped to WETH!
        self.assertEqual(len(ext_pi[2]["pools"]), 2)
        self.assertIn("0xpool6", ext_pi[2]["pools"])
        self.assertIn("0xpool7", ext_pi[2]["pools"])

        # Verify that raw pair tokens are valid 20-byte addresses parseable by rh_replay loader
        for entry in ext_pi:
            self.assertTrue(validate_address(entry["pair"][0]))
            self.assertTrue(validate_address(entry["pair"][1]))

    def test_rebuild_pair_index(self):
        """Test rebuilding pair_index with raw tokens and filtering."""
        print("\nRUNNING TEST: test_rebuild_pair_index", flush=True)

        token_x = "0x" + "11" * 20
        token_y = "0x" + "22" * 20
        token_z = "0x" + "33" * 20

        pools = {
            "0x" + "aa" * 20: {"token0": token_x, "token1": token_y},
            "0x" + "bb" * 20: {"token0": token_y, "token1": token_x},
            "0x" + "cc" * 20: {"token0": token_x, "token1": ZERO_ADDRESS},
            "0x" + "dd" * 20: {"token0": ZERO_ADDRESS, "token1": token_x},
            "0x" + "ee" * 20: {"token0": token_x, "token1": token_z},
        }

        # Raw tokens mode (preserves raw zero)
        pi_arb, stats_arb = rebuild_pair_index(pools, min_pools_per_pair=2, use_raw_tokens=True)
        self.assertEqual(stats_arb["total_unique_pairs"], 3)
        self.assertEqual(stats_arb["pairs_with_ge_2_pools"], 2)
        self.assertEqual(stats_arb["pairs_with_1_pool"], 1)
        self.assertEqual(len(pi_arb), 2)

        for e in pi_arb:
            self.assertLess(e["pair"][0].lower(), e["pair"][1].lower())

        pi_all, stats_all = rebuild_pair_index(pools, min_pools_per_pair=1, use_raw_tokens=True)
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

        # 6. Discover missing metadata with strict schema validation
        missing_whitelist_pools = set(p.lower() for p in pw_raw) - set(p.lower() for p in wl_raw["pools"].keys())
        resolved_pools, unresolved_pool_ids, unresolved_reasons = discover_missing_metadata(
            missing_whitelist_pools, focus_raw
        )

        self.assertEqual(len(resolved_pools), 78)
        self.assertEqual(len(unresolved_pool_ids), 658)
        self.assertEqual(len(resolved_pools) + len(unresolved_pool_ids), 736)
        self.assertEqual(unresolved_reasons.get("missing_from_source"), 658)

        # 7. Extended variant counts
        ext_obj, ext_bytes, ext_meta = build_extended_variant(wl_raw, resolved_pools, min_pools_per_pair=2)
        self.assertEqual(ext_meta["total_pools"], 3101)
        self.assertEqual(ext_meta["added_resolved_pools"], 78)
        self.assertEqual(ext_meta["baseline_pairs_preserved"], 627)
        self.assertEqual(ext_meta["extended_existing_groups"], 12)
        self.assertEqual(ext_meta["appended_new_groups"], 1)
        self.assertEqual(ext_meta["total_pairs_count"], 628)


if __name__ == "__main__":
    unittest.main(verbosity=2)

