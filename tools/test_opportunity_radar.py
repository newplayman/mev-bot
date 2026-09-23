#!/usr/bin/env python3
"""
Unit tests for Opportunity Radar (T3), Multicall3 (S2), and Flash Simulation (S3).
Conforms to Audit 10 Phase 2 Test Requirements.
"""

import copy
import json
import pytest

from tools.opportunity_radar import (
    EpisodeTracker,
    PoolMetadata,
    compute_percentiles,
)
from tools.multicall3 import (
    encode_call3_batch,
    decode_call3_results,
    decode_slot0,
    decode_liquidity,
    decode_chainlink_round,
    generate_provider_capability_report,
    generate_rpc_budget_allocation_report,
    SELECTOR_SLOT0,
    SELECTOR_LIQUIDITY,
    SELECTOR_LATEST_ROUND_DATA,
    pad_uint,
)
from tools.flash_simulation import (
    optimize_trade_size,
    calculate_profit_at_size,
    generate_flash_sources_registry,
    run_e_level_simulation,
)


def make_pool(addr: str, fee_bps: int) -> PoolMetadata:
    return PoolMetadata(
        pool_address=addr,
        token0="0x4200000000000000000000000000000000000006",
        token1="0x2c03d64e101735a703bc7d7f7fa083ee91e5d326",
        fee_bps=fee_bps,
        tick_spacing=10,
        protocol="UNISWAP_V3",
    )


def test_radar_reproducibility():
    """Recalculating from raw logs produces identical episode outputs."""
    p_a = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"
    p_b = "0x7e51b5caa723dbfbec8c849933d88c27d536809c8fd7ac417512415ef179f7e4"

    def run_simulation():
        tracker = EpisodeTracker()
        tracker.register_pool(make_pool(p_a, 5))
        tracker.register_pool(make_pool(p_b, 10))

        base_sqrt = 4148643009262750100468692
        dislocated_sqrt = 4190000000000000000000000

        # Block 10: open
        tracker.observe_swap(p_a, 10, "0xtx1", "0xuser", base_sqrt, 10**19, -78000, 1000)
        tracker.observe_swap(p_b, 10, "0xtx2", "0xuser", dislocated_sqrt, 10**19, -77800, 1000)
        tracker.finalize_block(10, 1000)

        # Block 11: continue
        tracker.observe_swap(p_a, 11, "0xtx3", "0xuser", base_sqrt, 10**19, -78000, 1020)
        tracker.observe_swap(p_b, 11, "0xtx4", "0xuser", dislocated_sqrt, 10**19, -77800, 1020)
        tracker.finalize_block(11, 1020)

        # Block 12: close
        tracker.observe_swap(p_a, 12, "0xtx5", "0xcloser", base_sqrt, 10**19, -78000, 1040)
        tracker.observe_swap(p_b, 12, "0xtx6", "0xcloser", base_sqrt, 10**19, -78000, 1040)
        tracker.finalize_block(12, 1040)

        return tracker.completed_episodes

    episodes1 = run_simulation()
    episodes2 = run_simulation()

    assert len(episodes1) == 1
    assert len(episodes2) == 1
    assert json.dumps(episodes1, sort_keys=True) == json.dumps(episodes2, sort_keys=True)
    assert episodes1[0]["open_block"] == 10
    assert episodes1[0]["close_block"] == 12
    assert episodes1[0]["duration_blocks"] == 2
    assert episodes1[0]["closer_address"] == "0xcloser"


def test_radar_mutation_affects_only_subsequent_episodes():
    """Mutation test: changing a future block price affects only subsequent episodes."""
    p_a = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"
    p_b = "0x7e51b5caa723dbfbec8c849933d88c27d536809c8fd7ac417512415ef179f7e4"

    def run_with_future_price(future_sqrt: int):
        tracker = EpisodeTracker()
        tracker.register_pool(make_pool(p_a, 5))
        tracker.register_pool(make_pool(p_b, 10))

        base_sqrt = 4148643009262750100468692
        ep1_dislocated = 4190000000000000000000000

        # Episode 1 at Block 10 -> close at Block 12
        tracker.observe_swap(p_a, 10, "0xtx1", "0xuser", base_sqrt, 10**19, -78000, 1000)
        tracker.observe_swap(p_b, 10, "0xtx2", "0xuser", ep1_dislocated, 10**19, -77800, 1000)
        tracker.finalize_block(10, 1000)

        tracker.observe_swap(p_a, 12, "0xtx3", "0xcloser1", base_sqrt, 10**19, -78000, 1040)
        tracker.observe_swap(p_b, 12, "0xtx4", "0xcloser1", base_sqrt, 10**19, -78000, 1040)
        tracker.finalize_block(12, 1040)

        # Episode 2 at Block 20 (mutated) -> close at Block 25
        tracker.observe_swap(p_a, 20, "0xtx5", "0xuser", base_sqrt, 10**19, -78000, 2000)
        tracker.observe_swap(p_b, 20, "0xtx6", "0xuser", future_sqrt, 10**19, -77800, 2000)
        tracker.finalize_block(20, 2000)

        tracker.observe_swap(p_a, 25, "0xtx7", "0xcloser2", base_sqrt, 10**19, -78000, 2100)
        tracker.observe_swap(p_b, 25, "0xtx8", "0xcloser2", base_sqrt, 10**19, -78000, 2100)
        tracker.finalize_block(25, 2100)

        return copy.deepcopy(tracker.completed_episodes)

    res1 = run_with_future_price(4200000000000000000000000)
    res2 = run_with_future_price(4250000000000000000000000)

    assert len(res1) == 2
    assert len(res2) == 2

    # Episode 1 must be identical across runs
    assert res1[0] == res2[0]

    # Episode 2 must differ in peak_excess_bps due to mutation
    assert res1[1]["peak_excess_bps"] != res2[1]["peak_excess_bps"]


def test_multicall3_batching_encode_and_decode():
    """Multicall3 batching test: encodes multiple reads and parses results."""
    target_v3 = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"
    target_oracle = "0x1234567890123456789012345678901234567890"

    calls = [
        (target_v3, True, SELECTOR_SLOT0),
        (target_v3, True, SELECTOR_LIQUIDITY),
        (target_oracle, True, SELECTOR_LATEST_ROUND_DATA),
    ]

    calldata = encode_call3_batch(calls)
    assert calldata.startswith("0x82ad56cb")
    assert len(calldata) > 200

    # Synthetic return data encoding 3 successful responses
    # Slot0: sqrtPriceX96 = 4148643009262750100468692, tick = -78000
    sqrt_hex = pad_uint(4148643009262750100468692)
    tick_raw = (-78000) & ((1 << 256) - 1)
    tick_hex = pad_uint(tick_raw)
    extra_slot0 = pad_uint(1) * 5
    slot0_payload = sqrt_hex + tick_hex + extra_slot0

    # Liquidity: 10^19
    liq_payload = pad_uint(10**19)

    # LatestRoundData: round=100, answer=260000000000, updated_at=1700000000
    round_payload = pad_uint(100) + pad_uint(260000000000) + pad_uint(1700000000) + pad_uint(1700000000) + pad_uint(100)

    # Decode individual getters
    s0 = decode_slot0(slot0_payload)
    assert s0 is not None
    assert s0["sqrt_price_x96"] == 4148643009262750100468692
    assert s0["tick"] == -78000

    liq = decode_liquidity(liq_payload)
    assert liq == 10**19

    rnd = decode_chainlink_round(round_payload)
    assert rnd is not None
    assert rnd["round_id"] == 100
    assert rnd["answer"] == 260000000000


def test_flashloan_uplift_arithmetic():
    """Flashloan uplift arithmetic test."""
    excess_bps = 50.0

    # Case 1: optimal size > own capital (e.g. own capital = 100, optimal = 300)
    opt = optimize_trade_size(excess_bps=excess_bps, own_capital_levels=[100.0, 500.0])
    res_100 = opt["own_capital_comparisons"]["100"]

    if opt["optimal_size_usdg"] > 100.0:
        assert res_100["status"] == "POSITIVE_FLASH_UPLIFT"
        assert res_100["flash_uplift_usdg"] > 0
        expected_uplift = round(
            res_100["flash_optimal_profit_usdg"]
            - res_100["own_capital_profit_usdg"]
            - res_100["flash_fee_usdg"],
            6,
        )
        assert abs(res_100["flash_uplift_usdg"] - expected_uplift) < 1e-5

    # Case 2: optimal size <= own capital (e.g. own capital = 1000)
    res_1000 = opt["own_capital_comparisons"]["500"]
    if opt["optimal_size_usdg"] <= 500.0:
        assert res_1000["status"] == "NO_UPLIFT_OPTIMAL_WITHIN_OWN_CAPITAL"
        assert res_1000["flash_uplift_usdg"] == 0.0

    # Case 3: Zero or negative excess yields zero optimal size and zero uplift
    zero_opt = optimize_trade_size(excess_bps=0.0)
    assert zero_opt["optimal_size_usdg"] == 0.0
    assert zero_opt["optimal_profit_usdg"] == 0.0
    for comp in zero_opt["own_capital_comparisons"].values():
        assert comp["flash_uplift_usdg"] == 0.0
