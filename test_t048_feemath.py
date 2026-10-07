#!/usr/bin/env python3
"""
Unit tests for T048 fee math and rounding contract analysis.
"""

from __future__ import annotations

import os
import sys
import unittest

# Ensure tools package is importable
repo_root = os.path.abspath(os.path.dirname(__file__))
if repo_root not in sys.path:
    sys.path.insert(0, repo_root)

from tools.chain_census.t048_feemath import (
    PIPS_DENOMINATOR,
    Q96,
    compute_swap_step,
    execute_caller_step,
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
        # amount_remaining is plentiful
        amount_rem = 10**24
        _, amount_in_used_1, _, fee_amount_1 = compute_swap_step(
            price_current, target, liquidity, amount_rem, fee_pips, True
        )
        # amount_in_to_target without fee
        net_in = get_amount0_delta(target, price_current, liquidity, True)
        self.assertEqual(amount_in_used_1, net_in + fee_amount_1)
        self.assertGreater(fee_amount_1, 0)

        # Branch 2: Target not reached
        # amount_remaining is small
        amount_rem_small = 10000
        _, amount_in_used_2, _, fee_amount_2 = compute_swap_step(
            price_current, target, liquidity, amount_rem_small, fee_pips, True
        )
        self.assertEqual(amount_in_used_2, amount_rem_small)
        # fee is part of amount_rem_small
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

    def test_disallowed_fees(self):
        """Task 2: Fee >= 1_000_000 must be rejected."""
        price_current = Q96
        target = (Q96 * 95) // 100
        liquidity = 10_000_000 * 10**18

        with self.assertRaises(ValueError):
            compute_swap_step(price_current, target, liquidity, 1000, 1_000_000, True)

        with self.assertRaises(ValueError):
            compute_swap_step(price_current, target, liquidity, 1000, 1_000_001, True)

    def test_census_report_generation(self):
        """Task 4: Run census report and verify no degeneration and dynamic verdicts."""
        report = run_census()
        self.assertIn("canonical_summary", report)
        summary = report["canonical_summary"]
        self.assertFalse(summary["is_degenerate"])
        self.assertEqual(summary["n_total"], summary["n_conserved"])
        self.assertIn("VERIFIED_CONSERVED", summary["verdict"])
        # Ensure numbers and deltas are present in text, not bare adjectives
        self.assertIn("0", summary["verdict"])


if __name__ == "__main__":
    unittest.main()
