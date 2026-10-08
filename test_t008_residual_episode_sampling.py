#!/usr/bin/env python3
"""
Unit and integration tests for T008 Residual Episode Sampling Census Tool.
Verifies all core axioms, edge cases, and safety constraints:
- Non-consecutive chain block gaps & run breaks
- False or incomplete coverage rejection
- Same-block contradiction conflict rejection (cannot firstwin)
- Same-block identical state deduplication (single independent sample)
- Inverted token orientation rejection (ordered tokens mismatch)
- Small n route degeneracy (n < 5 flagged DEGENERATE)
- Strict numeric parsing (no bool, float, non-digit, overflow)
- Intervening unknown / nonpositive samples break positive runs
- Dynamic verdict assembly flips when data changes
"""

from fractions import Fraction
import os
from pathlib import Path
import tempfile
import unittest

from tools.chain_census.t008_residual_episode_sampling import (
    UINT160_MAX,
    _summarize_cohort,
    assemble_verdict,
    audit_same_block_records,
    classify_route_degeneracy,
    compute_pure_amm_spot_margin,
    decompose_positive_runs,
    parse_strict_fee,
    parse_strict_uint160,
    run_residual_episode_pipeline,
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
        # Equal price, fee 3000 ppm each (0.3% fee)
        # fee factor = (0.997) * (0.997) = 0.994009
        # margin = 0.994009 - 1 = -0.005991 < 0
        sq = 79228162514264337593543950336
        m = compute_pure_amm_spot_margin(sq, 3000, sq, 3000)
        self.assertIsNotNone(m)
        self.assertLess(m, 0)
        self.assertEqual(m, Fraction(994009, 1000000) - 1)

        # Unequal price overcoming fee: sq_b = 2 * sq_a -> price ratio = 4
        # fee factor = 0.994009 -> ratio = 4 * 0.994009 = 3.976036 -> margin > 0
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


class TestSameBlockAudit(unittest.TestCase):
    def test_same_block_agreement_collapses(self):
        records = [
            {"status": "POSITIVE", "margin": Fraction(1, 100), "tx_hash": "0x1"},
            {"status": "POSITIVE", "margin": Fraction(1, 100), "tx_hash": "0x2"},
        ]
        status, margin, is_conflict, reason = audit_same_block_records(records)
        self.assertEqual(status, "POSITIVE")
        self.assertEqual(margin, Fraction(1, 100))
        self.assertFalse(is_conflict)
        self.assertIsNone(reason)

    def test_same_block_contradiction_cannot_firstwin(self):
        records = [
            {"status": "POSITIVE", "margin": Fraction(1, 100), "tx_hash": "0x1"},
            {"status": "NONPOSITIVE", "margin": Fraction(-1, 100), "tx_hash": "0x2"},
        ]
        status, margin, is_conflict, reason = audit_same_block_records(records)
        self.assertEqual(status, "UNKNOWN")
        self.assertIsNone(margin)
        self.assertTrue(is_conflict)
        self.assertIn("CONTRADICTORY_SAME_BLOCK_STATES", reason)

    def test_same_block_margin_contradiction(self):
        records = [
            {"status": "POSITIVE", "margin": Fraction(1, 100), "tx_hash": "0x1"},
            {"status": "POSITIVE", "margin": Fraction(2, 100), "tx_hash": "0x2"},
        ]
        status, margin, is_conflict, reason = audit_same_block_records(records)
        self.assertEqual(status, "UNKNOWN")
        self.assertIsNone(margin)
        self.assertTrue(is_conflict)


class TestPositiveRunsDecomposition(unittest.TestCase):
    def test_intervening_nonpos_breaks_run(self):
        # Blocks: 100 (POS), 101 (POS), 102 (NONPOS), 103 (POS)
        seq = [
            (100, "POSITIVE", Fraction(1, 100)),
            (101, "POSITIVE", Fraction(1, 100)),
            (102, "NONPOSITIVE", Fraction(-1, 100)),
            (103, "POSITIVE", Fraction(1, 100)),
        ]
        runs = decompose_positive_runs(seq)
        self.assertEqual(len(runs), 2)
        # Run 1: blocks 100, 101 -> length 2, span 1
        self.assertEqual(runs[0]["sample_blocks"], [100, 101])
        self.assertEqual(runs[0]["run_length_samples"], 2)
        self.assertEqual(runs[0]["block_span"], 1)
        self.assertTrue(runs[0]["is_consecutive_chain_blocks"])
        # Run 2: block 103 -> length 1, span 0
        self.assertEqual(runs[1]["sample_blocks"], [103])
        self.assertEqual(runs[1]["run_length_samples"], 1)
        self.assertEqual(runs[1]["block_span"], 0)

    def test_intervening_unknown_sample_breaks_run(self):
        # Intervening unknown block breaks the run
        seq = [
            (100, "POSITIVE", Fraction(1, 100)),
            (105, "UNKNOWN", None),
            (110, "POSITIVE", Fraction(1, 100)),
        ]
        runs = decompose_positive_runs(seq)
        self.assertEqual(len(runs), 2)
        self.assertEqual(runs[0]["sample_blocks"], [100])
        self.assertEqual(runs[1]["sample_blocks"], [110])

    def test_nonconsecutive_chain_blocks_gap(self):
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


class TestDegeneracyAndVerdicts(unittest.TestCase):
    def test_route_degeneracy_boundary(self):
        is_deg, reason = classify_route_degeneracy(4)
        self.assertTrue(is_deg)
        self.assertIn("DEGENERATE_SMALL_N", reason)

        is_deg, reason = classify_route_degeneracy(5)
        self.assertFalse(is_deg)
        self.assertIsNone(reason)

    def test_empty_cohort_summary_handles_zero_denominator(self):
        c = _summarize_cohort([], "test_empty")
        self.assertEqual(c["route_count"], 0)
        self.assertEqual(c["status"], "EMPTY_COHORT_DEGENERATE_ZERO_DENOMINATOR")

    def test_verdict_flips_with_data(self):
        # Case A: 100% degenerate in cohort <= 2 -> Negative finding accepted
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

        # Case B: 0% degenerate -> Flips to positive candidate finding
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

        # Retain external tmpdir per rules (no cleanup)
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

        self.assertEqual(c1["route_count"], 0)
        self.assertEqual(c1["status"], "EMPTY_COHORT_DEGENERATE_ZERO_DENOMINATOR")

        self.assertEqual(c2["route_count"], 11)
        self.assertEqual(c2["degenerate_routes_count"], 11)
        self.assertEqual(c2["degenerate_percentage"], 100.0)
        self.assertEqual(c2["status"], "ALL_DEGENERATE")

        self.assertEqual(c5["route_count"], 33)
        self.assertEqual(c5["degenerate_routes_count"], 22)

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
