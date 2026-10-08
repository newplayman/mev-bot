"""
test_t008_low_route_pool_context.py

Comprehensive test suite for T008 Offline Low Route Pool Context Census.
Tests required properties:
- confirmedSink inclusion: load_basis_data includes both CONFIRMED and CONFIRMED_SINK (12,403 records)
- metadataordered vs storedprojectionpartition: unordered token pair matches input historical_n and observed_from, while strict stored order is partitioned side-by-side
- actualhashsourceunique vs ambiguoushashunknown: unique endstate yields verified join; ambiguous/missing yields unknown
- sourcehashjoin notfirstpooltouch: join is strictly based on endstate tx_hash, not guessing first pool-touching transaction
- strictboolblock false/int/EVMids: strict type checking rejecting booleans and validating EVM hex addresses
- duplicateconflicthash invalidatewhole: duplicate conflicting transaction hashes invalidate the entire load
- Decimalnan/inf nullunknown: Decimal NaN, Infinity, and null are safely classified as unknown cash
- sharedbothpooldedup: transactions touching both pools are deduped, no double counting
- sametxexcludedothers: endpoint associated tx excluded from its own co-occurrence counts
- input file SHA integrity verification across all 5 read-only evidence files
- dynamic verdict assembly without static hardcoding
- full pipeline execution writing pool_context_details.json and NEVER primary_* files
"""

import os
import json
import pytest
import tempfile
from decimal import Decimal

from tools.chain_census.t008_low_route_pool_context import (
    compute_sha256,
    validate_band_boundaries,
    validate_block_number,
    canonicalize_address,
    load_basis_data,
    load_endstates_data,
    load_population_targets,
    analyze_pool_exposure,
    analyze_sample_cooccurrence,
    compile_summary_and_verdicts,
    run_pipeline,
    DEFAULT_BASIS_PATH,
    DEFAULT_POPULATION_PATH,
    DEFAULT_COHORTS_PATH,
    DEFAULT_ENDSTATES_PATH,
    DEFAULT_ENDSTATES_PROVENANCE_PATH,
    EXPECTED_BASIS_SHA,
    EXPECTED_POPULATION_SHA,
    EXPECTED_COHORTS_SHA,
    EXPECTED_ENDSTATES_SHA,
    EXPECTED_ENDSTATES_PROVENANCE_SHA,
    BAND_OFFSETS,
)


def test_input_file_hashes():
    """Verify exact SHA256 of all 5 supplied read-only evidence files."""
    assert compute_sha256(DEFAULT_BASIS_PATH) == EXPECTED_BASIS_SHA
    assert compute_sha256(DEFAULT_POPULATION_PATH) == EXPECTED_POPULATION_SHA
    assert compute_sha256(DEFAULT_COHORTS_PATH) == EXPECTED_COHORTS_SHA
    assert compute_sha256(DEFAULT_ENDSTATES_PATH) == EXPECTED_ENDSTATES_SHA
    assert compute_sha256(DEFAULT_ENDSTATES_PROVENANCE_PATH) == EXPECTED_ENDSTATES_PROVENANCE_SHA


def test_confirmed_sink_inclusion():
    """
    Test confirmedSink inclusion:
    Must load both CONFIRMED and CONFIRMED_SINK valid basis records.
    Total records from T005_basis must equal 12,403 (6,610 CONFIRMED + 5,793 CONFIRMED_SINK).
    """
    txs, meta, stats = load_basis_data(DEFAULT_BASIS_PATH)
    assert len(txs) == 12403
    assert stats["confirmed_count"] == 6610
    assert stats["confirmed_sink_count"] == 5793
    assert stats["known_net_usd_count"] == 12254
    assert stats["unknown_net_usd_count"] == 149
    assert stats["confirmed_count"] + stats["confirmed_sink_count"] == 12403


def test_metadata_ordered_vs_stored_projection_partition():
    """
    Test metadataordered vs storedprojectionpartition:
    Verify that metadata-ordered route (unordered two-pool set, unordered pair tokens)
    correctly matches historical_n and observed_from (e.g. Target #0 matches 2 and 2),
    while strict stored token appearance order is partitioned side-by-side.
    """
    p0 = "0x5496c765d80b1706d6da0442be08a120c224bef8"
    p1 = "0xc97894fc00c6eeb060838559d905b4c2253fd429"
    t0 = "0x05a3d1cd21d0c88145e82600e62e7e496e0f222b"
    t1 = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"

    target = {
        "target_index": 0,
        "candidate_pair_id": "pair_0",
        "ordered_tokens": [t0, t1],  # metadata order
        "pools": [p0, p1],
        "positive_blocks": [81719782, 81901619],
        "historical_n": 2,
        "observed_from": 2,
        "degen": True,
    }

    # Two transactions where swap flow appearance is [t1, t0] (reversed from metadata order [t0, t1])
    mock_txs = [
        {
            "tx_hash": "0x0001",
            "block_number": 81719782,
            "transaction_index": 1,
            "invoker_from": "0x1111111111111111111111111111111111111111",
            "pools": [p0, p1],
            "tokens": [t1, t0],  # reversed appearance
            "swap_count": 2,
            "net_usd": Decimal("100.0"),
            "raw_net_usd": 100.0,
        },
        {
            "tx_hash": "0x0002",
            "block_number": 81901619,
            "transaction_index": 2,
            "invoker_from": "0x2222222222222222222222222222222222222222",
            "pools": [p0, p1],
            "tokens": [t1, t0],  # reversed appearance
            "swap_count": 2,
            "net_usd": Decimal("200.0"),
            "raw_net_usd": 200.0,
        },
    ]

    results = analyze_pool_exposure([target], mock_txs)
    res = results[0]

    # Metadata exact route correctly identifies 2 transactions and 2 distinct actors
    assert res["counts"]["metadata_exact_two_pool_route_txs"] == 2
    assert res["actors"]["metadata_exact_route_distinct_observed_from"] == 2
    assert res["counts"]["metadata_exact_two_pool_route_txs"] == target["historical_n"]
    assert res["actors"]["metadata_exact_route_distinct_observed_from"] == target["observed_from"]

    # Strict stored token order projection isolates sequence sensitivity side-by-side
    assert res["counts"]["strict_stored_token_order_route_txs"] == 0
    assert res["counts"]["other_stored_route_projection_txs"] == 2

    # Conservation holds for both partitions
    assert res["counts"]["touching_either_pool_txs"] == res["counts"]["metadata_exact_two_pool_route_txs"] + res["counts"]["other_metadata_route_projection_txs"]
    assert res["counts"]["touching_either_pool_txs"] == res["counts"]["strict_stored_token_order_route_txs"] + res["counts"]["other_stored_route_projection_txs"]


def test_actual_hash_source_unique_vs_ambiguous_hash_unknown():
    """
    Test actualhashsourceunique vs ambiguoushashunknown:
    When endstate source hash is unique, has_actual_source_hash_join is True.
    When endstate is ambiguous or missing, has_actual_source_hash_join is False,
    and before/after counts are marked 'unknown' with no causal before/after claim.
    """
    p0 = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    p1 = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    t0 = "0x1111111111111111111111111111111111111111"
    t1 = "0x2222222222222222222222222222222222222222"

    target = {
        "target_index": 0,
        "candidate_pair_id": "pair_test",
        "ordered_tokens": [t0, t1],
        "pools": [p0, p1],
        "positive_blocks": [100, 200],  # 100 has unique endstate, 200 has no endstate
        "historical_n": 2,
        "observed_from": 2,
        "degen": True,
    }

    mock_txs = [
        {
            "tx_hash": "0xunique100",
            "block_number": 100,
            "transaction_index": 5,
            "invoker_from": "0xuser1",
            "pools": [p0, p1],
            "tokens": [t0, t1],
            "swap_count": 2,
            "net_usd": Decimal("10.0"),
            "raw_net_usd": 10.0,
        },
        {
            "tx_hash": "0xother100",
            "block_number": 100,
            "transaction_index": 2,
            "invoker_from": "0xuser2",
            "pools": [p0],
            "tokens": [t0, t1],
            "swap_count": 1,
            "net_usd": Decimal("5.0"),
            "raw_net_usd": 5.0,
        },
        {
            "tx_hash": "0xsome200",
            "block_number": 200,
            "transaction_index": 3,
            "invoker_from": "0xuser3",
            "pools": [p0, p1],
            "tokens": [t0, t1],
            "swap_count": 2,
            "net_usd": Decimal("15.0"),
            "raw_net_usd": 15.0,
        }
    ]

    # Endstates dict only has block 100
    endstates_map = {
        (100, frozenset([p0, p1])): {"tx_hash": "0xunique100", "arbitrage_block": 100}
    }

    coocc = analyze_sample_cooccurrence([target], mock_txs, endstates_by_block_pools=endstates_map)

    # Block 100 has verified join
    row100 = coocc[0]
    assert row100["sample_block"] == 100
    assert row100["has_actual_source_hash_join"] is True
    assert row100["endpoint_associated_tx_hash"] == "0xunique100"
    assert row100["same_block_cooccurrence"]["before_associated_tx_count"] == 1  # tx at index 2 < 5
    assert row100["same_block_cooccurrence"]["after_associated_tx_count"] == 0

    # Block 200 has missing endstate -> unknown
    row200 = coocc[1]
    assert row200["sample_block"] == 200
    assert row200["has_actual_source_hash_join"] is False
    assert row200["endpoint_associated_tx_hash"] is None
    assert row200["same_block_cooccurrence"]["before_associated_tx_count"] == "unknown"
    assert row200["same_block_cooccurrence"]["after_associated_tx_count"] == "unknown"


def test_source_hash_join_not_first_pool_touch():
    """
    Test sourcehashjoin notfirstpooltouch:
    Sample co-occurrence must join strictly on actual source endstate tx_hash,
    NOT by guessing the first pool-touching transaction in the block!
    """
    p0 = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    p1 = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    t0 = "0x1111111111111111111111111111111111111111"
    t1 = "0x2222222222222222222222222222222222222222"

    target = {
        "target_index": 0,
        "candidate_pair_id": "pair_test",
        "ordered_tokens": [t0, t1],
        "pools": [p0, p1],
        "positive_blocks": [100],
        "historical_n": 1,
        "observed_from": 1,
        "degen": True,
    }

    mock_txs = [
        # First pool-touching transaction in block (competing bot at index 1)
        {
            "tx_hash": "0xfirst_pool_touch_competing",
            "block_number": 100,
            "transaction_index": 1,
            "invoker_from": "0xcompetitor",
            "pools": [p0, p1],
            "tokens": [t0, t1],
            "swap_count": 2,
            "net_usd": Decimal("20.0"),
            "raw_net_usd": 20.0,
        },
        # Genuine source transaction at index 4
        {
            "tx_hash": "0xgenuine_source_tx",
            "block_number": 100,
            "transaction_index": 4,
            "invoker_from": "0xsource_bot",
            "pools": [p0, p1],
            "tokens": [t0, t1],
            "swap_count": 2,
            "net_usd": Decimal("50.0"),
            "raw_net_usd": 50.0,
        }
    ]

    # Endstate points to 0xgenuine_source_tx, NOT the first tx
    endstates_map = {
        (100, frozenset([p0, p1])): {"tx_hash": "0xgenuine_source_tx", "arbitrage_block": 100}
    }

    coocc = analyze_sample_cooccurrence([target], mock_txs, endstates_by_block_pools=endstates_map)
    row = coocc[0]

    # Must bind to genuine source, NOT first pool touch
    assert row["has_actual_source_hash_join"] is True
    assert row["endpoint_associated_tx_hash"] == "0xgenuine_source_tx"
    assert row["endpoint_associated_tx_index"] == 4
    # Competing tx at index 1 is correctly counted as BEFORE the genuine source tx
    assert row["same_block_cooccurrence"]["before_associated_tx_count"] == 1
    assert row["same_block_cooccurrence"]["after_associated_tx_count"] == 0


def test_strict_bool_block_and_evm_ids():
    """
    Test strictboolblock false/int/EVMids:
    Ensures booleans are strictly rejected for block numbers or band boundaries,
    and EVM address format is strictly validated (42 hex chars).
    """
    # 1. Band boundaries reject boolean
    with pytest.raises(TypeError, match="Band boundary must be a typed integer, got boolean"):
        validate_band_boundaries([True])

    with pytest.raises(TypeError, match="Band boundary must be a typed integer, got str"):
        validate_band_boundaries(["1"])  # type: ignore

    # 2. Block numbers reject boolean
    with pytest.raises(TypeError, match="Block number must be typed integer, got boolean"):
        validate_block_number(False)

    with pytest.raises(TypeError, match="Block number must be typed integer, got str"):
        validate_block_number("81719782")

    # 3. EVM address and pool ID validation
    valid_addr = canonicalize_address("0x5496c765d80b1706d6da0442be08a120c224bef8")
    assert valid_addr == "0x5496c765d80b1706d6da0442be08a120c224bef8"
    valid_pool_id = canonicalize_address("0xfbadffca5e8dfa71f33f9cd22bb5ceaab6ad9e17b6f1ce8f0c21012bac3e2db3")
    assert valid_pool_id == "0xfbadffca5e8dfa71f33f9cd22bb5ceaab6ad9e17b6f1ce8f0c21012bac3e2db3"

    # Non-hex address rejected
    with pytest.raises(ValueError, match="Invalid EVM identifier hex characters"):
        canonicalize_address("0xZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZ")

    # Wrong length address rejected
    with pytest.raises(ValueError, match="Invalid EVM identifier length"):
        canonicalize_address("0x1234")


def test_duplicate_conflict_hash_invalidate_whole():
    """
    Test duplicateconflicthash invalidatewhole:
    If duplicate conflicting transactions exist with the same tx_hash,
    load_basis_data must raise ValueError and invalidate the whole dataset.
    """
    tmp_dir = tempfile.mkdtemp(prefix="test_t008_duplicate_")
    conflict_basis_file = os.path.join(tmp_dir, "conflict_basis.jsonl")

    row1 = {
        "tx_hash": "0xduplicate_hash_1",
        "block_number": 100,
        "transaction_index": 1,
        "validation_status": "CONFIRMED",
        "pools": ["0x5496c765d80b1706d6da0442be08a120c224bef8", "0xc97894fc00c6eeb060838559d905b4c2253fd429"],
        "tokens": ["0x05a3d1cd21d0c88145e82600e62e7e496e0f222b", "0x5fc5360d0400a0fd4f2af552add042d716f1d168"],
    }
    # row2 has SAME tx_hash but conflicting block_number
    row2 = {
        "tx_hash": "0xduplicate_hash_1",
        "block_number": 200,  # CONFLICT!
        "transaction_index": 2,
        "validation_status": "CONFIRMED",
        "pools": ["0x5496c765d80b1706d6da0442be08a120c224bef8", "0xc97894fc00c6eeb060838559d905b4c2253fd429"],
        "tokens": ["0x05a3d1cd21d0c88145e82600e62e7e496e0f222b", "0x5fc5360d0400a0fd4f2af552add042d716f1d168"],
    }

    with open(conflict_basis_file, "w", encoding="utf-8") as f:
        f.write(json.dumps(row1) + "\n")
        f.write(json.dumps(row2) + "\n")

    with pytest.raises(ValueError, match="Conflicting duplicate transaction hash detected"):
        load_basis_data(conflict_basis_file)


def test_decimal_nan_inf_null_unknown():
    """
    Test Decimalnan/inf nullunknown:
    When net_usd is NaN, Infinity, or null, it is safely tracked as unknown cash,
    and unknown net count is preserved and not zero.
    """
    tmp_dir = tempfile.mkdtemp(prefix="test_t008_decimal_")
    decimal_test_file = os.path.join(tmp_dir, "decimal_basis.jsonl")

    rows = [
        # Normal positive Decimal
        {"tx_hash": "0x0001", "block_number": 1, "validation_status": "CONFIRMED", "net_usd": "100.50", "pools": ["0x5496c765d80b1706d6da0442be08a120c224bef8"]},
        # NaN net_usd
        {"tx_hash": "0x0002", "block_number": 1, "validation_status": "CONFIRMED", "net_usd": "NaN", "pools": ["0x5496c765d80b1706d6da0442be08a120c224bef8"]},
        # Infinity net_usd
        {"tx_hash": "0x0003", "block_number": 1, "validation_status": "CONFIRMED", "net_usd": "Infinity", "pools": ["0x5496c765d80b1706d6da0442be08a120c224bef8"]},
        # Null net_usd
        {"tx_hash": "0x0004", "block_number": 1, "validation_status": "CONFIRMED", "net_usd": None, "pools": ["0x5496c765d80b1706d6da0442be08a120c224bef8"]},
    ]

    with open(decimal_test_file, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    txs, meta, stats = load_basis_data(decimal_test_file)
    assert len(txs) == 4
    assert stats["known_net_usd_count"] == 1
    assert stats["unknown_net_usd_count"] == 3
    assert txs[0]["net_usd"] == Decimal("100.50")
    assert txs[1]["net_usd"] is None
    assert txs[2]["net_usd"] is None
    assert txs[3]["net_usd"] is None


def test_shared_both_pool_dedup():
    """
    Test sharedbothpooldedup:
    A transaction touching both target pools must be counted in pool0, pool1, both_pools,
    and exactly once in touching_either_pool (no double counting).
    Conservation: len(either) == len(pool0) + len(pool1) - len(both).
    """
    p0 = "0x5496c765d80b1706d6da0442be08a120c224bef8"
    p1 = "0xc97894fc00c6eeb060838559d905b4c2253fd429"
    t0 = "0x05a3d1cd21d0c88145e82600e62e7e496e0f222b"
    t1 = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"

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
            "invoker_from": "0x1111111111111111111111111111111111111111",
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
            "invoker_from": "0x2222222222222222222222222222222222222222",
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
            "invoker_from": "0x3333333333333333333333333333333333333333",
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
    assert counts["touching_either_pool_txs"] == 3
    assert counts["touching_either_pool_txs"] == counts["touching_pool0_txs"] + counts["touching_pool1_txs"] - counts["touching_both_pools_txs"]


def test_same_tx_excluded_others():
    """
    Test sametxexcludedothers:
    Endpoint associated transaction is excluded from its own co-occurrence counts.
    """
    p0 = "0x5496c765d80b1706d6da0442be08a120c224bef8"
    p1 = "0xc97894fc00c6eeb060838559d905b4c2253fd429"
    t0 = "0x05a3d1cd21d0c88145e82600e62e7e496e0f222b"
    t1 = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"

    target = {
        "target_index": 0,
        "candidate_pair_id": "pair_test",
        "ordered_tokens": [t0, t1],
        "pools": [p0, p1],
        "positive_blocks": [100],
        "historical_n": 1,
        "observed_from": 1,
        "degen": True,
    }

    # Only one tx in the block (the associated sample tx itself)
    mock_txs = [
        {
            "tx_hash": "0xself_sample_tx",
            "block_number": 100,
            "transaction_index": 1,
            "invoker_from": "0x1111111111111111111111111111111111111111",
            "pools": [p0, p1],
            "tokens": [t0, t1],
            "swap_count": 2,
            "net_usd": Decimal("10.0"),
            "raw_net_usd": 10.0,
        }
    ]

    endstates_map = {
        (100, frozenset([p0, p1])): {"tx_hash": "0xself_sample_tx", "arbitrage_block": 100}
    }

    coocc = analyze_sample_cooccurrence([target], mock_txs, endstates_by_block_pools=endstates_map)
    row = coocc[0]

    # The sample tx must be excluded from other counts: counts must be 0!
    assert row["same_block_cooccurrence"]["pool_context_other_txs_count"] == 0
    assert row["same_block_cooccurrence"]["full_basis_other_txs_count"] == 0
    assert row["same_block_cooccurrence"]["before_associated_tx_count"] == 0
    assert row["same_block_cooccurrence"]["after_associated_tx_count"] == 0


def test_dynamic_verdicts_not_hardcoded():
    """
    Test that verdicts are assembled dynamically from computed variables,
    not hardcoded static strings, and reflect actual data states.
    """
    # Scenario: Degenerate sample with competition expansion
    exp_degen = [{
        "target_index": 0,
        "candidate_pair_id": "pair_0",
        "target_observed_from": 2,
        "is_degenerate": True,  # n < 5
        "actors": {
            "pool_context_distinct_observed_from": 25,
            "extra_actors_count": 23,
        }
    }]
    coocc = [{
        "has_actual_source_hash_join": True,
        "same_block_cooccurrence": {"pool_context_other_txs_count": 1},
        "preceding_bands_cooccurrence": {"pool_context": {"preceding_8": 2}},
        "trailing_bands_cooccurrence": {"pool_context": {"trailing_8": 3}},
    }]
    summary = compile_summary_and_verdicts(exp_degen, coocc)
    verdict = summary["dynamic_assembled_verdicts"]["verdict_competition_status"]
    assert "LOW_COMPETITION_NOT_CERTIFIED" in verdict
    assert "DEGENERACY_IDENTIFIED" in summary["dynamic_assembled_verdicts"]["verdict_degeneracy_audit"]
    assert "POOL_CONTEXT_ACTOR_EXPANSION_SIGNIFICANT" in summary["dynamic_assembled_verdicts"]["verdict_actor_expansion"]
    assert "23.00" in summary["dynamic_assembled_verdicts"]["verdict_actor_expansion"]


def test_full_pipeline_execution_isolated_dir():
    """
    Execute full pipeline on actual read-only evidence files into an isolated test dir.
    Verifies execution succeeds, all 33 targets are analyzed,
    exact SHA integrity holds, pool_context_details.json is created,
    and NEVER any file starting with primary_* is written.
    """
    test_out_dir = tempfile.mkdtemp(prefix="test_t008_pipeline_")

    res = run_pipeline(
        basis_path=DEFAULT_BASIS_PATH,
        population_path=DEFAULT_POPULATION_PATH,
        cohorts_path=DEFAULT_COHORTS_PATH,
        endstates_path=DEFAULT_ENDSTATES_PATH,
        endstates_provenance_path=DEFAULT_ENDSTATES_PROVENANCE_PATH,
        out_dir=test_out_dir,
    )

    metrics = res["worker_delivery"]["metrics_summary"]

    assert metrics["total_targets"] == 33
    assert metrics["exact_from_lte_5"] == 33
    assert metrics["degenerate_targets_count"] == 22
    assert metrics["non_degenerate_targets_count"] == 11
    assert metrics["total_positive_sample_blocks"] == 86
    assert metrics["total_basis_transactions_loaded"] == 12403
    assert metrics["known_net_usd_records"] == 12254
    assert metrics["unknown_net_usd_records"] == 149

    # Verify output files exist and match hashes
    expected_files = [
        "pool_context_details.json",
        "sample_cooccurrence_matrix.json",
        "pool_context_summary.json",
        "worker_delivery.json",
    ]
    for fn in expected_files:
        fp = os.path.join(test_out_dir, fn)
        assert os.path.exists(fp), f"Missing output file: {fp}"
        assert compute_sha256(fp) == res["output_hashes"][fn]

    # Verify ABSOLUTELY NO primary_* files were written!
    written_files = os.listdir(test_out_dir)
    primary_files = [f for f in written_files if f.startswith("primary_")]
    assert len(primary_files) == 0, f"Violation: primary_* file detected: {primary_files}"
