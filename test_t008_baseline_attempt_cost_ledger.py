#!/usr/bin/env python3
"""Unit and Boundary Test Suite for T008w Baseline Attempt Cost Ledger.

Tests strict 6-field join, typed canonical requirements, hex-int gas consistency,
dual-scenario fee calculations, degeneracy detection, and all required error/boundary modes:
- mismatchedtraceidentity
- tokenpriceunknown
- hexintconflict
- typedcanonicalfalse
- zeroorboolgasprices
- unknownprofitnotzero
- duplicateconflict
- allfeesincludesSkips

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
    DEFAULT_PLAN_CONFIG,
    KNOWN_EXECUTOR,
    PUBLIC_EXPLICIT_DECIMALS,
    PUBLIC_EXPLICIT_PRICES,
    analyze_baseline_attempt_cost_ledger,
    compute_integer_quantiles,
    decode_arb_executed_log,
    decode_arb_skipped_log,
    decode_execute_arb_guarded,
    get_explicit_asset_price,
    load_jsonl,
    parse_numeric_int,
)

# Use external TMPDIR without cleanup
EXTERNAL_TMPDIR_BASE = Path(os.environ.get("TMPDIR", "/tmp")) / "t008_attemptcost_fixtures"
EXTERNAL_TMPDIR_BASE.mkdir(parents=True, exist_ok=True)


class TestT008BaselineAttemptCostLedger(unittest.TestCase):
    """Test suite covering exact evaluation and defensive error handling."""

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
        )

        # Verdict
        self.assertEqual(res["verdict_summary"]["overall_status"], "PASS")
        self.assertTrue(res["verdict_summary"]["crit_104_rows"])
        self.assertTrue(res["verdict_summary"]["crit_71e_33s"])
        self.assertTrue(res["verdict_summary"]["crit_strict_join"])
        self.assertTrue(res["verdict_summary"]["crit_skip_gas_fraction"])
        self.assertTrue(res["verdict_summary"]["crit_dual_price_scenario_exists"])
        self.assertEqual(res["verdict_summary"]["unknown_fail_rows"], 0)

        # Offsets
        self.assertEqual(res["offset_q1"]["attempts_count"], 52)
        self.assertEqual(res["offset_q1"]["e_count"], 40)
        self.assertEqual(res["offset_q1"]["s_count"], 12)
        self.assertEqual(res["offset_q1"]["all_rootgas"]["sum"], 17260947)

        self.assertEqual(res["offset_q2"]["attempts_count"], 52)
        self.assertEqual(res["offset_q2"]["e_count"], 31)
        self.assertEqual(res["offset_q2"]["s_count"], 21)
        self.assertEqual(res["offset_q2"]["all_rootgas"]["sum"], 14020714)

        # Overall 104
        ov = res["overall_104"]
        self.assertEqual(ov["attempts_count"], 104)
        self.assertEqual(ov["e_count"], 71)
        self.assertEqual(ov["s_count"], 33)
        self.assertEqual(ov["all_rootgas"]["sum"], 31281661)
        self.assertEqual(ov["executed_rootgas"]["sum"], 29700910)
        self.assertEqual(ov["guard_skipped_rootgas"]["sum"], 1580751)
        self.assertAlmostEqual(ov["s_gas_proportion"], 0.0505, places=4)

        # Integer quantiles check
        self.assertEqual(ov["all_rootgas"]["min"], 44753)
        self.assertEqual(ov["all_rootgas"]["max"], 540405)
        self.assertIsInstance(ov["all_rootgas"]["median"], int)

        # Dual pricing scenario check
        cand_fee_usd = ov["scenario_a_cand_fee"]["all_attempts_usd"]
        order_fee_usd = ov["scenario_b_order_fee"]["all_attempts_usd"]
        self.assertAlmostEqual(cand_fee_usd, 2.1744, places=4)
        self.assertAlmostEqual(order_fee_usd, 1.6465, places=4)
        self.assertNotEqual(cand_fee_usd, order_fee_usd)

        # Gross profit check
        self.assertAlmostEqual(ov["conditional_gross_usd"], 671.4740, places=4)

        # Degeneracy check: exact amount tiers have degeneracies and are marked
        exact_tiers = res["splits"]["size"]["exact_tiers"]
        self.assertTrue(exact_tiers["WETH_exact_9691695390481820"]["degenerate"])
        self.assertEqual(exact_tiers["WETH_exact_9691695390481820"]["sample_count"], 4)
        self.assertTrue(exact_tiers["WETH_exact_9693707547449010"]["degenerate"])
        self.assertEqual(exact_tiers["WETH_exact_9693707547449010"]["sample_count"], 2)

    def test_mismatched_trace_identity(self) -> None:
        """Test mismatched trace identity: modifying trace call_data_sha256 fails join."""
        sim = copy.deepcopy(self.gold_sim)
        trace = copy.deepcopy(self.gold_trace)
        cands = copy.deepcopy(self.gold_cands)

        # Tamper trace 0 call_data_sha256
        trace[0]["call_data_sha256"] = "0000000000000000000000000000000000000000000000000000000000000000"

        fixture = self.create_fixture_dir(sim, trace, cands)
        out_dir = Path(tempfile.mkdtemp(prefix="out_test_", dir=EXTERNAL_TMPDIR_BASE))

        res = analyze_baseline_attempt_cost_ledger(fixture, out_dir)
        self.assertEqual(res["verdict_summary"]["overall_status"], "FAIL")
        self.assertFalse(res["verdict_summary"]["crit_strict_join"])
        self.assertGreater(res["verdict_summary"]["unknown_fail_rows"], 0)

    def test_token_price_unknown(self) -> None:
        """Test token price unknown: unmapped quote asset raises ValueError denying fallback."""
        unmapped_token = "0x9999999999999999999999999999999999999999"
        with self.assertRaises(ValueError) as ctx:
            get_explicit_asset_price(unmapped_token)
        self.assertIn("DENIED_FALLBACK", str(ctx.exception))

    def test_hex_int_conflict(self) -> None:
        """Test hex-int conflict: root_gas_used_raw hex does not match root_gas_used_int."""
        sim = copy.deepcopy(self.gold_sim)
        trace = copy.deepcopy(self.gold_trace)
        cands = copy.deepcopy(self.gold_cands)

        # Tamper declared int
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

        # Tamper require_canonical to False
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

        # Find first plan_built and tamper gas_price_wei to "0"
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

        # Corrupt calldata in sim 0
        sim[0]["calldata"] = "0x12345678"

        fixture = self.create_fixture_dir(sim, trace, cands)
        out_dir = Path(tempfile.mkdtemp(prefix="out_test_", dir=EXTERNAL_TMPDIR_BASE))

        res = analyze_baseline_attempt_cost_ledger(fixture, out_dir)
        self.assertGreater(res["verdict_summary"]["unknown_fail_rows"], 0)
        self.assertEqual(res["verdict_summary"]["overall_status"], "FAIL")

    def test_duplicate_conflict(self) -> None:
        """Test duplicate conflict: repeating an identical attempt row triggers duplicate failure."""
        sim = copy.deepcopy(self.gold_sim)
        # Duplicate row 0 over row 1
        sim[1] = copy.deepcopy(sim[0])
        trace = copy.deepcopy(self.gold_trace)
        trace[1] = copy.deepcopy(trace[0])
        cands = copy.deepcopy(self.gold_cands)

        fixture = self.create_fixture_dir(sim, trace, cands)
        out_dir = Path(tempfile.mkdtemp(prefix="out_test_", dir=EXTERNAL_TMPDIR_BASE))

        res = analyze_baseline_attempt_cost_ledger(fixture, out_dir)
        self.assertGreater(res["verdict_summary"]["unknown_fail_rows"], 0)
        self.assertEqual(res["verdict_summary"]["overall_status"], "FAIL")

    def test_all_fees_includes_skips(self) -> None:
        """Test all fees includes skips: verify All 52 would-attempt exposure includes S."""
        out_dir = Path(tempfile.mkdtemp(prefix="out_gold_", dir=EXTERNAL_TMPDIR_BASE))
        res = analyze_baseline_attempt_cost_ledger(
            baseline_dir=self.baseline_dir,
            out_dir=out_dir,
            plan_config_path=DEFAULT_PLAN_CONFIG,
        )

        ov = res["overall_104"]
        cand_all_usd = ov["scenario_a_cand_fee"]["all_attempts_usd"]
        cand_only_e_usd = ov["scenario_a_cand_fee"]["only_e_comparator_usd"]
        cand_skip_usd = ov["scenario_a_cand_fee"]["guard_skipped_usd"]

        # All attempts fee must be strictly greater than only-E comparator fee
        self.assertGreater(cand_all_usd, cand_only_e_usd)
        # Difference must exactly equal the guard-skipped fee
        self.assertAlmostEqual(cand_all_usd - cand_only_e_usd, cand_skip_usd, places=6)

        order_all_usd = ov["scenario_b_order_fee"]["all_attempts_usd"]
        order_only_e_usd = ov["scenario_b_order_fee"]["only_e_comparator_usd"]
        order_skip_usd = ov["scenario_b_order_fee"]["guard_skipped_usd"]

        self.assertGreater(order_all_usd, order_only_e_usd)
        self.assertAlmostEqual(order_all_usd - order_only_e_usd, order_skip_usd, places=6)


if __name__ == "__main__":
    unittest.main()
