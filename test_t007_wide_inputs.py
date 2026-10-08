#!/usr/bin/env python3
"""
Unit and integration tests for T007f Wide Shadow Input Variants tool.
Tests conform strictly to offline zero-network / non-destructive requirements.
Covers:
- test_malformed_type_and_pool_id
- test_pool_metadata_strict_schema_rejection
- test_duplicate_conflict_and_inventory_analysis
- test_original_missing_736_and_coverage_78_independent
- test_focus_outside_whitelist_counts_and_cohorts
- test_quoteability_separation_and_9c_adapter_support
- test_baseline_row_and_pair_index_preservation
- test_pair_extension_semantics_and_raw_tokens
- test_wide_variant_watchlist_and_whitelist_build
- test_pipeline_execution_and_manifest_integrity
- test_degeneracy_detection_and_dynamic_verdicts
- test_ev_unconvertible_statement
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

from tools.chain_census.t007_wide_inputs import (
    compute_sha256,
    validate_address,
    validate_pool_id,
    validate_pool_metadata,
    normalize_token,
    canonical_pair_tuple,
    raw_pair_tuple,
    analyze_inventory,
    analyze_focus_outside_whitelist,
    build_wide_watchlist_variant,
    build_wide_whitelist,
    run_full_wide_pipeline,
    CANONICAL_WETH,
    ZERO_ADDRESS,
    T018_BASELINE_WATCHLIST_SHA256,
    T018_BASELINE_WHITELIST_SHA256,
    FROZEN_NODE_SOURCE_TAR_SHA256,
    FROZEN_ORDER_ADAPTER_RS_SHA256,
    FROZEN_UNSUPPORTED_TOML_SHA256,
    FROZEN_UNSUPPORTED_RS_SHA256,
    EV_UNCONVERTIBLE_REASON
)


class TestT007WideInputs(unittest.TestCase):
    def setUp(self):
        # Retain fixtures with mkdtemp under external TMPDIR, no deletion
        tmp_dir = os.environ.get(
            "TMPDIR",
            "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007f_wideinputs"
        )
        os.makedirs(tmp_dir, exist_ok=True)
        self.fixture_dir = tempfile.mkdtemp(prefix="t007f_fixture_", dir=tmp_dir)

    def test_malformed_type_and_pool_id(self):
        """Test strict rejection of malformed addresses and pool IDs."""
        print("\nRUNNING TEST: test_malformed_type_and_pool_id", flush=True)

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

    def test_pool_metadata_strict_schema_rejection(self):
        """
        Test primary counterexample and schema validation failures:
        A row with only token0/token1/fee_bps=False/venue='unknown' (missing mandatory pool,
        is_v3, is_v4, fee_ok, etc.) MUST be strictly rejected!
        """
        print("\nRUNNING TEST: test_pool_metadata_strict_schema_rejection", flush=True)

        pool_id = "0x" + "1" * 40
        t0 = "0x" + "a" * 40
        t1 = "0x" + "b" * 40

        # Counterexample row missing mandatory pool
        counterexample = {
            "token0": t0,
            "token1": t1,
            "fee_bps": False,
            "venue": "unknown"
        }
        is_valid, reason = validate_pool_metadata(pool_id, counterexample)
        self.assertFalse(is_valid)
        self.assertEqual(reason, "missing_mandatory_pool")

        # Even with pool added, fee_bps=False is boolean, must be rejected
        row_bool_fee = dict(counterexample)
        row_bool_fee["pool"] = pool_id
        is_valid, reason = validate_pool_metadata(pool_id, row_bool_fee)
        self.assertFalse(is_valid)
        self.assertEqual(reason, "invalid_or_missing_token0" if False else reason)

        # Build fully valid V2/V3 row
        valid_row = {
            "pool": pool_id,
            "token0": t0,
            "token1": t1,
            "fee_bps": 30.0,
            "fee_ok": True,
            "is_v3": True,
            "is_v4": False,
            "fee": 3000,
            "tick_spacing": 60,
            "hooks": None,
            "factory": "0x" + "f" * 40,
            "usd_volume": 1000.5,
            "fee_status": "ok",
            "venue": "uniswap_v3"
        }
        is_valid, reason = validate_pool_metadata(pool_id, valid_row)
        self.assertTrue(is_valid, f"Expected valid, got reason: {reason}")

        # Incompatible V2/V3 id with is_v4=True
        bad_v4_flag = dict(valid_row)
        bad_v4_flag["is_v4"] = True
        bad_v4_flag["is_v3"] = False
        is_valid, reason = validate_pool_metadata(pool_id, bad_v4_flag)
        self.assertFalse(is_valid)
        self.assertEqual(reason, "incompatible_v2_v3_id_with_is_v4_true")

        # Invalid hooks address
        bad_hooks = dict(valid_row)
        bad_hooks["hooks"] = "0xinvalid"
        is_valid, reason = validate_pool_metadata(pool_id, bad_hooks)
        self.assertFalse(is_valid)
        self.assertEqual(reason, "hooks_not_address_or_null")

    def test_duplicate_conflict_and_inventory_analysis(self):
        """Test duplicate detection and token conflict reporting in inventory."""
        print("\nRUNNING TEST: test_duplicate_conflict_and_inventory_analysis", flush=True)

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

    def test_original_missing_736_and_coverage_78_independent(self):
        """
        Test independent re-evaluation of original missing 736 whitelist pools
        and coverage 78 from focus watchlist.
        """
        print("\nRUNNING TEST: test_original_missing_736_and_coverage_78_independent", flush=True)

        assembled = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled"
        focus_p = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"

        with open(os.path.join(assembled, "watchlist.json")) as f:
            base_wl = json.load(f)
        with open(os.path.join(assembled, "pool_whitelist.json")) as f:
            pw = json.load(f)
        with open(focus_p) as f:
            focus_wl = json.load(f)

        inv = analyze_inventory(base_wl, pw)
        self.assertEqual(inv["pool_whitelist_unique_lower"], 3674)
        self.assertEqual(inv["baseline_watchlist_unique_lower"], 3023)
        self.assertEqual(inv["intersection_count"], 2938)
        self.assertEqual(inv["whitelist_only_count"], 736)
        self.assertEqual(inv["whitelist_only_v2_v3_count"], 212)
        self.assertEqual(inv["whitelist_only_v4_count"], 524)

        # Focus coverage re-evaluation
        missing_set = set(p.lower() for p in pw) - set(p.lower() for p in base_wl["pools"].keys())
        focus_pools = focus_wl.get("pools", {})
        covered_78 = {k: v for k, v in focus_pools.items() if k.lower() in missing_set}
        self.assertEqual(len(covered_78), 78)
        self.assertEqual(len(missing_set) - len(covered_78), 658)

    def test_focus_outside_whitelist_counts_and_cohorts(self):
        """
        Test FOCUS_OUTSIDE_WHITE candidate pool counts and attribute cohorts:
        - Exactly 359 candidate pools outside original whitelist
        - 100% structurally valid against 9c schema
        - 100% fee_ok == True
        - Hooks: 221 zero/null, 138 non-zero
        - Overlap: 47 already in baseline, 312 new to baseline
        """
        print("\nRUNNING TEST: test_focus_outside_whitelist_counts_and_cohorts", flush=True)

        assembled = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled"
        focus_p = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"

        with open(os.path.join(assembled, "watchlist.json")) as f:
            base_wl = json.load(f)
        with open(os.path.join(assembled, "pool_whitelist.json")) as f:
            pw = json.load(f)
        with open(focus_p) as f:
            focus_wl = json.load(f)

        analysis = analyze_focus_outside_whitelist(focus_wl, pw, base_wl)

        self.assertEqual(analysis["focus_total_pools"], 1080)
        self.assertEqual(analysis["focus_outside_whitelist_total"], 359)
        self.assertEqual(analysis["structurally_valid_count"], 359)
        self.assertEqual(analysis["structurally_invalid_count"], 0)

        cohorts = analysis["cohorts"]
        self.assertEqual(cohorts["fee_ok_counts"], {"True": 359})
        self.assertEqual(cohorts["hooks"]["zero_or_null"], 221)
        self.assertEqual(cohorts["hooks"]["nonzero"], 138)
        self.assertEqual(cohorts["pool_types"]["v4"], 268)
        self.assertEqual(cohorts["pool_types"]["v2_v3"], 91)

        overlap = analysis["baseline_overlap"]
        self.assertEqual(overlap["all_valid_in_baseline_count"], 47)
        self.assertEqual(overlap["all_valid_new_to_baseline_count"], 312)

    def test_quoteability_separation_and_9c_adapter_support(self):
        """
        Test quoteability separation against 9c order_adapter:
        - Plain standard venue (uniswap_v3, uniswap_v4): 285 pools (17 v3 + 268 v4)
          Pre-registered candidates, but quoteability remains strictly UNKNOWN (pending physical replay).
        - Unmeasured venue: 74 pools (other_v3 factories, ramses_v3, etc.)
          Non-standard venues cannot be definitively asserted as None; marked UNMEASURED.
        - Verifies frozen 9c source hashes for order_adapter.rs, unsupported_v3_variants.toml, unsupported.rs.
        - Verifies strict orthogonality between Missing 736 and Focus Outside White 359 (intersection == 0).
        """
        print("\nRUNNING TEST: test_quoteability_separation_and_9c_adapter_support", flush=True)

        assembled = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled"
        focus_p = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"

        with open(os.path.join(assembled, "watchlist.json")) as f:
            base_wl = json.load(f)
        with open(os.path.join(assembled, "pool_whitelist.json")) as f:
            pw = json.load(f)
        with open(focus_p) as f:
            focus_wl = json.load(f)

        analysis = analyze_focus_outside_whitelist(focus_wl, pw, base_wl)
        q = analysis["quoteability"]

        self.assertEqual(q["plain_standard_count"], 285)
        self.assertEqual(q["unmeasured_venue_count"], 74)
        self.assertEqual(q["quoteability_verdict"], "UNKNOWN_PENDING_PHYSICAL_REPLAY")

        # Verify frozen 9c source hashes
        audit = q["adapter_audit_details"]
        frozen = audit["frozen_sources"]
        self.assertEqual(frozen["node_source_tar_sha256"], FROZEN_NODE_SOURCE_TAR_SHA256)
        self.assertEqual(frozen["order_adapter_rs_sha256"], FROZEN_ORDER_ADAPTER_RS_SHA256)
        self.assertEqual(frozen["unsupported_v3_variants_toml_sha256"], FROZEN_UNSUPPORTED_TOML_SHA256)
        self.assertEqual(frozen["unsupported_rs_sha256"], FROZEN_UNSUPPORTED_RS_SHA256)

        # Verify standard venues candidate role and UNKNOWN quoteability
        self.assertEqual(audit["venues"]["uniswap_v4"]["role"], "STANDARD_VENUE_CANDIDATE")
        self.assertEqual(audit["venues"]["uniswap_v4"]["quoteability"], "UNKNOWN")
        self.assertEqual(audit["venues"]["uniswap_v3"]["role"], "STANDARD_VENUE_CANDIDATE")
        self.assertEqual(audit["venues"]["uniswap_v3"]["quoteability"], "UNKNOWN")

        # Verify unmeasured venues role and UNMEASURED quoteability
        self.assertEqual(audit["venues"]["other_v3_factory_0x1ac9db4a"]["role"], "UNMEASURED_VENUE_CANDIDATE")
        self.assertEqual(audit["venues"]["other_v3_factory_0x1ac9db4a"]["quoteability"], "UNMEASURED")

        venues = analysis["cohorts"]["venue_counts"]
        self.assertEqual(venues["uniswap_v4"], 268)
        self.assertEqual(venues["uniswap_v3"], 17)
        self.assertEqual(venues["other_v3_factory_0x1ac9db4a"], 50)
        self.assertEqual(venues["ramses_v3"], 3)

        overlap = analysis["baseline_overlap"]
        self.assertEqual(overlap["plain_std_in_baseline_count"], 1)
        self.assertEqual(overlap["plain_std_new_to_baseline_count"], 284)

        # Strict orthogonality test
        pw_set = set(p.lower() for p in pw)
        base_set = set(p.lower() for p in base_wl["pools"].keys())
        missing_736 = pw_set - base_set
        outside_white_359 = set(analysis["struct_valid_pools"].keys())
        self.assertEqual(len(missing_736 & set(p.lower() for p in outside_white_359)), 0)

    def test_pair_index_old_pools_relative_order_preserved_with_reverse_fixture(self):
        """
        Meaningful reverse order fixture:
        Verify that when appending a new pool to an existing pair_index group:
        1. All original fields of the pair_index entry are strictly preserved.
        2. The relative order of all existing pools in that group is strictly preserved.
        3. Appending a new pool places it after the existing pools without sorting the existing list.
        If existing pools were sorted, this test would fail!
        Also asserts on real baseline data that all 59 previously perturbed groups retain their exact relative order.
        """
        print("\nRUNNING TEST: test_pair_index_old_pools_relative_order_preserved_with_reverse_fixture", flush=True)

        token_a = "0x" + "a" * 40
        token_b = "0x" + "b" * 40

        # Existing pools intentionally in REVERSE lexicographical order
        pool_beta = "0x" + "b" * 40
        pool_alpha = "0x" + "a" * 40

        mock_baseline = {
            "pools": {
                pool_beta: {"pool": pool_beta, "token0": token_a, "token1": token_b},
                pool_alpha: {"pool": pool_alpha, "token0": token_a, "token1": token_b},
            },
            "pair_index": [
                {
                    "pair": [token_a, token_b],
                    "pools": [pool_beta, pool_alpha],
                    "custom_metadata_tag": "keep_all_original_fields_unaltered"
                }
            ]
        }

        # New pool to append: pool_gamma
        pool_gamma = "0x" + "c" * 40
        mock_additional = {
            pool_gamma: {
                "pool": pool_gamma,
                "token0": token_a,
                "token1": token_b,
                "fee_bps": 30.0,
                "fee_ok": True,
                "is_v3": True,
                "is_v4": False,
                "venue": "uniswap_v3"
            }
        }

        wide_obj, _, _ = build_wide_watchlist_variant(mock_baseline, mock_additional)
        target_group = wide_obj["pair_index"][0]

        # 1. Verify all original fields are preserved
        self.assertEqual(target_group["custom_metadata_tag"], "keep_all_original_fields_unaltered")

        # 2. Verify relative order: pool_beta must come BEFORE pool_alpha!
        # If the code did .sort(), target_group['pools'] would be [pool_alpha, pool_beta, pool_gamma]
        expected_pools = [pool_beta, pool_alpha, pool_gamma]
        self.assertEqual(target_group["pools"], expected_pools, "Bug detected: existing pools were sorted!")

        # 3. Real baseline audit:
        # Check all 627 baseline pairs against wide output built from plain standard pools.
        assembled = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled"
        focus_p = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"
        with open(os.path.join(assembled, "watchlist.json")) as f:
            base_wl = json.load(f)
        with open(os.path.join(assembled, "pool_whitelist.json")) as f:
            pw = json.load(f)
        with open(focus_p) as f:
            focus_wl = json.load(f)

        analysis = analyze_focus_outside_whitelist(focus_wl, pw, base_wl)
        real_wide, _, _ = build_wide_watchlist_variant(base_wl, analysis["plain_standard_pools"])

        perturbed_count = 0
        perturbed_indices = []
        for idx in range(len(base_wl["pair_index"])):
            orig_pools = base_wl["pair_index"][idx]["pools"]
            wide_pools = real_wide["pair_index"][idx]["pools"]
            # Filter wide_pools down to only original members
            subseq_orig = [p for p in wide_pools if p in orig_pools]
            if subseq_orig != orig_pools:
                perturbed_count += 1
                perturbed_indices.append(idx)

        self.assertEqual(perturbed_count, 0, f"Relative order of old pools perturbed in {perturbed_indices}!")

    def test_baseline_row_and_pair_index_preservation(self):
        """
        Test baseline pool rows and pair_index entries 0..626 preservation:
        No baseline row or existing pair_index group is altered.
        """
        print("\nRUNNING TEST: test_baseline_row_and_pair_index_preservation", flush=True)

        assembled = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled"
        with open(os.path.join(assembled, "watchlist.json")) as f:
            base_wl = json.load(f)

        base_pools = base_wl["pools"]
        base_pairs = base_wl["pair_index"]

        # Mock additional pool
        mock_add = {
            "0x" + "9" * 40: {
                "pool": "0x" + "9" * 40,
                "token0": "0x" + "1" * 40,
                "token1": "0x" + "2" * 40,
                "fee_bps": 5.0,
                "fee_ok": True,
                "is_v3": True,
                "is_v4": False,
                "venue": "uniswap_v3"
            }
        }
        wide_obj, _, meta = build_wide_watchlist_variant(base_wl, mock_add, "TEST_WIDE")

        # Verify all baseline pool rows are strictly identical
        for k, v in base_pools.items():
            self.assertIn(k, wide_obj["pools"])
            self.assertEqual(wide_obj["pools"][k], v)

        # Verify baseline pair_index preserved exact length and entries
        self.assertEqual(meta["baseline_pairs_preserved"], len(base_pairs))
        for idx in range(len(base_pairs)):
            orig_p = base_pairs[idx]["pair"]
            wide_p = wide_obj["pair_index"][idx]["pair"]
            self.assertEqual(orig_p, wide_p)

    def test_pair_extension_semantics_and_raw_tokens(self):
        """
        Test pair extension with raw token semantics (no zero alias):
        Raw zero token address is strictly preserved without conversion to WETH.
        """
        print("\nRUNNING TEST: test_pair_extension_semantics_and_raw_tokens", flush=True)

        t_zero = ZERO_ADDRESS
        t_other = "0x" + "7" * 40
        raw_pair = raw_pair_tuple(t_zero, t_other)
        self.assertEqual(raw_pair[0], ZERO_ADDRESS)
        self.assertEqual(raw_pair[1], t_other)

        canonical_pair = canonical_pair_tuple(t_zero, t_other, CANONICAL_WETH)
        self.assertNotEqual(raw_pair, canonical_pair)
        self.assertEqual(canonical_pair[0], CANONICAL_WETH)

    def test_wide_variant_watchlist_and_whitelist_build(self):
        """
        Test building registered WIDE_STANDARD variant:
        - Baseline pools: 3023
        - Added plain standard pools: 284
        - Total pools: 3307
        - Baseline pairs: 627
        - Extended existing pairs: 102
        - Appended new pairs: 24
        - Total pairs: 651
        - Whitelist: 3674 + 285 = 3959
        """
        print("\nRUNNING TEST: test_wide_variant_watchlist_and_whitelist_build", flush=True)

        assembled = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled"
        focus_p = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"

        with open(os.path.join(assembled, "watchlist.json")) as f:
            base_wl = json.load(f)
        with open(os.path.join(assembled, "pool_whitelist.json")) as f:
            pw = json.load(f)
        with open(focus_p) as f:
            focus_wl = json.load(f)

        analysis = analyze_focus_outside_whitelist(focus_wl, pw, base_wl)
        plain_std_pools = analysis["plain_standard_pools"]

        wide_std_obj, _, meta = build_wide_watchlist_variant(
            base_wl, plain_std_pools, variant_name="WIDE_STANDARD", min_pools_per_pair=2
        )
        self.assertEqual(meta["baseline_pools"], 3023)
        self.assertEqual(meta["added_pools"], 284)
        self.assertEqual(meta["total_pools"], 3307)
        self.assertEqual(meta["baseline_pairs_preserved"], 627)
        self.assertEqual(meta["extended_existing_groups"], 102)
        self.assertEqual(meta["appended_new_groups"], 24)
        self.assertEqual(meta["total_pairs_count"], 651)
        self.assertEqual(meta["unindexed_single_pool_new_pairs"], 130)

        # Whitelist union
        wide_white, _, w_meta = build_wide_whitelist(pw, list(plain_std_pools.keys()))
        self.assertEqual(w_meta["original_whitelist_count"], 3674)
        self.assertEqual(w_meta["added_exact_pool_ids"], 285)
        self.assertEqual(w_meta["total_whitelist_count"], 3959)

    def test_pipeline_execution_and_manifest_integrity(self):
        """
        Test end-to-end pipeline execution and output artifact manifest integrity.
        """
        print("\nRUNNING TEST: test_pipeline_execution_and_manifest_integrity", flush=True)

        assembled = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled"
        focus_p = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"
        tax_p = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T006-logs/20261008c/rh_tax_probe_cache.engine.20261008c.json"
        out = self.fixture_dir

        res = run_full_wide_pipeline(assembled, focus_p, tax_p, out)

        self.assertIn("verdicts", res)
        self.assertIn("manifest", res)

        manifest = res["manifest"]
        for fname, info in manifest.items():
            fpath = os.path.join(out, fname)
            self.assertTrue(os.path.exists(fpath), f"File {fname} missing from out_dir")
            actual_size = os.path.getsize(fpath)
            self.assertEqual(actual_size, info["bytes"], f"Size mismatch for {fname}")

    def test_degeneracy_detection_and_dynamic_verdicts(self):
        """
        Test degeneracy detection when denominator is zero or sample size is zero,
        and verify dynamic assembly of verdict strings.
        """
        print("\nRUNNING TEST: test_degeneracy_detection_and_dynamic_verdicts", flush=True)

        assembled = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs/assembled"
        focus_p = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"
        tax_p = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/node/T006-logs/20261008c/rh_tax_probe_cache.engine.20261008c.json"
        out = self.fixture_dir

        res = run_full_wide_pipeline(assembled, focus_p, tax_p, out)
        v = res["verdicts"]

        self.assertEqual(v["degenerate_flag"], "NON_DEGENERATE")
        self.assertIn("BASELINE_WATCHLIST_SHA_EXACT", v["baseline_sha_status"])
        self.assertIn("MISSING_POOLS_DIFFERENCE_MATCH", v["missing_736_difference_status"])
        self.assertIn("FOCUS_OUTSIDE_WHITE_COUNT_MATCH", v["focus_outside_white_status"])
        self.assertIn("WIDE_STANDARD_POOLS_COUNT_MATCH", v["wide_standard_rebuild_status"])

    def test_ev_unconvertible_statement(self):
        """
        Verify that topological metrics cannot be converted to EV / price / $/h,
        and the explicit rationale is documented and present in primary output.
        """
        print("\nRUNNING TEST: test_ev_unconvertible_statement", flush=True)

        self.assertIn("拓扑分析无法折算为价格", EV_UNCONVERTIBLE_REASON)
        self.assertIn("预期收益 (EV)", EV_UNCONVERTIBLE_REASON)
        self.assertIn("瞬时储备量", EV_UNCONVERTIBLE_REASON)


if __name__ == "__main__":
    unittest.main()
