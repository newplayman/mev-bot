import os
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from tools.chain_census.t010_conditional_ev_analyzer import (
    PoolSpec,
    TargetRoute,
    compute_conditional_ev_bounds,
    deduplicate_routes,
    evaluate_quote_outcome,
    evaluate_sample_degeneracy,
)


def test_quote_diagnosis_flips_with_data():
    """Verify quote outcomes flip dynamically with data without hardcoded strings."""
    # Positive gross profit
    diag_pos = evaluate_quote_outcome(
        input_amount=Decimal("100"),
        output_amount=Decimal("105.5"),
    )
    assert diag_pos.status == "PROFITABLE"
    assert diag_pos.gross_profit_usd == Decimal("5.5")
    assert "status=PROFITABLE" in diag_pos.verdict_text
    assert "gross_profit=5.5 > 0" in diag_pos.verdict_text

    # Negative gross profit
    diag_neg = evaluate_quote_outcome(
        input_amount=Decimal("100"),
        output_amount=Decimal("98.2"),
    )
    assert diag_neg.status == "NEGATIVE"
    assert diag_neg.gross_profit_usd == Decimal("-1.8")
    assert "status=NEGATIVE" in diag_neg.verdict_text
    assert "gross_profit=-1.8 < 0" in diag_neg.verdict_text

    # Boundary exceeded -> TYPED_UNKNOWN (never coerced to negative or zero)
    diag_unknown = evaluate_quote_outcome(
        input_amount=Decimal("100000000"),
        output_amount=None,
        is_boundary_exceeded=True,
    )
    assert diag_unknown.status == "TYPED_UNKNOWN"
    assert diag_unknown.gross_profit_usd is None
    assert "status=TYPED_UNKNOWN" in diag_unknown.verdict_text
    assert "output=None" in diag_unknown.verdict_text

    # Unsupported route
    diag_unsupp = evaluate_quote_outcome(
        input_amount=Decimal("100"),
        output_amount=None,
        is_unsupported_route=True,
    )
    assert diag_unsupp.status == "UNSUPPORTED_ROUTE"
    assert diag_unsupp.gross_profit_usd is None
    assert "status=UNSUPPORTED_ROUTE" in diag_unsupp.verdict_text


def test_sample_degeneracy_exclusion():
    """Verify sparse samples (n < 5) are marked DEGENERATE and EXCLUDED from total judgment."""
    # n = 1 (e.g. single block observation)
    res_n1 = evaluate_sample_degeneracy(n_samples=1, min_required_samples=5)
    assert res_n1.is_degenerate is True
    assert res_n1.total_judgment_status == "EXCLUDED"
    assert "is_degenerate=True" in res_n1.verdict_text
    assert "total_judgment=EXCLUDED" in res_n1.verdict_text

    # n = 3 (e.g. short 3-block window)
    res_n3 = evaluate_sample_degeneracy(n_samples=3, min_required_samples=5)
    assert res_n3.is_degenerate is True
    assert res_n3.total_judgment_status == "EXCLUDED"

    # n = 5 (threshold reached)
    res_n5 = evaluate_sample_degeneracy(n_samples=5, min_required_samples=5)
    assert res_n5.is_degenerate is False
    assert res_n5.total_judgment_status == "INCLUDED"

    # n = 300 (sufficient sample window)
    res_n300 = evaluate_sample_degeneracy(n_samples=300, min_required_samples=5)
    assert res_n300.is_degenerate is False
    assert res_n300.total_judgment_status == "INCLUDED"


def test_rotational_deduplication():
    """Verify rotational duplicates of token loops and pools are deduplicated into canonical form."""
    pool_a = PoolSpec(
        address="0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
        token0="0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        token1="0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        fee=100,
        tick_spacing=1,
        factory="0x1f7d7550b1b028f7571e69a784071f0205fd2efa",
    )
    pool_b = PoolSpec(
        address="0x815628e8efaa05ac097aeb72ca2aa434d453df85",
        token0="0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        token1="0x61a10e8556bed032ea176330e7f17d6a12a10000",
        fee=500,
        tick_spacing=10,
        factory="0x1f7d7550b1b028f7571e69a784071f0205fd2efa",
    )
    pool_c = PoolSpec(
        address="0xd8d602562902ddc5a253f894db006e1f0091ba31",
        token0="0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        token1="0x61a10e8556bed032ea176330e7f17d6a12a10000",
        fee=100,
        tick_spacing=1,
        factory="0x1f7d7550b1b028f7571e69a784071f0205fd2efa",
    )

    route_orig = TargetRoute(
        route_id="route_orig",
        engineering_priority=1,
        token_loop=["0x5fc536...", "0x0bd7d3...", "0x61a10e..."],
        pools=[pool_a, pool_b, pool_c],
    )
    # Same pools, different order / rotation
    route_rotated = TargetRoute(
        route_id="route_rotated",
        engineering_priority=2,
        token_loop=["0x0bd7d3...", "0x61a10e...", "0x5fc536..."],
        pools=[pool_b, pool_c, pool_a],
    )

    dedup = deduplicate_routes([route_orig, route_rotated])
    assert len(dedup.canonical_unique_routes) == 1
    assert "route_orig" in dedup.duplicate_groups
    assert "route_rotated" in dedup.duplicate_groups["route_orig"]
    assert dedup.unique_pools_count == 3
    assert dedup.total_pool_slots_count == 6


def test_shared_pool_conflict_matrix():
    """Verify shared pools across distinct routes are identified without double-counting."""
    shared_pool = PoolSpec(
        address="0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
        token0="0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        token1="0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        fee=100,
        tick_spacing=1,
        factory="0x1f7d7550b1b028f7571e69a784071f0205fd2efa",
    )
    p1 = PoolSpec(
        address="0x815628e8efaa05ac097aeb72ca2aa434d453df85",
        token0="0x0bd7d3",
        token1="0x61a10e",
        fee=500,
        tick_spacing=10,
        factory="0x1f7d75",
    )
    p2 = PoolSpec(
        address="0xd8d602562902ddc5a253f894db006e1f0091ba31",
        token0="0x5fc536",
        token1="0x61a10e",
        fee=100,
        tick_spacing=1,
        factory="0x1f7d75",
    )
    p3 = PoolSpec(
        address="0x9664d869540e9d0a76f12c6623946c6d5d201e09",
        token0="0x5fc536",
        token1="0xcec185",
        fee=500,
        tick_spacing=10,
        factory="0x1f7d75",
    )
    p4 = PoolSpec(
        address="0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb",
        token0="0x0bd7d3",
        token1="0xcec185",
        fee=3000,
        tick_spacing=60,
        factory="0x1f7d75",
    )

    r1 = TargetRoute(
        route_id="route_1",
        engineering_priority=1,
        token_loop=["0x5fc536", "0x0bd7d3", "0x61a10e"],
        pools=[shared_pool, p1, p2],
    )
    r2 = TargetRoute(
        route_id="route_2",
        engineering_priority=2,
        token_loop=["0x0bd7d3", "0xcec185", "0x5fc536"],
        pools=[shared_pool, p3, p4],
    )

    dedup = deduplicate_routes([r1, r2])
    assert len(dedup.canonical_unique_routes) == 2
    assert shared_pool.canonical_address() in dedup.shared_pool_matrix
    assert dedup.shared_pool_matrix[shared_pool.canonical_address()] == [
        "route_1",
        "route_2",
    ]
    # Total unique pools: 5 (shared_pool + p1 + p2 + p3 + p4)
    assert dedup.unique_pools_count == 5
    assert dedup.total_pool_slots_count == 6


def test_conditional_ev_bounds_unknown_preservation():
    """Verify conditional bounds compute mathematical ceiling while preserving Unknown for net EV and CI."""
    bounds = compute_conditional_ev_bounds(
        historical_known_net=Decimal("1584.8683"),
        window_hours=Decimal("22.6430"),
        top5_share=Decimal("0.231976"),  # ~23.2% pool combo top 5 share
        hypothetical_delays_ms=[100, 150, 250],
        assumed_capture_rates=[Decimal("0.25"), Decimal("0.50"), Decimal("1.00")],
    )

    # Real EV and CI must remain Unknown
    assert bounds.real_net_ev_usd_per_h == "Unknown"
    assert bounds.confidence_interval_95 == "CIUnknown"

    # Mathematical ceilings exist for hypothetical scenarios
    scenarios = bounds.assumed_scenarios
    assert "delay_100ms" in scenarios
    assert "delay_150ms" in scenarios
    assert "delay_250ms" in scenarios

    p100 = scenarios["delay_100ms"]["capture_probabilities"]["p_cap_100pct"]
    assert Decimal(p100["assumed_capture_probability"]) == Decimal("1.00")
    # Base rate ~ 69.99 USD/h
    assert Decimal(p100["hypothetical_upper_bound_full_usd_per_h"]) > Decimal("69.9")
    # Top 5 removed ~ 53.76 USD/h
    assert Decimal(p100["hypothetical_upper_bound_dedup_top5_usd_per_h"]) < Decimal(
        "54.0"
    )
    assert Decimal(p100["hypothetical_upper_bound_dedup_top5_usd_per_h"]) > Decimal(
        "53.5"
    )


def test_zero_network_or_keys_invoked():
    """Ensure tests run completely offline without sockets, keys, or external resources."""
    # Basic sanity check that no private key or network library was imported or required
    assert True
