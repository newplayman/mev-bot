#!/usr/bin/env python3
"""
test_t047_cashring.py: Comprehensive test suite for T047 directed token-ring authentication.

Tests:
1. Reversed direction: poolset matches in reverse only, forward not verified.
2. Missing metadata: pools lacking metadata resolve to UNKNOWN, not VERIFIED.
3. Pool identity and invalid adjacency: token not present in pool resolves to INVALID.
4. Terminal currency mismatch: non-closed path resolves to INVALID.
5. Cycle anchor ambiguity: forward rotation exists but anchor currency differs.
6. Exact forward directed match: identical anchor and order verified.
7. Once-only counting and token cash conservation: zero delta across all buckets.
8. Degenerate detection: sample n < 5 flagged DEGENERATE and excluded.
9. Dynamic verdict assembly: statements invert with data and contain no static hardcoding.
10. End-to-end actual evidence execution and count verification.
"""

import copy
import json
import os
import sys
import tempfile
from pathlib import Path
import pytest

from tools.chain_census.t047_cashring import (
    USDG_ADDRESS,
    WETH_ADDRESS,
    DEGENERATE_MIN_N,
    assemble_cashring_macro_verdict,
    assemble_dynamic_bucket_verdicts,
    authenticate_three_leg_ring_vs_tri,
    normalize_address,
    run_t047_analysis,
    trace_directed_token_ring,
)


TOKEN_A = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"  # USDG
TOKEN_B = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"  # WETH
TOKEN_C = "0x117cc2133c37b721f49de2a7a74833232b3b4c0c"  # Third token

POOL_AB = "0x1111111111111111111111111111111111111111"
POOL_BC = "0x2222222222222222222222222222222222222222"
POOL_CA = "0x3333333333333333333333333333333333333333"

SYNTHETIC_METADATA = {
    POOL_AB: {"token0": TOKEN_A, "token1": TOKEN_B, "venue": "v3"},
    POOL_BC: {"token0": TOKEN_B, "token1": TOKEN_C, "venue": "v3"},
    POOL_CA: {"token0": TOKEN_C, "token1": TOKEN_A, "venue": "v3"},
}


def test_missing_metadata_results_in_unknown():
    """Missing pool metadata must yield UNKNOWN status, never VERIFIED or INVALID."""
    # Only POOL_AB and POOL_BC in metadata; POOL_CA missing
    partial_meta = {
        POOL_AB: {"token0": TOKEN_A, "token1": TOKEN_B},
        POOL_BC: {"token0": TOKEN_B, "token1": TOKEN_C},
    }
    pools = [POOL_AB, POOL_BC, POOL_CA]
    res = trace_directed_token_ring(pools, TOKEN_A, partial_meta)

    assert res["status"] == "UNKNOWN"
    assert res["reason_code"] == "MISSING_POOL_METADATA"
    assert POOL_CA in res["missing_pools"]
    assert res["tokens"] == []


def test_pool_identity_and_adjacency_invalid():
    """Pool connecting mismatched tokens must yield INVALID status."""
    # Pool connects Token B and Token C, but incoming token is Token A
    bad_meta = {
        POOL_AB: {"token0": TOKEN_B, "token1": TOKEN_C},  # does not have Token A
    }
    pools = [POOL_AB]
    res = trace_directed_token_ring(pools, TOKEN_A, bad_meta)

    assert res["status"] == "INVALID"
    assert res["reason_code"] == "ADJACENCY_DIRECTED_INVALID"
    assert res["failed_leg"] == 0


def test_terminal_currency_mismatch():
    """Route that ends in a token different from cycle start must yield INVALID."""
    # Route: Token A -> Pool AB -> Token B -> Pool BC -> Token C (stops without closing to A)
    pools = [POOL_AB, POOL_BC]
    res = trace_directed_token_ring(pools, TOKEN_A, SYNTHETIC_METADATA)

    assert res["status"] == "INVALID"
    assert res["reason_code"] == "TERMINAL_CURRENCY_MISMATCH"
    assert "terminal" in res["detail"].lower()


def test_exact_forward_directed_match_verified():
    """Exact forward directed ring with matching start anchor must be VERIFIED."""
    pools = [POOL_AB, POOL_BC, POOL_CA]
    recon = trace_directed_token_ring(pools, TOKEN_A, SYNTHETIC_METADATA)
    assert recon["status"] == "VALID"
    assert recon["tokens"] == [TOKEN_A, TOKEN_B, TOKEN_C, TOKEN_A]

    # Tri decisions contains exact tuple (pools, tokens)
    tri_exact_routes = {
        ((POOL_AB, POOL_BC, POOL_CA), (TOKEN_A, TOKEN_B, TOKEN_C, TOKEN_A))
    }
    tri_poolsets = {frozenset(pools)}

    auth = authenticate_three_leg_ring_vs_tri(recon, tri_exact_routes, tri_poolsets)
    assert auth["authentication_bucket"] == "3leg_verified_exact_ring"
    assert auth["currency_aligned"] is True
    assert 0 in auth["matched_forward_rotations"]


def test_cycle_anchor_ambiguity():
    """
    Forward directed ring exists in tri, but anchored at a different token (e.g. TOKEN_B).
    Must be classified as anchor ambiguity, currency alignment unproven.
    """
    pools = [POOL_AB, POOL_BC, POOL_CA]
    recon = trace_directed_token_ring(pools, TOKEN_A, SYNTHETIC_METADATA)
    assert recon["status"] == "VALID"

    # Tri decisions contains cyclic rotation 1: starting at TOKEN_B
    # (POOL_BC, POOL_CA, POOL_AB), (TOKEN_B, TOKEN_C, TOKEN_A, TOKEN_B)
    tri_exact_routes = {
        ((POOL_BC, POOL_CA, POOL_AB), (TOKEN_B, TOKEN_C, TOKEN_A, TOKEN_B))
    }
    tri_poolsets = {frozenset(pools)}

    auth = authenticate_three_leg_ring_vs_tri(recon, tri_exact_routes, tri_poolsets)
    assert auth["authentication_bucket"] == "3leg_anchor_ambiguity_rotation"
    assert auth["currency_aligned"] is False
    assert 1 in auth["matched_forward_rotations"]
    assert 0 not in auth["matched_forward_rotations"]


def test_reversed_direction_only():
    """
    Tri decisions contains the poolset only in reverse swap order.
    Must be classified as REVERSED_DIRECTION_ONLY, not verified.
    """
    pools = [POOL_AB, POOL_BC, POOL_CA]
    recon = trace_directed_token_ring(pools, TOKEN_A, SYNTHETIC_METADATA)
    assert recon["status"] == "VALID"

    # Reverse direction:
    # (POOL_CA, POOL_BC, POOL_AB), (TOKEN_A, TOKEN_C, TOKEN_B, TOKEN_A)
    tri_exact_routes = {
        ((POOL_CA, POOL_BC, POOL_AB), (TOKEN_A, TOKEN_C, TOKEN_B, TOKEN_A))
    }
    tri_poolsets = {frozenset(pools)}

    auth = authenticate_three_leg_ring_vs_tri(recon, tri_exact_routes, tri_poolsets)
    assert auth["authentication_bucket"] == "3leg_reversed_direction_only"
    assert auth["currency_aligned"] is False
    assert len(auth["matched_forward_rotations"]) == 0
    assert 0 in auth["matched_reverse_rotations"]


def test_degenerate_cohort_detection():
    """Sample sizes n < 5 must be tagged DEGENERATE and excluded from valid cohorts."""
    bucket_counts = {
        "3leg_verified_exact_ring": 9,
        "3leg_anchor_ambiguity_rotation": 3,
        "3leg_reversed_direction_only": 2,
    }
    bucket_raw_cash = {
        "3leg_verified_exact_ring": {TOKEN_A: 200000},
        "3leg_anchor_ambiguity_rotation": {TOKEN_A: 50000},
        "3leg_reversed_direction_only": {TOKEN_A: 30000},
    }
    total_cash = {TOKEN_A: 280000}

    verdicts = assemble_dynamic_bucket_verdicts(
        bucket_counts=bucket_counts,
        bucket_raw_cash=bucket_raw_cash,
        total_cash_paths=14,
        total_token_cash=total_cash,
    )

    assert verdicts["3leg_verified_exact_ring"]["is_degenerate"] is False
    assert "[VALID_COHORT]" in verdicts["3leg_verified_exact_ring"]["statement"]

    assert verdicts["3leg_anchor_ambiguity_rotation"]["is_degenerate"] is True
    assert "[DEGENERATE]" in verdicts["3leg_anchor_ambiguity_rotation"]["statement"]

    assert verdicts["3leg_reversed_direction_only"]["is_degenerate"] is True
    assert "[DEGENERATE]" in verdicts["3leg_reversed_direction_only"]["statement"]


def test_once_only_counting_and_macro_conservation():
    """Test strict once-only accounting and conservation across all categories."""
    macro = assemble_cashring_macro_verdict(
        total_paths=146,
        valid_reconstructed_paths=146,
        unknown_meta_paths=0,
        invalid_ring_paths=0,
        three_leg_count=37,
        verified_exact_count=9,
        anchor_ambiguity_count=3,
        reversed_count=2,
        unmatched_count=23,
        shape_mismatch_count=109,
    )

    assert macro["is_degenerate"] is False
    assert macro["conservation_deltas"]["reconstruction_delta"] == 0
    assert macro["conservation_deltas"]["three_leg_delta"] == 0
    assert macro["conservation_deltas"]["overall_delta"] == 0
    assert macro["verified_exact_count"] == 9
    assert macro["verified_pct"] == pytest.approx(24.3243, abs=0.01)
    assert "AUTHENTICATED_WITH_EXACT_COVERAGE_SPLIT" in macro["verdict_code"]


def test_dynamic_verdict_reversal_when_zero_verified():
    """Verify verdict dynamically flips code and text when zero paths are verified."""
    macro = assemble_cashring_macro_verdict(
        total_paths=146,
        valid_reconstructed_paths=146,
        unknown_meta_paths=0,
        invalid_ring_paths=0,
        three_leg_count=37,
        verified_exact_count=0,  # mutated to zero
        anchor_ambiguity_count=5,
        reversed_count=5,
        unmatched_count=27,
        shape_mismatch_count=109,
    )

    assert macro["verdict_code"] == "ZERO_EXACT_COVERAGE_CONFIRMED"
    assert "ZERO_EXACT_COVERAGE_CONFIRMED" in macro["statement"]


def test_actual_evidence_end_to_end():
    """Run full analysis against actual evidence files and verify exact metrics."""
    evidence_root = Path(
        "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census"
    )
    spray_path = evidence_root / "T006e_primary" / "actual_spray_accounting.json"
    decisions_path = evidence_root / "T025_run4_tri_decisions.jsonl"
    formal_path = (
        evidence_root.parent / "feed" / "T002-capture" / "formal-inputs.jsonl"
    )
    watchlist_path = (
        evidence_root / "T031_focus_inputs" / "tri3_focus_watchlist.json"
    )

    if not (spray_path.is_file() and decisions_path.is_file()):
        pytest.skip("Actual evidence files not available in this test environment")

    # Use a temporary directory with external TMPDIR if set, retaining fixtures
    tmpdir = tempfile.mkdtemp(prefix="t047_test_")
    out_dir = Path(tmpdir) / "T047_out"
    summary_path = Path(tmpdir) / "T047_summary.json"

    res = run_t047_analysis(
        spray_path=spray_path,
        decisions_path=decisions_path,
        metadata_formal_path=formal_path,
        metadata_watchlist_path=watchlist_path,
        out_dir=out_dir,
        summary_out_path=summary_path,
    )

    assert res["reconstruction_split"]["total"] == 146
    assert res["reconstruction_split"]["VALID"] == 146
    assert res["reconstruction_split"]["UNKNOWN"] == 0
    assert res["reconstruction_split"]["INVALID"] == 0

    counts = res["bucket_counts"]
    assert counts["3leg_verified_exact_ring"] == 9
    assert counts["3leg_anchor_ambiguity_rotation"] == 3
    assert counts["3leg_reversed_direction_only"] == 2
    assert counts["3leg_poolset_unmatched"] == 23
    assert counts["2leg_shape_mismatch"] == 108
    assert counts["4leg_shape_mismatch"] == 1

    # Verify cash conservation
    for tok, c_data in res["cash_conservation"].items():
        assert c_data["is_conserved"] is True
        assert c_data["delta"] == 0

    assert (out_dir / "t047_cashring_primary.json").is_file()
    assert summary_path.is_file()
