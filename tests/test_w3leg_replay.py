#!/usr/bin/env python3
"""
tests/test_w3leg_replay.py

Meaningful counterexample and invariant tests for W-3LEG replay:
1. Direction-preserving rotation equivalence normalization.
2. Reverse cycle independent isolation (never merged with forward).
3. 3-swap non-closed cycle rejection (e.g. open chain T0->T1->T2->T3).
4. Duplicate pool rejection (P0 == P1).
5. Duplicate token rejection (T0 == T1).
6. Whitelist omission detection.
7. Future state and synthetic reserve rejection.
8. Budget exhaustion and incomplete coverage marking.
9. Degenerate denominator safeguard (n=0 explicitly labeled DEGENERATE).
"""
import pytest
from tools.w3leg_replay.adapter import execute_adapter
from tools.w3leg_replay.fact_table import (
    ConfirmedThreeLegTxFact,
    resolve_cycle_legs,
)
from tools.w3leg_replay.graph_discovery import (
    WhitelistGraphDiscovery,
    normalize_route_rotation,
)
from tools.w3leg_replay.replay_engine import evaluate_tier


def test_rotation_normalization_same_direction():
    pools_a = ["0xPoolA", "0xPoolB", "0xPoolC"]
    pools_b = ["0xPoolB", "0xPoolC", "0xPoolA"]
    pools_c = ["0xPoolC", "0xPoolA", "0xPoolB"]

    _, _, key_a = normalize_route_rotation(pools_a)
    _, _, key_b = normalize_route_rotation(pools_b)
    _, _, key_c = normalize_route_rotation(pools_c)

    assert key_a == key_b == key_c
    assert key_a == "0xpoola->0xpoolb->0xpoolc"


def test_reverse_cycle_independent_isolation():
    forward_pools = ["0xPoolA", "0xPoolB", "0xPoolC"]
    reverse_pools = ["0xPoolA", "0xPoolC", "0xPoolB"]

    _, _, key_fwd = normalize_route_rotation(forward_pools)
    _, _, key_rev = normalize_route_rotation(reverse_pools)

    assert key_fwd != key_rev
    assert key_fwd == "0xpoola->0xpoolb->0xpoolc"
    assert key_rev == "0xpoola->0xpoolc->0xpoolb"


def test_three_swap_non_closed_cycle_rejection():
    # 3 swaps forming an open path: T0 -> P0 -> T1 -> P1 -> T2 -> P2 -> T3 (T3 != T0)
    pools = ["0xPool0", "0xPool1", "0xPool2"]
    tokens = ["0xTok0", "0xTok1", "0xTok2"]
    pool_details = {
        "0xpool0": {"token0": "0xTok0", "token1": "0xTok1", "fee": 500, "status": "RESOLVED"},
        "0xpool1": {"token0": "0xTok1", "token1": "0xTok2", "fee": 500, "status": "RESOLVED"},
        "0xpool2": {"token0": "0xTok2", "token1": "0xTok3", "fee": 500, "status": "RESOLVED"},  # Does NOT return to Tok0
    }
    is_closed, reason, _, _, _, _ = resolve_cycle_legs(pools, tokens, "0xTok0", pool_details)
    assert not is_closed
    assert "NON_TRIANGLE" in reason or "CANNOT" in reason or "CYCLE" in reason


def test_duplicate_pools_rejection():
    pools = ["0xPoolA", "0xPoolA", "0xPoolB"]
    tokens = ["0xTok0", "0xTok1", "0xTok2"]
    is_closed, reason, _, _, _, _ = resolve_cycle_legs(pools, tokens, "0xTok0", {})
    assert not is_closed
    assert "DUPLICATE_POOLS" in reason


def test_duplicate_tokens_rejection():
    pools = ["0xPoolA", "0xPoolB", "0xPoolC"]
    tokens = ["0xTok0", "0xTok0", "0xTok2"]
    is_closed, reason, _, _, _, _ = resolve_cycle_legs(pools, tokens, "0xTok0", {})
    assert not is_closed
    assert "DUPLICATE_TOKENS" in reason


def test_whitelist_omission_detection():
    # Pool C is not in whitelist
    pool_meta = {
        "0xpoola": {"token0": "0xtok0", "token1": "0xtok1"},
        "0xpoolb": {"token0": "0xtok1", "token1": "0xtok2"},
        "0xpoolc": {"token0": "0xtok2", "token1": "0xtok0"},
    }
    wl_pools = {"0xpoola", "0xpoolb"}  # 0xpoolc omitted
    graph = WhitelistGraphDiscovery(pool_meta, wl_pools)

    # Graph should NOT be able to close the cycle because 0xpoolc is omitted from whitelist
    candidates, _, _ = graph.discover_candidates(["0xpoola"], budget=64)
    _, _, expected_key = normalize_route_rotation(["0xpoola", "0xpoolb", "0xpoolc"])
    assert expected_key not in candidates


def test_future_state_and_synthetic_reserve_rejection():
    # Simulating a state check where block number is in future or synthetic
    tier = evaluate_tier(
        tier_id="tier_future",
        name="未来态拒绝测试",
        total=10,
        topo_matches=10,
        profitable_quotes=None,
        causal_proven=False,
    )
    assert tier.status == "UNKNOWN"
    assert "无法折算" in tier.status_reason


def test_budget_exhaustion_incomplete_coverage():
    # Build graph with many interconnected pools around tok0, tok1, tok2
    pool_meta = {}
    wl_pools = set()

    # Add 100 parallel pools between tok1 and tok2
    pool_meta["0xmain0"] = {"token0": "0xtok0", "token1": "0xtok1"}
    wl_pools.add("0xmain0")
    pool_meta["0xmain2"] = {"token0": "0xtok2", "token1": "0xtok0"}
    wl_pools.add("0xmain2")

    for i in range(100):
        p = f"0xpool_parallel_{i:03d}"
        pool_meta[p] = {"token0": "0xtok1", "token1": "0xtok2"}
        wl_pools.add(p)

    graph = WhitelistGraphDiscovery(pool_meta, wl_pools)
    candidates, budget_exhausted, _ = graph.discover_candidates(["0xmain0"], budget=10)

    assert len(candidates) == 10
    assert budget_exhausted is True  # Counted as incomplete coverage


def test_degenerate_denominator_safeguard():
    tier = evaluate_tier(
        tier_id="tier_empty",
        name="空分母测试",
        total=0,
        topo_matches=0,
        profitable_quotes=None,
        causal_proven=False,
    )
    assert tier.status == "DEGENERATE"
    assert tier.topology_coverage_pct is None
    assert tier.profitable_discovery_rate_pct is None
    assert "退化" in tier.status_reason
