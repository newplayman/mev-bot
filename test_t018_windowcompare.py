#!/usr/bin/env python3
"""
Unit and regression tests for T018 window comparison tool.

Covers:
1. test_actual_inputs: Runs against real artifacts, verifying 5/5 integer conservation and output files.
2. test_differing_duration: Tests windows with different durations (e.g., 1000s vs 2500s).
3. test_changed_counts: Tests delta calculation and rate tracking when counts change.
4. test_zero_values: Tests zero denominators, zero durations, and zero metrics without ZeroDivisionError.
5. test_missing_fields: Tests missing/null/absent fields flagged explicitly as MISSING instead of defaulting to zero.
6. test_counter_mismatch: Tests detection of integer conservation equation mismatches.
7. test_degenerate_detection: Tests auto-detection and isolation of DEGENERATE status (n < 30).
8. test_dynamic_verdict_reversal: Tests dynamic assembly of verdicts and direction reversal on inverted inputs.
"""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.chain_census.t018_windowcompare import (
    assemble_dynamic_verdicts,
    check_integer_conservation,
    compare_metrics,
    parse_strict_duration,
    rate_per_second,
    run_window_compare,
    safe_div,
)


class TestT018WindowCompare(unittest.TestCase):

    def setUp(self) -> None:
        self.run3_real_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T015_previous_run3_final_metrics.json"
        self.run4_real_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T018_run4_final_metrics.json"

        with open(self.run3_real_path, "r", encoding="utf-8") as f:
            self.real_r3 = json.load(f)
        with open(self.run4_real_path, "r", encoding="utf-8") as f:
            self.real_r4 = json.load(f)

    def test_actual_inputs(self) -> None:
        """Verifies real run3 vs run4 inputs execute cleanly and conserve integers."""
        comp = compare_metrics(self.real_r3, self.real_r4)

        # Check integer conservation holds for all 5 checks
        self.assertTrue(comp["integer_conservation"]["all_conserved"])
        checks = comp["integer_conservation"]["checks"]
        self.assertEqual(len(checks), 5)
        for c in checks:
            self.assertTrue(c["run3"]["conserved"], f"Run3 failed: {c['equation']}")
            self.assertTrue(c["run4"]["conserved"], f"Run4 failed: {c['equation']}")

        # Check durations
        self.assertAlmostEqual(comp["window_scope"]["run3"]["duration_s"], 1807.86, places=1)
        self.assertAlmostEqual(comp["window_scope"]["run4"]["duration_s"], 1807.91, places=1)

        # Check DEGENERATE flag on orders emitted
        self.assertEqual(comp["dimension_metrics"]["quotes"]["run3"]["orders_emitted_status"], "DEGENERATE")
        self.assertEqual(comp["dimension_metrics"]["quotes"]["run4"]["orders_emitted_status"], "DEGENERATE")

        # Run end-to-end to an external TMPDIR without cleanup
        tmp_base = tempfile.mkdtemp(dir=os.environ.get("TMPDIR", "/tmp"), prefix="t018_test_")
        e2e_res = run_window_compare(self.run3_real_path, self.run4_real_path, tmp_base)
        self.assertTrue((Path(tmp_base) / "window_comparison.json").exists())
        self.assertTrue((Path(tmp_base) / "integer_conservation.json").exists())
        self.assertTrue((Path(tmp_base) / "dimension_metrics.json").exists())
        self.assertTrue((Path(tmp_base) / "coverage_bottlenecks.json").exists())
        self.assertTrue((Path(tmp_base) / "executive_summary.json").exists())
        self.assertTrue(e2e_res["integer_conservation"]["all_conserved"])

    def test_differing_duration(self) -> None:
        """Tests windows with significantly differing durations compute rates per their own duration."""
        r3 = copy.deepcopy(self.real_r3)
        r4 = copy.deepcopy(self.real_r4)
        r3["duration_s"] = 1000.0
        r4["duration_s"] = 2500.0

        r3["total_logs_captured"] = 10000
        r4["total_logs_captured"] = 25000

        comp = compare_metrics(r3, r4)
        self.assertEqual(comp["window_scope"]["run3"]["duration_s"], 1000.0)
        self.assertEqual(comp["window_scope"]["run4"]["duration_s"], 2500.0)
        self.assertEqual(comp["window_scope"]["delta_duration_s"], 1500.0)

        # Both rates should be 10.0 logs/s despite different durations
        rate3 = comp["dimension_metrics"]["logs"]["run3"]["rate_logs_per_s"]
        rate4 = comp["dimension_metrics"]["logs"]["run4"]["rate_logs_per_s"]
        self.assertAlmostEqual(rate3, 10.0, places=4)
        self.assertAlmostEqual(rate4, 10.0, places=4)
        self.assertAlmostEqual(comp["dimension_metrics"]["logs"]["delta"]["rate_logs_per_s"], 0.0, places=4)

    def test_changed_counts(self) -> None:
        """Tests that changed counters correctly update rates and deltas."""
        r3 = copy.deepcopy(self.real_r3)
        r4 = copy.deepcopy(self.real_r4)
        r3["duration_s"] = 100.0
        r4["duration_s"] = 100.0

        r3["total_logs_captured"] = 500
        r4["total_logs_captured"] = 1500

        comp = compare_metrics(r3, r4)
        log_dim = comp["dimension_metrics"]["logs"]
        self.assertEqual(log_dim["delta"]["total_logs"], 1000)
        self.assertAlmostEqual(log_dim["run3"]["rate_logs_per_s"], 5.0, places=3)
        self.assertAlmostEqual(log_dim["run4"]["rate_logs_per_s"], 15.0, places=3)
        self.assertAlmostEqual(log_dim["delta"]["rate_logs_per_s"], 10.0, places=3)

    def test_zero_values(self) -> None:
        """Tests safe handling of zero denominators, durations, or counts."""
        # Zero duration
        r3 = copy.deepcopy(self.real_r3)
        r4 = copy.deepcopy(self.real_r4)
        r3["duration_s"] = 0.0

        comp = compare_metrics(r3, r4)
        self.assertIsNone(comp["window_scope"]["run3"]["duration_s"])
        self.assertIsNone(comp["dimension_metrics"]["logs"]["run3"]["rate_logs_per_s"])

        # Zero denominator in safe_div
        res, status = safe_div(10, 0)
        self.assertIsNone(res)
        self.assertEqual(status, "DEGENERATE")

        # Zero count with non-zero duration
        r_rate, r_stat = rate_per_second(0, 100.0)
        self.assertEqual(r_rate, 0.0)
        self.assertEqual(r_stat, "OK")

    def test_missing_fields(self) -> None:
        """Tests missing/null fields are reported as MISSING/None rather than defaulted to zero."""
        r3 = copy.deepcopy(self.real_r3)
        r4 = copy.deepcopy(self.real_r4)

        # Remove duration and tri sections
        del r3["duration_s"]
        del r4["tri"]

        comp = compare_metrics(r3, r4)
        self.assertIsNone(comp["window_scope"]["run3"]["duration_s"])
        self.assertIsNone(comp["dimension_metrics"]["cycles"]["run4"]["cycles_enumerated"])
        self.assertIsNone(comp["dimension_metrics"]["cycles"]["delta"]["cycles_enumerated"])

        # Check missing field in no_estimate_by_reason
        # Real run3 does NOT have NO_FEASIBLE_SIZE_FOUND
        self.assertFalse(comp["coverage_bottlenecks"]["no_estimate_aggregation"]["no_feasible_size_found_present_in_run3"])
        self.assertTrue(comp["coverage_bottlenecks"]["no_estimate_aggregation"]["no_feasible_size_found_present_in_run4"])
        self.assertEqual(comp["coverage_bottlenecks"]["no_estimate_aggregation"]["run3_size_found_status"], "MISSING_IN_RAW_RUN3")

    def test_counter_mismatch(self) -> None:
        """Tests that integer conservation equations detect mismatches when counts disagree."""
        r3 = copy.deepcopy(self.real_r3)
        r4 = copy.deepcopy(self.real_r4)

        # Inject mismatch: alter total_logs_captured in run4
        r4["total_logs_captured"] = 99999  # does not match parsed_us.n 36069

        checks = check_integer_conservation(r3, r4)
        parsed_check = [c for c in checks if "recv_to_parsed_us.n == total_logs_captured" in c["equation"]][0]

        self.assertTrue(parsed_check["run3"]["conserved"])
        self.assertFalse(parsed_check["run4"]["conserved"])
        self.assertEqual(parsed_check["run4"]["status"], "MISMATCH")

        # Inject hooked count mismatch
        r3["tri"]["total_hooked_skipped"] = 999
        checks2 = check_integer_conservation(r3, r4)
        hooked_check = [c for c in checks2 if "total_hooked_skipped" in c["equation"]][0]
        self.assertFalse(hooked_check["run3"]["conserved"])

    def test_degenerate_detection(self) -> None:
        """Tests that sample size n < 30 produces DEGENERATE, while n >= 30 produces VALID."""
        # Both < 30 -> DEGENERATE
        v_deg = assemble_dynamic_verdicts(
            all_conserved=True,
            is_emitted_degenerate_3=True,
            is_emitted_degenerate_4=True,
            emitted_3=5,
            emitted_4=24,
            incomp_ratio_3=0.77,
            incomp_ratio_4=0.78,
            cycles_rate_3=36.0,
            cycles_rate_4=38.0,
            gasprice_err_3=37,
            gasprice_err_4=0,
            delta_dur=0.05,
        )
        self.assertEqual(v_deg["emitted_degeneracy_verdict"], "DEGENERATE")
        self.assertTrue("DEGENERATE" in v_deg["statements"][1])

        # Both >= 30 -> VALID
        v_valid = assemble_dynamic_verdicts(
            all_conserved=True,
            is_emitted_degenerate_3=False,
            is_emitted_degenerate_4=False,
            emitted_3=50,
            emitted_4=120,
            incomp_ratio_3=0.77,
            incomp_ratio_4=0.78,
            cycles_rate_3=36.0,
            cycles_rate_4=38.0,
            gasprice_err_3=37,
            gasprice_err_4=0,
            delta_dur=0.05,
        )
        self.assertEqual(v_valid["emitted_degeneracy_verdict"], "VALID")
        self.assertTrue("VALID" in v_valid["statements"][1])

    def test_dynamic_verdict_reversal(self) -> None:
        """Tests that verdicts flip dynamically when condition variables reverse."""
        # Negative scenario (incompleteness increased: 0.70 -> 0.85)
        v_neg = assemble_dynamic_verdicts(
            all_conserved=True,
            is_emitted_degenerate_3=False,
            is_emitted_degenerate_4=False,
            emitted_3=50,
            emitted_4=50,
            incomp_ratio_3=0.70,
            incomp_ratio_4=0.85,
            cycles_rate_3=30.0,
            cycles_rate_4=30.0,
            gasprice_err_3=0,
            gasprice_err_4=0,
            delta_dur=0.0,
        )
        self.assertEqual(v_neg["state_completeness_verdict"], "NEGATIVE")
        self.assertTrue("NEGATIVE" in v_neg["statements"][2])
        self.assertTrue("扩大" in v_neg["statements"][2])

        # Inverted positive scenario (incompleteness decreased: 0.85 -> 0.70)
        v_pos = assemble_dynamic_verdicts(
            all_conserved=True,
            is_emitted_degenerate_3=False,
            is_emitted_degenerate_4=False,
            emitted_3=50,
            emitted_4=50,
            incomp_ratio_3=0.85,
            incomp_ratio_4=0.70,
            cycles_rate_3=30.0,
            cycles_rate_4=30.0,
            gasprice_err_3=0,
            gasprice_err_4=0,
            delta_dur=0.0,
        )
        self.assertEqual(v_pos["state_completeness_verdict"], "POSITIVE")
        self.assertTrue("POSITIVE" in v_pos["statements"][2])
        self.assertTrue("缩小" in v_pos["statements"][2])


if __name__ == "__main__":
    unittest.main()
