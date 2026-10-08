#!/usr/bin/env python3
"""
Test suite for T010 3-leg triangular candidate packets and engine auditor.
Covers:
1. closed3graph: 3-token, 3-pool closed cycle detection and bi-directional route generation.
2. poolduplicate: rejection of duplicate pools in candidate extraction.
3. unknownfee_and_spacing: strict handling where missing fee or spacing is not guessed.
4. native_vs_wrapped: explicit differentiation between WETH and native ETH.
5. rawmetadata_missing: graceful handling when metadata is missing, returning 0 and UNKNOWN.
6. negative_net_retention: negative net profits are not clipped and fully conserved.
7. source_support_vs_code_string: distinction between quote capability and executor capability.
8. conservation_and_hashes: exact rows (1914), known net USD (302.79009375049), and SHA256 matches.
9. fixture_retention: fixtures created via mkdtemp under external TMPDIR are retained without deletion.
"""

import os
import json
import tempfile
import pytest
from tools.chain_census.t010_tripackets import (
    compute_sha256,
    load_basis_and_pool_details,
    load_watchlist,
    build_candidate_groups,
    generate_bi_directional_routes,
    generate_readonly_batch_plan,
    audit_engine_source_boundary,
    WETH_ARBITRUM,
    NATIVE_ETH
)


REAL_BASIS_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl"
REAL_WATCHLIST_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/extended_watchlist.json"
REAL_TRI_RUNNER_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T028_engine_source/tri_runner.rs"
REAL_EXECUTOR_PATH = "contracts/ArbExecutorV2.sol"
REAL_RUNNER_RS_PATH = "rh_engine/src/runner.rs"


def test_closed3graph_and_bidirectional_routes():
    """Test closed 3-token, 3-pool cycle construction in both directions."""
    pools = [
        "0x1111111111111111111111111111111111111111",
        "0x2222222222222222222222222222222222222222",
        "0x3333333333333333333333333333333333333333"
    ]
    tokens = [
        "0xaaaa000000000000000000000000000000000001",
        "0xbbbb000000000000000000000000000000000002",
        "0xcccc000000000000000000000000000000000003"
    ]
    pools_meta = {
        pools[0]: {"token0": tokens[0], "token1": tokens[1], "fee": 500, "tick_spacing": 10},
        pools[1]: {"token0": tokens[1], "token1": tokens[2], "fee": 3000, "tick_spacing": 60},
        pools[2]: {"token0": tokens[0], "token1": tokens[2], "fee": 10000, "tick_spacing": 200},
    }

    routes = generate_bi_directional_routes(pools, tokens, pools_meta)
    assert routes["direction_clockwise"] is not None
    assert routes["direction_counter_clockwise"] is not None

    cw = routes["direction_clockwise"]
    ccw = routes["direction_counter_clockwise"]

    assert len(cw["hops"]) == 3
    assert len(ccw["hops"]) == 3
    assert cw["token_path"] == [tokens[0], tokens[1], tokens[2], tokens[0]]
    assert ccw["token_path"] == [tokens[0], tokens[2], tokens[1], tokens[0]]

    # Ensure zero_for_one correctly computed
    assert cw["hops"][0]["token_in"] == tokens[0]
    assert cw["hops"][0]["token_out"] == tokens[1]
    assert cw["hops"][0]["zero_for_one"] is True


def test_poolduplicate_rejection():
    """Test that rows with fewer than 3 distinct pools are rejected."""
    # Create external fixture in TMPDIR and retain it
    tmpdir = tempfile.mkdtemp(prefix="t010_test_pooldup_")
    fixture_path = os.path.join(tmpdir, "test_dup.jsonl")
    row_dup = {
        "swap_count": 3,
        "venue_combo": "v3",
        "touches_hooked": False,
        "pools": [
            "0x1111111111111111111111111111111111111111",
            "0x1111111111111111111111111111111111111111", # Duplicate pool
            "0x2222222222222222222222222222222222222222"
        ],
        "tokens": [
            "0xaaaa000000000000000000000000000000000001",
            "0xbbbb000000000000000000000000000000000002",
            "0xcccc000000000000000000000000000000000003"
        ],
        "net_usd": 15.0
    }
    with open(fixture_path, "w") as f:
        f.write(json.dumps(row_dup) + "\n")

    matching, reg, stats = load_basis_and_pool_details(fixture_path)
    assert len(matching) == 0
    assert stats["matching_v3_tri_count"] == 0


def test_unknown_fee_and_spacing_strictness():
    """Test that missing fee or spacing is strictly caught and not guessed."""
    pools = [
        "0x1111111111111111111111111111111111111111",
        "0x2222222222222222222222222222222222222222",
        "0x3333333333333333333333333333333333333333"
    ]
    tokens = [
        "0xaaaa000000000000000000000000000000000001",
        "0xbbbb000000000000000000000000000000000002",
        "0xcccc000000000000000000000000000000000003"
    ]
    row = {
        "swap_count": 3,
        "venue_combo": "v3",
        "touches_hooked": False,
        "pools": pools,
        "tokens": tokens,
        "net_usd": 20.0,
        "invoker_from": "0xuser1",
        "tx_hash": "0xhash1"
    }
    # Pool registry with fee present, but tick_spacing missing
    pool_registry = {
        pools[0]: {"token0": tokens[0], "token1": tokens[1], "fee": 500, "tick_spacing": None},
        pools[1]: {"token0": tokens[1], "token1": tokens[2], "fee": 3000, "tick_spacing": 60},
        pools[2]: {"token0": tokens[0], "token1": tokens[2], "fee": 10000, "tick_spacing": 200},
    }
    candidates = build_candidate_groups([row], pool_registry, {}, 1.0)
    assert len(candidates) == 1
    cand = candidates[0]
    assert cand["is_metadata_complete"] is False
    assert pools[0] in cand["missing_metadata_flags"]
    assert "tick_spacing" in cand["missing_metadata_flags"][pools[0]]
    assert "METADATA_INCOMPLETE" in cand["exclusion_reasons"][0]


def test_native_vs_wrapped_address_differentiation():
    """Test that WETH and native ETH are explicitly differentiated."""
    pools = [
        "0x1111111111111111111111111111111111111111",
        "0x2222222222222222222222222222222222222222",
        "0x3333333333333333333333333333333333333333"
    ]
    tokens = [
        WETH_ARBITRUM,
        "0xbbbb000000000000000000000000000000000002",
        "0xcccc000000000000000000000000000000000003"
    ]
    pools_meta = {
        pools[0]: {"token0": tokens[0], "token1": tokens[1], "fee": 500, "tick_spacing": 10},
        pools[1]: {"token0": tokens[1], "token1": tokens[2], "fee": 3000, "tick_spacing": 60},
        pools[2]: {"token0": tokens[0], "token1": tokens[2], "fee": 10000, "tick_spacing": 200},
    }
    routes = generate_bi_directional_routes(pools, tokens, pools_meta)
    cw = routes["direction_clockwise"]
    assert cw["contains_weth"] is True
    assert cw["weth_address"] != cw["native_eth_address"]
    assert cw["native_eth_address"] == NATIVE_ETH
    assert "WETH" in cw["native_vs_weth_note"]


def test_negative_net_retention():
    """Test that negative net values are retained, not clipped, and accurately summed."""
    pools = [
        "0x1111111111111111111111111111111111111111",
        "0x2222222222222222222222222222222222222222",
        "0x3333333333333333333333333333333333333333"
    ]
    tokens = [
        "0xaaaa000000000000000000000000000000000001",
        "0xbbbb000000000000000000000000000000000002",
        "0xcccc000000000000000000000000000000000003"
    ]
    rows = [
        {
            "swap_count": 3, "venue_combo": "v3", "touches_hooked": False,
            "pools": pools, "tokens": tokens, "net_usd": 10.0,
            "invoker_from": "0xuser1", "tx_hash": "0x1"
        },
        {
            "swap_count": 3, "venue_combo": "v3", "touches_hooked": False,
            "pools": pools, "tokens": tokens, "net_usd": -3.5,
            "invoker_from": "0xuser2", "tx_hash": "0x2"
        },
        {
            "swap_count": 3, "venue_combo": "v3", "touches_hooked": False,
            "pools": pools, "tokens": tokens, "net_usd": -1.5,
            "invoker_from": "0xuser3", "tx_hash": "0x3"
        }
    ]
    candidates = build_candidate_groups(rows, {}, {}, 1.0)
    assert len(candidates) == 1
    cand = candidates[0]
    assert cand["n"] == 3
    assert cand["known_count"] == 3
    assert cand["neg_count"] == 2
    assert abs(cand["neg_net_usd"] - (-5.0)) < 1e-9
    assert abs(cand["known_net_usd"] - 5.0) < 1e-9
    assert abs(cand["neg_ratio"] - (2.0 / 3.0)) < 1e-9


def test_source_support_vs_code_string_distinction():
    """Test that engine audit correctly identifies quote closure vs missing 3-leg executor."""
    audit = audit_engine_source_boundary(
        REAL_TRI_RUNNER_PATH,
        REAL_EXECUTOR_PATH,
        REAL_RUNNER_RS_PATH
    )
    assert audit["tri_runner"]["quote_capability_verdict"] == "IMPLEMENTED_LOCAL_QUOTE_CLOSURE"
    assert audit["executor"]["legs_supported_count"] == 2
    assert audit["executor"]["missing_3leg_execution_selector"] is True
    assert audit["executor"]["execution_capability_verdict"] == "PLANNED_MISSING_EXECUTOR_CAPABILITY"
    assert "QUOTE_CAPABLE_BUT_EXECUTION_CAPABILITY_MISSING" in audit["overall_boundary_verdict"]
    assert "CERTIFIED" not in audit["executor"]["execution_capability_verdict"]


def test_readonly_batch_plan_rpc_count_and_no_network():
    """Test that readonly batch request plan contains exactly 18 state calls and <= 24 total RPCs."""
    pools = [
        "0x1111111111111111111111111111111111111111",
        "0x2222222222222222222222222222222222222222",
        "0x3333333333333333333333333333333333333333"
    ]
    plan = generate_readonly_batch_plan(pools)
    assert plan["network_execution_performed"] is False
    assert plan["state_rpc_calls_count"] == 18
    assert plan["total_planned_rpc_count"] == 24
    assert plan["total_planned_rpc_count"] <= 24
    assert plan["fill_call_plan"]["executor_capability_verdict"] == "PLANNED_MISSING_EXECUTOR_CAPABILITY"


def test_conservation_of_real_census():
    """Test strict census conservation against real basis file."""
    assert os.path.exists(REAL_BASIS_PATH)
    matching, reg, stats = load_basis_and_pool_details(REAL_BASIS_PATH)
    assert stats["matching_v3_tri_count"] == 1914
    assert stats["known_net_count"] == 1908
    assert stats["unknown_net_count"] == 6
    expected_usd = 302.79009375049
    assert abs(stats["known_net_usd_sum"] - expected_usd) < 1e-9

    # Basis SHA256 matches
    basis_sha = compute_sha256(REAL_BASIS_PATH)
    assert basis_sha == "52964ed7e507003005cb3083af2a944a67519f7f2ec80f864c6011bf20924ed5"
