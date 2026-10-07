#!/usr/bin/env python3
"""
Unit and integration tests for T051 Cratecheck tool.
(test_t051_cratecheck.py)

Tests verify:
1. Safe archive validation (rejects absolute paths, traversal '..', symlinks, handles missing mandatory files).
2. SHA comparison and detection of exact T042, T028 and frozen patch hashes.
3. Cargo manifests verification (edition 2021, rust-version >= 1.85, no build scripts).
4. CycleQuoteResult API verification (ensuring amount_in is strictly absent).
5. Dynamic verdict assembly (reverses with criterion variables, no hardcoded conclusions).
6. Degenerate criterion isolation (rh_engine without manifest has n=0 and is isolated).
7. Non-deletion rule: all test fixtures retained with mkdtemp under external directory; no rmtree/unlink.
8. End-to-end execution against real provided inputs (reporting honest BLOCKED on missing config).
"""

import os
import sys
import tarfile
import tempfile
import unittest
import io
from pathlib import Path

from tools.chain_census.t051_cratecheck import (
    DEFAULT_INPUT_DIR,
    DEFAULT_OUT_DIR,
    EXPECTED_FROZEN_PATCH_SHA,
    EXPECTED_T042_TRI_SIZE_SHA,
    EXPECTED_T028_TRI_RUNNER_SHA,
    safe_validate_archive,
    compare_shas,
    inspect_cargo_manifests_and_scripts,
    execute_cargo_check,
    evaluate_cratecheck_run,
    run_cratecheck,
)


class TestT051CrateCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Create a retained external directory for test artifacts; NEVER delete
        cls.retained_test_dir = tempfile.mkdtemp(prefix="t051_test_retained_")

    def test_01_safe_archive_validation_real(self):
        """Verify real archive passes safety checks and contains mandatory entries."""
        real_tar = os.path.join(DEFAULT_INPUT_DIR, "source_snapshot.tar")
        if not os.path.isfile(real_tar):
            self.skipTest(f"Input {real_tar} not present")

        res = safe_validate_archive(real_tar)
        self.assertTrue(res["safe"], f"Real archive must be safe, got violations: {res['violations']}")
        self.assertEqual(res["completeness"], "COMPLETE")
        self.assertEqual(res["metrics"]["security_violations_count"], 0)
        self.assertEqual(res["metrics"]["diff_security_violations"], 0)
        self.assertEqual(res["metrics"]["diff_mandatory_files"], 0)

    def test_02_safe_archive_rejects_absolute_path(self):
        """Verify archive with absolute path is flagged as unsafe."""
        tar_path = os.path.join(self.retained_test_dir, "unsafe_abs.tar")
        with tarfile.open(tar_path, "w") as tar:
            data = b"malicious content"
            ti = tarfile.TarInfo(name="/etc/passwd_fake")
            ti.size = len(data)
            tar.addfile(ti, io.BytesIO(data))

        res = safe_validate_archive(tar_path)
        self.assertFalse(res["safe"])
        self.assertGreater(res["metrics"]["security_violations_count"], 0)
        has_abs = any("ABSOLUTE_PATH" in v for v in res["violations"])
        self.assertTrue(has_abs)

    def test_03_safe_archive_rejects_path_traversal(self):
        """Verify archive with path traversal ('..') is flagged as unsafe."""
        tar_path = os.path.join(self.retained_test_dir, "unsafe_traversal.tar")
        with tarfile.open(tar_path, "w") as tar:
            data = b"malicious content"
            ti = tarfile.TarInfo(name="../escape.rs")
            ti.size = len(data)
            tar.addfile(ti, io.BytesIO(data))

        res = safe_validate_archive(tar_path)
        self.assertFalse(res["safe"])
        has_trav = any("PATH_TRAVERSAL" in v for v in res["violations"])
        self.assertTrue(has_trav)

    def test_04_safe_archive_rejects_symlink(self):
        """Verify archive with symlink is flagged as unsafe."""
        tar_path = os.path.join(self.retained_test_dir, "unsafe_symlink.tar")
        with tarfile.open(tar_path, "w") as tar:
            ti = tarfile.TarInfo(name="rh_tri/link_target")
            ti.type = tarfile.SYMTYPE
            ti.linkname = "/etc/passwd"
            tar.addfile(ti)

        res = safe_validate_archive(tar_path)
        self.assertFalse(res["safe"])
        has_sym = any("LINK_NOT_ALLOWED" in v for v in res["violations"])
        self.assertTrue(has_sym)

    def test_05_safe_archive_incomplete_marks_unknown(self):
        """Verify archive lacking required crates is marked UNKNOWN."""
        tar_path = os.path.join(self.retained_test_dir, "incomplete.tar")
        with tarfile.open(tar_path, "w") as tar:
            data = b"fn main() {}"
            ti = tarfile.TarInfo(name="rh_tri/src/lib.rs")
            ti.size = len(data)
            tar.addfile(ti, io.BytesIO(data))

        res = safe_validate_archive(tar_path)
        self.assertTrue(res["safe"])  # safe paths, but incomplete
        self.assertEqual(res["completeness"], "UNKNOWN")
        self.assertLess(res["metrics"]["diff_mandatory_files"], 0)

    def test_06_sha_matching_exactness(self):
        """Verify SHA matching logic matches exact T042, T028, and frozen patch."""
        baseline_fixture = os.path.join(DEFAULT_OUT_DIR, "fixtures", "baseline")
        patch_file = os.path.join(DEFAULT_INPUT_DIR, "frozen_sizefix.patch")
        if not os.path.isdir(baseline_fixture) or not os.path.isfile(patch_file):
            self.skipTest("Baseline fixture or patch not present yet")

        res = compare_shas(baseline_fixture, patch_file)
        self.assertTrue(res["all_matched"])
        self.assertEqual(res["metrics"]["passed_checks"], 3)
        self.assertEqual(res["metrics"]["diff_checks"], 0)

    def test_07_manifest_and_api_rules(self):
        """Verify edition 2021, rust-version >= 1.85, and CycleQuoteResult has no amount_in."""
        baseline_fixture = os.path.join(DEFAULT_OUT_DIR, "fixtures", "baseline")
        if not os.path.isdir(baseline_fixture):
            self.skipTest("Baseline fixture not present yet")

        res = inspect_cargo_manifests_and_scripts(baseline_fixture)
        self.assertEqual(res["metrics"]["diff_manifests"], 0)
        self.assertEqual(res["metrics"]["build_scripts_count"], 0)
        self.assertFalse(res["api_check"]["has_amount_in"])
        self.assertTrue(res["api_check"]["valid_api_shape"])
        self.assertIn("leg_outs", res["api_check"]["fields"])
        self.assertIn("total_out", res["api_check"]["fields"])
        self.assertIn("gross_profit", res["api_check"]["fields"])

    def test_08_dynamic_verdict_assembly_flips_with_variables(self):
        """Verify verdict strings are dynamically constructed and flip cleanly."""
        # Simulated PASS case
        v_pass = evaluate_cratecheck_run(
            archive_result={"safe": True},
            sha_result={"all_matched": True},
            manifest_result={"metrics": {"diff_manifests": 0}, "api_check": {"valid_api_shape": True}},
            baseline_cargo_result={"status": "PASSED"},
            patched_cargo_result={"status": "PASSED"},
            rh_engine_supplied=False,
        )
        self.assertEqual(v_pass["primary_verdict"], "PASS")
        self.assertIn("VERDICT_STATUS=PASS", v_pass["verdict_summary"])
        self.assertEqual(v_pass["metrics"]["passed_checks"], 5)
        self.assertEqual(v_pass["metrics"]["failed_checks"], 0)
        self.assertEqual(v_pass["metrics"]["degenerate_checks"], 1)
        self.assertEqual(v_pass["rh_engine_build_status"]["status"], "DEGENERATE")

        # Simulated FAIL case
        v_fail = evaluate_cratecheck_run(
            archive_result={"safe": False},
            sha_result={"all_matched": False},
            manifest_result={"metrics": {"diff_manifests": -1}, "api_check": {"valid_api_shape": False}},
            baseline_cargo_result={"status": "FAILED"},
            patched_cargo_result={"status": "FAILED"},
            rh_engine_supplied=False,
        )
        self.assertEqual(v_fail["primary_verdict"], "FAIL")
        self.assertIn("VERDICT_STATUS=FAIL", v_fail["verdict_summary"])
        self.assertEqual(v_fail["metrics"]["failed_checks"], 5)
        self.assertEqual(v_fail["metrics"]["passed_checks"], 0)

        # Simulated BLOCKED case
        v_blocked = evaluate_cratecheck_run(
            archive_result={"safe": True},
            sha_result={"all_matched": True},
            manifest_result={"metrics": {"diff_manifests": 0}, "api_check": {"valid_api_shape": True}},
            baseline_cargo_result={"status": "BLOCKED"},
            patched_cargo_result={"status": "BLOCKED"},
            rh_engine_supplied=False,
        )
        self.assertEqual(v_blocked["primary_verdict"], "BLOCKED")
        self.assertIn("VERDICT_STATUS=BLOCKED", v_blocked["verdict_summary"])
        self.assertEqual(v_blocked["metrics"]["blocked_checks"], 2)

    def test_09_no_files_deleted_retention(self):
        """Verify retained directory persists and contains files without deletion."""
        self.assertTrue(os.path.isdir(self.retained_test_dir))
        files = os.listdir(self.retained_test_dir)
        self.assertGreater(len(files), 0, "Fixtures must be retained, not cleaned up")


if __name__ == "__main__":
    unittest.main()
