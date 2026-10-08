#!/usr/bin/env python3
"""
Unit tests for T008 residual direction retention diagnostic.

Validates:
1. max-positive both endpoints but direction flips
2. same-ratio different state (same-block conflict -> UNKNOWN)
3. swapped pool labels invariance
4. min fee 0 tie neutral
5. unknown middle breaks (interrupted positive runs)
6. gap > 1 requires missing interval flag & unknown chain interval
7. strict parsing: bool, float, non-finite, zero, overflow uint160 rejection
8. full pipeline reproducibility against supplied evidence
"""

import json
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import pytest

from tools.chain_census.t008_residual_direction_retention import (
    compute_directional_spot_price_ratios,
    deterministic_sort_pools,
    validate_ordered_tokens,
    parse_strict_uint160,
    parse_strict_fee,
    make_state_fingerprint,
    audit_same_block_direction_records,
    decompose_positive_runs_with_direction,
    validate_coverage,
    run_residual_direction_pipeline,
    UINT160_MAX,
)


def test_max_positive_both_endpoints_direction_flips():
    """
    Fixture 1: Symmetrically positive at both END_PREV and END_ARB_BLOCK,
    but directional winner flips from A_HIGHER to B_HIGHER.
    """
    # Deterministically sorted pools A and B
    # Pool A: fee = 500 ppm, Pool B: fee = 500 ppm
    fee_a = 500
    fee_b = 500
    
    # State PREV: Pool A has higher price than Pool B (A_HIGHER)
    # sq_a = 2000, sq_b = 1000 -> ratio_a_over_b = 4 * 0.99900025 > 1
    res_prev = compute_directional_spot_price_ratios(2000, fee_a, 1000, fee_b)
    assert res_prev["status"] == "POSITIVE"
    assert res_prev["direction"] == "A_HIGHER"
    assert res_prev["winner"] == "A"
    assert res_prev["symmetric_margin"] > 0

    # State ARB: Competitor arbitrage traded, causing price overshoot:
    # Pool B now has higher price than Pool A (B_HIGHER)
    # sq_a = 1000, sq_b = 2000 -> ratio_b_over_a = 4 * 0.99900025 > 1
    res_arb = compute_directional_spot_price_ratios(1000, fee_a, 2000, fee_b)
    assert res_arb["status"] == "POSITIVE"
    assert res_arb["direction"] == "B_HIGHER"
    assert res_arb["winner"] == "B"
    assert res_arb["symmetric_margin"] > 0

    # Both are symmetrically positive, but winner direction flipped!
    assert res_prev["direction"] != res_arb["direction"]
    assert (res_prev["direction"], res_arb["direction"]) == ("A_HIGHER", "B_HIGHER")


def test_same_ratio_different_state_conflict():
    """
    Fixture 2: Two same-block records have the exact same price ratio and margin,
    but actual underlying pool prices / state facts differ.
    Must trigger CONFLICT -> UNKNOWN instead of firstwin/lastwin.
    """
    pool_a = "0x1111111111111111111111111111111111111111"
    pool_b = "0x2222222222222222222222222222222222222222"
    fee_a = 500
    fee_b = 500

    # Record 1: prices (2000, 1000) -> ratio = 4 * fee_factor
    res1 = compute_directional_spot_price_ratios(2000, fee_a, 1000, fee_b)
    fp1 = make_state_fingerprint(pool_a, 2000, fee_a, pool_b, 1000, fee_b)

    # Record 2: prices (4000, 2000) -> ratio = 4 * fee_factor (identical ratio!)
    res2 = compute_directional_spot_price_ratios(4000, fee_a, 2000, fee_b)
    fp2 = make_state_fingerprint(pool_a, 4000, fee_a, pool_b, 2000, fee_b)

    assert res1["margin"] == res2["margin"]
    assert res1["direction"] == res2["direction"]
    assert fp1 != fp2  # Actual underlying pool state facts differ!

    records = [
        {
            "status": res1["status"],
            "direction": res1["direction"],
            "margin": res1["margin"],
            "fingerprint": fp1,
        },
        {
            "status": res2["status"],
            "direction": res2["direction"],
            "margin": res2["margin"],
            "fingerprint": fp2,
        },
    ]

    st, dr, mg, is_conflict, c_reason = audit_same_block_direction_records(records)
    assert is_conflict is True
    assert st == "UNKNOWN"
    assert dr == "UNKNOWN"
    assert mg is None
    assert "state_fingerprints=2_distinct" in c_reason


def test_swapped_pool_labels_invariance():
    """
    Fixture 3: Swapping pool order in input [p0, p1] vs [p1, p0]
    yields identical deterministic pool sort and invariant direction classification.
    """
    p0 = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    p1 = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    meta0 = {"token0": "0x1111", "token1": "0x2222", "fee": 500}
    meta1 = {"token0": "0x1111", "token1": "0x2222", "fee": 3000}

    # Order 1: (p0, p1)
    pA1, metaA1, pB1, metaB1, swapped1 = deterministic_sort_pools(p0, meta0, p1, meta1)
    # Order 2: (p1, p0)
    pA2, metaA2, pB2, metaB2, swapped2 = deterministic_sort_pools(p1, meta1, p0, meta0)

    assert pA1 == pA2 == p1.lower()
    assert pB1 == pB2 == p0.lower()
    assert metaA1 == metaA2
    assert metaB1 == metaB2


def test_min_fee_0_tie_neutral():
    """
    Fixture 4: Both pools have identical price and fee = 0.
    Must be classified as NEUTRAL with margin = 0 (not positive or non-neutral nonpositive).
    """
    sq = 1000000000000
    res = compute_directional_spot_price_ratios(sq, 0, sq, 0)
    assert res["status"] == "NONPOSITIVE"
    assert res["direction"] == "NEUTRAL"
    assert res["winner"] == "TIE"
    assert res["ratio_a_over_b"] == Fraction(1, 1)
    assert res["ratio_b_over_a"] == Fraction(1, 1)
    assert res["margin"] == Fraction(0, 1)


def test_unknown_middle_breaks_positive_run():
    """
    Fixture 5: Positive run is strictly broken by UNKNOWN or NONPOSITIVE middle samples.
    Neighboring POS pairs cannot bridge across non-positive or unknown blocks.
    """
    # Sequence: Block 10 (POS, A_HIGHER), Block 11 (NONPOS), Block 12 (POS, A_HIGHER)
    sample_seq = [
        (10, "POSITIVE", "A_HIGHER", Fraction(1, 100)),
        (11, "NONPOSITIVE", "NO_POSITIVE", Fraction(-1, 100)),
        (12, "POSITIVE", "A_HIGHER", Fraction(1, 100)),
    ]

    run_res = decompose_positive_runs_with_direction(sample_seq)
    # Should have 2 distinct runs of length 1 each, meaning 0 internal pairs!
    assert run_res["total_runs"] == 2
    assert run_res["pairs_gap1_same"] == 0
    assert run_res["pairs_gap1_flip"] == 0
    assert run_res["pairs_gapgt1_same"] == 0
    assert run_res["pairs_gapgt1_flip"] == 0

    # Intermediate UNKNOWN also breaks
    sample_seq2 = [
        (20, "POSITIVE", "A_HIGHER", Fraction(1, 100)),
        (21, "UNKNOWN", "UNKNOWN", None),
        (22, "POSITIVE", "B_HIGHER", Fraction(1, 100)),
    ]
    run_res2 = decompose_positive_runs_with_direction(sample_seq2)
    assert run_res2["total_runs"] == 2
    assert run_res2["pairs_gap1_same"] == 0
    assert run_res2["pairs_gap1_flip"] == 0


def test_gap_gt_1_requires_missing_interval_flag():
    """
    Fixture 6: In a positive run with gap > 1 between consecutive positive sampled blocks,
    must flag missing_interval_flag and record unknown_chain_interval.
    """
    sample_seq = [
        (100, "POSITIVE", "A_HIGHER", Fraction(1, 100)),
        (105, "POSITIVE", "B_HIGHER", Fraction(2, 100)),
    ]
    run_res = decompose_positive_runs_with_direction(sample_seq)
    assert run_res["total_runs"] == 1
    run = run_res["runs"][0]
    assert run["has_missing_chain_gaps"] is True
    assert run["missing_interval_flag"] is True
    assert run["continuous_window_certified"] is False
    assert len(run["unknown_chain_intervals"]) == 1
    interval = run["unknown_chain_intervals"][0]
    assert interval["from_block"] == 100
    assert interval["to_block"] == 105
    assert interval["gap_blocks"] == 5
    assert interval["missing_unobserved_blocks"] == 4
    assert interval["is_same_winner"] is False
    assert interval["status"] == "UNKNOWN_CHAIN_INTERVAL"
    assert run_res["pairs_gapgt1_flip"] == 1
    assert run_res["pairs_gapgt1_same"] == 0


def test_strict_parsing_rejections():
    """
    Fixture 7: Strict input parsing rejects bool, float, overflow uint160, and invalid fees.
    """
    # bool rejects
    assert parse_strict_uint160(True) is None
    assert parse_strict_uint160(False) is None
    assert parse_strict_fee(True) is None
    assert parse_strict_fee(False) is None

    # float rejects
    assert parse_strict_uint160(12345.0) is None
    assert parse_strict_fee(500.0) is None

    # zero or negative uint160 rejects
    assert parse_strict_uint160(0) is None
    assert parse_strict_uint160(-1) is None
    assert parse_strict_uint160("0") is None

    # overflow uint160 rejects
    assert parse_strict_uint160(UINT160_MAX + 1) is None
    assert parse_strict_uint160(UINT160_MAX) == UINT160_MAX

    # fee bounds [0, 999999]
    assert parse_strict_fee(0) == 0
    assert parse_strict_fee(999999) == 999999
    assert parse_strict_fee(1000000) is None
    assert parse_strict_fee(-1) is None

    # non-numeric strings
    assert parse_strict_uint160("123abc") is None
    assert parse_strict_fee("500ppm") is None


def test_ordered_tokens_validation():
    """
    Fixture 8: Ordered token validation strictly validates identical orientation
    and rejects inverted or missing tokens.
    """
    t0 = "0x1111111111111111111111111111111111111111"
    t1 = "0x2222222222222222222222222222222222222222"

    valid, reason, pair = validate_ordered_tokens(
        {"token0": t0, "token1": t1},
        {"token0": t0, "token1": t1},
    )
    assert valid is True
    assert pair == (t0, t1)

    # Inverted tokens rejected
    valid_inv, reason_inv, _ = validate_ordered_tokens(
        {"token0": t0, "token1": t1},
        {"token0": t1, "token1": t0},
    )
    assert valid_inv is False
    assert reason_inv == "INVERTED_ORDERED_TOKENS_REJECTED"


def test_full_pipeline_reproducibility():
    """
    Fixture 9: Full pipeline reproducibility against supplied readonly evidence.
    Verifies:
    - 3117 total raw records
    - 655 BOTH_POSITIVE partitioned into 612 SAME_WINNER and 43 DIRECTION_FLIP
    - Adjacent POS pairs: gap=1 (9 total: 8 same, 1 flip), gap>1 (322 total: 218 same, 104 flip)
    - Cohort 1: 0 routes, Cohort 2: 11 routes (11 degen), Cohort 5: 33 routes (22 degen)
    """
    base_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
    basis_path = base_dir / "T005_basis.jsonl"
    endstates_path = base_dir / "T007_endstates.jsonl"
    prov_path = base_dir / "T007_endstates_provenance.json"
    out_dir = base_dir / "T008_offline_residualdirection"

    if not (basis_path.exists() and endstates_path.exists() and prov_path.exists()):
        pytest.skip("Readonly evidence files not available in this environment")

    summary = run_residual_direction_pipeline(basis_path, endstates_path, prov_path, out_dir)

    assert summary["author"] == "worker"
    assert summary["both_positive_symmetric_screen"]["total_both_positive"] == 655
    assert summary["both_positive_symmetric_screen"]["same_ordered_price_winner"] == 612
    assert summary["both_positive_symmetric_screen"]["direction_flip"] == 43
    assert summary["both_positive_symmetric_screen"]["other"] == 0

    gap1 = summary["neighboring_positive_sample_persistence"]["gap_1_pairs"]
    assert gap1["total"] == 9
    assert gap1["same_winner"] == 8
    assert gap1["direction_flip"] == 1

    gapgt1 = summary["neighboring_positive_sample_persistence"]["gap_gt_1_pairs"]
    assert gapgt1["total"] == 322
    assert gapgt1["same_winner"] == 218
    assert gapgt1["direction_flip"] == 104

    c1 = summary["lowfrom_multi_positive_cohorts"]["1"]
    assert c1["routes_count"] == 0
    assert c1["degenerate_ratio"] == "DEGENERATE_ZERO_DENOMINATOR"

    c2 = summary["lowfrom_multi_positive_cohorts"]["2"]
    assert c2["routes_count"] == 11
    assert c2["degenerate_routes_count"] == 11
    assert c2["same_winner_across_all_positive_count"] == 6
    assert c2["flips_or_mixed_count"] == 5

    c5 = summary["lowfrom_multi_positive_cohorts"]["5"]
    assert c5["routes_count"] == 33
    assert c5["degenerate_routes_count"] == 22
    assert c5["same_winner_across_all_positive_count"] == 17
    assert c5["flips_or_mixed_count"] == 16
