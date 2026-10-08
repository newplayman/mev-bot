#!/usr/bin/env python3
"""Unit and Boundary Test Suite for T008w Baseline Attempt Cost Ledger.

Tests strict 6-field join, typed canonical requirements, hex-int gas consistency,
per-order dynamic ETH pricing, separation of Fee A and Fee B, Decimal precision,
guard cohort Decimal summation, alternate offset mutual separation, degeneracy detection,
and worker author verification.

Retains fixtures under external TMPDIR without unlink/rmtree cleanup.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from tools.chain_census.t008_baseline_attempt_cost_ledger import (
    DEFAULT_BASELINE_DIR,
    DEFAULT_GIT_REPO,
    DEFAULT_PLAN_CONFIG,
    KNOWN_EXECUTOR,
    SOURCE_9C_SHA,
    WETH_ADDRESS,
    USDG_ADDRESS,
    analyze_baseline_attempt_cost_ledger,
    compute_integer_quantiles,
    decode_arb_executed_log,
    decode_arb_skipped_log,
    decode_execute_arb_guarded,
    get_quote_asset_price_usd,
    load_jsonl,
    parse_decimal_price,
    parse_numeric_int,
    verify_git_source_shas,
)

# Use external TMPDIR without cleanup
EXTERNAL_TMPDIR_BASE = Path(os.environ.get("TMPDIR", "/tmp")) / "t008_attemptcost_fixtures"
EXTERNAL_TMPDIR_BASE.mkdir(parents=True, exist_ok=True)


class TestT008BaselineAttemptCostLedger(unittest.TestCase):
    """Test suite covering exact evaluation and defensive boundary handling."""

    @classmethod
    def setUpClass(cls) -> None:
        """Load gold baseline records for synthetic test case derivation."""
        cls.baseline_dir = DEFAULT_BASELINE_DIR
        cls.fillsim_path = cls.baseline_dir / "results" / "fillsim.jsonl"
        cls.tracegas_path = cls.baseline_dir / "results" / "tracegas.jsonl"
        cls.cands_path = (
            cls.baseline_dir / "results" / "block-final" / "diag" / "shadow_candidates.jsonl"
        )

        assert cls.fillsim_path.exists(), f"Missing gold fillsim {cls.fillsim_path}"
        assert cls.tracegas_path.exists(), f"Missing gold tracegas {cls.tracegas_path}"
        assert cls.cands_path.exists(), f"Missing gold cands {cls.cands_path}"

        cls.gold_sim = load_jsonl(cls.fillsim_path)
        cls.gold_trace = load_jsonl(cls.tracegas_path)
        cls.gold_cands = load_jsonl(cls.cands_path)

    def create_fixture_dir(
        self,
        sim_records: list[dict],
        trace_records: list[dict],
        cand_records: list[dict],
    ) -> Path:
        """Create a persisted fixture directory under external TMPDIR without deleting."""
        fixture_dir = Path(tempfile.mkdtemp(prefix="fixture_", dir=EXTERNAL_TMPDIR_BASE))
        res_dir = fixture_dir / "results"
        diag_dir = res_dir / "block-final" / "diag"
        diag_dir.mkdir(parents=True, exist_ok=True)

        with open(res_dir / "fillsim.jsonl", "w", encoding="utf-8") as f:
            for r in sim_records:
                f.write(json.dumps(r) + "\n")

        with open(res_dir / "tracegas.jsonl", "w", encoding="utf-8") as f:
            for r in trace_records:
                f.write(json.dumps(r) + "\n")

        with open(diag_dir / "shadow_candidates.jsonl", "w", encoding="utf-8") as f:
            for r in cand_records:
                f.write(json.dumps(r) + "\n")

        return fixture_dir

    def test_e2e_actual_dataset(self) -> None:
        """Verify full run on the real 52-plan baseline dataset matches exact expected values."""
        out_dir = Path(tempfile.mkdtemp(prefix="out_gold_", dir=EXTERNAL_TMPDIR_BASE))
        res = analyze_baseline_attempt_cost_ledger(
            baseline_dir=self.baseline_dir,
            out_dir=out_dir,
            plan_config_path=DEFAULT_PLAN_CONFIG,
            git_repo_path=DEFAULT_GIT_REPO,
        )

        # Author check
        self.assertEqual(res["author"], "worker")
        self.assertNotIn("primary", res["author"].lower())

        # Verdict
        self.assertEqual(res["verdict_summary"]["overall_status"], "PASS")
        self.assertTrue(res["verdict_summary"]["crit_104_rows"])
        self.assertTrue(res["verdict_summary"]["crit_71e_33s"])
        self.assertTrue(res["verdict_summary"]["crit_strict_join"])
        self.assertTrue(res["verdict_summary"]["crit_gas_totals_verified"])
        self.assertTrue(res["verdict_summary"]["crit_dual_price_scenario_exists"])
        self.assertEqual(res["verdict_summary"]["unknown_fail_rows"], 0)

        # Verified numbers for offset q1
        self.assertEqual(res["offset_q1"]["attempts_count"], 52)
        self.assertEqual(res["offset_q1"]["e_count"], 40)
        self.assertEqual(res["offset_q1"]["s_count"], 12)
        self.assertEqual(res["offset_q1"]["all_rootgas"]["sum"], 17260947)
        self.assertEqual(res["offset_q1"]["executed_rootgas"]["sum"], 16688792)
        self.assertEqual(res["offset_q1"]["guard_skipped_rootgas"]["sum"], 572155)

        # Verified numbers for offset q2
        self.assertEqual(res["offset_q2"]["attempts_count"], 52)
        self.assertEqual(res["offset_q2"]["e_count"], 31)
        self.assertEqual(res["offset_q2"]["s_count"], 21)
        self.assertEqual(res["offset_q2"]["all_rootgas"]["sum"], 14020714)
        self.assertEqual(res["offset_q2"]["executed_rootgas"]["sum"], 13012118)
        self.assertEqual(res["offset_q2"]["guard_skipped_rootgas"]["sum"], 1008596)

        # Overall technical workload (gas only)
        ov = res["overall_104"]
        self.assertEqual(ov["attempts_count"], 104)
        self.assertEqual(ov["e_count"], 71)
        self.assertEqual(ov["s_count"], 33)
        self.assertEqual(ov["all_rootgas"]["sum"], 31281661)
        self.assertEqual(ov["executed_rootgas"]["sum"], 29700910)
        self.assertEqual(ov["guard_skipped_rootgas"]["sum"], 1580751)
        self.assertAlmostEqual(ov["s_gas_proportion"], 0.0505, places=4)

        # Combined amounts are nonrealizable diagnostic, not strategy cash ledger
        comb = res["combined_diagnostic_nonrealizable"]
        self.assertEqual(comb["status"], "NONREALIZABLE_DIAGNOSTIC")
        self.assertEqual(comb["strategy_realizability"], "CANNOT_SUM_ACROSS_OFFSETS")

        # Degeneracy check: exact amount tiers have degeneracies and are marked
        exact_tiers = res["splits"]["size"]["exact_tiers"]
        self.assertTrue(exact_tiers["WETH_exact_9691695390481820"]["degenerate"])
        self.assertEqual(exact_tiers["WETH_exact_9691695390481820"]["sample_count"], 4)
        self.assertTrue(exact_tiers["WETH_exact_9693707547449010"]["degenerate"])
        self.assertEqual(exact_tiers["WETH_exact_9693707547449010"]["sample_count"], 2)

    def test_author_is_worker_not_primary(self) -> None:
        """Verify author is strictly worker and does not impersonate primary."""
        out_dir = Path(tempfile.mkdtemp(prefix="out_auth_", dir=EXTERNAL_TMPDIR_BASE))
        res = analyze_baseline_attempt_cost_ledger(self.baseline_dir, out_dir)
        self.assertEqual(res["author"], "worker")
        self.assertNotIn("primary", res["author"].lower())

    def test_per_order_different_eth_prices(self) -> None:
        """Verify each candidate order uses its explicit eth_price_usd_used dynamically."""
        sim = copy.deepcopy(self.gold_sim)
        trace = copy.deepcopy(self.gold_trace)
        cands = copy.deepcopy(self.gold_cands)

        # Locate candidate 1 and mutate its eth_price_usd_used to 3000.0
        cand1 = next(c for c in cands if c.get("candidate_seq") == 1 and c.get("record") == "plan_built")
        cand1["candidate_order"]["eth_price_usd_used"] = 3000.0

        fixture = self.create_fixture_dir(sim, trace, cands)
        out_dir = Path(tempfile.mkdtemp(prefix="out_price_", dir=EXTERNAL_TMPDIR_BASE))

        res = analyze_baseline_attempt_cost_ledger(fixture, out_dir)
        row0 = next(r for r in res["joined_rows"] if r["candidate_seq"] == 1)
        self.assertEqual(row0["eth_price_usd_used_dec"], "3000.0")

    def test_null_or_unknown_price_rejected(self) -> None:
        """Verify None, boolean, negative, zero, and unmapped token prices are strictly rejected."""
        with self.assertRaises(TypeError):
            parse_decimal_price(True)
        with self.assertRaises(TypeError):
            parse_decimal_price(False)
        with self.assertRaises(ValueError):
            parse_decimal_price(None)
        with self.assertRaises(ValueError):
            parse_decimal_price("0")
        with self.assertRaises(ValueError):
            parse_decimal_price("-100.5")
        with self.assertRaises(ValueError):
            parse_decimal_price("nan")

        # Unmapped quote asset denied fallback
        with self.assertRaises(ValueError) as ctx:
            get_quote_asset_price_usd("0x9999999999999999999999999999999999999999", {})
        self.assertIn("DENIED_FALLBACK", str(ctx.exception))

    def test_two_slots_not_cash_added(self) -> None:
        """Verify offsets q1 and q2 are separate strategy ledgers and not cash summed."""
        out_dir = Path(tempfile.mkdtemp(prefix="out_slots_", dir=EXTERNAL_TMPDIR_BASE))
        res = analyze_baseline_attempt_cost_ledger(self.baseline_dir, out_dir)

        # q1 and q2 have their own subtotals and fees
        self.assertIn("scenario_a_cand_fee", res["offset_q1"])
        self.assertIn("scenario_a_cand_fee", res["offset_q2"])

        # overall_104 does NOT have scenario_a_cand_fee directly (avoids cash sum)
        self.assertNotIn("scenario_a_cand_fee", res["overall_104"])
        self.assertEqual(
            res["overall_104"]["strategy_ledger_status"],
            "OFFSETS_Q1_AND_Q2_MUTUALLY_EXCLUSIVE_NOT_CASH_SUMMED",
        )

        # Combined amounts are in nonrealizable diagnostic
        self.assertEqual(
            res["combined_diagnostic_nonrealizable"]["status"],
            "NONREALIZABLE_DIAGNOSTIC",
        )

    def test_decimal_precision_and_guard_cohort_no_float_sum(self) -> None:
        """Verify all fees and gross use Decimal strings and guard cohort sums Decimals directly."""
        out_dir = Path(tempfile.mkdtemp(prefix="out_dec_", dir=EXTERNAL_TMPDIR_BASE))
        res = analyze_baseline_attempt_cost_ledger(self.baseline_dir, out_dir)

        # Output contains Decimal string fields
        q1 = res["offset_q1"]
        self.assertIsInstance(q1["scenario_a_cand_fee"]["all_attempts_usd_dec"], str)
        self.assertIsInstance(q1["conditional_gross_usd_dec"], str)

        # Guard cohort uses Decimal strings
        g0 = res["splits"]["guard_index"]["guard_0"]
        self.assertIsInstance(g0["scenario_a_cand_fee_usd_dec"], str)
        self.assertIsInstance(g0["scenario_b_order_fee_usd_dec"], str)

    def test_no_counterfactual_saving_claim_and_no_arbitrary_skip_gate(self) -> None:
        """Verify skip<10% is not a PASS gate and no counterfactual saving claims are made."""
        out_dir = Path(tempfile.mkdtemp(prefix="out_gate_", dir=EXTERNAL_TMPDIR_BASE))
        res = analyze_baseline_attempt_cost_ledger(self.baseline_dir, out_dir)

        # crit_skip_gas_fraction should not be in verdict criteria
        self.assertNotIn("crit_skip_gas_fraction", res["verdict_summary"])

        # Statements do not contain arbitrary 88.5492% counterfactual saving claim
        for stmt in res["verdict_summary"]["statements"].values():
            self.assertNotIn("88.5492%", stmt)
            self.assertNotIn("反事实节省了", stmt)

    def test_fee_a_and_fee_b_independent_no_fallback(self) -> None:
        """Verify Fee A and Fee B are strictly independent with no fallback guessing."""
        sim = copy.deepcopy(self.gold_sim)
        trace = copy.deepcopy(self.gold_trace)
        cands = copy.deepcopy(self.gold_cands)

        # Mutate candidate gas_price_wei to a distinct value
        cand1 = next(c for c in cands if c.get("candidate_seq") == 1 and c.get("record") == "plan_built")
        cand1["gas_price_wei"] = "99999000"

        fixture = self.create_fixture_dir(sim, trace, cands)
        out_dir = Path(tempfile.mkdtemp(prefix="out_fees_", dir=EXTERNAL_TMPDIR_BASE))

        res = analyze_baseline_attempt_cost_ledger(fixture, out_dir)
        row0 = next(r for r in res["joined_rows"] if r["candidate_seq"] == 1)
        self.assertEqual(row0["candidate_gas_price_wei"], 99999000)
        self.assertEqual(row0["order_gas_price_wei"], 20000000)  # Unaltered order price

    def test_mismatched_trace_identity(self) -> None:
        """Test mismatched trace identity: modifying trace call_data_sha256 fails join."""
        sim = copy.deepcopy(self.gold_sim)
        trace = copy.deepcopy(self.gold_trace)
        cands = copy.deepcopy(self.gold_cands)

        trace[0]["call_data_sha256"] = "0000000000000000000000000000000000000000000000000000000000000000"

        fixture = self.create_fixture_dir(sim, trace, cands)
        out_dir = Path(tempfile.mkdtemp(prefix="out_test_", dir=EXTERNAL_TMPDIR_BASE))

        res = analyze_baseline_attempt_cost_ledger(fixture, out_dir)
        self.assertEqual(res["verdict_summary"]["overall_status"], "FAIL")
        self.assertFalse(res["verdict_summary"]["crit_strict_join"])
        self.assertGreater(res["verdict_summary"]["unknown_fail_rows"], 0)

    def test_hex_int_conflict(self) -> None:
        """Test hex-int conflict: root_gas_used_raw hex does not match root_gas_used_int."""
        sim = copy.deepcopy(self.gold_sim)
        trace = copy.deepcopy(self.gold_trace)
        cands = copy.deepcopy(self.gold_cands)

        trace[0]["root_gas_used_int"] = trace[0]["root_gas_used_int"] + 999

        fixture = self.create_fixture_dir(sim, trace, cands)
        out_dir = Path(tempfile.mkdtemp(prefix="out_test_", dir=EXTERNAL_TMPDIR_BASE))

        res = analyze_baseline_attempt_cost_ledger(fixture, out_dir)
        self.assertEqual(res["verdict_summary"]["overall_status"], "FAIL")
        self.assertFalse(res["verdict_summary"]["crit_strict_join"])
        self.assertGreater(res["verdict_summary"]["unknown_fail_rows"], 0)

    def test_typed_canonical_false(self) -> None:
        """Test typed canonical false: require_canonical is False or non-bool fails check."""
        sim = copy.deepcopy(self.gold_sim)
        trace = copy.deepcopy(self.gold_trace)
        cands = copy.deepcopy(self.gold_cands)

        trace[0]["require_canonical"] = False

        fixture = self.create_fixture_dir(sim, trace, cands)
        out_dir = Path(tempfile.mkdtemp(prefix="out_test_", dir=EXTERNAL_TMPDIR_BASE))

        res = analyze_baseline_attempt_cost_ledger(fixture, out_dir)
        self.assertEqual(res["verdict_summary"]["overall_status"], "FAIL")
        self.assertFalse(res["verdict_summary"]["crit_strict_join"])
        self.assertGreater(res["verdict_summary"]["unknown_fail_rows"], 0)

    def test_zero_or_bool_gas_prices(self) -> None:
        """Test zero or boolean gas prices: reject booleans or non-positive gas prices."""
        with self.assertRaises(TypeError):
            parse_numeric_int(True)
        with self.assertRaises(TypeError):
            parse_numeric_int(False)

        sim = copy.deepcopy(self.gold_sim)
        trace = copy.deepcopy(self.gold_trace)
        cands = copy.deepcopy(self.gold_cands)

        for c in cands:
            if c.get("record") == "plan_built":
                c["gas_price_wei"] = "0"
                break

        fixture = self.create_fixture_dir(sim, trace, cands)
        out_dir = Path(tempfile.mkdtemp(prefix="out_test_", dir=EXTERNAL_TMPDIR_BASE))

        res = analyze_baseline_attempt_cost_ledger(fixture, out_dir)
        self.assertEqual(res["verdict_summary"]["overall_status"], "FAIL")
        self.assertFalse(res["verdict_summary"]["crit_strict_join"])
        self.assertGreater(res["verdict_summary"]["unknown_fail_rows"], 0)

    def test_unknown_profit_not_zero(self) -> None:
        """Test unknown fail row not zero: corrupted row records positive unknown_fail_rows."""
        sim = copy.deepcopy(self.gold_sim)
        trace = copy.deepcopy(self.gold_trace)
        cands = copy.deepcopy(self.gold_cands)

        sim[0]["calldata"] = "0x12345678"

        fixture = self.create_fixture_dir(sim, trace, cands)
        out_dir = Path(tempfile.mkdtemp(prefix="out_test_", dir=EXTERNAL_TMPDIR_BASE))

        res = analyze_baseline_attempt_cost_ledger(fixture, out_dir)
        self.assertGreater(res["verdict_summary"]["unknown_fail_rows"], 0)
        self.assertEqual(res["verdict_summary"]["overall_status"], "FAIL")

    def test_duplicate_conflict(self) -> None:
        """Test duplicate conflict: repeating an identical attempt row triggers duplicate failure."""
        sim = copy.deepcopy(self.gold_sim)
        sim[1] = copy.deepcopy(sim[0])
        trace = copy.deepcopy(self.gold_trace)
        trace[1] = copy.deepcopy(trace[0])
        cands = copy.deepcopy(self.gold_cands)

        fixture = self.create_fixture_dir(sim, trace, cands)
        out_dir = Path(tempfile.mkdtemp(prefix="out_test_", dir=EXTERNAL_TMPDIR_BASE))

        res = analyze_baseline_attempt_cost_ledger(fixture, out_dir)
        self.assertGreater(res["verdict_summary"]["unknown_fail_rows"], 0)
        self.assertEqual(res["verdict_summary"]["overall_status"], "FAIL")

    def test_dynamic_git_source_sha_verification(self) -> None:
        """Test dynamic git source verification via git show on commit 9c."""
        res = verify_git_source_shas(DEFAULT_GIT_REPO, SOURCE_9C_SHA)
        self.assertIn("rh_plan/src/abi.rs", res)
        self.assertTrue(res["rh_plan/src/abi.rs"]["verified"])
        self.assertEqual(
            res["rh_plan/src/abi.rs"]["sha256"],
            "8e0def21e576b34b28e6fb0ee580097f1509b05da123b2cbb43525aeb8c1f344",
        )


if __name__ == "__main__":
    unittest.main()
