"""
test_t008_low_route_pool_context.py

Comprehensive test suite for T008 Offline Low Route Pool Context Census.
Tests required properties:
- sharedbothpooldedup: transactions touching both pools are deduped, no double counting
- tokenstoredorderdifferentnot exactroute: reversed/different token stored order is categorized as other stored projection
- largerpoolprojection: multi-hop / 3+ pool projections categorized as other stored projection
- knowncashunknown handling: missing net_usd tracked as unknown_net_count, known cash uses Decimal
- sametxexcludedothers: endpoint associated tx excluded from its own co-occurrence counts
- bandboundarytypedints no bool: band boundaries strictly typed integers, rejecting booleans
- missinghash invalid: missing or empty tx_hash rejected as invalid
- input file SHA integrity verification
- dynamic verdict assembly without static hardcoding
- full pipeline execution and worker delivery output integrity
"""

import os
import json
import pytest
from decimal import Decimal

from tools.chain_census.t008_low_route_pool_context import (
    compute_sha256,
    validate_band_boundaries,
    load_basis_data,
    load_population_targets,
    analyze_pool_exposure,
    analyze_sample_cooccurrence,
    compile_summary_and_verdicts,
    run_pipeline,
    DEFAULT_BASIS_PATH,
    DEFAULT_POPULATION_PATH,
    DEFAULT_COHORTS_PATH,
    DEFAULT_OUT_DIR,
    EXPECTED_BASIS_SHA,
    EXPECTED_POPULATION_SHA,
    EXPECTED_COHORTS_SHA,
    BAND_OFFSETS,
)


def test_input_file_hashes():
    """Verify exact SHA256 of all supplied read-only evidence files."""
    assert compute_sha256(DEFAULT_BASIS_PATH) == EXPECTED_BASIS_SHA
    assert compute_sha256(DEFAULT_POPULATION_PATH) == EXPECTED_POPULATION_SHA
    assert compute_sha256(DEFAULT_COHORTS_PATH) == EXPECTED_COHORTS_SHA


def test_shared_both_pool_dedup():
    """
    Test sharedbothpooldedup:
    A transaction touching both target pools must be counted in pool0, pool1, both_pools,
    and exactly once in touching_either_pool (no double counting).
    Conservation: len(either) == len(pool0) + len(pool1) - len(both).
    """
    p0 = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    p1 = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    t0 = "0x1111111111111111111111111111111111111111"
    t1 = "0x2222222222222222222222222222222222222222"

    targets = [{
        "target_index": 0,
        "candidate_pair_id": "pair_test__pools_test",
        "ordered_tokens": [t0, t1],
        "pools": [p0, p1],
        "positive_blocks": [100],
        "historical_n": 5,
        "observed_from": 2,
        "degen": False,
    }]

    mock_txs = [
        # tx1 touches both pools
        {
            "tx_hash": "0x0001",
            "block_number": 100,
            "transaction_index": 1,
            "invoker_from": "0xuser1",
            "pools": [p0, p1],
            "tokens": [t0, t1],
            "swap_count": 2,
            "net_usd": Decimal("10.0"),
            "raw_net_usd": 10.0,
        },
        # tx2 touches only p0
        {
            "tx_hash": "0x0002",
            "block_number": 100,
            "transaction_index": 2,
            "invoker_from": "0xuser2",
            "pools": [p0],
            "tokens": [t0, t1],
            "swap_count": 1,
            "net_usd": Decimal("5.0"),
            "raw_net_usd": 5.0,
        },
        # tx3 touches only p1
        {
            "tx_hash": "0x0003",
            "block_number": 101,
            "transaction_index": 3,
            "invoker_from": "0xuser3",
            "pools": [p1],
            "tokens": [t0, t1],
            "swap_count": 1,
            "net_usd": Decimal("7.0"),
            "raw_net_usd": 7.0,
        },
    ]

    results = analyze_pool_exposure(targets, mock_txs)
    res = results[0]
    counts = res["counts"]

    assert counts["touching_pool0_txs"] == 2  # tx1, tx2
    assert counts["touching_pool1_txs"] == 2  # tx1, tx3
    assert counts["touching_both_pools_txs"] == 1  # tx1 only
    # Crucial dedup assertion: exactly 3 distinct txs, NOT 2 + 2 = 4!
    assert counts["touching_either_pool_txs"] == 3
    assert counts["touching_either_pool_txs"] == counts["touching_pool0_txs"] + counts["touching_pool1_txs"] - counts["touching_both_pools_txs"]


def test_token_stored_order_different_not_exact_route():
    """
    Test tokenstoredorderdifferentnot exactroute:
    If transaction tokens order is reversed compared to target ordered_tokens,
    it must NOT be counted as same_exact_two_pool_route, but as other_stored_route_projection.
    """
    p0 = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    p1 = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    t0 = "0x1111111111111111111111111111111111111111"
    t1 = "0x2222222222222222222222222222222222222222"

    targets = [{
        "target_index": 0,
        "candidate_pair_id": "pair_test",
        "ordered_tokens": [t0, t1],  # strict order t0, t1
        "pools": [p0, p1],
        "positive_blocks": [100],
        "historical_n": 5,
        "observed_from": 2,
        "degen": False,
    }]

    mock_txs = [
        # Tx with REVERSED token stored order [t1, t0]
        {
            "tx_hash": "0xreversed",
            "block_number": 100,
            "transaction_index": 1,
            "invoker_from": "0xuser1",
            "pools": [p0, p1],
            "tokens": [t1, t0],  # Different stored order!
            "swap_count": 2,
            "net_usd": Decimal("15.0"),
            "raw_net_usd": 15.0,
        },
        # Tx with MATCHING token stored order [t0, t1]
        {
            "tx_hash": "0xexact",
            "block_number": 100,
            "transaction_index": 2,
            "invoker_from": "0xuser2",
            "pools": [p0, p1],
            "tokens": [t0, t1],  # Exact order!
            "swap_count": 2,
            "net_usd": Decimal("20.0"),
            "raw_net_usd": 20.0,
        }
    ]

    results = analyze_pool_exposure(targets, mock_txs)
    res = results[0]
    counts = res["counts"]

    # Only 0xexact should be counted as exact two-pool route
    assert counts["same_exact_two_pool_route_txs"] == 1
    # 0xreversed must be counted as other stored route projection
    assert counts["other_stored_route_projection_txs"] == 1
    assert counts["touching_either_pool_txs"] == 2


def test_larger_pool_projection():
    """
    Test largerpoolprojection:
    A transaction touching target pools [p0, p1] plus an additional pool p2 (3 pools / swap_count 3)
    must be classified as other_stored_route_projection, NOT same_exact_two_pool_route.
    """
    p0 = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    p1 = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    p2 = "0xcccccccccccccccccccccccccccccccccccccccc"
    t0 = "0x1111111111111111111111111111111111111111"
    t1 = "0x2222222222222222222222222222222222222222"
    t2 = "0x3333333333333333333333333333333333333333"

    targets = [{
        "target_index": 0,
        "candidate_pair_id": "pair_test",
        "ordered_tokens": [t0, t1],
        "pools": [p0, p1],
        "positive_blocks": [100],
        "historical_n": 5,
        "observed_from": 2,
        "degen": False,
    }]

    mock_txs = [
        # 3-leg larger pool projection
        {
            "tx_hash": "0xlarger",
            "block_number": 100,
            "transaction_index": 1,
            "invoker_from": "0xuser1",
            "pools": [p0, p1, p2],  # Larger projection!
            "tokens": [t0, t1, t2],
            "swap_count": 3,
            "net_usd": Decimal("30.0"),
            "raw_net_usd": 30.0,
        }
    ]

    results = analyze_pool_exposure(targets, mock_txs)
    res = results[0]
    counts = res["counts"]

    assert counts["same_exact_two_pool_route_txs"] == 0
    assert counts["other_stored_route_projection_txs"] == 1
    assert counts["touching_both_pools_txs"] == 1
    assert counts["touching_either_pool_txs"] == 1


def test_known_cash_unknown_handling():
    """
    Test knowncashunknown handling:
    Missing net_usd (None) must be tracked as unknown_net_count,
    and valid net_usd must be summed via Decimal with exact conservation.
    """
    p0 = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    p1 = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    t0 = "0x1111111111111111111111111111111111111111"
    t1 = "0x2222222222222222222222222222222222222222"

    targets = [{
        "target_index": 0,
        "candidate_pair_id": "pair_test",
        "ordered_tokens": [t0, t1],
        "pools": [p0, p1],
        "positive_blocks": [100],
        "historical_n": 5,
        "observed_from": 2,
        "degen": False,
    }]

    mock_txs = [
        {
            "tx_hash": "0xknown",
            "block_number": 100,
            "transaction_index": 1,
            "invoker_from": "0xuser1",
            "pools": [p0, p1],
            "tokens": [t0, t1],
            "swap_count": 2,
            "net_usd": Decimal("12.345678901234567890"),
            "raw_net_usd": 12.345678901234567890,
        },
        {
            "tx_hash": "0xunknown",
            "block_number": 100,
            "transaction_index": 2,
            "invoker_from": "0xuser2",
            "pools": [p0, p1],
            "tokens": [t0, t1],
            "swap_count": 2,
            "net_usd": None,  # Missing/unknown net USD
            "raw_net_usd": None,
        }
    ]

    results = analyze_pool_exposure(targets, mock_txs)
    fin = results[0]["financials"]

    assert fin["exact_route_known_net_usd"] == Decimal("12.345678901234567890")
    assert fin["exact_route_unknown_net_count"] == 1
    assert fin["pool_context_known_net_usd"] == Decimal("12.345678901234567890")
    assert fin["pool_context_unknown_net_count"] == 1


def test_same_tx_excluded_others():
    """
    Test sametxexcludedothers:
    The endpoint-associated transaction itself must NOT be counted as a co-occurring other transaction.
    Before and after ordering relative to sample tx must be correctly computed.
    """
    p0 = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    p1 = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    t0 = "0x1111111111111111111111111111111111111111"
    t1 = "0x2222222222222222222222222222222222222222"

    targets = [{
        "target_index": 0,
        "candidate_pair_id": "pair_test",
        "ordered_tokens": [t0, t1],
        "pools": [p0, p1],
        "positive_blocks": [500],
        "historical_n": 5,
        "observed_from": 2,
        "degen": False,
    }]

    mock_txs = [
        # Sample tx itself (tx_index = 5)
        {
            "tx_hash": "0xsample_endpoint_tx",
            "block_number": 500,
            "transaction_index": 5,
            "invoker_from": "0xuser1",
            "pools": [p0, p1],
            "tokens": [t0, t1],
            "swap_count": 2,
            "net_usd": Decimal("10.0"),
            "raw_net_usd": 10.0,
        },
        # Other tx in same block BEFORE sample (tx_index = 2)
        {
            "tx_hash": "0xother_before",
            "block_number": 500,
            "transaction_index": 2,
            "invoker_from": "0xuser2",
            "pools": [p0],
            "tokens": [t0, t1],
            "swap_count": 1,
            "net_usd": Decimal("5.0"),
            "raw_net_usd": 5.0,
        },
        # Other tx in same block AFTER sample (tx_index = 8)
        {
            "tx_hash": "0xother_after",
            "block_number": 500,
            "transaction_index": 8,
            "invoker_from": "0xuser3",
            "pools": [p1],
            "tokens": [t0, t1],
            "swap_count": 1,
            "net_usd": Decimal("8.0"),
            "raw_net_usd": 8.0,
        },
    ]

    rows = analyze_sample_cooccurrence(targets, mock_txs, band_offsets=[1, 8, 32])
    row = rows[0]

    assert row["has_actual_source_hash_join"] is True
    assert row["endpoint_associated_tx_hash"] == "0xsample_endpoint_tx"
    assert row["endpoint_associated_tx_index"] == 5

    same_blk = row["same_block_cooccurrence"]
    # Total other txs in same block: exactly 2 (sample tx is excluded!)
    assert same_blk["pool_context_other_txs_count"] == 2
    assert same_blk["before_associated_tx_count"] == 1
    assert same_blk["after_associated_tx_count"] == 1


def test_band_boundary_typed_ints_no_bool():
    """
    Test bandboundarytypedints no bool:
    Band boundaries must be strictly positive typed integers.
    Passing boolean values like True/False or floats/strings must raise TypeError.
    """
    # Valid positive integers
    validate_band_boundaries([1, 8, 32])

    # Rejection of boolean
    with pytest.raises(TypeError, match="Band boundary must be a typed integer, got boolean"):
        validate_band_boundaries([True, 8, 32])

    with pytest.raises(TypeError, match="Band boundary must be a typed integer, got boolean"):
        validate_band_boundaries([1, False, 32])

    # Rejection of non-integer
    with pytest.raises(TypeError, match="Band boundary must be a typed integer, got float"):
        validate_band_boundaries([1.0, 8, 32])

    # Rejection of zero or negative
    with pytest.raises(ValueError, match="Band boundary must be positive integer"):
        validate_band_boundaries([0, 8, 32])


def test_missing_hash_invalid(tmp_path):
    """
    Test missinghash invalid:
    Basis records without tx_hash or with empty tx_hash must be rejected as invalid.
    """
    # Create invalid fixture file in external tmp_path
    invalid_file = tmp_path / "invalid_basis.jsonl"
    invalid_file.write_text(json.dumps({
        "type": "incumbent",
        "block_number": 81709345,
        "transaction_index": 3,
        "validation_status": "CONFIRMED",
        # tx_hash is intentionally omitted!
        "pools": ["0xpool1", "0xpool2"],
    }) + "\n")

    with pytest.raises(ValueError, match="missing or empty tx_hash"):
        load_basis_data(str(invalid_file))


def test_dynamic_verdicts_not_hardcoded():
    """
    Test that verdicts are assembled dynamically from computed variables,
    not hardcoded static strings, and reflect actual data states.
    """
    # Mock scenario 1: High competition
    exp_high = [{
        "target_index": 0,
        "candidate_pair_id": "pair_0",
        "target_observed_from": 2,
        "is_degenerate": False,
        "actors": {
            "pool_context_distinct_observed_from": 25,
            "extra_actors_count": 23,
        }
    }]
    coocc = [{
        "same_block_cooccurrence": {"pool_context_other_txs_count": 1},
        "preceding_bands_cooccurrence": {"pool_context": {"preceding_8": 2}},
        "trailing_bands_cooccurrence": {"pool_context": {"trailing_8": 3}},
    }]
    summary_high = compile_summary_and_verdicts(exp_high, coocc)
    verdict_high = summary_high["dynamic_assembled_verdicts"]["verdict_competition_status"]
    assert "LOW_COMPETITION_NOT_CERTIFIED" in verdict_high
    assert "POOL_CONTEXT_ACTOR_EXPANSION_SIGNIFICANT" in summary_high["dynamic_assembled_verdicts"]["verdict_actor_expansion"]
    assert "23.00" in summary_high["dynamic_assembled_verdicts"]["verdict_actor_expansion"]

    # Mock scenario 2: Degenerate sample
    exp_degen = [{
        "target_index": 0,
        "candidate_pair_id": "pair_0",
        "target_observed_from": 2,
        "is_degenerate": True,  # n < 5
        "actors": {
            "pool_context_distinct_observed_from": 2,
            "extra_actors_count": 0,
        }
    }]
    summary_degen = compile_summary_and_verdicts(exp_degen, coocc)
    assert "DEGENERACY_IDENTIFIED" in summary_degen["dynamic_assembled_verdicts"]["verdict_degeneracy_audit"]
    assert "LOW_COMPETITION_NOT_CERTIFIED" in summary_degen["dynamic_assembled_verdicts"]["verdict_competition_status"]


def test_full_pipeline_execution():
    """
    Execute full pipeline on actual read-only evidence files.
    Verify execution succeeds, all 33 targets are analyzed,
    exact SHA integrity holds, and delivery manifest is produced.
    """
    res = run_pipeline(
        basis_path=DEFAULT_BASIS_PATH,
        population_path=DEFAULT_POPULATION_PATH,
        cohorts_path=DEFAULT_COHORTS_PATH,
        out_dir=DEFAULT_OUT_DIR,
    )

    summary = res["summary"]
    metrics = res["worker_delivery"]["metrics_summary"]

    assert metrics["total_targets"] == 33
    assert metrics["exact_from_lte_5"] == 33
    assert metrics["degenerate_targets_count"] == 22
    assert metrics["non_degenerate_targets_count"] == 11

    # Verify output files exist and match hashes
    out_files = [
        "primary_independent_pool_context.json",
        "sample_cooccurrence_matrix.json",
        "pool_context_summary.json",
        "worker_delivery.json",
    ]
    for fn in out_files:
        fp = os.path.join(DEFAULT_OUT_DIR, fn)
        assert os.path.exists(fp), f"Missing output file: {fp}"
        assert compute_sha256(fp) == res["output_hashes"][fn]
