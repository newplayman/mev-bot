#!/usr/bin/env python3
"""Targeted unit tests for G-008 offline finalize reconciler.

Verifies:
1. Timestamp & block STALE filter (e.g. known a4dafd...25dea1 counterexample).
2. Public exclusive vs decay window classification.
3. Order deadline expiration rejection.
4. Raw token unit separation and multi-output handling (no cross-asset sum).
5. Unknown cost handling (gas, tax, wrap as UNKNOWN, not 0).
6. Disjoint coverage aggregation (no false continuous 12h claim).
7. G-015 decision tier evaluation.
"""
from __future__ import annotations

import pytest
from eth_abi import encode

from tools.onchain_research.gen_g008_offline_finalize import (
    ORDER_V3,
    aggregate_disjoint_coverage,
    classify_quote_against_evidence,
    decode_order_info,
    evaluate_g015_tiers,
)

SAMPLE_HASH = "0xa4dafd8b858eedd876e06578a38cbef9b63a49e3447d3827519cb2ffd625dea1"
SWAPPER = "0x1111111111111111111111111111111111111111"
TOKEN_A = "0x2222222222222222222222222222222222222222"
TOKEN_B = "0x3333333333333333333333333333333333333333"
FILLER = "0x4444444444444444444444444444444444444444"
REACTOR = "0x000000007a1c8e570011eedf86a2a35593013cba"


def _make_encoded_order(deadline: int, nonce: int = 1) -> str:
    val = (
        (REACTOR, SWAPPER, nonce, deadline, "0x" + "00" * 20, b""),
        "0x" + "55" * 20,
        0,
        (TOKEN_A, 1000, (10, [0]), 1000, 0),
        ((TOKEN_B, 900, (10, [0]), SWAPPER, 900, 0),),
        (100, FILLER, 0, 0, [0]),
        b"",
    )
    return "0x" + encode([ORDER_V3], [val]).hex()


def test_actual_timestamp_and_block_stale_filter():
    """Known a4dafd case: gross 80739006585386823, filled at block 84246155 before quote at block 84246241."""
    quote = {
        "order_hash": SAMPLE_HASH,
        "observed_at": "2026-10-09T15:01:05.599Z",
        "quote_started_at": "2026-10-09T15:01:05.600Z",
        "observed_head_block": 84246241,
        "api_order_status": "open",
        "quote_state": "OBSERVED",
        "public_open_eligible": True,
        "gross_profit_input_raw": "80739006585386823",
        "net_profit": "UNKNOWN",
    }
    raw = {
        "encodedOrder": _make_encoded_order(deadline=1791558352),
        "cosignerData": {
            "decayStartBlock": 84246100,
            "exclusiveFiller": FILLER,
        },
    }
    proven_fills = [
        {
            "order_hash": SAMPLE_HASH,
            "is_proven": True,
            "proven_block_number": 84246155,
            "proven_timestamp": 1791558058,
            "proven_tx_hash": "0xabc",
        }
    ]

    res = classify_quote_against_evidence(quote, raw, proven_fills)
    assert res["classification"] == "STALE_AFTER_PROVEN_FILL"
    assert res["causal_basis"] == "CANONICAL_BLOCK_ORDER"
    assert res["stale_fill_block"] == 84246155
    assert res["pinned_block"] == 84246241
    assert res["is_causally_executable"] is False
    assert res["net_profit"] == "UNKNOWN"


def test_public_exclusive_and_decay_window():
    """Verify exclusive window before decayStartBlock is not classified as public-open."""
    quote = {
        "order_hash": SAMPLE_HASH,
        "observed_at": "2026-10-09T15:00:00Z",
        "observed_head_block": 84246050,
        "public_open_eligible": False,
        "gross_profit_input_raw": "1000",
    }
    raw = {
        "cosignerData": {
            "decayStartBlock": 84246100,
            "exclusiveFiller": FILLER,
        }
    }
    res = classify_quote_against_evidence(quote, raw, [])
    assert res["sample_exclusivity"] == "EXCLUSIVE"
    assert res["classification"] == "EXCLUSIVE_WINDOW_NON_PUBLIC"


def test_order_deadline_expiration():
    """Verify orders whose signed deadline has expired are flagged STALE_DEADLINE."""
    quote = {
        "order_hash": SAMPLE_HASH,
        "observed_at": "2026-10-09T15:10:00Z",
        "quote_started_at": "2026-10-09T15:10:00Z",
        "observed_head_block": 84247000,
    }
    # deadline is set to epoch 1700000000 (well before 2026)
    raw = {
        "encodedOrder": _make_encoded_order(deadline=1700000000),
        "cosignerData": {"exclusiveFiller": "0x0000000000000000000000000000000000000000"},
    }
    res = classify_quote_against_evidence(quote, raw, [])
    assert res["classification"] == "STALE_DEADLINE"
    assert res["causal_basis"] == "SIGNED_DEADLINE_EXPIRED"
    assert res["is_causally_executable"] is False


def test_raw_token_unit_separation_and_multioutput():
    """Verify multi-output legs are grouped per-token and never cross-asset raw summed."""
    quote = {
        "order_hash": SAMPLE_HASH,
        "observed_at": "2026-10-09T15:00:00Z",
        "observed_head_block": 84246500,
    }
    raw = {
        "outputs": [
            {"token": TOKEN_A, "startAmount": "500000000"},  # 500 * 10^6 (USDC)
            {"token": TOKEN_B, "startAmount": "1000000000000000000"},  # 1 * 10^18 (WETH)
            {"token": TOKEN_A, "startAmount": "250000000"},  # 250 * 10^6 (USDC)
        ]
    }
    res = classify_quote_against_evidence(quote, raw, [])
    assert res["output_leg_count"] == 3
    # Same token aggregated, different tokens separate
    assert res["outputs_per_token_raw"][TOKEN_A.lower()] == "750000000"
    assert res["outputs_per_token_raw"][TOKEN_B.lower()] == "1000000000000000000"


def test_unknown_costs_not_zero():
    """Verify execution costs (gas, tax, wrap) remain explicitly UNKNOWN and not 0."""
    quote = {
        "order_hash": SAMPLE_HASH,
        "observed_at": "2026-10-09T15:00:00Z",
        "observed_head_block": 84246500,
        "gross_profit_input_raw": "50000",
        "gas_cost_token": "UNKNOWN",
        "token_tax_status": "UNKNOWN_NOT_SIMULATED",
    }
    res = classify_quote_against_evidence(quote, None, [])
    assert res["gas_cost_token"] == "UNKNOWN"
    assert res["token_tax_status"] == "UNKNOWN_NOT_SIMULATED"
    assert res["wrap_execution_cost_status"] == "UNKNOWN"
    assert res["net_profit"] == "UNKNOWN"


def test_coverage_disjoint_aggregation_no_false_full():
    """Verify disjoint sessions aggregate valid seconds while recording intermission gap."""
    orig_cov = {
        "start_iso": "2026-10-09T14:45:57.903Z",
        "end_iso": "2026-10-10T02:45:55.024Z",
        "valid_observation_seconds": 43178.498,
        "total_wall_clock_seconds": 43197.122,
        "unavailable_intervals": [
            {"duration_s": 10.742, "reason": "ERROR_TimeoutError"},
            {"duration_s": 5.008, "reason": "ERROR_URLError"},
        ],
    }
    supp_cov = {
        "start_iso": "2026-10-10T02:51:22.522Z",
        "end_iso": "2026-10-10T03:01:21.000Z",
        "valid_observation_seconds": 598.478,
        "total_wall_clock_seconds": 598.478,
        "unavailable_intervals": [],
    }

    agg = aggregate_disjoint_coverage(orig_cov, supp_cov)
    assert agg["original_valid_seconds"] == 43178.498
    assert agg["supplement_valid_seconds"] == 598.478
    assert agg["aggregated_valid_seconds"] == 43776.976
    assert agg["target_12h_reached"] is True
    assert agg["gapless_continuous_12h"] is False
    assert agg["original_run_12h_complete"] is False
    # Check that session gap is recorded
    intermission = [u for u in agg["unavailable_intervals"] if u.get("reason") == "DISJOINT_SESSION_INTERMISSION_GAP"]
    assert len(intermission) == 1
    assert intermission[0]["duration_s"] > 300


def test_g015_tiers_evaluation():
    """Verify G-015 tier assignment is LOW_COST_STANDBY without treating free collection as free execution."""
    summary = {
        "positive_gross_quotes_count": 21,
        "stale_after_proven_fill_count": 19,
        "causally_executable_positive_net_samples": 0,
    }
    g015 = evaluate_g015_tiers(summary)
    assert g015["decision_tier"] == "LOW_COST_STANDBY"
    assert g015["metrics"]["infrastructure_cost_monthly_usd"] == "UNKNOWN"
    assert g015["metrics"]["coverage_ratio"] == "UNKNOWN"
    assert g015["metrics"]["proven_positive_net_samples"] == 0
