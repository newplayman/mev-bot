#!/usr/bin/env python3
"""
Unit tests for T053: Uniswap V4 effective directional fee provenance contract.
Tests:
- Directional 12-bit protocol fee extraction (zero_for_one vs one_for_zero)
- V4 PoolManager fee combination integer arithmetic (no float)
- Exact priority order: SWAP_LOG => SLOT0 => REGISTRY
- Handling of dynamic flag 0x800000 and >= 1_000_000 threshold
- Partial window (missing protocol_fee or lp_fee)
- Missing registry fallback unwrap_or(0) vs legitimate static 0 fee
- Novel type & range safeguards divergence from baseline Rust
- Metadata census conservation and degeneracy detection
"""

import unittest
import sys
import os

# Add tools/chain_census to sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "tools", "chain_census"))

from t053_v4feeproof import (
    v4_protocol_fee_for_direction,
    v4_calculate_swap_fee,
    resolve_v4_effective_fee,
    run_finite_resolver_test_cases,
    compute_verdicts,
    PIPS_DENOMINATOR,
    V4_DYNAMIC_FEE_FLAG,
    FEE_SRC_SWAP_LOG,
    FEE_SRC_SLOT0,
    FEE_SRC_REGISTRY,
)


class TestV4FeeProofMath(unittest.TestCase):
    def test_protocol_fee_extraction_directionality(self):
        # 24-bit: low 12 bits = 0x123 (291), high 12 bits = 0x456 (1110)
        packed_pf = (0x456 << 12) | 0x123
        pf_zfo = v4_protocol_fee_for_direction(packed_pf, zero_for_one=True)
        pf_ofz = v4_protocol_fee_for_direction(packed_pf, zero_for_one=False)
        self.assertEqual(pf_zfo, 0x123)
        self.assertEqual(pf_ofz, 0x456)
        self.assertNotEqual(pf_zfo, pf_ofz)

    def test_calculate_swap_fee_pf_zero(self):
        # protocol_fee = 0 => return lp_fee
        fee = v4_calculate_swap_fee(protocol_fee=0, lp_fee=3000)
        self.assertEqual(fee, 3000)

    def test_calculate_swap_fee_pf_nonzero_integer_arithmetic(self):
        # pf = 100, lp = 10_000
        # combined = pf + lp - (pf * lp) // 1_000_000
        #          = 100 + 10000 - 1000000 // 1000000 = 10100 - 1 = 10099
        fee = v4_calculate_swap_fee(protocol_fee=100, lp_fee=10000)
        self.assertEqual(fee, 10099)
        self.assertIsInstance(fee, int)


class TestV4EffectiveFeeBranches(unittest.TestCase):
    def test_swap_log_priority_over_slot0_and_registry(self):
        # Even if slot0 and registry are available, swap_log takes precedence
        fee, src = resolve_v4_effective_fee(
            meta_fee=3000,
            state_swap_fee_zfo=500,
            state_swap_fee_ofz=None,
            win_protocol_fee=100,
            win_lp_fee=2000,
            zero_for_one=True,
            has_window=True,
        )
        self.assertEqual(fee, 500)
        self.assertEqual(src, FEE_SRC_SWAP_LOG)

    def test_directional_swap_log_distinction(self):
        # zfo has 400, ofz has 800
        fee_zfo, src_zfo = resolve_v4_effective_fee(
            meta_fee=3000,
            state_swap_fee_zfo=400,
            state_swap_fee_ofz=800,
            win_protocol_fee=None,
            win_lp_fee=None,
            zero_for_one=True,
        )
        fee_ofz, src_ofz = resolve_v4_effective_fee(
            meta_fee=3000,
            state_swap_fee_zfo=400,
            state_swap_fee_ofz=800,
            win_protocol_fee=None,
            win_lp_fee=None,
            zero_for_one=False,
        )
        self.assertEqual((fee_zfo, src_zfo), (400, FEE_SRC_SWAP_LOG))
        self.assertEqual((fee_ofz, src_ofz), (800, FEE_SRC_SWAP_LOG))

    def test_slot0_priority_over_registry_when_log_missing(self):
        # Swap log is missing, but slot0 window is present
        fee, src = resolve_v4_effective_fee(
            meta_fee=3000,
            state_swap_fee_zfo=None,
            state_swap_fee_ofz=None,
            win_protocol_fee=0,
            win_lp_fee=2500,
            zero_for_one=True,
            has_window=True,
        )
        self.assertEqual(fee, 2500)
        self.assertEqual(src, FEE_SRC_SLOT0)

    def test_window_partial_missing_lp_falls_through_to_registry(self):
        fee, src = resolve_v4_effective_fee(
            meta_fee=4000,
            state_swap_fee_zfo=None,
            state_swap_fee_ofz=None,
            win_protocol_fee=100,
            win_lp_fee=None,  # missing lp
            zero_for_one=True,
            has_window=True,
        )
        self.assertEqual(fee, 4000)
        self.assertEqual(src, FEE_SRC_REGISTRY)

    def test_window_partial_missing_pf_falls_through_to_registry(self):
        fee, src = resolve_v4_effective_fee(
            meta_fee=4000,
            state_swap_fee_zfo=None,
            state_swap_fee_ofz=None,
            win_protocol_fee=None,  # missing pf
            win_lp_fee=2000,
            zero_for_one=True,
            has_window=True,
        )
        self.assertEqual(fee, 4000)
        self.assertEqual(src, FEE_SRC_REGISTRY)

    def test_registry_fallback_dynamic_flag_rejected(self):
        # dynamic flag 0x800000 in registry must return None
        fee, src = resolve_v4_effective_fee(
            meta_fee=V4_DYNAMIC_FEE_FLAG | 500,
            state_swap_fee_zfo=None,
            state_swap_fee_ofz=None,
            win_protocol_fee=None,
            win_lp_fee=None,
            zero_for_one=True,
            has_window=False,
        )
        self.assertIsNone(fee)
        self.assertEqual(src, FEE_SRC_REGISTRY)

    def test_registry_fallback_ge_1m_rejected(self):
        # >= 1_000_000 must return None
        fee, src = resolve_v4_effective_fee(
            meta_fee=1_000_000,
            state_swap_fee_zfo=None,
            state_swap_fee_ofz=None,
            win_protocol_fee=None,
            win_lp_fee=None,
            zero_for_one=True,
            has_window=False,
        )
        self.assertIsNone(fee)
        self.assertEqual(src, FEE_SRC_REGISTRY)

    def test_registry_missing_fee_unwrap_or_zero(self):
        # meta_fee is None => unwrap_or(0) => 0
        fee, src = resolve_v4_effective_fee(
            meta_fee=None,
            state_swap_fee_zfo=None,
            state_swap_fee_ofz=None,
            win_protocol_fee=None,
            win_lp_fee=None,
            zero_for_one=True,
            has_window=False,
        )
        self.assertEqual(fee, 0)
        self.assertEqual(src, FEE_SRC_REGISTRY)

    def test_static_legitimate_zero_fee(self):
        # meta_fee = 0 explicitly
        fee, src = resolve_v4_effective_fee(
            meta_fee=0,
            state_swap_fee_zfo=None,
            state_swap_fee_ofz=None,
            win_protocol_fee=None,
            win_lp_fee=None,
            zero_for_one=True,
            has_window=False,
        )
        self.assertEqual(fee, 0)
        self.assertEqual(src, FEE_SRC_REGISTRY)

    def test_dynamic_flag_overridden_by_swap_log(self):
        # Registry has dynamic flag, but swap log provides real observation
        fee, src = resolve_v4_effective_fee(
            meta_fee=V4_DYNAMIC_FEE_FLAG,
            state_swap_fee_zfo=999,
            state_swap_fee_ofz=None,
            win_protocol_fee=None,
            win_lp_fee=None,
            zero_for_one=True,
            has_window=False,
        )
        self.assertEqual(fee, 999)
        self.assertEqual(src, FEE_SRC_SWAP_LOG)

    def test_dynamic_flag_overridden_by_slot0(self):
        # Registry has dynamic flag, but slot0 provides lp_fee
        fee, src = resolve_v4_effective_fee(
            meta_fee=V4_DYNAMIC_FEE_FLAG,
            state_swap_fee_zfo=None,
            state_swap_fee_ofz=None,
            win_protocol_fee=0,
            win_lp_fee=1500,
            zero_for_one=True,
            has_window=True,
        )
        self.assertEqual(fee, 1500)
        self.assertEqual(src, FEE_SRC_SLOT0)


class TestSafeguardsAndDivergence(unittest.TestCase):
    def test_novel_strict_guards_type_error(self):
        # Prototype guard rejects non-bool zero_for_one
        with self.assertRaises(TypeError):
            resolve_v4_effective_fee(
                meta_fee=1000,
                state_swap_fee_zfo=None,
                state_swap_fee_ofz=None,
                win_protocol_fee=None,
                win_lp_fee=None,
                zero_for_one="not_bool",  # invalid type
                strict_guards=True,
            )

    def test_novel_strict_guards_negative_fee(self):
        # Prototype guard rejects negative integers
        with self.assertRaises(ValueError):
            resolve_v4_effective_fee(
                meta_fee=-100,
                state_swap_fee_zfo=None,
                state_swap_fee_ofz=None,
                win_protocol_fee=None,
                win_lp_fee=None,
                zero_for_one=True,
                strict_guards=True,
            )

    def test_suite_runner_completeness(self):
        summary = run_finite_resolver_test_cases()
        self.assertEqual(summary["failed"], 0)
        self.assertEqual(summary["passed"], summary["total"])
        self.assertGreaterEqual(summary["total"], 15)


class TestVerdictsAndDegeneracy(unittest.TestCase):
    def test_degeneracy_detection(self):
        # Create a mock census summary with 0 missing fee and empty V4 count to test degeneracy detection
        mock_census = {
            "total_pools_count": 0,
            "v4_pools_count": 0,
            "v4_cohorts": {
                "flagged_dynamic": 0,
                "hooked": 0,
                "hooked_and_dynamic": 0,
                "hooked_and_static": 0,
                "unhooked_and_dynamic": 0,
                "static_zero": 0,
                "missing_fee": 0,
                "fee_ge_1m": 0,
                "other_static": 0,
                "sum_cohorts": 0,
                "is_conserved": True,
                "conservation_delta": 0,
            },
        }
        mock_test = {"total": 15, "passed": 15, "failed": 0}
        mock_quotes = {
            "observed_complete_quotes_total": 1144,
            "affected_count": "UNKNOWN",
            "reason": "Missing raw fees in logs",
        }
        verdicts = compute_verdicts(mock_test, mock_census, mock_quotes)
        self.assertIn("DEGENERATE: v4_pools_count <= 0", verdicts["degeneracies"])
        self.assertIn("DEGENERATE: v4_missing_fee 计数为 0，缺失费率比例计算分母为 0", verdicts["degeneracies"])
        self.assertIn("DEGENERATE: 1144 条 quote 缺少 raw fees 快照，归因分母有效观测值为 0 (UNKNOWN)", verdicts["degeneracies"])


if __name__ == "__main__":
    unittest.main()
