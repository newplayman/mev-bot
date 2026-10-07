"""
Comprehensive Unit & Integration Test Suite for T043 Sentinel & Arithmetic Audit.
"""

from pathlib import Path
import pytest
from tools.chain_census.t043_sentinelaudit import (
    SignedU256,
    legacy_search_optimal_size,
    legacy_best_size,
    proposed_fixed_search_optimal_size,
    proposed_fixed_best_size,
    audit_sentinel_and_census,
    compute_sha256,
)


class TestSignedU256Semantics:
    """Tests bit-exact signed 256-bit integer ordering and subtraction."""

    def test_zero_and_equality(self):
        z1 = SignedU256.zero()
        z2 = SignedU256(is_neg=False, mag=0)
        z3 = SignedU256(is_neg=True, mag=0)
        assert z1 == z2
        assert z1 == z3
        assert z1.cmp(z3) == 0

    def test_opposite_signs_ordering(self):
        pos = SignedU256(is_neg=False, mag=100)
        neg = SignedU256(is_neg=True, mag=100)
        assert pos > neg
        assert neg < pos
        assert pos.cmp(neg) == 1
        assert neg.cmp(pos) == -1

        pos_one = SignedU256(is_neg=False, mag=1)
        neg_one = SignedU256(is_neg=True, mag=1)
        assert pos_one > neg_one
        assert neg_one < pos_one

    def test_negative_magnitudes_ordering(self):
        # In integer arithmetic: -1 > -2 > -10 > -47056
        minus_1 = SignedU256(is_neg=True, mag=1)
        minus_2 = SignedU256(is_neg=True, mag=2)
        minus_10 = SignedU256(is_neg=True, mag=10)
        minus_47056 = SignedU256(is_neg=True, mag=47056)

        assert minus_1 > minus_2
        assert minus_2 > minus_10
        assert minus_10 > minus_47056
        assert minus_1 > minus_47056

        assert minus_47056 < minus_1
        assert minus_47056.cmp(minus_1) == -1

    def test_subtraction_semantics(self):
        # last_out >= amount_in -> positive
        s1 = SignedU256.sub(150, 100)
        assert not s1.is_neg
        assert s1.mag == 50
        assert s1.to_int() == 50

        # last_out < amount_in -> negative
        s2 = SignedU256.sub(100, 150)
        assert s2.is_neg
        assert s2.mag == 50
        assert s2.to_int() == -50

        # exact equality
        s3 = SignedU256.sub(100, 100)
        assert not s3.is_neg
        assert s3.mag == 0
        assert s3.to_int() == 0


class TestSentinelMaskingBug:
    """Proves the root cause of the -1 sentinel masking in search_optimal_size."""

    def test_negative_losses_masked_by_minus_one_sentinel(self):
        # Simulates a curve where all evaluated profits are losses (e.g. -47056 at lo, -50000 at hi)
        def loss_profit_fn(x: int):
            return SignedU256.from_int(-47056)

        best_x, best_p, evals = legacy_search_optimal_size(
            loss_profit_fn, lo=1000, hi=5000, min_step=10, max_evals=10
        )
        # Because every pv is -47056, pv > best_p (-47056 > -1) is False.
        # Thus best_p is NEVER updated and remains the sentinel -1!
        assert best_p == SignedU256(is_neg=True, mag=1)
        assert best_p.to_int() == -1

    def test_exact_minus_one_loss_not_updating(self):
        # If profit is exactly -1: pv > best_p (-1 > -1) is False.
        def exact_minus_one_fn(x: int):
            return SignedU256.from_int(-1)

        best_x, best_p, evals = legacy_search_optimal_size(
            exact_minus_one_fn, lo=1000, hi=5000, min_step=10, max_evals=10
        )
        assert best_p.to_int() == -1

    def test_positive_profit_successfully_beats_minus_one(self):
        # If profit is positive (+2353606921708), pv > best_p (+2353606921708 > -1) is True!
        def pos_profit_fn(x: int):
            return SignedU256.from_int(2353606921708)

        best_x, best_p, evals = legacy_search_optimal_size(
            pos_profit_fn, lo=1000, hi=5000, min_step=10, max_evals=10
        )
        assert best_p.to_int() == 2353606921708

    def test_none_probe_returns_minus_one(self):
        def none_fn(x: int):
            return None

        best_x, best_p, evals = legacy_search_optimal_size(
            none_fn, lo=1000, hi=5000, min_step=10, max_evals=10
        )
        assert best_p.to_int() == -1


class TestBestSizeDivergence:
    """Tests the divergence between final_gross and final_quote in best_size."""

    def test_legacy_best_size_stale_gross_divergence(self):
        # Candidate sizes: [15000000, 30000000]
        # At 15000000, quote returns last_out = 14952944 (loss of -47056)
        # At 30000000, quote returns last_out = 29900000 (loss of -100000)
        def quote_fn(sz: int):
            if sz == 15000000:
                return ([100, 200, 14952944], 14952944, SignedU256.from_int(-47056))
            elif sz == 30000000:
                return ([100, 200, 29900000], 29900000, SignedU256.from_int(-100000))
            else:
                # Any refined size also returns loss
                return ([100, 200, sz - 50000], sz - 50000, SignedU256.from_int(-50000))

        legacy_res = legacy_best_size(quote_fn, grid_sizes=[15000000, 30000000])

        # Step 1 grid chose sz=15000000 with profit -47056.
        # Step 3 refine returned sentinel -1 (because all refine points had loss <= -1).
        # tri_size compared: refined_gross (-1) >= best_grid_profit (-47056) -> TRUE!
        # Thus legacy_res picked final_gross = -1!
        assert legacy_res["gross_profit"].to_int() == -1

        # But quote was requoted at refined_x!
        q = legacy_res["quote"]
        assert q is not None
        actual_diff = q["total_out"] - q["amount_in"]
        # The actual diff is negative (-50000 or -47056), completely divergent from -1!
        assert actual_diff != -1
        assert legacy_res["gross_profit"].to_int() != actual_diff

    def test_proposed_fixed_best_size_eliminates_divergence(self):
        def quote_fn(sz: int):
            if sz == 15000000:
                return ([100, 200, 14952944], 14952944, SignedU256.from_int(-47056))
            elif sz == 30000000:
                return ([100, 200, 29900000], 29900000, SignedU256.from_int(-100000))
            else:
                return ([100, 200, sz - 50000], sz - 50000, SignedU256.from_int(-50000))

        fixed_res = proposed_fixed_best_size(quote_fn, grid_sizes=[15000000, 30000000])

        # Fixed model chose best quote with loss -47056 (does not get overridden by -1)
        assert fixed_res["gross_profit"].to_int() == -47056
        assert fixed_res["optimal_amount_in"] == 15000000
        q = fixed_res["quote"]
        assert q is not None
        # Strict consistency: optimal_amount_in == quote.amount_in
        assert fixed_res["optimal_amount_in"] == q["amount_in"]
        # Strict consistency: gross_profit == total_out - amount_in
        assert fixed_res["gross_profit"].to_int() == q["total_out"] - q["amount_in"]


class TestTimeoutAndPartialBehavior:
    """Tests behavior when deadline is reached or partial quotes occur."""

    def test_legacy_deadline_returns_minus_one_with_cached_grid(self):
        def quote_fn(sz: int):
            return ([100, 200, sz - 100], sz - 100, SignedU256.from_int(-100))

        legacy_res = legacy_best_size(quote_fn, grid_sizes=[1000, 2000], deadline_hit_in_refine=True)
        # Refinement probe returned None immediately -> search_optimal_size returned -1
        # tri_size: -1 >= -100 -> TRUE -> final_gross becomes -1!
        assert legacy_res["gross_profit"].to_int() == -1

    def test_proposed_fixed_handles_refine_timeout_cleanly(self):
        def quote_fn(sz: int):
            return ([100, 200, sz - 100], sz - 100, SignedU256.from_int(-100))

        fixed_res = proposed_fixed_best_size(quote_fn, grid_sizes=[1000, 2000], deadline_hit_in_refine=True)
        # Gracefully keeps grid best without sentinel corruption
        assert fixed_res["gross_profit"].to_int() == -100
        assert fixed_res["optimal_amount_in"] == 1000
        assert fixed_res["gross_profit"].to_int() == fixed_res["quote"]["total_out"] - fixed_res["quote"]["amount_in"]


class TestRealDatasetCensusAndConservation:
    """Tests the full independent census on the 56,354 records from T025."""

    @pytest.fixture(scope="class")
    def census_result(self):
        base_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
        jsonl_path = base_dir / "T025_run4_tri_decisions.jsonl"
        sources = {
            "two_leg_rs": base_dir / "T043_size_source/two_leg.rs",
            "quote_types_rs": base_dir / "T043_size_source/quote_types.rs",
            "tri_size_rs": base_dir / "T042_quote_source/tri_size.rs",
            "tri_quote_rs": base_dir / "T042_quote_source/tri_quote.rs",
            "leg_quote_rs": base_dir / "T042_quote_source/leg_quote.rs",
            "t025_jsonl": jsonl_path,
            "t043_primary_json": base_dir / "T043_primary_initial_arithmetic.json",
        }
        return audit_sentinel_and_census(jsonl_path, sources)

    def test_exact_source_sha256(self, census_result):
        sources = census_result["sources"]
        assert sources["two_leg_rs"]["sha256"] == "d43528480d273164c04c401595d1ff83ae58fdd5720b138c2cc218bda07be7e6"
        assert sources["quote_types_rs"]["sha256"] == "751736bb56a32f8d5597c852816f7236469b6e2874ef5b8715c47374f39403cb"
        assert sources["tri_size_rs"]["sha256"] == "8795167d0ccee5436e648e804d36c500c7968bcfede5bd8d78e8b60616226b8d"
        assert sources["tri_quote_rs"]["sha256"] == "cd2b376706536601517a378f2b6a606bba30f0ba7612b50b6e8b8209682c5d93"
        assert sources["leg_quote_rs"]["sha256"] == "96cd481362c020b278d826ee5b7d117ab3d508dea3b167196f722b77a36976fe"
        assert sources["t025_jsonl"]["sha256"] == "2a71313fd9894bf90b7db54d16baa5bc5b2eb926d3721d41d2aff232a4d0f1df"
        assert sources["t043_primary_json"]["sha256"] == "35846f9c96e639c258b68aa11d5c426e83e9adc228d4e30cc462f7daa949360d"

    def test_row_counts_conservation(self, census_result):
        c = census_result["conservation"]
        assert c["total_records"] == 56354
        assert c["complete_records"] == 1144
        assert c["incomplete_records"] == 55210
        assert c["total_records"] == c["complete_records"] + c["incomplete_records"]
        assert c["closed_cycles"] == 56354
        assert c["non_closed_cycles"] == 0
        assert c["is_conservation_preserved"] is True

    def test_arithmetic_counts_exact_match(self, census_result):
        a = census_result["arithmetic_divergence"]
        assert a["complete_count"] == 1144
        assert a["nonzero_leg_outputs"] == 1128
        assert a["all_zero_leg_outputs"] == 16
        assert a["complete_count"] == a["nonzero_leg_outputs"] + a["all_zero_leg_outputs"]

        assert a["gross_raw_distribution"] == {-1: 1143, 2353606921708: 1}
        assert a["reported_gross_mismatches_total"] == 1143
        assert a["reported_gross_matches_total"] == 1
        assert a["nonzero_legs_mismatches"] == 1127
        assert a["zero_legs_mismatches"] == 16

    def test_currency_separation_and_counts(self, census_result):
        curr = census_result["currency_separation"]
        weth = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
        usdg = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"

        assert curr["total_by_token"][weth] == 446
        assert curr["total_by_token"][usdg] == 698
        assert curr["total_by_token"][weth] + curr["total_by_token"][usdg] == 1144

        assert curr["positive_diffs_by_token"][weth] == 99
        assert curr["negative_diffs_by_token"][weth] == 347
        assert curr["positive_diffs_by_token"][usdg] == 100
        assert curr["negative_diffs_by_token"][usdg] == 598

        total_pos = curr["positive_diffs_by_token"][weth] + curr["positive_diffs_by_token"][usdg]
        total_neg = curr["negative_diffs_by_token"][weth] + curr["negative_diffs_by_token"][usdg]
        assert total_pos == 199
        assert total_neg == 945
        assert total_pos + total_neg == 1144

    def test_degeneracy_detection(self, census_result):
        deg = census_result["degeneracy_flags"]
        # n = 1 for reported positive profit -> explicitly marked DEGENERATE
        assert deg["reported_positive_profit"]["n"] == 1
        assert deg["reported_positive_profit"]["is_degenerate"] is True
        assert "DEGENERATE" in deg["reported_positive_profit"]["status"]

        # n = 16 for all-zero legs -> explicitly marked DEGENERATE
        assert deg["all_zero_legs"]["n"] == 16
        assert deg["all_zero_legs"]["is_degenerate"] is True
        assert "DEGENERATE" in deg["all_zero_legs"]["status"]

    def test_historical_branch_remains_unknown(self, census_result):
        v = census_result["verdict"]
        assert v["root_cause_proven"] is False
        assert "HISTORICAL_BRANCH_UNKNOWN" in v["summary"]
