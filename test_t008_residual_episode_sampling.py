#!/usr/bin/env python3
"""
Unit and integration tests for T008 Residual Episode Sampling Census Tool.
Verifies all core axioms, edge cases, and safety constraints:
- Same-ratio different sqrt prices contradiction detection (state fingerprint conflict)
- Raw positive records and duplicate reduction conservation
- Basis duplicate contradiction strict full-group invalidation
- Coverage strict typed booleans, boundary, and segment validation
- Missing gap flag and unknown chain intervals in positive sample runs
- Empty cohort NULL amount (no fabricated 0) and zero denominator handling
- Small n route degeneracy (n < 5 flagged DEGENERATE)
- Inverted token orientation rejection (ordered tokens mismatch)
- Strict numeric parsing (no bool, float, non-digit, overflow)
- Real data pipeline execution, conservation, and dynamic verdict assembly
"""

from decimal import Decimal
from fractions import Fraction
import os
from pathlib import Path
import tempfile
from typing import Any, Dict, List, Optional
import unittest

from tools.chain_census.t008_residual_episode_sampling import (
    UINT160_MAX,
    _summarize_cohort,
    assemble_verdict,
    audit_same_block_records,
    classify_route_degeneracy,
    compute_pure_amm_spot_margin,
    decompose_positive_runs,
    make_state_fingerprint,
    parse_strict_fee,
    parse_strict_uint160,
    run_residual_episode_pipeline,
    validate_coverage,
    validate_ordered_tokens,
)


class TestStrictNumericParsing(unittest.TestCase):
    def test_uint160_rejections(self):
        # Rejects bool (bool subclasses int)
        self.assertIsNone(parse_strict_uint160(True))
        self.assertIsNone(parse_strict_uint160(False))
        # Rejects float (prevents truncation)
        self.assertIsNone(parse_strict_uint160(12345.67))
        # Rejects non-digit strings
        self.assertIsNone(parse_strict_uint160("0x123abc"))
        self.assertIsNone(parse_strict_uint160("abc"))
        # Rejects <= 0
        self.assertIsNone(parse_strict_uint160(0))
        self.assertIsNone(parse_strict_uint160(-100))
        # Rejects overflow > UINT160_MAX
        self.assertIsNone(parse_strict_uint160(UINT160_MAX + 1))
        # Accepts valid int & str
        self.assertEqual(parse_strict_uint160(1000000), 1000000)
        self.assertEqual(parse_strict_uint160("79228162514264337593543950336"), 79228162514264337593543950336)

    def test_fee_rejections(self):
        # Rejects bool & float
        self.assertIsNone(parse_strict_fee(True))
        self.assertIsNone(parse_strict_fee(500.5))
        # Rejects out of bounds [0, 999999]
        self.assertIsNone(parse_strict_fee(-1))
        self.assertIsNone(parse_strict_fee(1_000_000))
        self.assertIsNone(parse_strict_fee(2_000_000))
        # Accepts valid fee
        self.assertEqual(parse_strict_fee(0), 0)
        self.assertEqual(parse_strict_fee(3000), 3000)
        self.assertEqual(parse_strict_fee("500"), 500)


class TestGeometryMargin(unittest.TestCase):
    def test_pure_amm_spot_margin_math(self):
        sq = 79228162514264337593543950336
        m = compute_pure_amm_spot_margin(sq, 3000, sq, 3000)
        self.assertIsNotNone(m)
        self.assertLess(m, 0)
        self.assertEqual(m, Fraction(994009, 1000000) - 1)

        m_pos = compute_pure_amm_spot_margin(sq, 3000, sq * 2, 3000)
        self.assertIsNotNone(m_pos)
        self.assertGreater(m_pos, 0)
        self.assertEqual(m_pos, Fraction(4 * 994009, 1000000) - 1)

    def test_invalid_margin_inputs(self):
        sq = 79228162514264337593543950336
        self.assertIsNone(compute_pure_amm_spot_margin(None, 3000, sq, 3000))
        self.assertIsNone(compute_pure_amm_spot_margin(sq, None, sq, 3000))
        self.assertIsNone(compute_pure_amm_spot_margin(True, 3000, sq, 3000))
        self.assertIsNone(compute_pure_amm_spot_margin(sq, 3000, sq, 1_500_000))


class TestOrderedTokensValidation(unittest.TestCase):
    def test_identical_ordered_tokens(self):
        meta_a = {"token0": "0xAAA", "token1": "0xBBB"}
        meta_b = {"token0": "0xAAA", "token1": "0xBBB"}
        valid, reason, ord_pair = validate_ordered_tokens(meta_a, meta_b)
        self.assertTrue(valid)
        self.assertEqual(reason, "IDENTICAL_ORDERED_TOKENS")
        self.assertEqual(ord_pair, ("0xaaa", "0xbbb"))

    def test_inverted_ordered_tokens_rejected(self):
        meta_a = {"token0": "0xAAA", "token1": "0xBBB"}
        meta_b = {"token0": "0xBBB", "token1": "0xAAA"}
        valid, reason, ord_pair = validate_ordered_tokens(meta_a, meta_b)
        self.assertFalse(valid)
        self.assertEqual(reason, "INVERTED_ORDERED_TOKENS_REJECTED")
        self.assertIsNone(ord_pair)

    def test_mismatched_token_pair_rejected(self):
        meta_a = {"token0": "0xAAA", "token1": "0xBBB"}
        meta_b = {"token0": "0xAAA", "token1": "0xCCC"}
        valid, reason, ord_pair = validate_ordered_tokens(meta_a, meta_b)
        self.assertFalse(valid)
        self.assertEqual(reason, "MISMATCHED_TOKEN_PAIR")
        self.assertIsNone(ord_pair)


class TestSameBlockAuditAndStateFingerprint(unittest.TestCase):
    def test_same_block_agreement_collapses(self):
        fp = make_state_fingerprint("0xpoolA", 1000, 3000, "0xpoolB", 2000, 3000)
        records = [
            {"status": "POSITIVE", "margin": Fraction(1, 100), "fingerprint": fp, "tx_hash": "0x1"},
            {"status": "POSITIVE", "margin": Fraction(1, 100), "fingerprint": fp, "tx_hash": "0x2"},
        ]
        status, margin, is_conflict, reason = audit_same_block_records(records)
        self.assertEqual(status, "POSITIVE")
        self.assertEqual(margin, Fraction(1, 100))
        self.assertFalse(is_conflict)
        self.assertIsNone(reason)

    def test_same_block_contradiction_cannot_firstwin(self):
        fp = make_state_fingerprint("0xpoolA", 1000, 3000, "0xpoolB", 2000, 3000)
        records = [
            {"status": "POSITIVE", "margin": Fraction(1, 100), "fingerprint": fp, "tx_hash": "0x1"},
            {"status": "NONPOSITIVE", "margin": Fraction(-1, 100), "fingerprint": fp, "tx_hash": "0x2"},
        ]
        status, margin, is_conflict, reason = audit_same_block_records(records)
        self.assertEqual(status, "UNKNOWN")
        self.assertIsNone(margin)
        self.assertTrue(is_conflict)
        self.assertIn("CONTRADICTORY_SAME_BLOCK_FACTS", reason)

    def test_same_block_margin_contradiction(self):
        fp1 = make_state_fingerprint("0xpoolA", 1000, 3000, "0xpoolB", 2000, 3000)
        fp2 = make_state_fingerprint("0xpoolA", 1000, 3000, "0xpoolB", 2500, 3000)
        records = [
            {"status": "POSITIVE", "margin": Fraction(1, 100), "fingerprint": fp1, "tx_hash": "0x1"},
            {"status": "POSITIVE", "margin": Fraction(2, 100), "fingerprint": fp2, "tx_hash": "0x2"},
        ]
        status, margin, is_conflict, reason = audit_same_block_records(records)
        self.assertEqual(status, "UNKNOWN")
        self.assertIsNone(margin)
        self.assertTrue(is_conflict)

    def test_same_ratio_different_sqrt_contradiction_counterexample(self):
        """
        Counterexample: prices shift by the exact same ratio so margin is identical,
        but actual underlying sqrt prices differ. Must detect conflict and reject collapse!
        """
        sq_a1 = 10000000000000000000000000000
        sq_b1 = 20000000000000000000000000000
        # Double both prices: ratio sq_b^2 / sq_a^2 is still exactly 4!
        sq_a2 = 20000000000000000000000000000
        sq_b2 = 40000000000000000000000000000

        m1 = compute_pure_amm_spot_margin(sq_a1, 3000, sq_b1, 3000)
        m2 = compute_pure_amm_spot_margin(sq_a2, 3000, sq_b2, 3000)
        self.assertEqual(m1, m2)  # Identical margin!

        fp1 = make_state_fingerprint("0xpoolA", sq_a1, 3000, "0xpoolB", sq_b1, 3000)
        fp2 = make_state_fingerprint("0xpoolA", sq_a2, 3000, "0xpoolB", sq_b2, 3000)
        self.assertNotEqual(fp1, fp2)  # State facts differ!

        records = [
            {"status": "POSITIVE", "margin": m1, "fingerprint": fp1, "tx_hash": "0x1"},
            {"status": "POSITIVE", "margin": m2, "fingerprint": fp2, "tx_hash": "0x2"},
        ]
        status, margin, is_conflict, reason = audit_same_block_records(records)
        # Cannot firstwin and cannot collapse identical margins if underlying facts differ!
        self.assertEqual(status, "UNKNOWN")
        self.assertIsNone(margin)
        self.assertTrue(is_conflict)
        self.assertIn("state_fingerprints=2_distinct", reason)


class TestPositiveRunsDecompositionAndGaps(unittest.TestCase):
    def test_intervening_nonpos_breaks_run(self):
        seq = [
            (100, "POSITIVE", Fraction(1, 100)),
            (101, "POSITIVE", Fraction(1, 100)),
            (102, "NONPOSITIVE", Fraction(-1, 100)),
            (103, "POSITIVE", Fraction(1, 100)),
        ]
        runs = decompose_positive_runs(seq)
        self.assertEqual(len(runs), 2)
        self.assertEqual(runs[0]["sample_blocks"], [100, 101])
        self.assertEqual(runs[0]["run_length_samples"], 2)
        self.assertEqual(runs[0]["block_span"], 1)
        self.assertTrue(runs[0]["is_consecutive_chain_blocks"])
        self.assertFalse(runs[0]["missing_gap_flag"])
        self.assertTrue(runs[0]["continuous_window_certified"])
        self.assertEqual(len(runs[0]["unknown_chain_intervals"]), 0)

        self.assertEqual(runs[1]["sample_blocks"], [103])
        self.assertEqual(runs[1]["run_length_samples"], 1)

    def test_intervening_unknown_sample_breaks_run(self):
        seq = [
            (100, "POSITIVE", Fraction(1, 100)),
            (105, "UNKNOWN", None),
            (110, "POSITIVE", Fraction(1, 100)),
        ]
        runs = decompose_positive_runs(seq)
        self.assertEqual(len(runs), 2)
        self.assertEqual(runs[0]["sample_blocks"], [100])
        self.assertEqual(runs[1]["sample_blocks"], [110])

    def test_nonconsecutive_chain_blocks_gap_annotates_missing_intervals(self):
        # Two positive samples with gap > 1
        seq = [
            (100, "POSITIVE", Fraction(1, 100)),
            (105, "POSITIVE", Fraction(1, 100)),
        ]
        runs = decompose_positive_runs(seq)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["run_length_samples"], 2)
        self.assertEqual(runs[0]["block_span"], 5)
        self.assertEqual(runs[0]["internal_gaps"], [5])
        self.assertFalse(runs[0]["is_consecutive_chain_blocks"])
        self.assertTrue(runs[0]["has_missing_chain_gaps"])
        self.assertTrue(runs[0]["missing_gap_flag"])
        self.assertFalse(runs[0]["continuous_window_certified"])
        self.assertEqual(len(runs[0]["unknown_chain_intervals"]), 1)
        unk_int = runs[0]["unknown_chain_intervals"][0]
        self.assertEqual(unk_int["from_block"], 100)
        self.assertEqual(unk_int["to_block"], 105)
        self.assertEqual(unk_int["gap_blocks"], 5)
        self.assertEqual(unk_int["missing_unobserved_blocks"], 4)
        self.assertEqual(unk_int["status"], "UNKNOWN_CHAIN_INTERVAL")


class TestCoverageStrictValidation(unittest.TestCase):
    def test_typed_boolean_coverage_rejections(self):
        valid_segs = {1, 2, 3}
        # Valid baseline row
        valid_row = {
            "segment": 1,
            "arbitrage_block": 100,
            "coverage": {
                "manifest_complete": True,
                "boundary_complete": True,
                "from_block": 90,
                "to_block": 110,
            },
        }
        self.assertTrue(validate_coverage(valid_row, valid_segs, True))

        # Rejects int 1 instead of typed bool True
        row_int_bool = dict(valid_row, coverage=dict(valid_row["coverage"], manifest_complete=1))
        self.assertFalse(validate_coverage(row_int_bool, valid_segs, True))

        # Rejects string 'true'
        row_str_bool = dict(valid_row, coverage=dict(valid_row["coverage"], boundary_complete="true"))
        self.assertFalse(validate_coverage(row_str_bool, valid_segs, True))

        # Rejects if arbitrage_block > to_block
        row_out_to = dict(valid_row, coverage=dict(valid_row["coverage"], to_block=99))
        self.assertFalse(validate_coverage(row_out_to, valid_segs, True))

        # Rejects if arbitrage_block - 1 < from_block (from_block does not cover necessary prev block)
        row_out_prev = dict(valid_row, coverage=dict(valid_row["coverage"], from_block=100))
        self.assertFalse(validate_coverage(row_out_prev, valid_segs, True))

        # Rejects invalid segment not in provenance
        row_bad_seg = dict(valid_row, segment=99)
        self.assertFalse(validate_coverage(row_bad_seg, valid_segs, True))

        # Rejects unverified provenance
        self.assertFalse(validate_coverage(valid_row, valid_segs, False))


class TestConservationAndCohortSummary(unittest.TestCase):
    def test_raw_positive_conservation_and_deduplication(self):
        # Construct route with:
        # 3 raw records: 2 POSITIVE (in same block), 1 NONPOSITIVE
        # collapsed: 1 POSITIVE block, 1 NONPOSITIVE block
        # pos_dedup_red = 2 - 1 = 1
        route1 = {
            "route_id": {"ordered_tokens": ["0xa", "0xb"], "unordered_pool_pair": ["0xp1", "0xp2"]},
            "raw_all_records_count": 3,
            "raw_positive_records_count": 2,
            "raw_nonpositive_records_count": 1,
            "raw_unknown_records_count": 0,
            "collapsed_sample_blocks_count": 2,
            "positive_sample_blocks_count": 1,
            "nonpositive_sample_blocks_count": 1,
            "unknown_sample_blocks_count": 0,
            "positive_duplicate_reduction": 1,
            "total_duplicate_reduction": 1,
            "positive_cluster_block_span": 0,
            "is_route_degenerate": False,
            "historical_captured_net_usd_known_subtotal": "10.50",
            "historical_captured_net_usd_unknown_count": 0,
        }

        # Route 2 with 2 POSITIVE across 2 different blocks
        route2 = {
            "route_id": {"ordered_tokens": ["0xc", "0xd"], "unordered_pool_pair": ["0xp3", "0xp4"]},
            "raw_all_records_count": 2,
            "raw_positive_records_count": 2,
            "raw_nonpositive_records_count": 0,
            "raw_unknown_records_count": 0,
            "collapsed_sample_blocks_count": 2,
            "positive_sample_blocks_count": 2,
            "nonpositive_sample_blocks_count": 0,
            "unknown_sample_blocks_count": 0,
            "positive_duplicate_reduction": 0,
            "total_duplicate_reduction": 0,
            "positive_cluster_block_span": 5,
            "is_route_degenerate": True,
            "historical_captured_net_usd_known_subtotal": "5.25",
            "historical_captured_net_usd_unknown_count": 1,
        }

        summary = _summarize_cohort([route1, route2], "test_cohort")
        # Strict conservation checks:
        self.assertEqual(summary["total_raw_positive_records"], 4)
        self.assertEqual(summary["total_positive_sample_blocks_dedup"], 3)
        self.assertEqual(summary["positive_duplicate_reduction"], 1)
        self.assertEqual(
            summary["positive_duplicate_reduction"],
            summary["total_raw_positive_records"] - summary["total_positive_sample_blocks_dedup"],
        )
        self.assertEqual(summary["total_raw_all_records"], 5)
        self.assertEqual(summary["total_collapsed_sample_blocks"], 4)
        self.assertEqual(summary["total_duplicate_reduction"], 1)

        # Decimal currency subtotal & unknown count
        self.assertEqual(summary["historical_captured_net_usd_known_subtotal"], "15.75")
        self.assertEqual(summary["historical_captured_net_usd_unknown_count"], 1)

    def test_empty_cohort_summary_null_amount(self):
        summary = _summarize_cohort([], "empty_cohort")
        self.assertEqual(summary["route_count"], 0)
        self.assertIsNone(summary["degenerate_percentage"])
        self.assertIsNone(summary["historical_captured_net_usd_known_subtotal"])
        self.assertEqual(summary["historical_captured_net_usd_unknown_count"], 0)
        self.assertEqual(summary["status"], "EMPTY_COHORT_DEGENERATE_ZERO_DENOMINATOR")


class TestDegeneracyAndVerdicts(unittest.TestCase):
    def test_route_degeneracy_boundary(self):
        is_deg, reason = classify_route_degeneracy(4)
        self.assertTrue(is_deg)
        self.assertIn("DEGENERATE_SMALL_N", reason)

        is_deg, reason = classify_route_degeneracy(5)
        self.assertFalse(is_deg)
        self.assertIsNone(reason)

    def test_verdict_flips_with_data(self):
        cohorts_degen = {
            "cohort_lowfrom_le_1": {"route_count": 0},
            "cohort_lowfrom_le_2": {"route_count": 5, "degenerate_routes_count": 5, "degenerate_percentage": 100.0},
            "cohort_lowfrom_le_5": {"route_count": 10, "degenerate_routes_count": 10, "degenerate_percentage": 100.0},
        }
        v_degen = assemble_verdict(
            total_raw_records=100,
            total_collapsed_blocks=95,
            total_same_block_dedup_reduction=5,
            total_same_block_conflicts=0,
            raw_status_counts={"POSITIVE": 20},
            collapsed_status_counts={"POSITIVE": 18},
            intra_run_consecutive_chain_pairs=1,
            intra_run_nonconsecutive_chain_pairs=10,
            all_intra_run_gaps=[100],
            cohort_stats=cohorts_degen,
            top_candidate=None,
        )
        self.assertIn("负向结论接受 (NEGATIVE_FINDINGS_ACCEPTED)", v_degen)
        self.assertIn("退化率 100.0%", v_degen)

        cohorts_clean = {
            "cohort_lowfrom_le_1": {"route_count": 0},
            "cohort_lowfrom_le_2": {"route_count": 5, "degenerate_routes_count": 0, "degenerate_percentage": 0.0},
            "cohort_lowfrom_le_5": {"route_count": 10, "degenerate_routes_count": 0, "degenerate_percentage": 0.0},
        }
        v_clean = assemble_verdict(
            total_raw_records=100,
            total_collapsed_blocks=95,
            total_same_block_dedup_reduction=5,
            total_same_block_conflicts=0,
            raw_status_counts={"POSITIVE": 20},
            collapsed_status_counts={"POSITIVE": 18},
            intra_run_consecutive_chain_pairs=10,
            intra_run_nonconsecutive_chain_pairs=0,
            all_intra_run_gaps=[1],
            cohort_stats=cohorts_clean,
            top_candidate=None,
        )
        self.assertIn("存在统计显著的低参与度多区块复发候选路线", v_clean)
        self.assertNotIn("负向结论接受", v_clean)


class TestRealDataPipelineIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.basis = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl")
        cls.endstates = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl")
        cls.provenance = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates_provenance.json")

    def test_pipeline_execution_and_conservation(self):
        if not (self.basis.exists() and self.endstates.exists() and self.provenance.exists()):
            self.skipTest("Readonly census artifacts not mounted")

        tmpdir = tempfile.mkdtemp(prefix="t008_test_")
        summary = run_residual_episode_pipeline(
            basis_path=self.basis,
            endstates_path=self.endstates,
            provenance_path=self.provenance,
            out_dir=tmpdir,
        )

        # 1. Total samples conservation
        self.assertEqual(summary["total_raw_records"], 3117)
        self.assertEqual(summary["total_collapsed_sample_blocks"], 3083)
        self.assertEqual(summary["same_block_duplicates_removed"], 34)
        self.assertEqual(summary["same_block_conflicts"], 0)

        # 2. Positive records & duplicate reduction
        raw_pos = summary["raw_status_counts"]["POSITIVE"]
        col_pos = summary["collapsed_status_counts"]["POSITIVE"]
        self.assertEqual(raw_pos, 698)
        self.assertEqual(col_pos, 684)
        self.assertEqual(raw_pos - col_pos, 14)

        # 3. Routes & Cohorts
        self.assertEqual(summary["total_distinct_routes"], 296)
        self.assertEqual(summary["routes_with_ge_2_positive_blocks"], 73)

        c1 = summary["cohort_statistics"]["cohort_lowfrom_le_1"]
        c2 = summary["cohort_statistics"]["cohort_lowfrom_le_2"]
        c5 = summary["cohort_statistics"]["cohort_lowfrom_le_5"]
        all_multi = summary["cohort_statistics"]["cohort_all_multi_pos"]

        self.assertEqual(c1["route_count"], 0)
        self.assertEqual(c1["status"], "EMPTY_COHORT_DEGENERATE_ZERO_DENOMINATOR")
        self.assertIsNone(c1["degenerate_percentage"])
        self.assertIsNone(c1["historical_captured_net_usd_known_subtotal"])

        self.assertEqual(c2["route_count"], 11)
        self.assertEqual(c2["degenerate_routes_count"], 11)
        self.assertEqual(c2["degenerate_percentage"], 100.0)
        self.assertEqual(c2["status"], "ALL_DEGENERATE")
        self.assertEqual(c2["total_raw_all_records"], 24)
        self.assertEqual(c2["total_raw_positive_records"], 22)
        self.assertEqual(c2["total_positive_sample_blocks_dedup"], 22)
        self.assertEqual(c2["positive_duplicate_reduction"], 0)
        self.assertEqual(c2["historical_captured_net_usd_known_subtotal"], "1.6932733383135949119")

        self.assertEqual(c5["route_count"], 33)
        self.assertEqual(c5["degenerate_routes_count"], 22)
        self.assertEqual(c5["total_raw_all_records"], 133)
        self.assertEqual(c5["total_raw_positive_records"], 86)
        self.assertEqual(c5["total_positive_sample_blocks_dedup"], 86)
        self.assertEqual(c5["positive_duplicate_reduction"], 0)

        # All multi-positive cohort conservation: raw positive MUST be <= total 698
        self.assertEqual(all_multi["total_raw_all_records"], 1405)
        self.assertEqual(all_multi["total_raw_positive_records"], 636)
        self.assertEqual(all_multi["total_positive_sample_blocks_dedup"], 622)
        self.assertEqual(all_multi["positive_duplicate_reduction"], 14)
        self.assertEqual(all_multi["positive_duplicate_reduction"], all_multi["total_raw_positive_records"] - all_multi["total_positive_sample_blocks_dedup"])

        # 4. Intra-run gaps
        chain_1 = summary["intra_run_consecutive_chain_block_pairs"]
        chain_gt1 = summary["intra_run_nonconsecutive_chain_block_pairs"]
        self.assertEqual(chain_1, 9)
        self.assertEqual(chain_gt1, 322)

        # 5. Top 10 candidates
        top10 = summary["top_10_candidates"]
        self.assertEqual(len(top10), 10)
        self.assertEqual(top10[0]["tx_hash"], "0x5bcc9dac9713b91b121c00c6ecd96115baeddf5ebb39b231b2d686d4e27e5e9e")
        self.assertAlmostEqual(top10[0]["margin_arb_float"], 0.0256649, places=6)
        self.assertIsNotNone(top10[0]["margin_arb_frac"])
        self.assertIsNotNone(top10[0]["margin_prev_frac"])


if __name__ == "__main__":
    unittest.main()
