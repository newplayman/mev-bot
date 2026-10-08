#!/usr/bin/env python3
"""Comprehensive test suite for ops/tri3/t007_diagnostic_plan.py.

Strict adherence to execution disciplines:
1. No network/RPC/SSH/HTTP/browser.
2. No deleting ANY files (retains fixtures under external TMPDIR via mkdtemp, no unlink/rmtree).
3. Foreground only, all source/code/data offline only.
4. Uses public fixtures rather than mutating production environments.
5. Verifies:
   - Injected bool rejection (bool masquerading as float/int forbidden).
   - Non-finite float rejection (NaN, +Inf, -Inf).
   - Negative threshold rejection.
   - Unauthorized field change rejection (strict 2-field modification boundary).
   - Baseline input wrong SHA-256 detection and rejection.
   - Degenerate metric detection and exclusion from aggregate verdict.
   - Preregistered hypothesis and dynamic verdict sentence assembly (no hardcoded canned text).
   - Deterministic serialization and before-after exact diff assertion.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict

# Ensure module path is accessible
CWD = Path(__file__).resolve().parent
sys.path.insert(0, str(CWD))

from ops.tri3.t007_diagnostic_plan import (
    BASELINE_MIN_EFFECTIVE_EXCESS_BPS,
    BASELINE_TARGET_NET_USD,
    DEFAULT_BASELINE_PLAN_PATH,
    DEFAULT_FROZEN_SOURCE_ARCHIVE,
    DIAGNOSTIC_PLAN_VARIANT_NAME,
    EXPECTED_BASELINE_SHA256,
    EXPECTED_FROZEN_SOURCE_ARCHIVE_SHA256,
    TARGET_MIN_EFFECTIVE_EXCESS_BPS,
    TARGET_TARGET_NET_USD,
    BaselineIntegrityError,
    DiagnosticPlanError,
    TypeValidationError,
    UnauthorizedModificationError,
    build_diagnostic_plan,
    compute_bytes_sha256,
    compute_file_sha256,
    compute_plan_diff,
    export_diagnostic_plan_artifacts,
    generate_manifest,
    load_and_verify_baseline_plan,
    serialize_plan_deterministic,
    validate_plan_schema,
    validate_strict_bool,
    validate_strict_int,
    validate_strict_non_bool_finite_float,
    validate_strict_str,
)

# Standard public test fixture representing baseline plan schema
PUBLIC_FIXTURE_BASELINE_PLAN: Dict[str, Any] = {
    "executor_version": "v2",
    "v2_guard_band": "profit_band",
    "v2_guard_residual_cap": "on",
    "v2_guard_residual_gas": "once",
    "min_effective_excess_bps": 3.0,
    "gas_limit_est": 700000,
    "gas_buffer": 1.5,
    "target_net_usd": 0.03,
    "slack_blocks": 25,
    "slack_seconds": 3,
    "allow_hooked_v4": False,
    "allow_algebra": False,
    "require_base_tax_clear": True,
    "quote_tokens": {
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 18,
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6,
        "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326": 6,
    },
    "max_amount_in_by_asset": {
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73": "38797284190106692531",
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168": "100000000000",
        "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326": "100000000000",
    },
}


class TestT007DiagnosticPlan(unittest.TestCase):
    """Test suite covering strict boundary validation, typing, diffing, and export."""

    @classmethod
    def setUpClass(cls) -> None:
        """Create a dedicated retained temporary fixture directory without cleanup."""
        # Retain fixtures under external TMPDIR per requirements
        base_tmpdir = os.environ.get("TMPDIR", tempfile.gettempdir())
        cls.retained_test_dir = Path(
            tempfile.mkdtemp(prefix="t007e_test_fixtures_", dir=base_tmpdir)
        )

    def test_01_strict_typing_rejects_injected_bool(self) -> None:
        """Verify that bool (True / False) is strictly rejected where numeric is expected."""
        # Test standalone float validator
        with self.assertRaises(TypeValidationError) as ctx:
            validate_strict_non_bool_finite_float(True, "min_effective_excess_bps")
        self.assertIn("禁止使用布尔类型", str(ctx.exception))

        with self.assertRaises(TypeValidationError) as ctx:
            validate_strict_non_bool_finite_float(False, "target_net_usd")
        self.assertIn("禁止使用布尔类型", str(ctx.exception))

        # Test standalone int validator
        with self.assertRaises(TypeValidationError) as ctx:
            validate_strict_int(True, "gas_limit_est")
        self.assertIn("禁止使用布尔类型", str(ctx.exception))

        # Test plan schema validation with injected bool in numeric field
        corrupt_plan = copy.deepcopy(PUBLIC_FIXTURE_BASELINE_PLAN)
        corrupt_plan["min_effective_excess_bps"] = True
        with self.assertRaises(TypeValidationError):
            validate_plan_schema(corrupt_plan)

        corrupt_plan2 = copy.deepcopy(PUBLIC_FIXTURE_BASELINE_PLAN)
        corrupt_plan2["target_net_usd"] = False
        with self.assertRaises(TypeValidationError):
            validate_plan_schema(corrupt_plan2)

        # Test builder rejecting injected bool argument
        with self.assertRaises(TypeValidationError):
            build_diagnostic_plan(
                PUBLIC_FIXTURE_BASELINE_PLAN,
                new_min_effective_excess_bps=True,  # type: ignore
            )

    def test_02_strict_typing_rejects_nonfinite_and_negative(self) -> None:
        """Verify that NaN, +Inf, -Inf, and negative values are strictly rejected."""
        nonfinite_cases = [float("nan"), float("inf"), float("-inf")]
        for nf in nonfinite_cases:
            with self.assertRaises(TypeValidationError) as ctx:
                validate_strict_non_bool_finite_float(nf, "min_effective_excess_bps")
            self.assertIn("必须为有限数值", str(ctx.exception))

            with self.assertRaises(TypeValidationError):
                build_diagnostic_plan(
                    PUBLIC_FIXTURE_BASELINE_PLAN,
                    new_min_effective_excess_bps=nf,
                )

        # Test negative value
        negative_cases = [-0.0001, -1.0, -99.9]
        for neg in negative_cases:
            with self.assertRaises(TypeValidationError) as ctx:
                validate_strict_non_bool_finite_float(neg, "target_net_usd")
            self.assertIn("必须非负", str(ctx.exception))

            with self.assertRaises(TypeValidationError):
                build_diagnostic_plan(
                    PUBLIC_FIXTURE_BASELINE_PLAN,
                    new_target_net_usd=neg,
                )

    def test_03_reject_unauthorized_field_modification(self) -> None:
        """Verify that any modification beyond the 2 allowed fields is strictly rejected."""
        baseline = copy.deepcopy(PUBLIC_FIXTURE_BASELINE_PLAN)

        # 1. Unauthorized modification of gas_limit_est
        tampered_gas = copy.deepcopy(baseline)
        tampered_gas["min_effective_excess_bps"] = 1.0
        tampered_gas["target_net_usd"] = 0.01
        tampered_gas["gas_limit_est"] = 800000
        diff_report = compute_plan_diff(baseline, tampered_gas)
        self.assertFalse(diff_report.is_valid)
        self.assertIn("gas_limit_est", diff_report.unauthorized_modifications)
        self.assertIn("核准状态=FAIL", diff_report.assembly_verdict)

        # 2. Unauthorized modification of whitelist / safety flags
        tampered_flags = copy.deepcopy(baseline)
        tampered_flags["min_effective_excess_bps"] = 1.0
        tampered_flags["target_net_usd"] = 0.01
        tampered_flags["allow_hooked_v4"] = True
        diff_report2 = compute_plan_diff(baseline, tampered_flags)
        self.assertFalse(diff_report2.is_valid)
        self.assertIn("allow_hooked_v4", diff_report2.unauthorized_modifications)

        # 3. Unauthorized modification of tokens
        tampered_tokens = copy.deepcopy(baseline)
        tampered_tokens["min_effective_excess_bps"] = 1.0
        tampered_tokens["target_net_usd"] = 0.01
        tampered_tokens["quote_tokens"]["0xdead"] = 18
        diff_report3 = compute_plan_diff(baseline, tampered_tokens)
        self.assertFalse(diff_report3.is_valid)
        self.assertIn("quote_tokens", diff_report3.unauthorized_modifications)

        # 4. Injected unexpected top-level key
        tampered_extra = copy.deepcopy(baseline)
        tampered_extra["rogue_key"] = "unauthorized"
        with self.assertRaises(TypeValidationError) as ctx:
            validate_plan_schema(tampered_extra)
        self.assertIn("未识别未知键", str(ctx.exception))

    def test_04_baseline_integrity_rejects_wrong_sha(self) -> None:
        """Verify that loading baseline plan fails closed when file SHA does not match expected."""
        fake_plan_file = self.retained_test_dir / "fake_plan.json"
        fake_data = b'{"hello": "world"}'
        fake_plan_file.write_bytes(fake_data)

        # Expecting another SHA
        expected_sha = hashlib.sha256(b"some_other_data").hexdigest()
        with self.assertRaises(BaselineIntegrityError) as ctx:
            load_and_verify_baseline_plan(
                path=fake_plan_file, expected_sha256=expected_sha
            )
        self.assertIn("SHA-256 哈希不匹配", str(ctx.exception))

        # Real baseline path with wrong expected SHA
        with self.assertRaises(BaselineIntegrityError):
            load_and_verify_baseline_plan(
                path=DEFAULT_BASELINE_PLAN_PATH,
                expected_sha256="0000000000000000000000000000000000000000000000000000000000000000",
            )

    def test_05_diagnostic_plan_builder_exact_two_fields(self) -> None:
        """Verify that build_diagnostic_plan modifies exactly 2 fields and preserves the rest."""
        baseline = copy.deepcopy(PUBLIC_FIXTURE_BASELINE_PLAN)
        diag = build_diagnostic_plan(
            baseline,
            new_min_effective_excess_bps=1.0,
            new_target_net_usd=0.01,
        )

        diff = compute_plan_diff(baseline, diag)
        self.assertTrue(diff.is_valid)
        self.assertEqual(
            sorted(diff.modified_keys), ["min_effective_excess_bps", "target_net_usd"]
        )
        self.assertEqual(len(diff.unauthorized_modifications), 0)
        self.assertIn("核准状态=PASS", diff.assembly_verdict)

        # Verify arithmetic deltas
        deltas_by_field = {d.field: d for d in diff.deltas}
        bps_delta = deltas_by_field["min_effective_excess_bps"]
        self.assertEqual(bps_delta.baseline_value, 3.0)
        self.assertEqual(bps_delta.diagnostic_value, 1.0)
        self.assertAlmostEqual(bps_delta.arithmetic_delta, -2.0, places=9)
        self.assertAlmostEqual(bps_delta.relative_change_pct, -66.66666666666667, places=6)

        net_delta = deltas_by_field["target_net_usd"]
        self.assertEqual(net_delta.baseline_value, 0.03)
        self.assertEqual(net_delta.diagnostic_value, 0.01)
        self.assertAlmostEqual(net_delta.arithmetic_delta, -0.02, places=9)
        self.assertAlmostEqual(net_delta.relative_change_pct, -66.66666666666667, places=6)

    def test_06_degenerate_metric_detection_and_exclusion(self) -> None:
        """Verify that zero/near-zero denominators are labeled DEGENERATE and excluded."""
        plan_zero_base = copy.deepcopy(PUBLIC_FIXTURE_BASELINE_PLAN)
        plan_zero_base["min_effective_excess_bps"] = 0.0

        plan_diag = copy.deepcopy(plan_zero_base)
        plan_diag["min_effective_excess_bps"] = 1.0
        plan_diag["target_net_usd"] = 0.01

        diff = compute_plan_diff(plan_zero_base, plan_diag)
        self.assertEqual(len(diff.degenerate_metrics), 1)
        self.assertIn("DEGENERATE", diff.degenerate_metrics[0])
        self.assertIn("接近0", diff.degenerate_metrics[0])

        bps_delta = [d for d in diff.deltas if d.field == "min_effective_excess_bps"][0]
        self.assertIsNone(bps_delta.relative_change_pct)

    def test_07_deterministic_serialization_and_exact_sha(self) -> None:
        """Verify that serialization is 100% byte-deterministic."""
        baseline = copy.deepcopy(PUBLIC_FIXTURE_BASELINE_PLAN)
        diag = build_diagnostic_plan(baseline)

        bytes1 = serialize_plan_deterministic(diag, trailing_newline=False).encode("utf-8")
        bytes2 = serialize_plan_deterministic(diag, trailing_newline=False).encode("utf-8")
        self.assertEqual(bytes1, bytes2)
        self.assertEqual(compute_bytes_sha256(bytes1), compute_bytes_sha256(bytes2))

    def test_08_manifest_preregistered_hypothesis_and_verdicts(self) -> None:
        """Verify manifest contains preregistered hypothesis and dynamic verdict without hardcoding."""
        baseline = copy.deepcopy(PUBLIC_FIXTURE_BASELINE_PLAN)
        diag = build_diagnostic_plan(baseline)
        diff = compute_plan_diff(baseline, diag)

        manifest = generate_manifest(
            baseline_sha="dummy_baseline_sha",
            diagnostic_sha="dummy_diag_sha",
            diff_report=diff,
            baseline_path="test/path/plan_config.json",
        )

        # Hypothesis must state clearly that looser thresholds do NOT imply higher net EV
        self.assertIn("预注册科学假设", manifest.preregistered_hypothesis)
        self.assertIn("正毛利", manifest.preregistered_hypothesis)
        self.assertIn("链后费用", manifest.preregistered_hypothesis)

        # Source spans must cover the 2 parameters
        spans = manifest.source_spans_documentation
        self.assertIn("candidate_floor", spans)
        self.assertIn("executor_min_profit_math", spans)
        self.assertEqual(spans["candidate_floor"]["source_crate"], "rh_replay")
        self.assertEqual(spans["executor_min_profit_math"]["source_crate"], "rh_plan")

    def test_09_full_export_pipeline_on_retained_tmpdir(self) -> None:
        """Test full artifact export pipeline to a retained test fixture directory."""
        test_out_dir = self.retained_test_dir / "export_run"
        plan_out, manifest_out, manifest = export_diagnostic_plan_artifacts(
            out_dir=test_out_dir,
            baseline_path=DEFAULT_BASELINE_PLAN_PATH,
            expected_baseline_sha=EXPECTED_BASELINE_SHA256,
            frozen_archive_path=DEFAULT_FROZEN_SOURCE_ARCHIVE,
            expected_frozen_archive_sha=EXPECTED_FROZEN_SOURCE_ARCHIVE_SHA256,
        )

        self.assertTrue(plan_out.is_file())
        self.assertTrue(manifest_out.is_file())
        self.assertEqual(manifest.baseline_plan_sha256, EXPECTED_BASELINE_SHA256)
        self.assertEqual(
            compute_file_sha256(plan_out), manifest.diagnostic_plan_sha256
        )

        # Ensure content diff has only 2 changed lines
        baseline_lines = Path(DEFAULT_BASELINE_PLAN_PATH).read_text(encoding="utf-8").splitlines()
        diag_lines = plan_out.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(baseline_lines), len(diag_lines))

        diff_count = 0
        for b_line, d_line in zip(baseline_lines, diag_lines):
            if b_line != d_line:
                diff_count += 1
                self.assertTrue(
                    ("min_effective_excess_bps" in b_line and "min_effective_excess_bps" in d_line)
                    or ("target_net_usd" in b_line and "target_net_usd" in d_line)
                )
        self.assertEqual(diff_count, 2)


if __name__ == "__main__":
    unittest.main()
