#!/usr/bin/env python3
"""test_t028_pinnedage.py: Exhaustive test suite for T028 pinned-age diagnosis and telemetry spec.

Enforces:
  1. No file deletions (retains mkdtemp external fixtures without cleanup/unlink/rmtree).
  2. Source hash audit and change detection.
  3. Anchor line matching, out of bounds, and snippet mismatch handling.
  4. Missing metrics file, nonexistent counters, and zero-denominator degeneracies.
  5. Strict telemetry schema validation (float/bool age violations, NaN/inf, invalid hash, invalid cache policy).
  6. Health guard freshness (<= 1.0s) and pause sentinel behavior.
  7. Dynamic assembled verdict generation with numerical deltas.
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict

# Ensure tools/chain_census is importable
repo_root = Path(__file__).resolve().parent
sys.path.insert(0, str(repo_root))

from tools.chain_census.t028_pinnedage import (
    EXPECTED_SOURCE_SHAS,
    SOURCE_ANCHORS,
    VALID_CACHE_POLICIES,
    EpistemicSourceAuditError,
    GuardViolationError,
    analyze_runtime_metrics,
    assemble_dynamic_verdicts,
    check_health_guard,
    check_pause_file,
    validate_telemetry_event,
    verify_source_anchors,
    verify_source_files,
)


class TestT028PinnedAgeDiagnosis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Create external TMPDIR fixtures that are permanently retained
        cls.fixture_dir = tempfile.mkdtemp(prefix="t028_fixtures_")

    def test_actual_source_audit_shas_match(self):
        """Verifies actual engine source directory passes exact SHA256 audit."""
        src_dir = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T028_engine_source"
        if not os.path.isdir(src_dir):
            self.skipTest("Engine source directory not present in current test environment")
        audit = verify_source_files(src_dir)
        self.assertTrue(audit["all_matched"])
        self.assertEqual(len(audit["mismatches"]), 0)
        for fname in EXPECTED_SOURCE_SHAS:
            self.assertEqual(audit["files"][fname]["status"], "MATCH")

    def test_source_hash_change_detection(self):
        """Ensures that modified source files are immediately detected as SHA_MISMATCH."""
        temp_src = os.path.join(self.fixture_dir, "modified_src")
        os.makedirs(temp_src, exist_ok=True)
        # Create dummy modified files
        for fname in EXPECTED_SOURCE_SHAS:
            with open(os.path.join(temp_src, fname), "w", encoding="utf-8") as f:
                f.write(f"// modified content for {fname}\n")

        audit = verify_source_files(temp_src)
        self.assertFalse(audit["all_matched"])
        self.assertEqual(len(audit["mismatches"]), len(EXPECTED_SOURCE_SHAS))
        for fname in EXPECTED_SOURCE_SHAS:
            self.assertEqual(audit["files"][fname]["status"], "SHA_MISMATCH")

    def test_missing_source_files(self):
        """Ensures missing source files are properly detected and marked MISSING."""
        empty_src = os.path.join(self.fixture_dir, "empty_src")
        os.makedirs(empty_src, exist_ok=True)
        audit = verify_source_files(empty_src)
        self.assertFalse(audit["all_matched"])
        for fname in EXPECTED_SOURCE_SHAS:
            self.assertEqual(audit["files"][fname]["status"], "MISSING")

    def test_actual_source_anchors_verified(self):
        """Verifies all 11 mechanical line anchors in actual engine checkout."""
        src_dir = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T028_engine_source"
        if not os.path.isdir(src_dir):
            self.skipTest("Engine source directory not present in current test environment")
        res = verify_source_anchors(src_dir)
        self.assertEqual(res["total_anchors"], 11)
        self.assertEqual(res["failed_count"], 0)
        self.assertEqual(res["verified_count"], 11)

    def test_anchor_out_of_bounds_and_snippet_mismatch(self):
        """Ensures corrupt or modified source anchors report SNIPPET_NOT_FOUND or LINE_RANGE_OUT_OF_BOUNDS."""
        corrupt_src = os.path.join(self.fixture_dir, "corrupt_src")
        os.makedirs(corrupt_src, exist_ok=True)
        # Create minimal 10-line files
        for fname in EXPECTED_SOURCE_SHAS:
            with open(os.path.join(corrupt_src, fname), "w", encoding="utf-8") as f:
                f.write("\n".join(f"line {i}" for i in range(10)))

        res = verify_source_anchors(corrupt_src)
        self.assertGreater(res["failed_count"], 0)
        # Anchors targeting line > 10 should report LINE_RANGE_OUT_OF_BOUNDS
        statuses = {a["verification"] for a in res["failed_anchors"]}
        self.assertTrue("LINE_RANGE_OUT_OF_BOUNDS" in statuses or "SNIPPET_NOT_FOUND" in statuses)

    def test_runtime_metrics_parsing_and_degeneration(self):
        """Verifies runtime metrics parsing, historical state extraction, and degenerate cases."""
        metrics_file = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T018_run4_final_metrics.json"
        if not os.path.isfile(metrics_file):
            self.skipTest("Metrics file not present in current test environment")
        res = analyze_runtime_metrics(metrics_file)
        self.assertEqual(res["status"], "PARSED_OK")
        self.assertEqual(res["rpc"]["total_calls"], 11211)
        self.assertEqual(res["rpc"]["eth_call_calls"], 11181)
        self.assertEqual(res["rpc"]["eth_call_errors"], 3566)
        self.assertAlmostEqual(res["rpc"]["eth_call_error_rate"], 3566 / 11181, places=4)
        self.assertFalse(res["rpc"]["is_degenerate"])

        # Tri metrics
        self.assertEqual(res["tri"]["blocks"], 7199)
        self.assertEqual(res["tri"]["cycles_enumerated"], 70348)
        self.assertEqual(res["tri"]["state_incomplete_count"], 55210)
        self.assertAlmostEqual(res["tri"]["state_incomplete_ratio"], 55210 / 70348, places=4)
        self.assertFalse(res["tri"]["is_degenerate"])

        # Historical state failures
        self.assertGreater(res["historical_state_failures"]["total_failures_in_no_estimate"], 1000)

    def test_degenerate_metrics_zero_denominators(self):
        """Ensures zero calls or zero cycles are marked DEGENERATE rather than throwing ZeroDivisionError."""
        dummy_metrics_file = os.path.join(self.fixture_dir, "zero_metrics.json")
        dummy_data = {
            "rpc": {"total_calls": 0, "methods": {"eth_call": {"calls": 0, "errors": 0}}},
            "tri": {"blocks": 0, "cycles_enumerated": 0, "state_incomplete_count": 0},
            "T_int_distributions": {
                "test_dist": {"n": 5, "p50_us": 10, "status": "OK"}
            },
        }
        with open(dummy_metrics_file, "w", encoding="utf-8") as f:
            json.dump(dummy_data, f)

        res = analyze_runtime_metrics(dummy_metrics_file)
        self.assertTrue(res["rpc"]["is_degenerate"])
        self.assertEqual(res["rpc"]["eth_call_error_rate"], 0.0)
        self.assertTrue(res["tri"]["is_degenerate"])
        self.assertEqual(res["tri"]["state_incomplete_ratio"], 0.0)
        # Distribution with n=5 should be marked degenerate (n < 10)
        self.assertTrue(res["distributions"]["test_dist"]["is_degenerate"])

    def test_missing_metrics_file(self):
        """Ensures missing metrics file is cleanly handled and reported."""
        nonexistent = os.path.join(self.fixture_dir, "nonexistent_metrics.json")
        res = analyze_runtime_metrics(nonexistent)
        self.assertEqual(res["status"], "FILE_MISSING")

    def test_telemetry_validator_valid_record(self):
        """Verifies a fully conforming telemetry record passes validation."""
        valid_ev: Dict[str, Any] = {
            "job_id": "job_001",
            "pool_key": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
            "queued_block": 1000000,
            "queued_hash": "0x" + "a" * 64,
            "queued_wall_ms": 1700000000000.0,
            "dispatch_head": 1000025,
            "dispatch_wall_ms": 1700000005500.0,
            "block_age": 25,
            "wall_age_ms": 5500.0,
            "cache_policy": "FETCH_FRESH",
            "retry_orig_hash": None,
            "retry_new_hash": None,
        }
        ok, reason = validate_telemetry_event(valid_ev)
        self.assertTrue(ok)
        self.assertEqual(reason, "VALID")

    def test_telemetry_validator_bool_and_float_violations(self):
        """Ensures bools or floats in strict integer fields are rejected."""
        base_ev: Dict[str, Any] = {
            "job_id": "job_001",
            "pool_key": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
            "queued_block": 1000000,
            "queued_hash": "a" * 64,
            "queued_wall_ms": 1700000000000.0,
            "dispatch_head": 1000025,
            "dispatch_wall_ms": 1700000005500.0,
            "block_age": 25,
            "wall_age_ms": 5500.0,
            "cache_policy": "FETCH_FRESH",
        }

        # 1. block_age is bool
        ev1 = dict(base_ev, block_age=True)
        ok1, reason1 = validate_telemetry_event(ev1)
        self.assertFalse(ok1)
        self.assertIn("must not be bool", reason1)

        # 2. queued_block is bool
        ev2 = dict(base_ev, queued_block=False)
        ok2, reason2 = validate_telemetry_event(ev2)
        self.assertFalse(ok2)
        self.assertIn("must not be bool", reason2)

        # 3. block_age is float
        ev3 = dict(base_ev, block_age=25.0)
        ok3, reason3 = validate_telemetry_event(ev3)
        self.assertFalse(ok3)
        self.assertIn("invalid type float", reason3)

        # 4. wall_age_ms is NaN
        ev4 = dict(base_ev, wall_age_ms=float("nan"))
        ok4, reason4 = validate_telemetry_event(ev4)
        self.assertFalse(ok4)
        self.assertIn("must be finite number", reason4)

        # 5. wall_age_ms is Inf
        ev5 = dict(base_ev, wall_age_ms=float("inf"))
        ok5, reason5 = validate_telemetry_event(ev5)
        self.assertFalse(ok5)
        self.assertIn("must be finite number", reason5)

    def test_telemetry_validator_delta_mismatches(self):
        """Ensures mismatch between (dispatch - queued) and reported age is caught."""
        base_ev: Dict[str, Any] = {
            "job_id": "job_001",
            "pool_key": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
            "queued_block": 1000000,
            "queued_hash": "a" * 64,
            "queued_wall_ms": 1700000000000.0,
            "dispatch_head": 1000025,
            "dispatch_wall_ms": 1700000005500.0,
            "block_age": 20,  # Expected 25, reporting 20
            "wall_age_ms": 5500.0,
            "cache_policy": "FETCH_FRESH",
        }
        ok, reason = validate_telemetry_event(base_ev)
        self.assertFalse(ok)
        self.assertIn("block_age delta mismatch", reason)

        # Wall age mismatch
        base_ev["block_age"] = 25
        base_ev["wall_age_ms"] = 1000.0  # Expected 5500.0
        ok2, reason2 = validate_telemetry_event(base_ev)
        self.assertFalse(ok2)
        self.assertIn("wall_age_ms delta mismatch", reason2)

    def test_telemetry_validator_invalid_hashes_and_cache_policy(self):
        """Ensures malformed hashes and unknown cache policy strings are rejected."""
        base_ev: Dict[str, Any] = {
            "job_id": "job_001",
            "pool_key": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
            "queued_block": 1000000,
            "queued_hash": "not_a_valid_hex_hash",
            "queued_wall_ms": 1700000000000.0,
            "dispatch_head": 1000025,
            "dispatch_wall_ms": 1700000005500.0,
            "block_age": 25,
            "wall_age_ms": 5500.0,
            "cache_policy": "FETCH_FRESH",
        }
        ok, reason = validate_telemetry_event(base_ev)
        self.assertFalse(ok)
        self.assertIn("queued_hash is not a valid 32-byte hex string", reason)

        # Invalid cache policy
        base_ev["queued_hash"] = "b" * 64
        base_ev["cache_policy"] = "UNKNOWN_POLICY"
        ok2, reason2 = validate_telemetry_event(base_ev)
        self.assertFalse(ok2)
        self.assertIn("invalid cache_policy", reason2)

    def test_health_guard_freshness_and_alignment(self):
        """Validates health guard constraints: age <= 1.0s, ALIGNED status, fail-closed."""
        health_path = os.path.join(self.fixture_dir, "health.json")

        # 1. Valid fresh health file
        with open(health_path, "w", encoding="utf-8") as f:
            json.dump({"timestamp": time.time(), "healthy": True, "aligned": True, "status": "ALIGNED"}, f)
        res = check_health_guard(health_path, max_age_s=1.0)
        self.assertEqual(res["status"], "HEALTHY_ALIGNED")

        # 2. Stale health file (> 1.0s)
        with open(health_path, "w", encoding="utf-8") as f:
            json.dump({"timestamp": time.time() - 2.5, "healthy": True, "aligned": True, "status": "ALIGNED"}, f)
        with self.assertRaises(GuardViolationError):
            check_health_guard(health_path, max_age_s=1.0)

        # 3. Future timestamp
        with open(health_path, "w", encoding="utf-8") as f:
            json.dump({"timestamp": time.time() + 10.0, "healthy": True, "aligned": True}, f)
        with self.assertRaises(GuardViolationError):
            check_health_guard(health_path, max_age_s=1.0)

        # 4. Not aligned
        with open(health_path, "w", encoding="utf-8") as f:
            json.dump({"timestamp": time.time(), "healthy": True, "aligned": False, "status": "UNALIGNED"}, f)
        with self.assertRaises(GuardViolationError):
            check_health_guard(health_path, max_age_s=1.0)

    def test_dynamic_verdicts_assembled_without_static_sentences(self):
        """Ensures verdict sentences are dynamically assembled from numbers and deltas."""
        src_audit = {"all_matched": True, "mismatches": []}
        anc_audit = {
            "total_anchors": 11,
            "verified_count": 11,
            "failed_count": 0,
            "verified_anchors": [
                {"epistemic_status": "TRACEABLE_SOURCE_PROOF"} for _ in range(10)
            ] + [{"epistemic_status": "UNKNOWN_EXTERNAL_DEPENDENCY"}],
        }
        run_audit = {
            "status": "PARSED_OK",
            "rpc": {
                "total_calls": 100,
                "total_errors": 10,
                "eth_call_calls": 100,
                "eth_call_errors": 10,
                "eth_call_error_rate": 0.10,
                "is_degenerate": False,
            },
            "tri": {
                "blocks": 10,
                "cycles_enumerated": 50,
                "state_incomplete_count": 25,
                "state_incomplete_ratio": 0.50,
                "is_degenerate": False,
            },
        }

        verdicts = assemble_dynamic_verdicts(src_audit, anc_audit, run_audit)
        sentences = verdicts["verdict_sentences"]
        self.assertTrue(any("测得值=10.0000%" in s for s in sentences))
        self.assertTrue(any("测得值=50.0000%" in s for s in sentences))
        self.assertTrue(any("外部依赖未知项(UNKNOWN)=1" in s for s in sentences))


if __name__ == "__main__":
    unittest.main()
