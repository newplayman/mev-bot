"""
Comprehensive Unit & Integration Test Suite for T009 Route Coverage.
Strictly compliant with SPEC-T010-t009routecoverage Scope 4.
"""

import os
import json
import pytest
from tools.chain_census.t009_routecoverage_models import (
    ARBITRUM_WETH,
    NATIVE_ETH,
    STANDARD_UNISWAP_V3_FACTORY,
    INTERMEDIATE_TOKENS,
    TypedMissingReason,
    PoolCandidate,
    SingleHopRoute,
    TwoHopRoute,
    OrderRouteAnalysis,
)
from tools.chain_census.t009_routecoverage import RouteCoverageEngine, compute_file_sha256


@pytest.fixture
def test_engine():
    return RouteCoverageEngine()


def test_freeze_inputs_and_hashes(test_engine):
    """
    Scope 4: Validate frozen input SHA-256 hashes and file presence.
    """
    manifest = test_engine.freeze_inputs()
    assert "captures_frozen_33" in manifest
    assert "order_captures_13" in manifest
    assert "order_captures_45" in manifest
    assert "watchlist" in manifest
    assert "extended78_watchlist" in manifest
    assert "tax_cache" in manifest
    assert "primary_explicit_standard_v3_catalog" in manifest

    # Validate that frozen SHA-256 matches actual computation
    for key, item in manifest.items():
        if item["exists"]:
            assert item["sha256"] is not None
            assert len(item["sha256"]) == 64
            # Recompute to verify integrity
            recomputed = compute_file_sha256(item["path"])
            assert recomputed == item["sha256"]


def test_bytes32_v4_pool_id_rejection(test_engine):
    """
    Scope 2 & 4: Reject bytes32 Uniswap v4 poolId as a 20-byte address.
    Treating 32-byte poolId as a 20-byte contract address causes EVM revert / ABI panic.
    """
    v4_pool_id = "0x000f9b9d0abc961a3883c1ba9476e78dacf6da67de1629fe511ce132a8fcbc50"
    token_a = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    token_b = "0x9fa1c5e90a11294f83a9f135b81ad1b537a5ffdc"

    cand = PoolCandidate(
        pool_id_or_address=v4_pool_id,
        token0=token_a,
        token1=token_b,
        fee=42210,
        tick_spacing=422,
        factory=None,
        venue="uniswap_v4",
        is_v3=False,
        is_v4=True,
        is_standard_v3=False,
        is_20byte_address=(len(v4_pool_id) == 42),
        metadata_source="test",
    )
    assert not cand.is_20byte_address
    test_engine._register_candidate(cand)

    order_rec = {
        "order_hash": "0xtest_order_v4",
        "source_dataset": "synthetic_test",
        "raw_token_in": token_a,
        "raw_token_out": token_b,
        "amount_in": "1000000",
        "amount_out": "2000000",
    }
    analysis = test_engine.analyze_order_route(order_rec)
    assert not analysis.has_valid_route
    assert TypedMissingReason.V4_POOL_ID_BYTES32_INVALID_TARGET.value in analysis.typed_missing_reasons


def test_non_standard_factory_abi_isolation(test_engine):
    """
    Scope 2 & 4: Non-standard factory (Ramses V3 / Generic V3) must not pose as Standard Uniswap V3 ABI.
    """
    ramses_pool = "0x7a3031070ffcf98075355a2ee20c548fb24300bf"
    token_a = "0x82af49447d8a07e3bd95bd0d56f35241523fbab1"
    token_b = "0xaf88d065e77c8cc2239327c5edb3a432268e5831"
    ramses_factory = "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8"

    cand = PoolCandidate(
        pool_id_or_address=ramses_pool,
        token0=token_a,
        token1=token_b,
        fee=500,
        tick_spacing=10,
        factory=ramses_factory,
        venue="ramses_v3",
        is_v3=True,
        is_v4=False,
        is_standard_v3=(ramses_factory.lower() == STANDARD_UNISWAP_V3_FACTORY.lower()),
        is_20byte_address=True,
        metadata_source="test",
    )
    assert not cand.is_standard_v3
    test_engine._register_candidate(cand)

    order_rec = {
        "order_hash": "0xtest_order_ramses",
        "source_dataset": "synthetic_test",
        "raw_token_in": token_a,
        "raw_token_out": token_b,
        "amount_in": "1000",
        "amount_out": "1000",
    }
    analysis = test_engine.analyze_order_route(order_rec)
    assert not analysis.has_valid_route
    assert TypedMissingReason.NON_STANDARD_FACTORY_INCOMPATIBLE_ABI.value in analysis.typed_missing_reasons


def test_tick_spacing_not_guessed(test_engine):
    """
    Scope 2 & 3: tickSpacing must come from actual getter/metadata.
    Strictly forbidden to guess tickSpacing from fee (e.g. 3000 -> 60).
    Must mark requires_getter_tick_spacing=True and append to collector plan.
    """
    pool_addr = "0x1234567890123456789012345678901234567890"
    token_a = "0x82af49447d8a07e3bd95bd0d56f35241523fbab1"
    token_b = "0xaf88d065e77c8cc2239327c5edb3a432268e5831"

    cand = PoolCandidate(
        pool_id_or_address=pool_addr,
        token0=token_a,
        token1=token_b,
        fee=3000,
        tick_spacing=None,  # Not verified yet
        factory=STANDARD_UNISWAP_V3_FACTORY,
        venue="uniswap_v3",
        is_v3=True,
        is_v4=False,
        is_standard_v3=True,
        is_20byte_address=True,
        metadata_source="test",
    )
    test_engine._register_candidate(cand)

    order_rec = {
        "order_hash": "0xtest_order_spacing",
        "source_dataset": "synthetic_test",
        "raw_token_in": token_a,
        "raw_token_out": token_b,
        "amount_in": "1000000000",
        "amount_out": "1000000000",
    }
    analysis = test_engine.analyze_order_route(order_rec)
    assert analysis.has_valid_route
    assert len(analysis.single_hop_candidates) == 1
    route = analysis.single_hop_candidates[0]
    assert route.requires_getter_tick_spacing is True
    assert route.tick_spacing is None

    # Verify collector plan has tickSpacing() item
    methods_in_plan = [item.method for item in analysis.collector_plan]
    assert "tickSpacing()" in methods_in_plan
    assert "slot0()" in methods_in_plan
    assert "liquidity()" in methods_in_plan


def test_native_wrapper_continuity_and_proof(test_engine):
    """
    Scope 1 & 4: Native ETH (0x000...000) must map to canonical Arbitrum WETH,
    and retain raw vs normalized distinction.
    """
    pool_addr = "0x9999999999999999999999999999999999999999"
    token_usdc = "0xaf88d065e77c8cc2239327c5edb3a432268e5831"

    cand = PoolCandidate(
        pool_id_or_address=pool_addr,
        token0=ARBITRUM_WETH,
        token1=token_usdc,
        fee=500,
        tick_spacing=10,
        factory=STANDARD_UNISWAP_V3_FACTORY,
        venue="uniswap_v3",
        is_v3=True,
        is_v4=False,
        is_standard_v3=True,
        is_20byte_address=True,
        metadata_source="test",
    )
    test_engine._register_candidate(cand)

    order_rec = {
        "order_hash": "0xtest_order_native",
        "source_dataset": "synthetic_test",
        "raw_token_in": NATIVE_ETH,
        "raw_token_out": token_usdc,
        "is_native_input": True,
        "is_native_output": False,
        "amount_in": "1000000000000000000",
        "amount_out": "2000000000",
    }
    analysis = test_engine.analyze_order_route(order_rec)
    assert analysis.is_native_input is True
    assert analysis.normalized_token_in == ARBITRUM_WETH
    assert analysis.has_valid_route is True
    assert len(analysis.single_hop_candidates) == 1
    assert analysis.single_hop_candidates[0].pool == pool_addr


def test_two_hop_strict_token_continuity(test_engine):
    """
    Scope 2 & 4: Two-hop routing must enforce strict token continuity:
    Pool 1 output == Pool 2 input == mid_token.
    """
    token_in = "0x1111111111111111111111111111111111111111"
    mid_token = ARBITRUM_WETH
    token_out = "0x2222222222222222222222222222222222222222"

    pool1 = "0xaaaa1111aaaa1111aaaa1111aaaa1111aaaa1111"
    pool2 = "0xbbbb2222bbbb2222bbbb2222bbbb2222bbbb2222"

    cand1 = PoolCandidate(
        pool_id_or_address=pool1,
        token0=token_in,
        token1=mid_token,
        fee=3000,
        tick_spacing=60,
        factory=STANDARD_UNISWAP_V3_FACTORY,
        venue="uniswap_v3",
        is_v3=True,
        is_v4=False,
        is_standard_v3=True,
        is_20byte_address=True,
        metadata_source="test",
    )
    cand2 = PoolCandidate(
        pool_id_or_address=pool2,
        token0=mid_token,
        token1=token_out,
        fee=500,
        tick_spacing=10,
        factory=STANDARD_UNISWAP_V3_FACTORY,
        venue="uniswap_v3",
        is_v3=True,
        is_v4=False,
        is_standard_v3=True,
        is_20byte_address=True,
        metadata_source="test",
    )
    test_engine._register_candidate(cand1)
    test_engine._register_candidate(cand2)

    order_rec = {
        "order_hash": "0xtest_order_twohop",
        "source_dataset": "synthetic_test",
        "raw_token_in": token_in,
        "raw_token_out": token_out,
        "amount_in": "1000",
        "amount_out": "2000",
    }
    analysis = test_engine.analyze_order_route(order_rec)
    assert analysis.has_valid_route is True
    assert len(analysis.two_hop_candidates) >= 1
    two_hop = analysis.two_hop_candidates[0]
    assert two_hop.token_in == token_in
    assert two_hop.mid_token == mid_token
    assert two_hop.token_out == token_out
    assert two_hop.pool1 != two_hop.pool2


def test_duplicate_routes_deduplication(test_engine):
    """
    Scope 4: Prevent duplicate candidate routes when identical pools are registered.
    """
    token_a = "0x82af49447d8a07e3bd95bd0d56f35241523fbab1"
    token_b = "0xaf88d065e77c8cc2239327c5edb3a432268e5831"
    pool_addr = "0x5555555555555555555555555555555555555555"

    for _ in range(3):
        cand = PoolCandidate(
            pool_id_or_address=pool_addr,
            token0=token_a,
            token1=token_b,
            fee=500,
            tick_spacing=10,
            factory=STANDARD_UNISWAP_V3_FACTORY,
            venue="uniswap_v3",
            is_v3=True,
            is_v4=False,
            is_standard_v3=True,
            is_20byte_address=True,
            metadata_source="test",
        )
        test_engine._register_candidate(cand)

    order_rec = {
        "order_hash": "0xtest_dedup",
        "source_dataset": "synthetic_test",
        "raw_token_in": token_a,
        "raw_token_out": token_b,
        "amount_in": "100",
        "amount_out": "100",
    }
    analysis = test_engine.analyze_order_route(order_rec)
    assert len(analysis.single_hop_candidates) == 1


def test_order_hash_binding(test_engine):
    """
    Scope 3 & 4: Ensure exact binding of order_hash with all analysis records.
    Alias or external name must not replace actual order hash evidence.
    """
    test_hash = "0x491e1f0880e4eafbe32970fea0c594d17bca8743c8955429d98b06f098dd8286"
    order_rec = {
        "order_hash": test_hash,
        "source_dataset": "captures_frozen_33",
        "raw_token_in": "0x9cc546a4091f184898c4155c1b9f6290075ef8fb",
        "raw_token_out": NATIVE_ETH,
        "amount_in": "5651544398057510596793939",
        "amount_out": "305595245599884145",
    }
    analysis = test_engine.analyze_order_route(order_rec)
    assert analysis.order_hash == test_hash
    assert analysis.source_dataset == "captures_frozen_33"


def test_metadata_mutation_defense(test_engine):
    """
    Scope 4: Defense against corrupt metadata (e.g. token0 == token1, negative fee).
    """
    corrupt_cand = PoolCandidate(
        pool_id_or_address="0xbad0bad0bad0bad0bad0bad0bad0bad0bad0bad0",
        token0=ARBITRUM_WETH,
        token1=ARBITRUM_WETH,  # Invalid: self-loop
        fee=-100,              # Invalid: negative fee
        tick_spacing=10,
        factory=STANDARD_UNISWAP_V3_FACTORY,
        venue="uniswap_v3",
        is_v3=True,
        is_v4=False,
        is_standard_v3=True,
        is_20byte_address=True,
        metadata_source="test_corrupt",
    )
    # Does not connect two distinct tokens
    assert not corrupt_cand.connects(ARBITRUM_WETH, "0xaf88d065e77c8cc2239327c5edb3a432268e5831")


def test_dynamic_verdicts_no_hardcoding(test_engine):
    """
    Golden Rules:
    1. Verdicts assembled dynamically from calculated variables.
    2. Zero static conclusions.
    3. Small n (<5) triggers DEGENERATE.
    """
    # 1. Under small sample (n < 5), DEGENERATE is flagged
    analyses_small = [
        OrderRouteAnalysis(
            order_hash="0x1",
            source_dataset="test",
            raw_token_in="0xa",
            raw_token_out="0xb",
            normalized_token_in="0xa",
            normalized_token_out="0xb",
            amount_in="1",
            amount_out="1",
            is_native_input=False,
            is_native_output=False,
            native_wrapper_verified=True,
        )
    ]
    summary_small = test_engine._build_dynamic_verdicts(analyses_small)
    assert summary_small["is_degenerate"] is True
    assert any("DEGENERATE" in s for s in summary_small["dynamic_sentences"])

    # 2. When n >= 5, DEGENERATE is False
    analyses_large = [
        OrderRouteAnalysis(
            order_hash=f"0x{i}",
            source_dataset="test",
            raw_token_in="0xa",
            raw_token_out="0xb",
            normalized_token_in="0xa",
            normalized_token_out="0xb",
            amount_in="1",
            amount_out="1",
            is_native_input=False,
            is_native_output=False,
            native_wrapper_verified=True,
        )
        for i in range(10)
    ]
    summary_large = test_engine._build_dynamic_verdicts(analyses_large)
    assert summary_large["is_degenerate"] is False
    assert not any("DEGENERATE" in s for s in summary_large["dynamic_sentences"])
    # Contains numerical counts and differences
    assert summary_large["total_orders"] == 10


def test_full_engine_execution_on_real_datasets(tmp_path):
    """
    End-to-End Test: Execute full RouteCoverageEngine on real inputs
    and verify all required output files exist and contain valid schemas.
    """
    out_dir = str(tmp_path / "routecoverage_test_out")
    engine = RouteCoverageEngine()
    delivery = engine.generate_catalogs_and_reports(out_dir)

    assert os.path.exists(os.path.join(out_dir, "input_manifest.json"))
    assert os.path.exists(os.path.join(out_dir, "single_hop_catalog.json"))
    assert os.path.exists(os.path.join(out_dir, "two_hop_catalog.json"))
    assert os.path.exists(os.path.join(out_dir, "machine_route_catalog.json"))
    assert os.path.exists(os.path.join(out_dir, "typed_missing_orders.json"))
    assert os.path.exists(os.path.join(out_dir, "collector_getter_plan.json"))
    assert os.path.exists(os.path.join(out_dir, "callback_38c200b5_readiness.json"))
    assert os.path.exists(os.path.join(out_dir, "integration.md"))
    assert os.path.exists(os.path.join(out_dir, "delivery.json"))

    # Validate machine route catalog contents
    with open(os.path.join(out_dir, "machine_route_catalog.json"), "r") as f:
        cat = json.load(f)
    assert isinstance(cat, dict)

    # Validate callback readiness matrix contents
    with open(os.path.join(out_dir, "callback_38c200b5_readiness.json"), "r") as f:
        readiness = json.load(f)
    assert readiness["can_quote_realistically"]["status"] is True
    assert readiness["can_deploy_callback"]["status"] is False
    assert readiness["can_execute_live"]["status"] is False
