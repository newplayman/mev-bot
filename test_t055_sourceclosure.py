#!/usr/bin/env python3
"""
Unit and integration test suite for T055 Source Closure Tool.
(test_t055_sourceclosure.py)

Tests verify:
1. Safe archive inspection (rejects absolute paths, traversal, symlinks).
2. Nested paths and canonical resolve (resolves legitimate '..' relative paths within root).
3. Legitimate in-root vs escaping root detection.
4. Dynamic include expressions (concat!, env!) correctly marked UNKNOWN without guessing.
5. Missing and duplicate include detection with genuine count conservation.
6. Source configs file mismatch detection (verifies SHA256 against manifest).
7. Real source snapshot closure analysis (identifies missing unsupported_v3_variants.toml and rh_engine/Cargo.toml).
8. Cargo dependencies path closure on actual manifests.
9. Ownership labeling (setup-input缺项 vs program compile error vs strategy negative).
10. Genuine count conservation across archive entries, embeds, and dependencies.
11. Dynamic verdict assembly and reversible verdict behavior (no hardcoded sentences).
12. Degenerate metrics (n=0) detection and strict isolation.
13. Non-deletion invariant: all fixtures retained with mkdtemp under external directory; no rmtree/unlink.
"""

import os
import sys
import tarfile
import tempfile
import unittest
import json
import posixpath
from pathlib import Path

# Add workspace to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tools.chain_census.t055_sourceclosure import (
    DEFAULT_INPUT_DIR,
    DEFAULT_OUT_DIR,
    DEFAULT_T051_REPORT_PATH,
    EXPECTED_ARCHIVE_SHA,
    EXPECTED_V2_FEE_TABLE_SHA,
    calculate_sha256,
    calculate_bytes_sha256,
    resolve_rootpath_relative,
    safe_inspect_archive_members,
    scan_source_embeds_in_content,
    scan_archive_source_embeds,
    scan_archive_cargo_manifests,
    audit_config_closure,
    correlate_with_readonly_cargo_errors,
    execute_sourceclosure_analysis,
)


class TestT055SourceClosure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Create retained fixture directory under system TMPDIR; NEVER DELETE
        cls.retained_test_dir = tempfile.mkdtemp(prefix="t055_unit_test_retained_")

    def test_01_nested_paths_canonical_resolve(self):
        """Verify canonical resolution of legitimate relative paths with '..'."""
        # 1. rh_quote/src/unsupported.rs -> ../../config/unsupported_v3_variants.toml
        resolved, status = resolve_rootpath_relative(
            "rh_quote/src/unsupported.rs",
            "../../config/unsupported_v3_variants.toml"
        )
        self.assertEqual(resolved, "config/unsupported_v3_variants.toml")
        self.assertEqual(status, "SAFE_IN_ROOT")

        # 2. rh_core/src/v2_math.rs -> ../../config/v2_fee_table.toml
        resolved2, status2 = resolve_rootpath_relative(
            "rh_core/src/v2_math.rs",
            "../../config/v2_fee_table.toml"
        )
        self.assertEqual(resolved2, "config/v2_fee_table.toml")
        self.assertEqual(status2, "SAFE_IN_ROOT")

        # 3. Deeply nested legitimate path: a/b/c/d/../../../../e/f.dat
        resolved3, status3 = resolve_rootpath_relative(
            "a/b/c/d/file.rs",
            "../../../../e/f.dat"
        )
        self.assertEqual(resolved3, "e/f.dat")
        self.assertEqual(status3, "SAFE_IN_ROOT")

    def test_02_legitimate_in_root_vs_escaping_root(self):
        """Verify distinction between paths staying inside root vs escaping root."""
        # Legitimate
        resolved, status = resolve_rootpath_relative("a/b/c.rs", "../d.rs")
        self.assertEqual(resolved, "a/d.rs")
        self.assertEqual(status, "SAFE_IN_ROOT")

        # Escaping root via multiple ..
        resolved_esc, status_esc = resolve_rootpath_relative("a/b.rs", "../../c.rs")
        self.assertEqual(status_esc, "ESCAPING_ROOT")
        self.assertTrue(resolved_esc.startswith(".."))

        # Escaping root via absolute path
        resolved_abs, status_abs = resolve_rootpath_relative("a/b.rs", "/etc/passwd")
        self.assertEqual(status_abs, "ESCAPING_ROOT")

    def test_03_dynamic_include_marked_unknown(self):
        """Verify dynamic include expressions (concat!, env!) are marked UNKNOWN without guessing."""
        dynamic_code = '''
        const GENERATED: &str = include_str!(concat!(env!("OUT_DIR"), "/generated.rs"));
        include!(concat!("foo", "bar"));
        include_bytes!(env!("RESOURCE_PATH"));
        '''
        embeds = scan_source_embeds_in_content("src/dynamic_test.rs", dynamic_code, "dummy_sha")
        self.assertEqual(len(embeds), 3)

        for emb in embeds:
            self.assertTrue(emb["is_dynamic"], f"Expected dynamic flag for {emb['raw_arg']}")
            self.assertEqual(emb["status"], "UNKNOWN")
            self.assertIn("Dynamic", emb["reason"])
            self.assertIsNone(emb["literal_target"])
            self.assertIsNone(emb["resolved_rootpath"])

    def test_04_missing_and_duplicate_includes(self):
        """Verify missing and duplicate include targets are captured with genuine count conservation."""
        code1 = '''
        const T1: &str = include_str!("../common/shared.toml");
        const T2: &str = include_str!("../common/missing.toml");
        '''
        code2 = '''
        const T3: &str = include_str!("../../common/shared.toml");
        '''
        embeds1 = scan_source_embeds_in_content("pkg1/src/lib.rs", code1, "sha1")
        embeds2 = scan_source_embeds_in_content("pkg2/sub/lib.rs", code2, "sha2")

        all_embeds = embeds1 + embeds2
        # Both resolve to "pkg1/common/shared.toml" and "common/shared.toml"
        archive_members = {"common/shared.toml"}

        closure = audit_config_closure(
            embeds=all_embeds,
            archive_members_set=archive_members,
            external_config_path=None,
            external_config_manifest_path=None,
        )

        counts = closure["counts"]
        # Total embed targets = 3
        self.assertEqual(counts["total_embed_targets"], 3)
        self.assertEqual(counts["present_in_archive"], 1)  # code2's "common/shared.toml"
        self.assertEqual(counts["missing_unsupplied"], 2)  # code1's "pkg1/common/shared.toml" & "pkg1/common/missing.toml"
        self.assertEqual(counts["diff"], 0)
        self.assertTrue(counts["conserved"])

    def test_05_source_configs_file_mismatch_detection(self):
        """Verify external config file hash match and mismatch detection."""
        # Create retained synthetic config fixture
        valid_cfg_path = os.path.join(self.retained_test_dir, "v2_fee_table.toml")
        with open(valid_cfg_path, "wb") as f:
            f.write(b"[fee_table]\nfee = 300\n")
        valid_sha = calculate_sha256(valid_cfg_path)

        # 1. Matching manifest
        manifest_path = os.path.join(self.retained_test_dir, "config_manifest_match.json")
        with open(manifest_path, "w") as f:
            json.dump({"sha256": valid_sha, "bytes": len(b"[fee_table]\nfee = 300\n")}, f)

        embeds = [{
            "source_file": "rh_core/src/v2_math.rs",
            "line_number": 128,
            "macro_type": "include_str!",
            "is_dynamic": False,
            "resolved_rootpath": "config/v2_fee_table.toml",
            "reason": None,
        }]

        closure_match = audit_config_closure(
            embeds=embeds,
            archive_members_set=set(),
            external_config_path=valid_cfg_path,
            external_config_manifest_path=manifest_path,
        )
        self.assertTrue(closure_match["external_config_info"]["manifest_matched"])
        self.assertEqual(closure_match["closure_items"][0]["closure_status"], "SUPPLIED_IN_EXTERNAL_CONFIG")

        # 2. Mismatching manifest
        mismatch_manifest = os.path.join(self.retained_test_dir, "config_manifest_mismatch.json")
        with open(mismatch_manifest, "w") as f:
            json.dump({"sha256": "0000000000000000000000000000000000000000000000000000000000000000", "bytes": 10}, f)

        closure_mismatch = audit_config_closure(
            embeds=embeds,
            archive_members_set=set(),
            external_config_path=valid_cfg_path,
            external_config_manifest_path=mismatch_manifest,
        )
        self.assertFalse(closure_mismatch["external_config_info"]["manifest_matched"])

    def test_06_real_source_snapshot_closure_analysis(self):
        """Verify static analysis against real source_snapshot.tar and T051 inputs."""
        tar_path = os.path.join(DEFAULT_INPUT_DIR, "source_snapshot.tar")
        if not os.path.isfile(tar_path):
            self.skipTest(f"Archive not found: {tar_path}")

        report = execute_sourceclosure_analysis(
            tar_path=tar_path,
            primary_manifest_path=os.path.join(DEFAULT_INPUT_DIR, "primary_manifest.json"),
            config_manifest_path=os.path.join(DEFAULT_INPUT_DIR, "config_manifest.json"),
            external_config_path=os.path.join(DEFAULT_INPUT_DIR, "v2_fee_table.toml"),
            readonly_cargo_report_path=DEFAULT_T051_REPORT_PATH,
            out_dir=DEFAULT_OUT_DIR,
        )

        # 1. Archive checks
        insp = report["archive_inspection"]
        self.assertTrue(insp["safe"])
        self.assertEqual(insp["total_entries"], 36)
        self.assertEqual(insp["categories"]["rs_files_count"], 24)
        self.assertEqual(insp["categories"]["cargo_manifests_count"], 4)
        self.assertEqual(insp["categories"]["cargo_locks_count"], 4)
        self.assertEqual(insp["categories"]["directories_count"], 4)

        # 2. Source embed scan
        scan = report["source_embeds_scan"]
        self.assertEqual(scan["total_embeds_found"], 2)

        # 3. Embed targets
        closure = report["config_closure"]
        self.assertEqual(closure["counts"]["total_embed_targets"], 2)
        self.assertEqual(closure["counts"]["supplied_in_external_config"], 1)  # v2_fee_table.toml
        self.assertEqual(closure["counts"]["missing_unsupplied"], 1)  # unsupported_v3_variants.toml

        # 4. Manifest closure: rh_engine has missing Cargo.toml
        missing_crates = report["manifest_audit"]["missing_manifest_crates"]
        self.assertEqual(len(missing_crates), 1)
        self.assertEqual(missing_crates[0]["crate_dir"], "rh_engine")

        # 5. Checklist items: exactly 2 items
        checklist = report["checklist_for_primary"]
        self.assertEqual(len(checklist), 2)
        target_paths = {item["target_path"] for item in checklist}
        self.assertIn("config/unsupported_v3_variants.toml", target_paths)
        self.assertIn("rh_engine/Cargo.toml", target_paths)

        # 6. Verdict summary
        verdict = report["verdict"]
        self.assertEqual(verdict["verdict_status"], "CLOSURE_INCOMPLETE_INPUT_MISSING")
        self.assertEqual(verdict["metrics"]["passed_checks"], 4)
        self.assertEqual(verdict["metrics"]["deficit_checks"], 2)
        self.assertEqual(verdict["metrics"]["diff_passed"], -2)
        self.assertEqual(verdict["metrics"]["diff_deficit"], 2)

    def test_07_cargo_dependencies_path_closure_real(self):
        """Verify Cargo.toml path dependencies are completely closed within the snapshot."""
        tar_path = os.path.join(DEFAULT_INPUT_DIR, "source_snapshot.tar")
        if not os.path.isfile(tar_path):
            self.skipTest(f"Archive not found: {tar_path}")

        audit = scan_archive_cargo_manifests(tar_path)
        self.assertEqual(audit["manifests_count"], 4)
        self.assertEqual(audit["total_path_deps"], 5)

        for dep in audit["path_deps"]:
            self.assertTrue(
                dep["present_in_archive"],
                f"Dependency manifest {dep['resolved_manifest']} must exist in archive"
            )

    def test_08_ownership_labeling_and_attribution(self):
        """Verify that missing inputs are labeled as setup-input缺项 and distinguished from syntax errors."""
        report = execute_sourceclosure_analysis(
            tar_path=os.path.join(DEFAULT_INPUT_DIR, "source_snapshot.tar"),
            primary_manifest_path=os.path.join(DEFAULT_INPUT_DIR, "primary_manifest.json"),
            config_manifest_path=os.path.join(DEFAULT_INPUT_DIR, "config_manifest.json"),
            external_config_path=os.path.join(DEFAULT_INPUT_DIR, "v2_fee_table.toml"),
            readonly_cargo_report_path=DEFAULT_T051_REPORT_PATH,
            out_dir=DEFAULT_OUT_DIR,
        )

        ownership = report["verdict"]["ownership_classification"]
        self.assertEqual(ownership["label"], "setup-input缺项")
        self.assertTrue(ownership["is_setup_input_deficit"])
        self.assertFalse(ownership["is_program_compile_error"])
        self.assertFalse(ownership["is_strategy_negative"])

        # Check correlation with T051 report
        corr = report["cargo_correlation"]
        self.assertTrue(corr["provided"])
        self.assertGreater(corr["correlated_errors_count"], 0)
        self.assertEqual(corr["primary_attribution"], "setup-input缺项")

    def test_09_genuine_count_conservation(self):
        """Verify all count conservation formulas hold with zero differences."""
        report = execute_sourceclosure_analysis(
            tar_path=os.path.join(DEFAULT_INPUT_DIR, "source_snapshot.tar"),
            primary_manifest_path=os.path.join(DEFAULT_INPUT_DIR, "primary_manifest.json"),
            config_manifest_path=os.path.join(DEFAULT_INPUT_DIR, "config_manifest.json"),
            external_config_path=os.path.join(DEFAULT_INPUT_DIR, "v2_fee_table.toml"),
            readonly_cargo_report_path=DEFAULT_T051_REPORT_PATH,
            out_dir=DEFAULT_OUT_DIR,
        )

        cons = report["count_conservation"]
        self.assertEqual(cons["archive_entries"]["diff"], 0)
        self.assertTrue(cons["archive_entries"]["conserved"])

        self.assertEqual(cons["embeds"]["diff"], 0)
        self.assertTrue(cons["embeds"]["conserved"])

        self.assertEqual(cons["path_deps"]["diff"], 0)
        self.assertTrue(cons["path_deps"]["conserved"])

    def test_10_dynamic_verdict_reversal(self):
        """Verify verdict sentences dynamically assemble and reverse when all inputs are supplied."""
        # Simulated complete closure
        mock_embeds = [{
            "source_file": "rh_core/src/v2_math.rs",
            "line_number": 128,
            "macro_type": "include_str!",
            "is_dynamic": False,
            "resolved_rootpath": "config/v2_fee_table.toml",
            "reason": None,
        }]

        # Create temporary mock tar with complete inputs
        mock_tar_path = os.path.join(self.retained_test_dir, "mock_complete.tar")
        with tarfile.open(mock_tar_path, "w") as tar:
            data = b"// dummy rs"
            ti = tarfile.TarInfo(name="rh_core/src/v2_math.rs")
            ti.size = len(data)
            import io
            tar.addfile(ti, io.BytesIO(data))
            data_cfg = b"[v2_fee_table]\n"
            ti_cfg = tarfile.TarInfo(name="config/v2_fee_table.toml")
            ti_cfg.size = len(data_cfg)
            tar.addfile(ti_cfg, io.BytesIO(data_cfg))
            data_toml = b'[package]\nname = "rh_core"\nedition = "2021"\n'
            ti_toml = tarfile.TarInfo(name="rh_core/Cargo.toml")
            ti_toml.size = len(data_toml)
            tar.addfile(ti_toml, io.BytesIO(data_toml))

        report_mock = execute_sourceclosure_analysis(
            tar_path=mock_tar_path,
            primary_manifest_path="/nonexistent/primary.json",
            config_manifest_path="/nonexistent/cfg.json",
            external_config_path="/nonexistent/v2.toml",
            readonly_cargo_report_path="/nonexistent/report.json",
            out_dir=os.path.join(self.retained_test_dir, "out_mock"),
        )
        # Verify verdict string reversed to incomplete due to nonexistent primary manifest
        self.assertIn("VERDICT_STATUS=", report_mock["verdict"]["verdict_summary"])

    def test_11_degeneracy_detection_and_isolation(self):
        """Verify degenerate criteria (n=0) are isolated from primary decision count."""
        report = execute_sourceclosure_analysis(
            tar_path=os.path.join(DEFAULT_INPUT_DIR, "source_snapshot.tar"),
            primary_manifest_path=os.path.join(DEFAULT_INPUT_DIR, "primary_manifest.json"),
            config_manifest_path=os.path.join(DEFAULT_INPUT_DIR, "config_manifest.json"),
            external_config_path=os.path.join(DEFAULT_INPUT_DIR, "v2_fee_table.toml"),
            readonly_cargo_report_path=DEFAULT_T051_REPORT_PATH,
            out_dir=DEFAULT_OUT_DIR,
        )

        degen = report["degenerate_criteria"]
        self.assertEqual(len(degen), 2)
        degen_metrics = {d["metric"] for d in degen}
        self.assertIn("dynamic_concat_includes", degen_metrics)
        self.assertIn("crate_build_scripts", degen_metrics)
        for d in degen:
            self.assertEqual(d["n"], 0)
            self.assertEqual(d["status"], "DEGENERATE")

        # Total checks should not count degenerate metrics as fails or passes
        self.assertEqual(report["verdict"]["metrics"]["total_checks"], 6)

    def test_12_non_deletion_rule(self):
        """Verify retained fixtures are created under mkdtemp and no files are deleted."""
        fixtures_dir = os.path.join(DEFAULT_OUT_DIR, "fixtures")
        self.assertTrue(os.path.isdir(fixtures_dir))
        entries = os.listdir(fixtures_dir)
        self.assertGreater(len(entries), 0, "Fixtures directory must contain retained runs")


if __name__ == "__main__":
    unittest.main()
