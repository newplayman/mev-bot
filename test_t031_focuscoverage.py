#!/usr/bin/env python3
"""
Unit and integration tests for T031: Structural research-focus coverage of observed 146 confirmed cash paths.
Complies with foreground-only execution, non-deletion rules (retain fixtures with mkdtemp under TMPDIR),
and dynamic criteria verifications.
"""

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict

import pytest

from tools.chain_census.t031_focuscoverage import (
    DEFAULT_SPRAY_ACCOUNTING,
    DEFAULT_FORMAL_INPUTS,
    DEFAULT_FOCUS_WATCHLIST,
    DEFAULT_FOCUS_PAIR_PERSISTENCE,
    DEFAULT_RUN4_METRICS,
    DEFAULT_OUT_DIR,
    compute_sha256_bytes,
    compute_file_sha256_and_size,
    normalize_address,
    make_pair_key,
    load_formal_pools,
    load_focus_watchlist,
    load_focus_pair_persistence,
    load_spray_cash_subset,
    load_run4_args,
    analyze_pool_footprint,
    evaluate_cycle_structural_coverage,
    assemble_structural_coverage_verdict,
    assemble_cash_aggregation_verdict,
    assemble_pair_persistence_verdict,
    assemble_historical_continuity_verdict,
    assemble_tri_vs_2leg_capability_verdict,
    run_t031_audit,
)


def create_retained_temp_dir() -> Path:
    """
    Creates a temporary directory under TMPDIR and retains it without deletion.
    Complies strictly with non-deletion rule.
    """
    tmp_path = tempfile.mkdtemp(prefix="t031_test_retained_")
    return Path(tmp_path)


def test_absent_config():
    """
    Test absent config: when an input configuration file is missing,
    FileNotFoundError is raised and gracefully identified.
    """
    non_existent = Path("/path/that/definitely/does/not/exist_t031.json")
    with pytest.raises(FileNotFoundError):
        compute_file_sha256_and_size(non_existent)

    with pytest.raises(FileNotFoundError):
        load_focus_watchlist(non_existent)

    with pytest.raises(FileNotFoundError):
        load_focus_pair_persistence(non_existent)

    with pytest.raises(FileNotFoundError):
        load_spray_cash_subset(non_existent)

    with pytest.raises(FileNotFoundError):
        load_formal_pools(non_existent)

    with pytest.raises(FileNotFoundError):
        load_run4_args(non_existent)


def test_missing_leg():
    """
    Test missing leg scenario: cycles with partial or no legs covered in watchlist.
    Verifies that missing pools are detected, categorized, and metadata is populated.
    """
    p1 = "0x1111111111111111111111111111111111111111"
    p2 = "0x2222222222222222222222222222222222222222"
    p3 = "0x3333333333333333333333333333333333333333"
    token = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

    watchlist_pools = {p1: {"venue": "uniswap_v3"}}
    formal_pools = {
        p1: {"venue": "uniswap_v3", "is_v3": True, "is_v4": False, "hooks": None},
        p2: {"venue": "other_v3_factory_0x16494a80", "is_v3": True, "is_v4": False, "hooks": None, "usd_volume": 1000.0},
        p3: {"venue": "other_v2_factory_0x8bceaa40", "is_v3": False, "is_v4": False, "hooks": None, "usd_volume": 500.0},
    }
    pair_persistence = {}

    # Cycle A: 1 covered, 1 missing -> partial
    cycle_partial = {
        "tx_hash": "0xaaa",
        "cycle_token": token,
        "raw_cash": 100,
        "pools": [p1, p2],
    }

    # Cycle B: 0 covered, 2 missing -> none
    cycle_none = {
        "tx_hash": "0xbbb",
        "cycle_token": token,
        "raw_cash": 200,
        "pools": [p2, p3],
    }

    results = evaluate_cycle_structural_coverage(
        cycles=[cycle_partial, cycle_none],
        watchlist_pools=watchlist_pools,
        formal_pools=formal_pools,
        pair_persistence=pair_persistence,
    )

    assert results["total_cycles_count"] == 2
    assert results["all_legs_covered_count"] == 0
    assert results["partial_legs_covered_count"] == 1
    assert results["no_legs_covered_count"] == 1
    assert results["missing_unique_pools_count"] == 2
    assert p2 in results["missing_pools_details"]
    assert p3 in results["missing_pools_details"]
    assert results["missing_pools_details"][p2]["venue"] == "other_v3_factory_0x16494a80"
    assert results["missing_pools_details"][p3]["venue"] == "other_v2_factory_0x8bceaa40"


def test_different_case():
    """
    Test different case handling: mixed-case and uppercase addresses
    must match lowercase addresses identically after normalization.
    """
    addr_upper = "0X5FC5360D0400A0FD4F2AF552ADD042D716F1D168"
    addr_lower = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    addr_mixed = "0x5Fc5360D0400A0Fd4f2af552add042d716f1d168"

    assert normalize_address(addr_upper) == addr_lower
    assert normalize_address(addr_mixed) == addr_lower

    p_a = "0xAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    p_b = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    key1 = make_pair_key(p_a, p_b)
    key2 = make_pair_key(p_a.lower(), p_b.upper())
    assert key1 == key2
    assert key1.startswith("0xaaaa")

    # In cycle evaluation
    wl = {normalize_address(p_a): {}}
    cycle = {
        "tx_hash": "0x123",
        "cycle_token": addr_upper,
        "raw_cash": 50,
        "pools": [p_a],
    }
    res = evaluate_cycle_structural_coverage([cycle], wl, {}, {})
    assert res["all_legs_covered_count"] == 1
    assert addr_lower in res["cash_aggregation_by_bucket"]["all_legs_covered"]


def test_hash_snapshot():
    """
    Test hash and size snapshot provenance computation.
    """
    sample_bytes = b"Hello T031 Census Focus Coverage"
    expected_sha = compute_sha256_bytes(sample_bytes)
    assert len(expected_sha) == 64

    tmp_dir = create_retained_temp_dir()
    test_file = tmp_dir / "sample.json"
    test_file.write_bytes(sample_bytes)

    sha, sz = compute_file_sha256_and_size(test_file)
    assert sha == expected_sha
    assert sz == len(sample_bytes)


def test_overlap_cash_once():
    """
    Test overlap cash once: raw_cash is counted ONCE per cycle per token,
    never multiplied by pool leg count, and unlike assets are never combined.
    """
    tok_a = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    tok_b = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    p1 = "0x1111111111111111111111111111111111111111"
    p2 = "0x2222222222222222222222222222222222222222"
    p3 = "0x3333333333333333333333333333333333333333"

    wl = {p1: {}, p2: {}, p3: {}}

    # 3-leg cycle for tok_a with 1000 cash
    cycle_a = {
        "tx_hash": "0x1",
        "cycle_token": tok_a,
        "raw_cash": 1000,
        "pools": [p1, p2, p3],
    }
    # 2-leg cycle for tok_b with 500 cash
    cycle_b = {
        "tx_hash": "0x2",
        "cycle_token": tok_b,
        "raw_cash": 500,
        "pools": [p1, p2],
    }

    res = evaluate_cycle_structural_coverage([cycle_a, cycle_b], wl, {}, {})

    # Cash must be 1000 for tok_a, NOT 1000 * 3 = 3000
    all_cash = res["cash_aggregation_by_bucket"]["all_legs_covered"]
    assert all_cash[tok_a] == 1000
    assert all_cash[tok_b] == 500

    # Ensure unlike assets are not merged into single scalar
    verdict = assemble_cash_aggregation_verdict(res["cash_aggregation_by_bucket"], 2)
    assert verdict["conservation_ok"] is True
    assert "无法折算" in verdict["conversion_blocked_reason"]
    assert len(verdict["tokens_evaluated"]) == 2


def test_nonbool_integer():
    """
    Test non-boolean integer scalar criteria handling and degenerate detection.
    Integers like n, block numbers, tick_spacing must remain int (not bool).
    Degenerate condition (n < 5 or insufficient=True) must be detected and tagged.
    """
    p1 = "0x1111111111111111111111111111111111111111"
    p2 = "0x2222222222222222222222222222222222222222"
    pair_k = make_pair_key(p1, p2)

    # Valid record with integer n = 150
    valid_record = {
        "n": 150,
        "last_seen_block": 82000000,
        "insufficient": False,
        "close_le1_frac": 0.05,
    }

    # Degenerate record with n = 2 (< 5)
    degen_record = {
        "n": 2,
        "last_seen_block": 82000001,
        "insufficient": True,
        "close_le1_frac": 0.0,
    }

    # Assert n is integer and not boolean
    assert isinstance(valid_record["n"], int)
    assert not isinstance(valid_record["n"], bool)
    assert isinstance(valid_record["last_seen_block"], int)

    # Degenerate detection in evaluation
    pp = {pair_k: degen_record}
    wl = {p1: {}, p2: {}}
    cycle = {
        "tx_hash": "0xdegen",
        "cycle_token": "0xabc",
        "raw_cash": 10,
        "pools": [p1, p2],
    }

    res = evaluate_cycle_structural_coverage([cycle], wl, {}, pp)
    assert len(res["degenerate_pair_records"]) == 1
    assert res["degenerate_pair_records"][0]["degenerate_tag"] == "DEGENERATE_SAMPLE_TOO_SMALL"
    assert res["degenerate_pair_records"][0]["is_degenerate"] is True


def test_gap_config_history_unknown():
    """
    Test historical config continuity: even when filename and SHA match runtime args,
    historical continuity must be explicitly evaluated as UNKNOWN.
    """
    current_sha = "cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f"
    arg_sha = "cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f"
    current_path = "/path/to/tri3_focus_watchlist.json"
    arg_path = "/home/u00/tri3/tri3_focus_watchlist.json"

    verdict = assemble_historical_continuity_verdict(
        current_sha=current_sha,
        arg_sha=arg_sha,
        current_path=current_path,
        arg_path=arg_path,
    )

    assert verdict["sha_matches"] is True
    assert verdict["basename_matches"] is True
    assert verdict["historical_continuity"] == "UNKNOWN"
    assert verdict["verdict_code"] == "HISTORICAL_CONFIG_CONTINUITY_UNKNOWN"
    assert "UNKNOWN" in verdict["verdict_description"]

    # Capability verdict test
    cap_verdict = assemble_tri_vs_2leg_capability_verdict(
        watchlist_raw={"_meta": {"watchlist_mode": "arb-pairs"}},
        run4_args={"enable_tri": True},
    )
    assert cap_verdict["capability_status"] == "UNKNOWN"
    assert cap_verdict["verdict_code"] == "TRI_VS_2LEG_CAPABILITIES_UNKNOWN"


def test_real_artifacts_execution():
    """
    End-to-end execution test using actual workspace artifacts.
    Verifies 146 cycles, 55 pools footprint, 141 all covered, 3 partial, 2 none, 7 missing pools.
    """
    out_dir = create_retained_temp_dir() / "t031_test_output"
    payload = run_t031_audit(out_dir=out_dir)

    metrics = payload["coverage_metrics"]
    assert metrics["total_cycles_count"] == 146
    assert metrics["all_legs_covered_count"] == 141
    assert metrics["partial_legs_covered_count"] == 3
    assert metrics["no_legs_covered_count"] == 2
    assert metrics["missing_unique_pools_count"] == 7

    footprint = payload["pool_footprint"]
    assert footprint["total_observed_pools"] == 55
    assert footprint["in_formal_inputs_count"] == 55
    assert footprint["missing_from_formal_count"] == 0

    verdicts = payload["verdicts"]
    assert verdicts["structural_coverage"]["verdict_code"] == "PARTIAL_STRUCTURAL_COVERAGE"
    assert verdicts["cash_aggregation"]["verdict_code"] == "CASH_CONSERVED_PER_TOKEN_ONCE_PER_CYCLE"
    assert verdicts["pair_persistence"]["verdict_code"] == "PAIR_PERSISTENCE_CRITERIA_PROCESSED"
    assert verdicts["historical_config_continuity"]["verdict_code"] == "HISTORICAL_CONFIG_CONTINUITY_UNKNOWN"
    assert verdicts["tri_vs_2leg_capabilities"]["verdict_code"] == "TRI_VS_2LEG_CAPABILITIES_UNKNOWN"

    # Verify primary JSON file was created
    primary_json = out_dir / "T031_focuscoverage_primary.json"
    assert primary_json.is_file()
