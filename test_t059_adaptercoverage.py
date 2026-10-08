#!/usr/bin/env python3
"""
Test suite for T059 Adapter Coverage Census & Dispatch Contract Analysis.

Covers:
1. Source snapshot reading in-memory, line anchors, and SHA256 integrity.
2. Dispatcher precedence on contradictory flags (V4 vs V3 precedence).
3. Strict type validation: missing, null, stringified bools, malformed addresses/IDs.
4. Unknown and custom venue strings (dispatch contract vs venue string independence).
5. Deduplication and conflict detection on overlapping records.
6. V2 fee resolution contract: table lookup, registry fallback, and unsupported cases.
7. V4 Hook status classification and structural separation from quote dispatcher.
8. Count conservation across Formal (3023), Focus (1080), and Union (3413).
9. Degeneracy detection for small sample cohorts (n < 5).
10. Dynamic verdict assembly flipping on data change.
"""

import os
import unittest
from typing import Any, Dict

from tools.chain_census.t059_adaptercoverage import (
    MODEL_V2_ADAPTER_VERIFIED_FEE,
    MODEL_V3_EXACT,
    MODEL_V4_EXACT,
    ZERO_ADDRESS_20,
    analyze_cohort,
    build_union_catalog_with_conflict_tracking,
    compute_bytes_sha256,
    compute_sha256,
    dispatch_adapter_branch,
    generate_dynamically_assembled_verdicts,
    load_raw_inputs,
    normalize_venue_family,
    read_source_snapshot_in_memory,
    resolve_v2_fee_py,
    validate_strict_pool_record,
)


class TestT059AdapterCoverage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tar_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_build_inputs/source_snapshot.tar"
        cls.formal_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/feed/T002-capture/formal-inputs.jsonl"
        cls.focus_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json"
        cls.tri_runner_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T028_engine_source/tri_runner.rs"
        cls.cfg_v2_fee_path = "config/v2_fee_table.toml"
        cls.t051_v2_fee_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_build_inputs/v2_fee_table.toml"
        cls.t052_primary_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T052_widegraph/t052_widegraph_primary.json"

    def test_01_source_snapshot_in_memory_and_anchors(self):
        """Verify source snapshot reading without extraction and line anchors."""
        file_bytes, file_shas, line_counts = read_source_snapshot_in_memory(self.tar_path)
        self.assertIn("rh_core/src/types.rs", file_bytes)
        self.assertIn("rh_quote/src/leg_quote.rs", file_bytes)
        self.assertIn("rh_engine/src/tri_runner.rs", file_bytes)

        # tri_runner.rs SHA identity
        tr_sha_tar = file_shas["rh_engine/src/tri_runner.rs"]
        tr_sha_disk = compute_sha256(self.tri_runner_path)
        self.assertEqual(tr_sha_tar, tr_sha_disk)
        self.assertEqual(tr_sha_disk, "14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6")

    def test_02_dispatcher_precedence_contradictory_flags(self):
        """Verify dispatcher precedence when contradictory flags are supplied."""
        # Case A: both is_v3 and is_v4 True -> V4 takes precedence in Rust source
        res_both = dispatch_adapter_branch(is_v3=True, is_v4=True)
        self.assertEqual(res_both["model_family"], MODEL_V4_EXACT)
        self.assertEqual(res_both["adapter"], "v4_step_loop")
        self.assertTrue(res_both["contradiction"])

        # Case B: is_v4=True, is_v3=False -> V4
        res_v4 = dispatch_adapter_branch(is_v3=False, is_v4=True)
        self.assertEqual(res_v4["model_family"], MODEL_V4_EXACT)
        self.assertEqual(res_v4["adapter"], "v4_step_loop")
        self.assertFalse(res_v4["contradiction"])

        # Case C: is_v3=True, is_v4=False -> V3
        res_v3 = dispatch_adapter_branch(is_v3=True, is_v4=False)
        self.assertEqual(res_v3["model_family"], MODEL_V3_EXACT)
        self.assertEqual(res_v3["adapter"], "v3_step_loop")
        self.assertFalse(res_v3["contradiction"])

        # Case D: is_v3=False, is_v4=False -> V2
        res_v2 = dispatch_adapter_branch(is_v3=False, is_v4=False)
        self.assertEqual(res_v2["model_family"], MODEL_V2_ADAPTER_VERIFIED_FEE)
        self.assertEqual(res_v2["adapter"], "v2_constant_product")
        self.assertFalse(res_v2["contradiction"])

    def test_03_strict_validation_malformed_fields(self):
        """Verify strict rejection of malformed fields, types, and stringified bools."""
        valid_pid20 = "0x" + "1" * 40
        valid_pid32 = "0x" + "2" * 64
        valid_t0 = "0x" + "3" * 40
        valid_t1 = "0x" + "4" * 40

        base_v4: Dict[str, Any] = {
            "is_v3": False,
            "is_v4": True,
            "token0": valid_t0,
            "token1": valid_t1,
            "fee": 3000,
            "hooks": ZERO_ADDRESS_20,
        }

        # Valid V4 record
        ok, err = validate_strict_pool_record(valid_pid32, base_v4)
        self.assertTrue(ok, err)

        # Malformed: stringified bool "true"
        bad_b1 = dict(base_v4, is_v4="true")
        ok, err = validate_strict_pool_record(valid_pid32, bad_b1)
        self.assertFalse(ok)
        self.assertIn("IS_V4_NOT_BOOL", str(err))

        # Malformed: integer bool 1
        bad_b2 = dict(base_v4, is_v3=0)
        ok, err = validate_strict_pool_record(valid_pid32, bad_b2)
        self.assertFalse(ok)
        self.assertIn("IS_V3_NOT_BOOL", str(err))

        # Malformed: None bool
        bad_b3 = dict(base_v4, is_v4=None)
        ok, err = validate_strict_pool_record(valid_pid32, bad_b3)
        self.assertFalse(ok)
        self.assertIn("IS_V4_NOT_BOOL", str(err))

        # Malformed ID length: 20-byte ID marked as V4
        ok, err = validate_strict_pool_record(valid_pid20, base_v4)
        self.assertFalse(ok)
        self.assertIn("V4_ID_LENGTH_MISMATCH", str(err))

        # Malformed token address
        bad_tok = dict(base_v4, token0="0xinvalid123")
        ok, err = validate_strict_pool_record(valid_pid32, bad_tok)
        self.assertFalse(ok)
        self.assertIn("INVALID_TOKEN0_ADDRESS", str(err))

    def test_04_unknown_venues_and_custom_naming(self):
        """Verify custom venue names map according to structural flags without rejection."""
        # Ramses V3: venue='ramses_v3', is_v3=True, is_v4=False
        struct_fam, str_fam = normalize_venue_family("ramses_v3", is_v3=True, is_v4=False)
        self.assertEqual(struct_fam, "v3")
        self.assertEqual(str_fam, "v3")

        # Other V2 factory: venue='other_v2_factory_0x8bceaa40', is_v3=False, is_v4=False
        struct_fam2, str_fam2 = normalize_venue_family(
            "other_v2_factory_0x8bceaa40", is_v3=False, is_v4=False
        )
        self.assertEqual(struct_fam2, "v2")
        self.assertEqual(str_fam2, "v2")

        # Unknown venue string: 'sushiswap_v2' -> mapped to V2 if flags are False/False
        struct_fam3, str_fam3 = normalize_venue_family("sushiswap_v2", is_v3=False, is_v4=False)
        self.assertEqual(struct_fam3, "v2")
        self.assertEqual(str_fam3, "v2")

        # Completely unknown string: 'balancer_v1'
        struct_fam4, str_fam4 = normalize_venue_family("balancer_v1", is_v3=False, is_v4=False)
        self.assertEqual(struct_fam4, "v2")
        self.assertEqual(str_fam4, "UNKNOWN")

    def test_05_dedup_and_conflicts(self):
        """Verify deduplication and conflict detection when merging catalogs."""
        pid_clean = "0x" + "a" * 40
        pid_conflict = "0x" + "b" * 40
        valid_t0 = "0x" + "1" * 40
        valid_t1 = "0x" + "2" * 40
        valid_t2 = "0x" + "3" * 40

        formal = {
            pid_clean: {
                "token0": valid_t0,
                "token1": valid_t1,
                "fee": 30,
                "is_v3": False,
                "is_v4": False,
                "venue": "other_v2_factory_0x8bceaa40",
            },
            pid_conflict: {
                "token0": valid_t0,
                "token1": valid_t1,
                "fee": 30,
                "is_v3": False,
                "is_v4": False,
                "venue": "other_v2_factory_0x8bceaa40",
            },
        }

        focus = {
            pid_clean: {
                "token0": valid_t0,
                "token1": valid_t1,
                "fee": 30,
                "is_v3": False,
                "is_v4": False,
                "venue": "other_v2_factory_0x8bceaa40",
            },
            pid_conflict: {
                "token0": valid_t0,
                "token1": valid_t2,  # CONFLICT on token1!
                "fee": 30,
                "is_v3": False,
                "is_v4": False,
                "venue": "other_v2_factory_0x8bceaa40",
            },
        }

        union_pools, stats, conflicts = build_union_catalog_with_conflict_tracking(formal, focus)
        self.assertEqual(stats["union_total"], 2)
        self.assertEqual(stats["conflicts_count"], 1)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["field"], "token1")
        self.assertEqual(conflicts[0]["formal_value"], valid_t1)
        self.assertEqual(conflicts[0]["focus_value"], valid_t2)

    def test_06_v2_fee_resolution(self):
        """Verify V2 fee resolution contract matching rh_core::v2_math::resolve_v2_fee."""
        fac_known = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"
        fac_unknown = "0x9999999999999999999999999999999999999999"

        table = {
            "factories": {
                fac_known: {
                    "fee_numerator": 30,
                    "fee_denominator": 10000,
                    "verified": True,
                }
            }
        }

        # Case 1: Factory in table -> TABLE_VERIFIED
        pool_in_table = {"factory": fac_known, "fee": 0}
        res1 = resolve_v2_fee_py(pool_in_table, table)
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["resolution_kind"], "TABLE_VERIFIED")
        self.assertTrue(res1["verified"])
        self.assertEqual(res1["fee_numerator"], 30)

        # Case 2: Factory not in table, valid registry fee (<10000) -> REGISTRY_FALLBACK
        pool_fallback = {"factory": fac_unknown, "fee": 25}
        res2 = resolve_v2_fee_py(pool_fallback, table)
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["resolution_kind"], "REGISTRY_FALLBACK")
        self.assertFalse(res2["verified"])
        self.assertEqual(res2["fee_numerator"], 25)

        # Case 3: Factory not in table, null fee -> UNRESOLVED
        pool_unresolved = {"factory": fac_unknown, "fee": None}
        res3 = resolve_v2_fee_py(pool_unresolved, table)
        self.assertFalse(res3["ok"])
        self.assertEqual(res3["resolution_kind"], "UNRESOLVED")
        self.assertIn("UNSUPPORTED_V2_FEE_UNKNOWN", res3["reason"])

    def test_07_count_conservation_formal_focus_union(self):
        """Verify absolute count conservation across formal, focus, and union cohorts."""
        formal_pools, focus_pools, _, shas = load_raw_inputs(self.formal_path, self.focus_path)
        self.assertEqual(len(formal_pools), 3023)
        self.assertEqual(len(focus_pools), 1080)

        union_pools, overlap_stats, conflicts = build_union_catalog_with_conflict_tracking(
            formal_pools, focus_pools
        )
        self.assertEqual(overlap_stats["union_total"], 3413)
        self.assertEqual(overlap_stats["intersection"], 690)
        self.assertEqual(overlap_stats["formal_only"], 2333)
        self.assertEqual(overlap_stats["focus_only"], 390)
        self.assertEqual(overlap_stats["conflicts_count"], 0)

        # Family count breakdown
        analysis = analyze_cohort("union3413", union_pools, None, None)
        v4_cnt = analysis["structural_families"]["v4"]
        v3_cnt = analysis["structural_families"]["v3"]
        v2_cnt = analysis["structural_families"]["v2"]
        self.assertEqual(v4_cnt, 2610)
        self.assertEqual(v3_cnt, 753)
        self.assertEqual(v2_cnt, 50)
        self.assertEqual(v4_cnt + v3_cnt + v2_cnt, 3413)
        self.assertTrue(analysis["conservation"]["verified"])
        self.assertEqual(analysis["conservation"]["addr20_count"], 803)
        self.assertEqual(analysis["conservation"]["id32_count"], 2610)

    def test_08_degeneracy_detection(self):
        """Verify that small n or zero denominators trigger DEGENERATE classification."""
        small_cohort = {
            "0x" + "1" * 40: {
                "token0": "0x" + "2" * 40,
                "token1": "0x" + "3" * 40,
                "fee": 30,
                "is_v3": False,
                "is_v4": False,
            }
        }
        res = analyze_cohort("small_test", small_cohort, None, None)
        self.assertTrue(res["is_degenerate"])

        # Union 3413 should not be degenerate
        formal_pools, focus_pools, _, _ = load_raw_inputs(self.formal_path, self.focus_path)
        union_pools, _, _ = build_union_catalog_with_conflict_tracking(formal_pools, focus_pools)
        normal_res = analyze_cohort("union3413", union_pools, None, None)
        self.assertFalse(normal_res["is_degenerate"])

    def test_09_dynamic_verdicts_flipping(self):
        """Verify that verdict sentences dynamically flip when data conditions change."""
        dummy_formal = {"total_pools": 100}
        dummy_focus = {"total_pools": 50}
        dummy_union = {
            "total_pools": 130,
            "structural_families": {"v4": 100, "v3": 20, "v2": 10},
            "contradictions_count": 0,
            "v2_fee_resolution": {
                "v2_total_pools": 10,
                "using_config_table": {"TABLE_VERIFIED": 8, "REGISTRY_FALLBACK": 2, "UNRESOLVED": 0},
                "using_t051_table": {"TABLE_VERIFIED": 9, "REGISTRY_FALLBACK": 1, "UNRESOLVED": 0},
            },
        }
        dummy_overlap_clean = {
            "formal_only": 80,
            "focus_only": 30,
            "intersection": 20,
            "union_total": 130,
            "conflicts_count": 0,
        }
        v_clean = generate_dynamically_assembled_verdicts(
            dummy_formal, dummy_focus, dummy_union, dummy_overlap_clean,
            {"config_v2_fee_table": "abc12345", "t051_v2_fee_table": "def67890"}
        )
        self.assertIn("Conflict status=ZERO_CONFLICT", v_clean["verdict_overlap"])
        self.assertIn("conservation=CONSERVED", v_clean["verdict_conservation"])

        # Flip 1: inject conflict
        dummy_overlap_conflict = dict(dummy_overlap_clean, conflicts_count=3)
        v_flipped = generate_dynamically_assembled_verdicts(
            dummy_formal, dummy_focus, dummy_union, dummy_overlap_conflict,
            {"config_v2_fee_table": "abc12345", "t051_v2_fee_table": "def67890"}
        )
        self.assertIn("Conflict status=CONFLICT_DETECTED(n=3)", v_flipped["verdict_overlap"])

        # Flip 2: inject non-conservation
        dummy_union_broken = dict(dummy_union, structural_families={"v4": 100, "v3": 20, "v2": 5})
        v_broken = generate_dynamically_assembled_verdicts(
            dummy_formal, dummy_focus, dummy_union_broken, dummy_overlap_clean,
            {"config_v2_fee_table": "abc12345", "t051_v2_fee_table": "def67890"}
        )
        self.assertIn("conservation=NON_CONSERVED(diff=5)", v_broken["verdict_conservation"])


if __name__ == "__main__":
    unittest.main()


def test_primary_unsigned_registry_fee_and_no_synthetic_table_defaults():
    import pytest
    for fee in (True, False, -1, 2**32, 0.5, "0"):
        assert not resolve_v2_fee_py({"fee": fee}, None)["ok"]
    assert resolve_v2_fee_py({"fee": 0}, None)["ok"]
    fac = "0x" + "1" * 40
    for entry in ({}, {"fee_numerator": True, "fee_denominator": 10000},
                  {"fee_numerator": 30, "fee_denominator": 10000, "verified": "false"}):
        with pytest.raises(ValueError):
            resolve_v2_fee_py({"factory": fac, "fee": 0}, {"factories": {fac: entry}})


def test_primary_typed_conflict_stays_unknown():
    pid = "0x" + "1" * 40
    record = {"token0": "0x" + "2" * 40, "token1": "0x" + "3" * 40,
              "is_v3": False, "is_v4": False, "fee": 0}
    union, _, conflicts = build_union_catalog_with_conflict_tracking(
        {pid: record}, {pid: dict(record, fee="0")})
    assert len(conflicts) == 1
    ok, why = validate_strict_pool_record(pid, union[pid])
    assert not ok and why == "UNKNOWN_CONFLICT"
    for fee in (-1, 2**32):
        assert not validate_strict_pool_record(pid, dict(record, fee=fee))[0]
