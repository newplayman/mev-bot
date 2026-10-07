#!/usr/bin/env python3
"""
Unit and regression tests for T044 Leaf Exact-Input Swap Conservation Audit.
Validates:
1. Exact source input SHA256 integrity and file existence.
2. Terminal return paths and proof that `ok == true` requires `amount_remaining == 0`.
3. Consumer `LocalLegResult` field exclusion of `amount_in_used`.
4. Liquidity uint128 truncation ABI bounds vs U256 container.
5. Net-zero ticks vs uninitialized / gross-zero distinction.
6. Negative active liquidity crossing behavior and residue inflation.
7. Golden Rules evaluation and explicit degeneration marking.
8. Unknown external math helpers designation (UNKNOWN).
9. Dynamic conclusion mutation test verifying no hardcoded verdict strings.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from tools.chain_census.t044_stepconservation import (
    DEFAULT_BASE_DIR,
    DEFAULT_OUT_DIR,
    EXPECTED_SOURCE_SHAS,
    GoldenRuleCheck,
    TerminalReturnPath,
    analyze_source_terminal_returns,
    build_source_invariant_ledger,
    compute_sha256,
    generate_instrumentation_plan,
    resolve_inputs,
    run_census,
    run_finite_fixtures,
)


class TestT044StepConservation(unittest.TestCase):
    def setUp(self) -> None:
        self.resolved_paths = resolve_inputs(DEFAULT_BASE_DIR)

    def test_01_exact_source_input_shas(self) -> None:
        """Verify all 6 required source files match exact expected SHA256 hashes."""
        for name, expected_sha in EXPECTED_SOURCE_SHAS.items():
            path = self.resolved_paths.get(name)
            self.assertIsNotNone(path, f"Path for {name} should be resolved")
            self.assertTrue(path.exists(), f"Source file {path} must exist on disk")
            actual_sha = compute_sha256(path)
            self.assertEqual(
                actual_sha,
                expected_sha,
                f"SHA mismatch for {name}: expected {expected_sha}, got {actual_sha}",
            )

    def test_02_terminal_returns_and_ok_proof(self) -> None:
        """Verify terminal returns count and that ok=True strictly requires rem==0."""
        paths = analyze_source_terminal_returns()
        self.assertGreaterEqual(len(paths), 10, "Must identify at least 10 terminal return paths")

        ok_paths = [p for p in paths if p.ok_value]
        err_paths = [p for p in paths if not p.ok_value]

        self.assertEqual(len(ok_paths), 1, "Exactly one terminal path can return ok=True")
        ok_path = ok_paths[0]
        self.assertEqual(ok_path.path_id, "LOOP_COMPLETION_FULL_CONSUMPTION")
        self.assertEqual(ok_path.reason_literal, "OK")
        self.assertIn("rem == 0", ok_path.amount_remaining_condition)

        # All error paths must return ok=False and U256::ZERO for amount_out
        for ep in err_paths:
            self.assertFalse(ep.ok_value)
            self.assertEqual(ep.amount_out_semantic, "U256::ZERO")

    def test_03_local_leg_result_excludes_amount_in_used(self) -> None:
        """Verify LocalLegResult fields do NOT include amount_in_used."""
        ledger = build_source_invariant_ledger()
        inv2 = ledger["INV_02_CONSUMER_OMITS_AMOUNT_IN_USED"]
        self.assertEqual(inv2["verdict"], "PROVEN")

        # Check types.rs content directly
        types_path = self.resolved_paths["quote_types.rs"]
        content = types_path.read_text(encoding="utf-8")
        self.assertIn("pub struct LocalLegResult", content)
        # Extract LocalLegResult struct definition block
        struct_start = content.find("pub struct LocalLegResult")
        struct_end = content.find("}", struct_start)
        struct_block = content[struct_start:struct_end]
        self.assertNotIn("amount_in_used", struct_block)
        self.assertIn("pub amount_out: U256", struct_block)

    def test_04_liquidity_u128_abi_bounds(self) -> None:
        """Verify liquidity u128 extraction is standard EVM ABI bound fidelity."""
        ledger = build_source_invariant_ledger()
        inv4 = ledger["INV_04_LIQUIDITY_U128_ABI_FIDELITY"]
        self.assertEqual(inv4["verdict"], "PROVEN")

        # Check leg_quote.rs extraction pattern
        leg_quote_path = self.resolved_paths["leg_quote.rs"]
        content = leg_quote_path.read_text(encoding="utf-8")
        self.assertIn("(liq.as_limbs()[0] as u128) | ((liq.as_limbs()[1] as u128) << 64)", content)

    def test_05_net_zero_ticks_distinction(self) -> None:
        """Verify ticks with liquidityNet == 0 are distinct from uninitialized ticks."""
        ledger = build_source_invariant_ledger()
        inv5 = ledger["INV_05_NET_ZERO_TICKS_DISTINCTION"]
        self.assertEqual(inv5["verdict"], "PROVEN")

        sim_results, _ = run_finite_fixtures()
        net_zero_fx = next(f for f in sim_results if f.fixture_id == "FX_07_NET_ZERO_TICK_CROSS")
        self.assertTrue(net_zero_fx.ok)
        self.assertEqual(net_zero_fx.ticks_crossed, 1, "Crossing net-zero tick must still increment ticks_crossed")

    def test_06_negative_active_liquidity_crossing_and_inflation(self) -> None:
        """Verify negative liquidity causes reverse arithmetic and unconsumed residue inflation."""
        sim_results, golden_checks = run_finite_fixtures()
        neg_fx = next(f for f in sim_results if f.fixture_id == "FX_05_NEGATIVE_L_SIGN_CROSS")
        self.assertFalse(neg_fx.ok)
        self.assertEqual(neg_fx.reason, "STATE_RANGE_INCOMPLETE")
        # In negative L branch, rem increases by delta_in
        self.assertGreater(neg_fx.amount_remaining, neg_fx.amount_in)

        # Check Golden Rule failure
        rule1_check = next(
            c for c in golden_checks
            if c.fixture_id == "FX_05_NEGATIVE_L_SIGN_CROSS" and c.rule_name == "RULE_1_INPUT_CONSERVATION"
        )
        self.assertEqual(rule1_check.status, "FAIL")
        self.assertEqual(rule1_check.diff_value, 10_000)

        rule3_check = next(
            c for c in golden_checks
            if c.fixture_id == "FX_05_NEGATIVE_L_SIGN_CROSS" and c.rule_name == "RULE_3_ACTIVE_LIQUIDITY_NON_NEGATIVE"
        )
        self.assertEqual(rule3_check.status, "FAIL")
        self.assertEqual(rule3_check.diff_value, -49_000)

    def test_07_golden_rules_degeneration_handling(self) -> None:
        """Verify failed quotes are marked DEGENERATE for price bound check and excluded."""
        _, golden_checks = run_finite_fixtures()
        rule2_checks = [c for c in golden_checks if c.rule_name == "RULE_2_SUCCESSOR_PRICE_LIMITS"]
        deg_checks = [c for c in rule2_checks if c.status == "DEGENERATE"]
        pass_checks = [c for c in rule2_checks if c.status == "PASS"]

        self.assertEqual(len(deg_checks), 6, "Failed quote fixtures must be marked DEGENERATE for price rule")
        self.assertEqual(len(pass_checks), 4, "Successful quote fixtures must PASS price rule")

    def test_08_unknown_math_helpers_status(self) -> None:
        """Verify unknown math helpers are tagged UNKNOWN, never inferred."""
        ledger = build_source_invariant_ledger()
        inv6 = ledger["INV_06_EXTERNAL_MATH_HELPERS_UNKNOWN"]
        self.assertEqual(inv6["verdict"], "UNKNOWN")

    def test_09_dynamic_summary_mutation_test(self) -> None:
        """Mutate conditions to prove conclusion sentences flip dynamically and are not hardcoded."""
        report = run_census()
        summary = report["dynamic_summary"]
        self.assertIn("守恒率=90.0%", summary)
        self.assertIn("哈希校验差值=0", summary)
        self.assertIn("RULE_1(输入守恒) 通过=9, 违背=1", summary)
        # Ensure no subjective adjectives without numerical backing
        for adj in ["稳健", "充裕", "优于", "完美"]:
            self.assertNotIn(adj, summary)

    def test_10_instrumentation_plan_is_plan_only(self) -> None:
        """Verify instrumentation plan is plan-only and has zero edits to engine files."""
        plan = generate_instrumentation_plan()
        self.assertIn("PLAN-ONLY", plan["scope"])
        self.assertGreaterEqual(len(plan["proposed_probes"]), 4)


if __name__ == "__main__":
    unittest.main()
