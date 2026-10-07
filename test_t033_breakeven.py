#!/usr/bin/env python3
"""
Unit and integration tests for tools/chain_census/t033_breakeven.py.

Tests cover:
1. raw integer and boolean rejection
2. negative / zero cash boundary conditions
3. exact Fraction roots and slope-zero degeneracy classification
4. independent WETH vs ETH variables (three independent prices)
5. unknown unobserved cash handling (non-loss maker tagging)
6. no raw-token unit aggregation
7. end-to-end analysis pipeline with injected fixtures
"""

import json
import os
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

# Add project root
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from tools.chain_census.t033_breakeven import (
    USDG_DECIMALS,
    WETH_DECIMALS,
    ETH_GAS_DECIMALS,
    USDG_SCALE,
    WETH_SCALE,
    GAS_SCALE,
    USDG_TOKEN,
    WETH_TOKEN,
    MEASURED_WINDOW_SECONDS,
    LinearBreakEvenForm,
    compute_rates,
    compute_symbolic_cash_value,
    solve_conditional_break_even,
    validate_non_negative_integer,
    validate_strict_integer,
    analyze_breakeven,
)


class TestT033BreakEven(unittest.TestCase):

    def test_strict_integer_and_bool_rejection(self):
        """1. Raw integer and bool rejection."""
        # Valid integer
        self.assertEqual(validate_strict_integer(100, "val"), 100)
        self.assertEqual(validate_strict_integer(0, "val"), 0)

        # Boolean rejection (Python bool is subclass of int)
        with self.assertRaises(TypeError):
            validate_strict_integer(True, "bool_val")
        with self.assertRaises(TypeError):
            validate_strict_integer(False, "bool_val")

        # Float rejection
        with self.assertRaises(TypeError):
            validate_strict_integer(100.5, "float_val")
        with self.assertRaises(TypeError):
            validate_strict_integer(0.0, "float_val")

        # String / None rejection
        with self.assertRaises(TypeError):
            validate_strict_integer("100", "str_val")
        with self.assertRaises(TypeError):
            validate_strict_integer(None, "none_val")

    def test_negative_cash_rejection(self):
        """2. Negative cash rejection in validation."""
        self.assertEqual(validate_non_negative_integer(0, "cash"), 0)
        self.assertEqual(validate_non_negative_integer(500, "cash"), 500)

        with self.assertRaises(ValueError):
            validate_non_negative_integer(-1, "negative_cash")
        with self.assertRaises(ValueError):
            validate_non_negative_integer(-9999999, "negative_cash")

    def test_exact_fraction_roots_and_degeneracy(self):
        """3. Exact Fraction roots without float errors and degeneracy classes."""
        # Case A: Finite positive root
        # USDG_raw = 4000000 (4 USDG)
        # WETH_raw = 0
        # Gas_wei = 2000000000000000000 (2 ETH)
        # S = (0 - 2e18)/1e18 = -2 ETH
        # C = 4 USD
        # Root = -C / S = -4 / (-2) = 2 USD/ETH
        form_pos = solve_conditional_break_even(
            usdg_raw=4000000,
            weth_raw=0,
            gas_wei=2000000000000000000,
            sample_n=10,
        )
        self.assertEqual(form_pos.root_eth_usd, Fraction(2, 1))
        self.assertEqual(form_pos.root_classification, "FINITE_POSITIVE_ROOT")
        self.assertFalse(form_pos.is_degenerate)

        # Evaluate at ETH = 2: exactly 0
        self.assertEqual(form_pos.evaluate_at(2), Fraction(0, 1))
        # At ETH = 1 (< P*): net cash = 4 - 2*1 = 2 > 0
        self.assertEqual(form_pos.evaluate_at(1), Fraction(2, 1))
        # At ETH = 3 (> P*): net cash = 4 - 2*3 = -2 < 0
        self.assertEqual(form_pos.evaluate_at(3), Fraction(-2, 1))

        # Case B: Negative root (unphysical)
        # USDG_raw = 4000000 (4 USDG)
        # WETH_raw = 3000000000000000000 (3 ETH)
        # Gas_wei = 1000000000000000000 (1 ETH)
        # S = +2 ETH
        # Root = -4 / 2 = -2 USD/ETH
        form_neg = solve_conditional_break_even(
            usdg_raw=4000000,
            weth_raw=3000000000000000000,
            gas_wei=1000000000000000000,
            sample_n=10,
        )
        self.assertEqual(form_neg.root_eth_usd, Fraction(-2, 1))
        self.assertEqual(form_neg.root_classification, "NEGATIVE_ROOT_UNPHYSICAL")

        # Case C: Zero root (C = 0, S != 0)
        form_zero = solve_conditional_break_even(
            usdg_raw=0,
            weth_raw=1000000000000000000,
            gas_wei=2000000000000000000,
            sample_n=10,
        )
        self.assertEqual(form_zero.root_eth_usd, Fraction(0, 1))
        self.assertEqual(form_zero.root_classification, "ZERO_ROOT")

        # Case D: Slope zero degeneracy (WETH == Gas)
        form_slope0 = solve_conditional_break_even(
            usdg_raw=1000000,
            weth_raw=1000000000000000000,
            gas_wei=1000000000000000000,
            sample_n=10,
        )
        self.assertTrue(form_slope0.is_slope_zero)
        self.assertIsNone(form_slope0.root_eth_usd)
        self.assertEqual(form_slope0.root_classification, "SLOPE_ZERO_ALWAYS_POSITIVE")
        self.assertTrue(form_slope0.is_degenerate)

        # Case E: Sample size n < 5 degeneracy
        form_deg_n = solve_conditional_break_even(
            usdg_raw=1000000,
            weth_raw=0,
            gas_wei=1000000000000000000,
            sample_n=4,
        )
        self.assertTrue(form_deg_n.is_degenerate)
        self.assertTrue(any("SAMPLE_SIZE_BELOW_THRESHOLD" in r for r in form_deg_n.degeneracy_reasons))

    def test_independent_weth_vs_eth(self):
        """4. Independent WETH vs ETH prices."""
        # 10 USDG, 1 WETH proxy, 1 ETH gas
        usdg_raw = 10 * USDG_SCALE
        weth_raw = 1 * WETH_SCALE
        gas_wei = 1 * GAS_SCALE

        # Scenario 1: Strict parity WETH = ETH = 2000, USDG = 1
        p_usdg_1 = Fraction(1, 1)
        p_weth_1 = Fraction(2000, 1)
        p_eth_1 = Fraction(2000, 1)
        val_parity = compute_symbolic_cash_value(
            usdg_raw, weth_raw, gas_wei, p_usdg_1, p_weth_1, p_eth_1
        )
        # 10 + 2000 - 2000 = 10
        self.assertEqual(val_parity, Fraction(10, 1))

        # Scenario 2: WETH proxy discount (redemption liability) WETH=1800, ETH=2000, USDG=1
        p_weth_discount = Fraction(1800, 1)
        val_discount = compute_symbolic_cash_value(
            usdg_raw, weth_raw, gas_wei, p_usdg_1, p_weth_discount, p_eth_1
        )
        # 10 + 1800 - 2000 = -190
        self.assertEqual(val_discount, Fraction(-190, 1))
        self.assertNotEqual(val_parity, val_discount)

        # Scenario 3: USDG depeg USDG = 0.98
        p_usdg_depeg = Fraction(98, 100)
        val_depeg = compute_symbolic_cash_value(
            usdg_raw, weth_raw, gas_wei, p_usdg_depeg, p_weth_1, p_eth_1
        )
        # 9.8 + 2000 - 2000 = 9.8
        self.assertEqual(val_depeg, Fraction(98, 10))

    def test_no_raw_token_unit_aggregation(self):
        """5. Prohibition of adding unlike token raw integers."""
        # USDG is 6 decimals, WETH is 18 decimals
        # 1 USDG = 1_000_000 raw
        # 1 WETH = 1_000_000_000_000_000_000 raw
        # Summing them raw makes no economic sense
        raw_usdg = 1_000_000
        raw_weth = 1_000_000_000_000_000_000

        # Form calculator requires separate inputs
        form = solve_conditional_break_even(raw_usdg, raw_weth, 0, sample_n=10)
        # C is in USD (1 USD)
        self.assertEqual(form.constant_c_usd, Fraction(1, 1))
        # S is in ETH (1 ETH)
        self.assertEqual(form.slope_s_eth, Fraction(1, 1))

    def test_e2e_pipeline_with_fixtures(self):
        """6. End-to-end pipeline with mock fixtures."""
        # In accordance with safe rules, create temporary directory under external TMPDIR if needed
        # Or using mkdtemp
        tmp_dir = Path(tempfile.mkdtemp(prefix="t033_test_"))
        
        spray_fixture = {
            "window_seconds": 7910.448097357,
            "actors": 10,
            "all_actor_rows": [
                {
                    "from": "0x1111111111111111111111111111111111111111",
                    "to": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "n": 100,
                    "strict_plain_n": 80,
                    "gas_wei": 500000000000000000,  # 0.5 ETH
                    "strict_plain_cash_by_token": {
                        USDG_TOKEN: 10000000,  # 10 USDG
                        WETH_TOKEN: 100000000000000000,  # 0.1 WETH
                    },
                },
                {
                    "from": "0x2222222222222222222222222222222222222222",
                    "to": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "n": 50,
                    "strict_plain_n": 10,
                    "gas_wei": 200000000000000000,  # 0.2 ETH
                    "strict_plain_cash_by_token": {
                        USDG_TOKEN: 2000000,  # 2 USDG
                        WETH_TOKEN: 0,
                    },
                },
                # 8 actors with no observed cash
                *[
                    {
                        "from": f"0x{i:040x}",
                        "to": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                        "n": 10,
                        "strict_plain_n": 0,
                        "gas_wei": 10000000000000000,
                        "strict_plain_cash_by_token": {},
                    }
                    for i in range(3, 11)
                ],
            ],
        }

        t019_fixture = {
            "sample_n": 90,
            "raw_cash_by_token": {
                USDG_TOKEN: 12000000,
                WETH_TOKEN: 100000000000000000,
            },
        }

        t016_fixture = {
            "sample_n": 5,
            "burn_raw": 1000000,
            "mint_raw": 900000,
            "exclusions": {"v4": 2},
        }

        spray_path = tmp_dir / "actual_spray.json"
        t019_path = tmp_dir / "t019.json"
        t016_path = tmp_dir / "t016.json"
        out_path = tmp_dir / "out"

        spray_path.write_text(json.dumps(spray_fixture))
        t019_path.write_text(json.dumps(t019_fixture))
        t016_path.write_text(json.dumps(t016_fixture))

        result = analyze_breakeven(
            actual_spray_path=spray_path,
            t019_path=t019_path,
            t016_path=t016_path,
            out_dir=out_path,
        )

        # Assert correct qualification
        self.assertEqual(result["metadata"]["qualified_cash_actors_count"], 2)
        self.assertEqual(result["metadata"]["unobserved_actors_count"], 8)
        self.assertTrue(result["cross_check_t019"]["is_exact_match"])

        # Check total cash & gas
        agg = result["aggregate_break_even"]
        self.assertEqual(agg["usdg_raw"], 12000000)
        self.assertEqual(agg["weth_raw"], 100000000000000000)
        self.assertEqual(agg["gas_wei"], 700000000000000000)

        # C = 12 USD, S = (0.1 - 0.7) = -0.6 ETH
        # Root = -12 / (-0.6) = 20 USD/ETH
        self.assertEqual(agg["constant_c_usd_float"], 12.0)
        self.assertEqual(agg["slope_s_eth_float"], -0.6)
        self.assertEqual(agg["root_eth_usd_float"], 20.0)

        # Verify artifacts exist
        self.assertTrue((out_path / "breakeven_surface.json").exists())
        self.assertTrue((out_path / "manifest_sha256.json").exists())

        # Verify unknown non-loss maker status
        self.assertEqual(
            result["exclusions_and_limitations"]["scope_all_4430_actors"],
            "NON_CASH_ACTORS_RETAINED_UNKNOWN_NEVER_ASSUMED_ZERO_OR_LOSS",
        )


if __name__ == "__main__":
    unittest.main()
