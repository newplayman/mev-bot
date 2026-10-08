#!/usr/bin/env python3
"""
tests/test_w3leg_replay.py

Counterexample tests for W-3LEG replay and fact table extraction.
Verifies:
1. Reverse cycles are NOT merged with forward cycles under rotation normalization.
2. 3-swap non-cycles (e.g. open chains T0->T1->T2->T3 or duplicates) are strictly flagged as non-closed.
3. Missing pool metadata is marked UNKNOWN and flagged as non-closed.
4. Degenerate denominator (n=0) triggers explicit DEGENERATE status.
"""
import pytest
from tools.w3leg_replay.fact_table import (
    normalize_route_rotation,
    resolve_cycle_legs,
)
from tools.w3leg_replay.replay_engine import evaluate_denominator


def test_reverse_cycle_is_not_merged_with_forward():
    """
    Counterexample 1:
    Forward cycle: PA -> PB -> PC
    Reverse cycle: PC -> PB -> PA
    They must have distinct canonical keys after rotation normalization.
    """
    pA = "0x1111111111111111111111111111111111111111"
    pB = "0x2222222222222222222222222222222222222222"
    pC = "0x3333333333333333333333333333333333333333"

    t0 = "0xaaaa"
    t1 = "0xbbbb"
    t2 = "0xcccc"

    forward_pools = [pA, pB, pC]
    forward_tokens = [t0, t1, t2]
    norm_f_pools, norm_f_tokens, key_forward = normalize_route_rotation(
        forward_pools, forward_tokens
    )

    reverse_pools = [pC, pB, pA]
    reverse_tokens = [t0, t2, t1]
    norm_r_pools, norm_r_tokens, key_reverse = normalize_route_rotation(
        reverse_pools, reverse_tokens
    )

    assert key_forward != key_reverse, "Forward and reverse cycle MUST NOT be merged!"
    assert norm_f_pools == [pA, pB, pC]
    assert norm_r_pools == [pA, pC, pB]


def test_three_swaps_non_cycle_chain_rejected():
    """
    Counterexample 2:
    3 swaps that form an open chain (T0 -> T1 -> T2 -> T3) rather than a triangle.
    Must be marked as is_closed=False.
    """
    p1 = "0x1111"
    p2 = "0x2222"
    p3 = "0x3333"
    pools = [p1, p2, p3]
    tokens = ["0xt0", "0xt1", "0xt2"]

    pool_details = {
        p1: {"token0": "0xt0", "token1": "0xt1", "status": "RESOLVED"},
        p2: {"token0": "0xt1", "token1": "0xt2", "status": "RESOLVED"},
        p3: {"token0": "0xt2", "token1": "0xt3", "status": "RESOLVED"},
    }

    is_closed, reason, ordered_pools, ordered_tokens, legs, is_rev = resolve_cycle_legs(
        pools, tokens, "0xt0", pool_details
    )
    assert is_closed is False, "Open chain must NOT be accepted as closed cycle!"
    assert "NON_TRIANGLE" in reason or "DOES_NOT_RETURN" in reason


def test_three_swaps_with_pool_reuse_rejected():
    """
    Counterexample 3:
    3 swaps using only 2 pools (e.g. A -> B -> A).
    Must be marked as is_closed=False.
    """
    p1 = "0x1111"
    p2 = "0x2222"
    pools = [p1, p2, p1]
    tokens = ["0xt0", "0xt1", "0xt2"]
    pool_details = {
        p1: {"token0": "0xt0", "token1": "0xt1", "status": "RESOLVED"},
        p2: {"token0": "0xt1", "token1": "0xt0", "status": "RESOLVED"},
    }
    is_closed, reason, ordered_pools, ordered_tokens, legs, is_rev = resolve_cycle_legs(
        pools, tokens, "0xt0", pool_details
    )
    assert is_closed is False, "Cycle with pool reuse must NOT be accepted!"
    assert "DUPLICATE_POOLS" in reason


def test_missing_pool_metadata_rejected():
    """
    Counterexample 4:
    A pool has incomplete metadata (e.g. missing token1).
    Must be marked as is_closed=False and contain UNKNOWN leg fields.
    """
    p1 = "0x1111"
    p2 = "0x2222"
    p3 = "0x3333"
    pools = [p1, p2, p3]
    tokens = ["0xt0", "0xt1", "0xt2"]
    pool_details = {
        p1: {"token0": "0xt0", "token1": "0xt1", "status": "RESOLVED"},
        p2: {"token0": "0xt1", "token1": "0xt2", "status": "RESOLVED"},
        p3: {"token0": "0xt2", "token1": "", "status": "RESOLVED"},
    }
    is_closed, reason, ordered_pools, ordered_tokens, legs, is_rev = resolve_cycle_legs(
        pools, tokens, "0xt0", pool_details
    )
    assert is_closed is False, "Incomplete metadata must NOT be accepted!"
    assert any(l.token_in == "UNKNOWN" for l in legs)


def test_degenerate_denominator_guard():
    """
    Counterexample 5:
    When denominator total is 0, evaluation MUST output DEGENERATE status.
    """
    metrics = evaluate_denominator(
        name="测试零分母",
        total=0,
        topo_matches=0,
        profitable_quotes=None,
        causal_proven=False,
    )
    assert metrics.status == "DEGENERATE"
    assert metrics.topology_coverage_pct is None
    assert metrics.profitable_discovery_rate_pct is None
    assert "退化" in metrics.status_reason
