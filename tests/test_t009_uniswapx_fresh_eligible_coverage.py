import os
import json
import tempfile
import pytest

from tools.chain_census.t009_uniswapx_fresh_eligible_coverage import (
    norm_addr,
    resolve_token_for_amm,
    LocalMetadataUniverse,
    build_local_universe,
    find_direct_pools,
    find_two_hop_plans,
    assess_engine_and_route_support,
    analyze_order_coverage,
    run_census_coverage,
    ZERO_ADDRESS,
    CANONICAL_WETH,
    CANONICAL_USDG
)


def test_ambiguous_ids_normalization():
    """
    Test 1: ambiguousIDs
    Validates case normalization, stripping whitespace, handling mixed-case hex and None.
    """
    addr_lower = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    addr_upper = "0X5FC5360D0400A0FD4F2AF552ADD042D716F1D168"
    addr_with_spaces = "  0x5fc5360D0400a0fd4F2af552add042d716f1d168  "

    assert norm_addr(addr_lower) == addr_lower
    assert norm_addr(addr_upper) == addr_lower
    assert norm_addr(addr_with_spaces) == addr_lower
    assert norm_addr(None) == ZERO_ADDRESS
    assert norm_addr("") == ZERO_ADDRESS


def test_direction_pair_indexing():
    """
    Test 2: direction
    Ensures pair indexing handles token0/token1 regardless of pool declaration direction.
    """
    universe = LocalMetadataUniverse(is_partial=True)
    tA = "0x1111111111111111111111111111111111111111"
    tB = "0x2222222222222222222222222222222222222222"

    # Pool 1 has tA as token0, tB as token1
    universe.add_pool("0xpool1", {
        "token0": tA,
        "token1": tB,
        "venue": "uniswap_v3",
        "fee": 3000
    })

    # Pool 2 has tB as token0, tA as token1 (reverse direction)
    universe.add_pool("0xpool2", {
        "token0": tB,
        "token1": tA,
        "venue": "uniswap_v4",
        "fee": 500
    })

    # Query direction A -> B
    directs_ab = find_direct_pools(universe, tA, tB)
    assert len(directs_ab) == 2
    pool_ids_ab = {p["pool"] for p in directs_ab}
    assert pool_ids_ab == {"0xpool1", "0xpool2"}

    # Query direction B -> A
    directs_ba = find_direct_pools(universe, tB, tA)
    assert len(directs_ba) == 2
    pool_ids_ba = {p["pool"] for p in directs_ba}
    assert pool_ids_ba == {"0xpool1", "0xpool2"}


def test_source_unsupported_and_category_classification():
    """
    Test 3: sourceunsupported
    Ensures unrecognized factories/venues are marked as unknown_factory / UNSUPPORTED_UNKNOWN.
    """
    universe = LocalMetadataUniverse(is_partial=True)
    pool_data = {
        "token0": "0x1111111111111111111111111111111111111111",
        "token1": "0x2222222222222222222222222222222222222222",
        "venue": "exotic_curve_derivative",
        "factory": "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
        "fee": 100
    }
    universe.add_pool("0xexotic", pool_data)
    stored = universe.pools["0xexotic"]
    assert stored["category"] == "unknown_factory"

    assessment = assess_engine_and_route_support(stored, universe_is_partial=True)
    assert assessment["engine_protocol_support"] == "UNSUPPORTED_UNKNOWN"


def test_hook_missing_dependency():
    """
    Test 4: hookmissing
    Tests hook missing dependency flags for V4 pools:
    - Non-zero hook address -> hook_missing_dependency = True
    - Zero hook address -> hook_missing_dependency = False
    """
    v4_with_hook = {
        "is_v4": True,
        "hooks": "0x9999999999999999999999999999999999999999",
        "venue": "uniswap_v4",
        "category": "v4_hooks"
    }
    res_hooked = assess_engine_and_route_support(v4_with_hook, universe_is_partial=True)
    assert res_hooked["hook_missing_dependency"] is True
    assert "HOOK_SPECIFIED" in res_hooked["hook_status"]
    assert any("hook_permissions" in dep for dep in res_hooked["state_dependencies"])

    v4_zero_hook = {
        "is_v4": True,
        "hooks": ZERO_ADDRESS,
        "venue": "uniswap_v4",
        "category": "v4_hooks"
    }
    res_zero = assess_engine_and_route_support(v4_zero_hook, universe_is_partial=True)
    assert res_zero["hook_missing_dependency"] is False
    assert res_zero["hook_status"] == "ZERO_HOOKS_SINGLETON"


def test_native_token_resolution_and_proposal():
    """
    Test 5: native
    Ensures native ETH (0x0...0) is mapped to WETH for AMM swap routing,
    while signed output ETH remains strictly ETH with explicit unwrap proposal.
    """
    amm_tok, wrapped_prop = resolve_token_for_amm(ZERO_ADDRESS)
    assert amm_tok == CANONICAL_WETH
    assert wrapped_prop is True

    # Non-native token
    regular_tok = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    amm_reg, wrapped_reg = resolve_token_for_amm(regular_tok)
    assert amm_reg == regular_tok
    assert wrapped_reg is False


def test_noncanonical_data_handling():
    """
    Test 6: noncanonical data
    Validates robustness against empty outputs, missing fields, and non-canonical structures.
    """
    universe = LocalMetadataUniverse(is_partial=True)
    expected_hash = "0xbad0000000000000000000000000000000000000000000000000000000000001"
    malformed_order = {
        "order_hash": expected_hash,
        "input": {"token": "0x1111111111111111111111111111111111111111", "amount": "100"},
        "outputs": [],  # empty outputs
        "nonce_clear_at_pinned_head": False
    }
    analyzed = analyze_order_coverage(malformed_order, None, universe)
    assert analyzed["order_hash"] == norm_addr(expected_hash)
    assert analyzed["monetary_units"]["output"]["raw_token"] == ZERO_ADDRESS
    assert analyzed["coverage"]["direct_plans_count"] == 0


def test_missing_catalog_partial_universe():
    """
    Test 7: missingcatalog
    Verifies that when full catalog is absent, universe is marked partial,
    and tax support is marked UNKNOWN (not False).
    """
    universe = build_local_universe(watchlist_path=None)
    assert universe.is_partial is True

    pool = {
        "pool": "0xpool1",
        "token0": "0x1111111111111111111111111111111111111111",
        "token1": "0x2222222222222222222222222222222222222222",
        "venue": "uniswap_v3"
    }
    assessment = assess_engine_and_route_support(pool, universe_is_partial=universe.is_partial)
    assert assessment["tax_support"] == "UNKNOWN_NO_LOCAL_EVIDENCE"


def test_no_direct_v3_with_v4_direct():
    """
    Test 8: NOdirectV3+V4direct
    Direct missing V3 does not mean entire pair has no liquidity:
    If a V4 direct pool exists, pair liquidity is present and flag is True.
    """
    universe = LocalMetadataUniverse(is_partial=True)
    tIn = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    tOut = "0x45242320dbb855eea8fd36804c6487e10e97fcf9"

    # Add only a V4 pool (no V3 pool)
    universe.add_pool("0xv4pool", {
        "token0": tIn,
        "token1": tOut,
        "venue": "uniswap_v4",
        "is_v4": True,
        "fee": 15000,
        "hooks": ZERO_ADDRESS
    })

    order = {
        "order_hash": "0xsampleorder",
        "input": {"token": tIn, "amount": "1000"},
        "outputs": [{"token": tOut, "amount": "2000"}],
        "nonce_clear_at_pinned_head": True
    }
    result = analyze_order_coverage(order, None, universe)
    cov = result["coverage"]
    assert cov["has_standard_v3_direct"] is False
    assert cov["has_v4_direct"] is True
    assert cov["direct_missing_v3_not_entire_pair_no_liquidity"] is True
    assert "LIQUIDITY_PRESENT" in cov["liquidity_verdict"]


def test_actual_two_hop_continuity():
    """
    Test 9: actualtwohopcontinuity
    Ensures that for any 2-hop route, hop1.token_out == mid_token == hop2.token_in.
    """
    universe = LocalMetadataUniverse(is_partial=True)
    tIn = "0x1111111111111111111111111111111111111111"
    tOut = "0x3333333333333333333333333333333333333333"
    tMid = CANONICAL_WETH  # known mid

    # Pool 1: tIn <-> tMid
    universe.add_pool("0xpoolA", {
        "token0": tIn,
        "token1": tMid,
        "venue": "uniswap_v3",
        "fee": 3000
    })
    # Pool 2: tMid <-> tOut
    universe.add_pool("0xpoolB", {
        "token0": tMid,
        "token1": tOut,
        "venue": "uniswap_v4",
        "fee": 500
    })

    plans = find_two_hop_plans(universe, tIn, tOut, known_mids={CANONICAL_WETH: "WETH"})
    assert len(plans) == 1
    plan = plans[0]
    assert plan["mid_token"] == CANONICAL_WETH
    assert plan["hop1"]["token_in"] == tIn
    assert plan["hop1"]["token_out"] == CANONICAL_WETH
    assert plan["hop2"]["token_in"] == CANONICAL_WETH
    assert plan["hop2"]["token_out"] == tOut
    assert plan["hop_continuity_verified"] is True


def test_differentiate_installed_capability_from_planned_codepath():
    """
    Test 10: Installed engine capability vs planned codepath
    Standard V3 is installed capability; V4/Ramses/V2 are planned codepaths.
    """
    standard_v3_pool = {
        "category": "standard_v3",
        "venue": "uniswap_v3"
    }
    compat_v3_pool = {
        "category": "compatible_v3",
        "venue": "ramses_v3"
    }
    v4_pool = {
        "category": "v4_hooks",
        "venue": "uniswap_v4"
    }

    assert assess_engine_and_route_support(standard_v3_pool, True)["engine_protocol_support"] == "INSTALLED_CAPABILITY"
    assert assess_engine_and_route_support(compat_v3_pool, True)["engine_protocol_support"] == "PLANNED_CODEPATH"
    assert assess_engine_and_route_support(v4_pool, True)["engine_protocol_support"] == "PLANNED_CODEPATH"


def test_degenerate_population_rate_verdict():
    """
    Test 11: Degenerate verdict when sample size is below threshold (n < 10)
    """
    order1 = {
        "order_hash": "0x11",
        "input": {"token": "0xaa", "amount": "1"},
        "outputs": [{"token": "0xbb", "amount": "2"}],
        "nonce_clear_at_pinned_head": True
    }
    order2 = {
        "order_hash": "0x22",
        "input": {"token": "0xcc", "amount": "1"},
        "outputs": [{"token": "0xdd", "amount": "2"}],
        "nonce_clear_at_pinned_head": True
    }

    # Save to temp file retaining fixtures
    tmpdir = tempfile.mkdtemp(prefix="test_t009_census_")
    orders_file = os.path.join(tmpdir, "orders.json")
    with open(orders_file, "w") as f:
        json.dump({"rows": [order1, order2]}, f)

    res = run_census_coverage(
        canonical_quoter_path=orders_file,
        fill_matches_path=None,
        watchlist_path=None,
        extra_registry_paths=None,
        token_registry_path=None
    )

    summary = res["summary"]
    assert summary["total_canonical_orders"] == 2
    assert "DEGENERATE" in summary["population_rate_verdict"]
    assert "sample_size=2" in summary["population_rate_verdict"]


def test_actual_samples_live_integration():
    """
    Test 12: Actual samples vs fixtures separate.
    Integrates with real T009 canonical file and T007b extended_watchlist.
    """
    canonical_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_actual_quoter_resolved_success_1218Z.json"
    fill_matches_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/primary_fill_fresh_snapshot_1220Z/primary_success2_fill_matches.json"
    watchlist_path = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/extended_watchlist.json"
    token_reg_path = "data/token_registry.json"

    if not (os.path.exists(canonical_path) and os.path.exists(watchlist_path)):
        pytest.skip("Actual files not present on disk")

    res = run_census_coverage(
        canonical_quoter_path=canonical_path,
        fill_matches_path=fill_matches_path,
        watchlist_path=watchlist_path,
        extra_registry_paths=None,
        token_registry_path=token_reg_path
    )

    orders = res["orders"]
    assert len(orders) == 2

    # Order 1: 0xae6a0923... USDG -> TENDIES
    o1 = orders[0]
    assert o1["order_hash"].startswith("0xae6a0923")
    assert o1["nonce_clear_at_pinned_head"] is True
    assert o1["coverage"]["direct_plans_count"] > 0
    # Must have other_v3 / ramses_v3 / v4 pools
    assert o1["coverage"]["has_v4_direct"] is True
    assert o1["fill_evidence"]["joined"] is True

    # Order 2: 0x1810589f... Index -> ETH (0x0)
    o2 = orders[1]
    assert o2["order_hash"].startswith("0x1810589f")
    assert o2["nonce_clear_at_pinned_head"] is True
    assert o2["monetary_units"]["output"]["is_native"] is True
    assert o2["monetary_units"]["output"]["signed_output_preserved_as_eth"] is True
    assert o2["monetary_units"]["output"]["amm_routing_wrapped_proposal"] is True
    assert o2["coverage"]["has_standard_v3_direct"] is True
    assert o2["fill_evidence"]["joined"] is True
