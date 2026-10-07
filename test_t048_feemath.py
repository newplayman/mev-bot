#!/usr/bin/env python3
"""
Unit tests for T048 fee math and rounding contract analysis.
"""

from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

# Ensure tools package is importable
repo_root = os.path.abspath(os.path.dirname(__file__))
if repo_root not in sys.path:
    sys.path.insert(0, repo_root)

from tools.chain_census.t048_feemath import (
    PIPS_DENOMINATOR,
    Q96,
    U256_MAX,
    OutOfDomainInputError,
    RustUnderflowUnknownError,
    compute_swap_step,
    execute_caller_step,
    extract_source_metrics,
    get_amount0_delta,
    get_amount1_delta,
    get_next_sqrt_price_from_input,
    run_census,
    verify_source_integrity,
)


class TestT048FeeMath(unittest.TestCase):
    def test_source_sha256_integrity(self):
        """Task 1: Verify actual source file SHA256 against recorded anchors."""
        integrity = verify_source_integrity()
        for name, info in integrity.items():
            self.assertTrue(info["exists"], f"Source file {name} must exist at {info['path']}")
            self.assertEqual(
                info["actual_sha256"],
                info["expected_sha256"],
                f"SHA256 mismatch for {name}: expected {info['expected_sha256']}, got {info['actual_sha256']}",
            )

    def test_source_metrics_dynamic_extraction(self):
        """Task 1 & Task 4: Extract actual source branches, arity, line fragments dynamically."""
        metrics = extract_source_metrics()
        self.assertEqual(metrics["extraction_mode"], "MEASURED_SOURCE_EXTRACTION")

        # swapmath.rs
        swap_info = metrics["swapmath"]
        self.assertEqual(swap_info["return_branches_count"], 2)
        self.assertEqual(swap_info["return_tuple_arity"], 4)
        self.assertTrue(swap_info["has_target_reached_branch"])
        self.assertTrue(swap_info["has_target_not_reached_branch"])
        self.assertEqual(swap_info["compute_swap_step_line_range"], [102, 154])

        # local_quote.rs
        local_info = metrics["local_quote"]
        self.assertEqual(local_info["fee_amount_post_binding_references"], 0)
        self.assertEqual(local_info["caller_binding_line"], 345)
        self.assertEqual(local_info["negative_liquidity_branches"], 1)
        self.assertEqual(local_info["zero_liquidity_branches"], 1)
        self.assertEqual(local_info["no_progress_guards"], 1)

        # tri_quote.rs
        tri_info = metrics["tri_quote"]
        self.assertEqual(tri_info["zero_amount_out_checks"], 1)

    def test_fee_conservation_canonical(self):
        """Task 2: Fee-in-total conservation in canonical caller mode (rem -= amount_in_used)."""
        fee_values = [0, 100, 3000, 999999]
        price_current = Q96
        target_down = (Q96 * 90) // 100
        target_up = (Q96 * 110) // 100
        liquidity = 50_000_000 * 10**18

        for fee in fee_values:
            for zfo, target in [(True, target_down), (False, target_up)]:
                if zfo:
                    needed_net = get_amount0_delta(target, price_current, liquidity, True)
                else:
                    needed_net = get_amount1_delta(price_current, target, liquidity, True)
                den = PIPS_DENOMINATOR - fee
                amount_large = (needed_net * PIPS_DENOMINATOR) // den + 1_000_000

                # Target Reached case
                res_reached = execute_caller_step(
                    price_current, target, liquidity, amount_large, fee, zfo, "CANONICAL"
                )
                self.assertTrue(res_reached.target_reached)
                self.assertEqual(
                    res_reached.conservation_delta,
                    0,
                    f"Conservation delta must be 0, got {res_reached.conservation_delta} for fee {fee}",
                )
                self.assertTrue(res_reached.is_conserved)

                # Target Not Reached case
                res_not_reached = execute_caller_step(
                    price_current, target, liquidity, 1000, fee, zfo, "CANONICAL"
                )
                self.assertFalse(res_not_reached.target_reached)
                self.assertEqual(
                    res_not_reached.conservation_delta,
                    0,
                    f"Conservation delta must be 0, got {res_not_reached.conservation_delta} for fee {fee}",
                )
                self.assertTrue(res_not_reached.is_conserved)

    def test_amount_in_used_includes_fee(self):
        """Task 1 & 2: Prove amount_in_used explicitly includes fee in both branches."""
        price_current = Q96
        target = (Q96 * 95) // 100
        liquidity = 10_000_000 * 10**18
        fee_pips = 3000

        # Branch 1: Target reached
        amount_rem = 10**24
        _, amount_in_used_1, _, fee_amount_1 = compute_swap_step(
            price_current, target, liquidity, amount_rem, fee_pips, True
        )
        net_in = get_amount0_delta(target, price_current, liquidity, True)
        self.assertEqual(amount_in_used_1, net_in + fee_amount_1)
        self.assertGreater(fee_amount_1, 0)

        # Branch 2: Target not reached
        amount_rem_small = 10000
        _, amount_in_used_2, _, fee_amount_2 = compute_swap_step(
            price_current, target, liquidity, amount_rem_small, fee_pips, True
        )
        self.assertEqual(amount_in_used_2, amount_rem_small)
        self.assertGreater(fee_amount_2, 0)
        self.assertLess(fee_amount_2, amount_rem_small)

    def test_divergent_implementations_double_charged_and_omitted(self):
        """Task 3: Test divergent implementation fees double-charged and omitted."""
        price_current = Q96
        target = (Q96 * 95) // 100
        liquidity = 10_000_000 * 10**18
        fee_pips = 3000
        amount_rem = 10**24

        # Canonical: delta == 0
        canonical = execute_caller_step(
            price_current, target, liquidity, amount_rem, fee_pips, True, "CANONICAL"
        )
        self.assertEqual(canonical.conservation_delta, 0)

        # Double charged: delta > 0 (excess ledger reduction)
        double = execute_caller_step(
            price_current, target, liquidity, amount_rem, fee_pips, True, "DOUBLE_CHARGED"
        )
        self.assertNotEqual(double.conservation_delta, 0)
        self.assertEqual(double.conservation_delta, double.fee_amount)

        # Omitted fee: delta != 0
        omitted = execute_caller_step(
            price_current, target, liquidity, amount_rem, fee_pips, True, "OMITTED_FEE"
        )
        self.assertNotEqual(omitted.conservation_delta, 0)
        self.assertEqual(omitted.conservation_delta, -omitted.fee_amount)

    def test_exact_1m_fee_boundary_behavior(self):
        """Task 2 & PRIMARY rejection 1: Source-faithful exact 1m boundary."""
        price_current = Q96
        target_different = (Q96 * 95) // 100
        liquidity = 10_000_000 * 10**18
        amount_rem = 5000

        # Subcase 1: targetin > 0
        # amount_remaining_less_fee = 0 < amount_in_to_target -> Branch 2
        # Consumes all amount_remaining as fee, produces 0 amount_out
        next_p, in_used, out, fee = compute_swap_step(
            price_current, target_different, liquidity, amount_rem, 1_000_000, True
        )
        self.assertEqual(out, 0)
        self.assertEqual(in_used, amount_rem)
        self.assertEqual(fee, amount_rem)
        self.assertEqual(next_p, price_current)

        caller_res = execute_caller_step(
            price_current, target_different, liquidity, amount_rem, 1_000_000, True, "CANONICAL"
        )
        self.assertEqual(caller_res.tri_quote_error, "ZERO_AMOUNT_OUT")

        # Subcase 2: targetin == 0 (current price == target price)
        # amount_remaining_less_fee = 0 >= 0 -> Branch 1
        # num = 0 -> fee_amount = 0 (avoids den=0 division), in_used = 0, out = 0
        next_p0, in_used0, out0, fee0 = compute_swap_step(
            price_current, price_current, liquidity, amount_rem, 1_000_000, True
        )
        self.assertEqual(out0, 0)
        self.assertEqual(in_used0, 0)
        self.assertEqual(fee0, 0)
        self.assertEqual(next_p0, price_current)

    def test_fee_greater_than_1m_underflow(self):
        """Task 2 & PRIMARY rejection 1: fee > 1m causes Rust u64 underflow."""
        price_current = Q96
        target = (Q96 * 95) // 100
        liquidity = 10_000_000 * 10**18

        with self.assertRaises(RustUnderflowUnknownError):
            compute_swap_step(price_current, target, liquidity, 1000, 1_000_001, True)

        with self.assertRaises(RustUnderflowUnknownError):
            compute_swap_step(price_current, target, liquidity, 1000, 2_000_000, True)

    def test_malicious_and_out_of_domain_inputs(self):
        """PRIMARY rejection 4: Test bool as int, negative values, and U256 overflow."""
        price = Q96
        target = (Q96 * 95) // 100
        liquidity = 10_000_000 * 10**18

        # Bool as int
        with self.assertRaises(OutOfDomainInputError):
            compute_swap_step(price, target, liquidity, 1000, True, True)  # type: ignore

        with self.assertRaises(OutOfDomainInputError):
            compute_swap_step(price, target, liquidity, False, 3000, True)  # type: ignore

        # Negative numbers
        with self.assertRaises(OutOfDomainInputError):
            compute_swap_step(price, target, liquidity, 1000, -1, True)

        with self.assertRaises(OutOfDomainInputError):
            compute_swap_step(price, target, liquidity, -500, 3000, True)

        # Exceeds U256_MAX
        with self.assertRaises(OutOfDomainInputError):
            compute_swap_step(price, target, liquidity, U256_MAX + 1, 3000, True)

    def test_fail_closed_on_integrity_error(self):
        """PRIMARY rejection 2: Fail closed if SHA mismatch occurs."""
        fake_integrity = {
            "swapmath.rs": {
                "path": "/fake/path",
                "exists": True,
                "actual_sha256": "bad_sha",
                "expected_sha256": "good_sha",
                "sha_matches": False,
            }
        }
        with patch("tools.chain_census.t048_feemath.verify_source_integrity", return_value=fake_integrity):
            report = run_census()
            self.assertEqual(report["status"], "INTEGRITY_FAIL_CLOSED")
            self.assertIn("INTEGRITY_CHECK_FAILED", report["canonical_summary"]["verdict"])
            self.assertTrue(report["canonical_summary"]["is_degenerate"])

    def test_census_report_generation(self):
        """Task 4: Run census report and verify no degeneration and dynamic verdicts."""
        report = run_census()
        self.assertEqual(report["status"], "SUCCESS")
        self.assertIn("canonical_summary", report)
        summary = report["canonical_summary"]
        self.assertFalse(summary["is_degenerate"])
        self.assertEqual(summary["n_total"], summary["n_conserved"])
        self.assertIn("MODEL_VERIFIED_ON_FINITE_FIXTURES", summary["verdict"])
        self.assertIn("0", summary["verdict"])

        # Boundary summary check
        self.assertIn("boundary_summary", report)
        b_summary = report["boundary_summary"]
        self.assertEqual(b_summary["n_total"], b_summary["n_passed"])
        self.assertIn("BOUNDARY_TESTS_EVALUATED", b_summary["verdict"])


if __name__ == "__main__":
    unittest.main()
