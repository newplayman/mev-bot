#!/usr/bin/env python3
"""
Test suite for T065 Unsupported V3 Variant Source-Policy to Metadata Projection.

Covers:
1. Source snapshot reading in-memory, line anchors, and SHA256 integrity.
2. Authentic config schema validation, exact keys, and counts.
3. Exact hash source wrong fails (integrity check).
4. Branching precedence: V4/V3 filter, matched factory vs different factory, pool fallback.
5. Unknown codehash and getter criterion handling (UNKNOWN, not false).
6. Venue independence and Ramses override guard.
7. Strict pool record validation: address formatting, bool/fee/type conflicts.
8. Collection denominator conservation across formal (3023), focus (1080), intersection (690), union (3413)
   and matched variants (64, 47, 42, 69).
9. Degeneracy detection on small sample cohorts (n < 5).
10. Dynamic verdict assembly flipping on data change (no hardcoded sentences).
"""

import os
import unittest
from typing import Any, Dict

from tools.chain_census.t065_variantrules import (
    EXPECTED_TOML_BYTES,
    EXPECTED_TOML_SHA256,
    EXPECTED_UNSUPPORTED_RS_SHA256,
    ZERO_ADDRESS_20,
    analyze_cohort_projection,
    build_union_catalog,
    compute_sha256,
    extract_source_anchors,
    generate_dynamically_assembled_verdicts,
    load_raw_inputs,
    match_unsupported_variant_rule,
    parse_authentic_config_schema,
    read_source_snapshot_in_memory,
    validate_strict_pool_record,
)


class TestT065VariantRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T065_variant_inputs/unsupported_v3_variants.toml"
        cls.manifest_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T065_variant_inputs/primary_manifest.json"
        cls.source_snapshot = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_build_inputs/source_snapshot.tar"
        cls.formal_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl"
        cls.focus_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"

    def test_01_source_snapshot_in_memory_and_anchors(self):
        """Verify source snapshot reading without extraction and line anchors."""
        file_contents, file_shas, file_stats = read_source_snapshot_in_memory(self.source_snapshot)
        self.assertIn("rh_quote/src/unsupported.rs", file_contents)
        self.assertIn("rh_quote/src/prescreen.rs", file_contents)

        unsupported_sha = file_shas["rh_quote/src/unsupported.rs"]
        self.assertEqual(unsupported_sha, EXPECTED_UNSUPPORTED_RS_SHA256)

        anchors = extract_source_anchors(file_contents)
        self.assertIsNotNone(anchors["unsupported_rs_struct"]["start_line"])
        self.assertIn("pub struct UnsupportedV3Variants", anchors["unsupported_rs_struct"]["snippet"])
        self.assertIsNotNone(anchors["unsupported_rs_match_meta"]["start_line"])
        self.assertIn("pub fn match_meta(", anchors["unsupported_rs_match_meta"]["snippet"])
        self.assertIsNotNone(anchors["unsupported_rs_load_from_str"]["start_line"])
        self.assertIn("pub fn load_from_str(", anchors["unsupported_rs_load_from_str"]["snippet"])
        self.assertIsNotNone(anchors["unsupported_rs_default_config"]["start_line"])
        self.assertIn("pub fn default_config(", anchors["unsupported_rs_default_config"]["snippet"])
        self.assertIsNotNone(anchors["prescreen_rs_call"]["start_line"])
        self.assertIn("if let Some(uv3) = unsupported_v3_variants", anchors["prescreen_rs_call"]["snippet"])

    def test_02_authentic_config_schema_and_keys(self):
        """Verify authentic config schema exact keys, byte size, and counts."""
        policy, report = parse_authentic_config_schema(self.config_path)
        self.assertEqual(report["sha256"], EXPECTED_TOML_SHA256)
        self.assertEqual(report["byte_size"], EXPECTED_TOML_BYTES)
        self.assertEqual(report["exact_keys"], ["factories", "pools"])
        self.assertEqual(report["unknown_keys"], [])
        self.assertEqual(report["factories_count"], 8)
        self.assertEqual(report["pools_count"], 51)
        self.assertEqual(len(policy["factories"]), 8)
        self.assertEqual(len(policy["pools"]), 51)

    def test_03_exact_hash_source_wrong_fails(self):
        """Verify that passing an unexpected SHA causes validation to fail."""
        with self.assertRaises(ValueError) as ctx:
            parse_authentic_config_schema(
                self.config_path, expected_sha="0000000000000000000000000000000000000000000000000000000000000000"
            )
        self.assertIn("Config TOML SHA256 mismatch", str(ctx.exception))

    def test_04_policy_precedence_and_matching(self):
        """Verify branching precedence for V4 vs V3, factory match vs pool fallback."""
        policy, _ = parse_authentic_config_schema(self.config_path)
        f_known = "0x16494a80e08bcb9285d87b67149d7b01774d82f8"
        f_unknown = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        p_known = "0x7a35168956f129c032ec035cc47383a605a71df0"
        p_unknown = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

        # 1. Non-V3 pool is never matched
        v2_pool = {"is_v3": False, "is_v4": False, "factory": f_known, "pool": p_known}
        res_v2 = match_unsupported_variant_rule(v2_pool, policy, p_known)
        self.assertFalse(res_v2["matched"])
        self.assertEqual(res_v2["match_tier"], "NOT_APPLICABLE_NON_V3")

        # 2. V4 pool is never matched even if factory or pool matches
        v4_pool = {"is_v3": True, "is_v4": True, "factory": f_known, "pool": p_known}
        res_v4 = match_unsupported_variant_rule(v4_pool, policy, p_known)
        self.assertFalse(res_v4["matched"])
        self.assertEqual(res_v4["match_tier"], "NOT_APPLICABLE_NON_V3")

        # 3. Both factory and pool match
        v3_both = {"is_v3": True, "is_v4": False, "factory": f_known, "pool": p_known}
        res_both = match_unsupported_variant_rule(v3_both, policy, p_known)
        self.assertTrue(res_both["matched"])
        self.assertEqual(res_both["match_tier"], "MATCHED_BOTH")
        self.assertEqual(res_both["matched_by"], "factory")  # Rust precedence
        self.assertEqual(res_both["reason_code"], f"UNSUPPORTED_V3_VARIANT:side:{f_known}")

        # 4. Factory only match (matched factory vs different factory)
        v3_fac = {"is_v3": True, "is_v4": False, "factory": f_known, "pool": p_unknown}
        res_fac = match_unsupported_variant_rule(v3_fac, policy, p_unknown)
        self.assertTrue(res_fac["matched"])
        self.assertEqual(res_fac["match_tier"], "MATCHED_FACTORY")
        self.assertEqual(res_fac["matched_by"], "factory")

        # 5. Pool only match (factory is different/unmatched)
        v3_pool = {"is_v3": True, "is_v4": False, "factory": f_unknown, "pool": p_known}
        res_pool = match_unsupported_variant_rule(v3_pool, policy, p_known)
        self.assertTrue(res_pool["matched"])
        self.assertEqual(res_pool["match_tier"], "MATCHED_POOL")
        self.assertEqual(res_pool["matched_by"], "pool")
        self.assertEqual(res_pool["reason_code"], f"UNSUPPORTED_V3_VARIANT:side:{p_known}")

        # 6. Unmatched V3 pool
        v3_unm = {"is_v3": True, "is_v4": False, "factory": f_unknown, "pool": p_unknown}
        res_unm = match_unsupported_variant_rule(v3_unm, policy, p_unknown)
        self.assertFalse(res_unm["matched"])
        self.assertEqual(res_unm["match_tier"], "SUPPORTED_OR_UNMATCHED_V3")

    def test_05_unknown_codehash_and_getter_criterion(self):
        """Verify that bytecode hash and getter criteria report UNKNOWN, not false."""
        policy, report = parse_authentic_config_schema(self.config_path)
        self.assertIn("UNKNOWN", report["missing_criteria"]["codehash"])
        self.assertIn("UNKNOWN", report["missing_criteria"]["getter_data"])

        pool_sample = {
            "is_v3": True,
            "is_v4": False,
            "factory": "0x16494a80e08bcb9285d87b67149d7b01774d82f8",
            "pool": "0x7a35168956f129c032ec035cc47383a605a71df0",
        }
        res = match_unsupported_variant_rule(pool_sample, policy, pool_sample["pool"])
        self.assertTrue(res["matched"])
        self.assertIn("UNKNOWN", res["bytecode_hash_status"])
        self.assertIn("UNKNOWN", res["getter_data_status"])

    def test_06_venue_independence_and_ramses_guard(self):
        """Verify that venue naming does not label all Ramses pools as unsupported."""
        policy, _ = parse_authentic_config_schema(self.config_path)
        ramses_factory = "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8"
        ramses_pool_addr = "0x028779ca5d91c7f016acb98e0afa5102f4e436e4"

        # Neither Ramses factory nor its pool is in config
        self.assertNotIn(ramses_factory, policy["factories"])
        self.assertNotIn(ramses_pool_addr, policy["pools"])

        ramses_meta = {
            "venue": "ramses_v3",
            "factory": ramses_factory,
            "pool": ramses_pool_addr,
            "is_v3": True,
            "is_v4": False,
            "fee": 500,
        }
        res = match_unsupported_variant_rule(ramses_meta, policy, ramses_pool_addr)
        self.assertFalse(res["matched"])
        self.assertEqual(res["match_tier"], "SUPPORTED_OR_UNMATCHED_V3")

    def test_07_strict_pool_type_and_conflict_validation(self):
        """Verify strict pool record typing: bools, addresses, and fee bounds."""
        valid_pid = "0x1111111111111111111111111111111111111111"
        valid_pool = {
            "is_v3": True,
            "is_v4": False,
            "fee": 3000,
            "factory": "0x2222222222222222222222222222222222222222",
        }
        ok, errs = validate_strict_pool_record(valid_pid, valid_pool)
        self.assertTrue(ok)
        self.assertEqual(errs, [])

        # Malformed ID
        ok, errs = validate_strict_pool_record("0xbad", valid_pool)
        self.assertFalse(ok)
        self.assertIn("Invalid pool_id format", errs[0])

        # String boolean
        bad_bool_pool = dict(valid_pool)
        bad_bool_pool["is_v3"] = "true"  # type: ignore
        ok, errs = validate_strict_pool_record(valid_pid, bad_bool_pool)
        self.assertFalse(ok)
        self.assertTrue(any("is_v3 not boolean" in e for e in errs))

        # Negative fee
        bad_fee_pool = dict(valid_pool)
        bad_fee_pool["fee"] = -10
        ok, errs = validate_strict_pool_record(valid_pid, bad_fee_pool)
        self.assertFalse(ok)
        self.assertTrue(any("fee out of u32 bounds" in e for e in errs))

        # Boolean fee
        bool_fee_pool = dict(valid_pool)
        bool_fee_pool["fee"] = True  # type: ignore
        ok, errs = validate_strict_pool_record(valid_pid, bool_fee_pool)
        self.assertFalse(ok)
        self.assertTrue(any("fee is not integer" in e for e in errs))

    def test_08_collection_denominator_conservation(self):
        """Verify exact conservation of denominators and matched variant pools."""
        formal_pools, focus_pools, _ = load_raw_inputs(self.formal_path, self.focus_path)
        self.assertEqual(len(formal_pools), 3023)
        self.assertEqual(len(focus_pools), 1080)

        union_pools, overlap_stats, conflicts = build_union_catalog(formal_pools, focus_pools)
        self.assertEqual(overlap_stats["formal_total"], 3023)
        self.assertEqual(overlap_stats["focus_total"], 1080)
        self.assertEqual(overlap_stats["intersection"], 690)
        self.assertEqual(overlap_stats["union_total"], 3413)
        self.assertEqual(conflicts, [])
        # Conservation: 3023 + 1080 - 690 == 3413
        self.assertEqual(3023 + 1080 - 690, 3413)

        policy, _ = parse_authentic_config_schema(self.config_path)
        formal_analysis = analyze_cohort_projection("formal3023", formal_pools, policy)
        focus_analysis = analyze_cohort_projection("focus1080", focus_pools, policy)
        union_analysis = analyze_cohort_projection("union3413", union_pools, policy)

        self.assertEqual(formal_analysis["matched_total"], 64)
        self.assertEqual(focus_analysis["matched_total"], 47)
        self.assertEqual(union_analysis["matched_total"], 69)

        inter_matched = len(set(formal_analysis["matched_pids"]) & set(focus_analysis["matched_pids"]))
        self.assertEqual(inter_matched, 42)
        # Matched conservation: 64 + 47 - 42 == 69
        self.assertEqual(64 + 47 - 42, 69)

    def test_09_degeneracy_detection(self):
        """Verify that cohorts with n < 5 are flagged as DEGENERATE."""
        policy, _ = parse_authentic_config_schema(self.config_path)
        small_cohort = {
            "0x1111111111111111111111111111111111111111": {
                "is_v3": True,
                "is_v4": False,
                "factory": "0x16494a80e08bcb9285d87b67149d7b01774d82f8",
            }
        }
        res = analyze_cohort_projection("small_test", small_cohort, policy)
        self.assertTrue(res["degenerate"])
        self.assertEqual(res["total_pools"], 1)

    def test_10_dynamic_verdicts_flip_on_data_change(self):
        """Verify dynamic verdict assembly flips status when data values change."""
        policy, report = parse_authentic_config_schema(self.config_path)
        formal_pools, focus_pools, _ = load_raw_inputs(self.formal_path, self.focus_path)
        union_pools, overlap_stats, _ = build_union_catalog(formal_pools, focus_pools)

        formal_analysis = analyze_cohort_projection("formal3023", formal_pools, policy)
        focus_analysis = analyze_cohort_projection("focus1080", focus_pools, policy)
        union_analysis = analyze_cohort_projection("union3413", union_pools, policy)

        v_normal = generate_dynamically_assembled_verdicts(
            formal_analysis,
            focus_analysis,
            union_analysis,
            overlap_stats,
            report,
            {"source_host": "u26d"},
        )
        self.assertIn("Status=CONSERVED", v_normal["verdict_conservation"])
        self.assertIn("CollectionDenominatorConservation=EXACT", v_normal["verdict_conservation"])

        # Inject discrepancy in overlap stats
        bad_overlap = dict(overlap_stats)
        bad_overlap["union_total"] = 9999
        v_bad = generate_dynamically_assembled_verdicts(
            formal_analysis,
            focus_analysis,
            union_analysis,
            bad_overlap,
            report,
            {"source_host": "u26d"},
        )
        self.assertIn("Status=DISCREPANCY", v_bad["verdict_conservation"])
        self.assertIn("CollectionDenominatorConservation=BROKEN", v_bad["verdict_conservation"])


if __name__ == "__main__":
    unittest.main()
