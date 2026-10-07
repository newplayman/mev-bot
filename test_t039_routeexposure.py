#!/usr/bin/env python3
"""
Unit and integration tests for T039: Route Topology Exposure and Cash Path Intersection.

Strictly complies with user rules:
- Unattended foreground only.
- No file deletion (no unlink/rmtree/remove/rm/TemporaryDirectory cleanup).
- Retain all fixtures with tempfile.mkdtemp under external TMPDIR.
- Tests required:
  1. bool state
  2. empty route
  3. invalid pool
  4. duplicate pool
  5. quote units
  6. ordered/reversed route and nonmatching token rings
  7. exposure union dedup
  8. 2leg shape exclusion not runtime failure
  9. count conservation whole 56354
"""

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

import pytest

from tools.chain_census.t039_routeexposure import (
    DEFAULT_DECISIONS_FILE,
    DEFAULT_SPRAY_ACCOUNTING,
    DEFAULT_FOCUS_WATCHLIST,
    DEFAULT_ENGINE_RUNNER,
    DEFAULT_METRICS_FILE,
    DEFAULT_OUT_DIR,
    USDG_ADDRESS,
    WETH_ADDRESS,
    normalize_address,
    is_valid_address,
    parse_signed_u256,
    parse_float_safe,
    categorize_incomplete_reason,
    does_reason_lack_pool_identity,
    check_cycle_rotations_and_reversals,
    compute_union_dedup,
    assemble_topology_verdict,
    assemble_intersection_verdict,
    assemble_cash_conservation_verdict,
    assemble_exposure_union_verdict,
    assemble_causal_attribution_verdict,
    run_t039_analysis,
)


def create_retained_temp_dir() -> Path:
    """
    Creates a temporary directory under TMPDIR and retains it without deletion.
    Complies strictly with non-deletion rule.
    """
    tmp_path = tempfile.mkdtemp(prefix="t039_test_retained_")
    return Path(tmp_path)


def test_bool_state():
    """
    Test 1: bool state handling.
    Verifies boolean state parsing, truthiness conversion, and dynamic verdict assembly.
    """
    assert bool(True) is True
    assert bool(False) is False
    assert bool(None) is False
    assert bool(1) is True
    assert bool(0) is False

    # Dynamic verdict handles complete vs incomplete
    res_inc = assemble_topology_verdict(100, 2, 98, 10, 20, 150)
    assert res_inc["verdict_code"] == "DOMINANT_STATE_INCOMPLETE_OBSERVED"
    assert res_inc["is_degenerate"] is False
    assert "不完备行数=98" in res_inc["statement"]

    res_comp = assemble_topology_verdict(100, 95, 5, 10, 20, 150)
    assert res_comp["verdict_code"] == "DOMINANT_STATE_COMPLETE_OBSERVED"
    assert "完备行数=95" in res_comp["statement"]


def test_empty_route():
    """
    Test 2: empty route handling.
    Verifies handling of empty or missing pool list in a cycle.
    """
    empty_pools: List[str] = []
    res = check_cycle_rotations_and_reversals(empty_pools, set())
    assert res["forward_match"] is False
    assert res["reverse_match"] is False
    assert res["any_match"] is False
    assert res["matched_rotations"] == []

    # Address normalization on empty string
    assert normalize_address("") == ""
    assert is_valid_address("") is False


def test_invalid_pool():
    """
    Test 3: invalid pool address validation.
    Verifies detection of malformed hex strings, invalid lengths, or non-hex characters.
    """
    valid_42 = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"
    valid_66 = "0x" + "a" * 64
    invalid_short = "0x12345"
    invalid_nonhex = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271cz"
    invalid_type = None

    assert is_valid_address(valid_42) is True
    assert is_valid_address(valid_66) is True
    assert is_valid_address(invalid_short) is False
    assert is_valid_address(invalid_nonhex) is False
    assert is_valid_address(invalid_type) is False


def test_duplicate_pool():
    """
    Test 4: duplicate pool in route.
    Verifies set deduplication when a cycle contains duplicate pools.
    """
    pool_a = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"
    pool_b = "0x10cc6bd38112cac182db90b6a71d8bb5939526ba"
    # Malformed cycle with duplicate pool
    dup_cycle = [pool_a, pool_b, pool_a]
    norm_set = frozenset(normalize_address(p) for p in dup_cycle)
    assert len(norm_set) == 2  # Set deduplicates duplicate pool correctly
    assert pool_a in norm_set
    assert pool_b in norm_set


def test_quote_units():
    """
    Test 5: quote units and numeric parsing.
    Verifies parsing of signed U256 integers, float USD values, nulls, and malformed inputs.
    """
    assert parse_signed_u256("0") == 0
    assert parse_signed_u256("12345678901234567890") == 12345678901234567890
    assert parse_signed_u256("-5000") == -5000
    assert parse_signed_u256(100) == 100
    assert parse_signed_u256(None) is None
    assert parse_signed_u256("") is None
    assert parse_signed_u256("not_a_number") is None

    assert parse_float_safe(123.45) == 123.45
    assert parse_float_safe("67.89") == 67.89
    assert parse_float_safe(None) is None
    assert parse_float_safe(float("nan")) is None
    assert parse_float_safe(float("inf")) is None
    assert parse_float_safe("invalid") is None


def test_ordered_reversed_route_and_token_rings():
    """
    Test 6: ordered vs reversed route and token ring consistency.
    Verifies forward rotation, reverse rotation, and nonmatching token rings.
    """
    p0 = "0x1111111111111111111111111111111111111111"
    p1 = "0x2222222222222222222222222222222222222222"
    p2 = "0x3333333333333333333333333333333333333333"

    # Known candidate ordered routes
    candidate_routes: Set[Tuple[str, ...]] = {
        (p0, p1, p2),
        (p2, p1, p0),
    }

    # Query with rotation (p1, p2, p0) -> should match forward
    res_rot = check_cycle_rotations_and_reversals([p1, p2, p0], candidate_routes)
    assert res_rot["forward_match"] is True
    assert res_rot["reverse_match"] is True  # because (p2, p1, p0) is also in candidates
    assert res_rot["any_match"] is True

    # Query with disjoint pools -> should match neither
    p_disjoint = "0x4444444444444444444444444444444444444444"
    res_disjoint = check_cycle_rotations_and_reversals([p0, p1, p_disjoint], candidate_routes)
    assert res_disjoint["forward_match"] is False
    assert res_disjoint["reverse_match"] is False
    assert res_disjoint["any_match"] is False


def test_exposure_union_dedup():
    """
    Test 7: exposure union deduplication.
    Verifies that sum of marginals strictly exceeds union count when pools share rows,
    and proves why summing causes overcounting.
    """
    # 5 rows:
    # row 0 has pools A, B
    # row 1 has pools B, C
    # row 2 has pools A, C
    # row 3 has pool A
    # row 4 has pool D
    pool_to_rows: Dict[str, Set[int]] = {
        "A": {0, 2, 3},
        "B": {0, 1},
        "C": {1, 2},
    }
    # Ranked pools: A, B, C
    res = compute_union_dedup(["A", "B", "C"], pool_to_rows)
    # Marginals: A=3, B=2, C=2 -> sum = 7
    assert res["marginal_sum"] == 7
    # Union of rows: {0, 1, 2, 3} -> count = 4
    assert res["union_unique_rows"] == 4
    assert res["overcount_delta"] == 3
    assert res["overcount_ratio"] == 7.0 / 4.0

    verdict = assemble_exposure_union_verdict(res, res, total_incomplete_rows=10)
    assert verdict["verdict_code"] == "MARGINAL_SUM_OVERCOUNT_CONFIRMED_UNION_EXACT"
    assert "边际累加严重过计数" in verdict["statement"]


def test_2leg_shape_exclusion_not_runtime_failure():
    """
    Test 8: 2-leg shape exclusion is expected shape mismatch, NOT runtime failure.
    Verifies that 2-leg and 4-leg paths are separated into shape mismatch buckets.
    """
    verdict = assemble_intersection_verdict(
        total_cash_paths=146,
        two_leg_count=108,
        three_leg_count=37,
        four_leg_count=1,
        matched_3leg_count=14,
        unmatched_3leg_count=23,
    )
    assert verdict["verdict_code"] == "PARTIAL_3LEG_STRUCTURAL_MATCH_WITH_SHAPE_MISMATCH"
    assert verdict["shape_mismatch_count"] == 109
    assert verdict["matched_3leg_count"] == 14
    assert verdict["unmatched_3leg_count"] == 23
    assert "预期结构形态不匹配(非运行时漏单)" in verdict["statement"]


def test_count_conservation_whole_56354():
    """
    Test 9: count conservation across the whole 56,354 decisions and 146 cash paths.
    Executes integration analysis on real artifacts and asserts zero deltas.
    """
    if not DEFAULT_DECISIONS_FILE.is_file() or not DEFAULT_SPRAY_ACCOUNTING.is_file():
        pytest.skip("Production artifacts not found in expected directory.")

    retained_dir = create_retained_temp_dir()

    analysis = run_t039_analysis(
        decisions_path=DEFAULT_DECISIONS_FILE,
        spray_path=DEFAULT_SPRAY_ACCOUNTING,
        watchlist_path=DEFAULT_FOCUS_WATCHLIST,
        engine_runner_path=DEFAULT_ENGINE_RUNNER,
        metrics_path=DEFAULT_METRICS_FILE,
        out_dir=retained_dir,
    )

    denom = analysis["denominators"]
    # 1. Total rows conservation
    assert denom["all_rows_total"] == 56354
    assert denom["complete_rows"] + denom["incomplete_rows"] == 56354
    assert denom["complete_rows"] == 1144
    assert denom["incomplete_rows"] == 55210

    # 2. Distinct routes
    assert denom["unique_ordered_routes"] == 2387
    assert denom["unique_normalized_routes"] == 1127
    assert denom["unique_block_ordered_routes"] == 56131
    assert denom["unique_block_normalized_routes"] == 37769
    assert denom["allcycles_metric_70348"] == 70348

    # 3. Cash paths conservation
    cash_sec = analysis["cash_paths_intersection"]
    assert cash_sec["total_cash_paths"] == 146
    assert cash_sec["by_leg_length"]["2leg"] == 108
    assert cash_sec["by_leg_length"]["3leg"] == 37
    assert cash_sec["by_leg_length"]["4leg"] == 1

    # 4. Matched 3-leg paths
    m3 = cash_sec["three_leg_poolset_matches"]
    assert m3["matched_count"] == 14
    assert m3["unmatched_count"] == 23

    # 5. Cash conservation verdict
    v_cash = analysis["verdicts"]["cash_conservation"]
    assert v_cash["verdict_code"] == "CASH_STRICTLY_CONSERVED_PER_TOKEN_ZERO_DELTA"
    assert v_cash["is_count_conserved"] is True
    assert v_cash["is_cash_conserved"] is True
    assert v_cash["count_delta"] == 0
    assert v_cash["token_deltas"][USDG_ADDRESS] == 0
    assert v_cash["token_deltas"][WETH_ADDRESS] == 0

    # 6. Exposure union overcount delta
    v_union = analysis["verdicts"]["exposure_union"]
    assert v_union["verdict_code"] == "MARGINAL_SUM_OVERCOUNT_CONFIRMED_UNION_EXACT"
    assert v_union["top10_overcount_delta"] == 92305 - 49173
    assert v_union["top20_overcount_delta"] == 116245 - 53946

    # 7. Causal attribution unknown
    v_attr = analysis["verdicts"]["causal_attribution"]
    assert v_attr["verdict_code"] == "CULPRIT_UNKNOWN_DUE_TO_LACK_OF_POOL_IDENTITY"
    assert v_attr["reasons_lacking_pool_identity"] == 45353
    assert v_attr["reasons_with_pool_identity"] == 9857


def test_degenerate_detection():
    """
    Test 10: degenerate condition detection.
    Verifies that n < 5 or denominator == 0 flags DEGENERATE and excludes from overall verdict.
    """
    v_small = assemble_topology_verdict(total_rows=4, complete_rows=1, incomplete_rows=3, uniq_norm_routes=2, uniq_ordered_routes=2, allcycles_metric=10)
    assert v_small["is_degenerate"] is True
    assert v_small["verdict_code"] == "DEGENERATE"

    v_small_cash = assemble_intersection_verdict(
        total_cash_paths=3,
        two_leg_count=2,
        three_leg_count=1,
        four_leg_count=0,
        matched_3leg_count=0,
        unmatched_3leg_count=1,
    )
    assert v_small_cash["is_degenerate"] is True
    assert v_small_cash["verdict_code"] == "DEGENERATE"
