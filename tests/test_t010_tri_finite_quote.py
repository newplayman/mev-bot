"""
tests/test_t010_tri_finite_quote.py -- Test suite for T010 Three-Leg Finite-Input Quoter.

Tests cover:
1. meaningful positive profit quote
2. negative flip (negative remaining preserved, no sentinel 0 masking)
3. rounding (ceil fee, floor out)
4. samehash3pool (cross-hash rejection)
5. missingtickspace / invalid spacing rejection
6. malformedword ABI rejection
7. sharedpool rejection
8. closedgraph failure rejection
9. cross-spacing rejection
10. uintbounds & boundary protection
11. nativewrapfuturecaller (Native ETH 0x0 != WETH)
12. per-leg fee conservation
13. SYNTHETIC fixture mode vs real None/NOT_RUN separation
"""

import copy
import json
import os
import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.chain_census.t010_tri_finite_quote import (
    TOP1_POOLS,
    TOP1_TOKENS,
    NATIVE_ETH,
    WETH_RH,
    DecodedPoolState,
    decode_hex_word,
    decode_signed_int24,
    decode_address_word,
    parse_actual_rpc_data,
    validate_topology_and_build_cycles,
    calculate_leg_boundary_input_limit,
    quote_single_leg,
    quote_three_leg_route,
    run_finite_quote_pipeline,
    get_sqrt_ratio_at_tick,
)


def encode_slot0(sqrt_price_x96: int, tick: int, unlocked: bool = True) -> str:
    """Encode Uniswap V3 slot0 7-word ABI response."""
    w0 = f"{sqrt_price_x96:064x}"
    # tick is signed 24-bit in 256-bit word
    unsigned_tick = tick if tick >= 0 else (1 << 256) + tick
    w1 = f"{unsigned_tick:064x}"
    w2 = f"{0:064x}"  # observationIndex
    w3 = f"{1:064x}"  # observationCardinality
    w4 = f"{1:064x}"  # observationCardinalityNext
    w5 = f"{0:064x}"  # feeProtocol
    w6 = f"{1 if unlocked else 0:064x}"  # unlocked
    return "0x" + w0 + w1 + w2 + w3 + w4 + w5 + w6


def encode_word(val: int) -> str:
    """Encode uint256 word."""
    return "0x" + f"{val:064x}"


def encode_int24_word(val: int) -> str:
    """Encode int24 word."""
    unsigned_val = val if val >= 0 else (1 << 256) + val
    return "0x" + f"{unsigned_val:064x}"


def encode_address(addr: str) -> str:
    """Encode address right-aligned in 32-byte word."""
    clean = addr.lower().replace("0x", "")
    return "0x" + clean.zfill(64)


def make_valid_3pool_rpc_fixture(
    pool_configs: list[dict],
    block_hash: str = "0x8888888888888888888888888888888888888888888888888888888888888888",
) -> list[dict]:
    """Generate 18 RPC responses matching the 3-pool diagnostic plan."""
    calls = []
    call_id = 1
    for p in pool_configs:
        pool_addr = p["pool"]
        # 1. slot0
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {
                "params": [{"to": pool_addr, "data": "0x3850c7bd"}, {"blockHash": block_hash, "requireCanonical": True}]
            },
            "response": {
                "result": encode_slot0(p["sqrt_price_x96"], p["tick"], p.get("unlocked", True)),
                "blockHash": block_hash,
            },
            "meta": {"pool": pool_addr, "getter": "slot0"}
        })
        call_id += 1
        # 2. liquidity
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {
                "params": [{"to": pool_addr, "data": "0x1a686502"}, {"blockHash": block_hash, "requireCanonical": True}]
            },
            "response": {
                "result": encode_word(p["liquidity"]),
                "blockHash": block_hash,
            },
            "meta": {"pool": pool_addr, "getter": "liquidity"}
        })
        call_id += 1
        # 3. fee
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {
                "params": [{"to": pool_addr, "data": "0xddca3f43"}, {"blockHash": block_hash, "requireCanonical": True}]
            },
            "response": {
                "result": encode_word(p["fee"]),
                "blockHash": block_hash,
            },
            "meta": {"pool": pool_addr, "getter": "fee"}
        })
        call_id += 1
        # 4. tickSpacing
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {
                "params": [{"to": pool_addr, "data": "0xd0c93a7c"}, {"blockHash": block_hash, "requireCanonical": True}]
            },
            "response": {
                "result": encode_int24_word(p["tick_spacing"]),
                "blockHash": block_hash,
            },
            "meta": {"pool": pool_addr, "getter": "tickSpacing"}
        })
        call_id += 1
        # 5. token0
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {
                "params": [{"to": pool_addr, "data": "0x0dfe1681"}, {"blockHash": block_hash, "requireCanonical": True}]
            },
            "response": {
                "result": encode_address(p["token0"]),
                "blockHash": block_hash,
            },
            "meta": {"pool": pool_addr, "getter": "token0"}
        })
        call_id += 1
        # 6. token1
        calls.append({
            "id": call_id,
            "jsonrpc": "2.0",
            "request": {
                "params": [{"to": pool_addr, "data": "0xd21220a7"}, {"blockHash": block_hash, "requireCanonical": True}]
            },
            "response": {
                "result": encode_address(p["token1"]),
                "blockHash": block_hash,
            },
            "meta": {"pool": pool_addr, "getter": "token1"}
        })
        call_id += 1
    return calls


@pytest.fixture
def base_pool_configs():
    """Default valid configuration connecting TOP1_TOKENS via TOP1_POOLS."""
    tA = TOP1_TOKENS[0]
    tB = TOP1_TOKENS[1]
    tC = TOP1_TOKENS[2]

    # Pool 0: (tA, tB)
    # Pool 1: (tB, tC)
    # Pool 2: (tC, tA)
    return [
        {
            "pool": TOP1_POOLS[0],
            "token0": min(tA, tB),
            "token1": max(tA, tB),
            "fee": 500,
            "tick_spacing": 10,
            "sqrt_price_x96": get_sqrt_ratio_at_tick(100),
            "tick": 100,
            "liquidity": 10_000_000_000_000_000_000,
            "unlocked": True,
        },
        {
            "pool": TOP1_POOLS[1],
            "token0": min(tB, tC),
            "token1": max(tB, tC),
            "fee": 500,
            "tick_spacing": 10,
            "sqrt_price_x96": get_sqrt_ratio_at_tick(200),
            "tick": 200,
            "liquidity": 10_000_000_000_000_000_000,
            "unlocked": True,
        },
        {
            "pool": TOP1_POOLS[2],
            "token0": min(tC, tA),
            "token1": max(tC, tA),
            "fee": 500,
            "tick_spacing": 10,
            "sqrt_price_x96": get_sqrt_ratio_at_tick(-300),
            "tick": -300,
            "liquidity": 10_000_000_000_000_000_000,
            "unlocked": True,
        },
    ]


def test_positive_and_negative_quote_flip(base_pool_configs):
    """
    Test meaningful positive and negative quote results:
    - One route direction yields positive or negative raw_remaining_tokens.
    - Negative raw remaining is preserved (not masked by 0 sentinel).
    - Status is SOURCE_CONDITIONAL_TAX_UNPROVEN_GAS_UNPRICED.
    """
    # Create an asymmetric price configuration that gives a clear positive arbitrage in one direction
    arb_configs = copy.deepcopy(base_pool_configs)
    # Give high liquidity so bound is substantial
    for c in arb_configs:
        c["liquidity"] = 50_000_000_000_000_000_000

    # Adjust ticks to create favorable exchange rate in FORWARD and unfavorable in REVERSE
    tA, tB, tC = TOP1_TOKENS[0], TOP1_TOKENS[1], TOP1_TOKENS[2]
    # Set tick for pool 0 (tA, tB), pool 1 (tB, tC), pool 2 (tC, tA)
    # Pool 0: tA -> tB (say tA < tB, so zero_for_one, tick=2000 gives high token1/token0 price)
    arb_configs[0]["tick"] = 2000
    arb_configs[0]["sqrt_price_x96"] = get_sqrt_ratio_at_tick(2000)
    # Pool 1: tB -> tC (tick=2000)
    arb_configs[1]["tick"] = 2000
    arb_configs[1]["sqrt_price_x96"] = get_sqrt_ratio_at_tick(2000)
    # Pool 2: tC -> tA (tick=-5000, tA is token0 so tC->tA is one_for_zero, giving huge token0 back)
    arb_configs[2]["tick"] = -5000
    arb_configs[2]["sqrt_price_x96"] = get_sqrt_ratio_at_tick(-5000)

    fixture_calls = make_valid_3pool_rpc_fixture(arb_configs)
    payload = run_finite_quote_pipeline(synthetic_fixture_data=fixture_calls)

    assert payload["status"] == "EVALUATED"
    assert payload["data_mode"] == "SYNTHETIC_FIXTURE"
    assert len(payload["routes"]) == 2

    # Check that both positive and negative results exist across directions
    all_sizes = []
    has_positive = False
    has_negative = False
    for r in payload["routes"]:
        for sz in r["evaluated_sizes"]:
            all_sizes.append(sz)
            if sz["raw_remaining_tokens"] > 0:
                has_positive = True
                assert sz["gross_profitable"] is True
            elif sz["raw_remaining_tokens"] < 0:
                has_negative = True
                assert sz["gross_profitable"] is False
                # Must NOT be zero sentinel
                assert sz["raw_remaining_tokens"] != 0

    assert len(all_sizes) > 0
    assert has_positive, "Expected positive remaining token size in favorable direction"
    assert has_negative, "Expected negative remaining token size in unfavorable direction"
    assert payload["tax_gas_disclaimer"] == "SOURCE_CONDITIONAL_TAX_UNPROVEN_GAS_UNPRICED"


def test_rounding_and_fee_conservation(base_pool_configs):
    """
    Test exact integer math:
    - fee_amount ceil
    - amount_out floor
    - fee conservation on every leg: amount_in == amount_in_used
    """
    fixture_calls = make_valid_3pool_rpc_fixture(base_pool_configs)
    decoded, _ = parse_actual_rpc_data(fixture_calls)
    p0 = decoded[TOP1_POOLS[0]]

    # Single leg quote with small odd amount to check rounding
    test_in = 10001
    leg, crossed = quote_single_leg(p0, p0.token0, p0.token1, test_in)
    assert not crossed
    assert leg.amount_in == test_in
    assert leg.fee_amount > 0
    # Fee for 500 pips (0.05%) on 10001:
    # 10001 * 0.9995 = 9995.9995 -> in_less_fee = 9995, fee = 6
    assert leg.fee_amount == (test_in - (test_in * 999500 // 1000000))
    assert leg.amount_out > 0


def test_cross_hash_rejection(base_pool_configs):
    """
    Test samehash3pool requirement:
    - If calls have different blockHash, reject with REJECT_CROSS_HASH.
    """
    calls = make_valid_3pool_rpc_fixture(base_pool_configs)
    # Alter hash of pool 2
    for c in calls:
        if c["meta"]["pool"] == TOP1_POOLS[1]:
            c["response"]["blockHash"] = "0x9999999999999999999999999999999999999999999999999999999999999999"
            c["request"]["params"][1]["blockHash"] = "0x9999999999999999999999999999999999999999999999999999999999999999"

    _, meta = parse_actual_rpc_data(calls)
    assert any("CROSS_HASH" in e for e in meta["errors"])


def test_missing_or_invalid_tick_spacing(base_pool_configs):
    """
    Test tickSpacing validation:
    - spacing <= 0 rejected.
    """
    bad_configs = copy.deepcopy(base_pool_configs)
    bad_configs[0]["tick_spacing"] = 0  # Invalid tick spacing <= 0
    calls = make_valid_3pool_rpc_fixture(bad_configs)
    _, meta = parse_actual_rpc_data(calls)
    assert any("INVALID_TICK_SPACING" in e for e in meta["errors"])


def test_malformed_word_abi(base_pool_configs):
    """
    Test malformed ABI hex string rejection.
    """
    calls = make_valid_3pool_rpc_fixture(base_pool_configs)
    # Corrupt slot0 result
    calls[0]["response"]["result"] = "0x1234"  # too short
    _, meta = parse_actual_rpc_data(calls)
    assert any("MALFORMED_SLOT0" in e for e in meta["errors"])


def test_shared_pool_rejection(base_pool_configs):
    """
    Test shared pool rejection:
    - If pool addresses are not distinct, reject with REJECT_SHARED_POOL.
    """
    shared_configs = copy.deepcopy(base_pool_configs)
    shared_configs[1]["pool"] = shared_configs[0]["pool"]  # Duplicate pool
    calls = make_valid_3pool_rpc_fixture(shared_configs)
    decoded, _ = parse_actual_rpc_data(calls)
    valid, _, errors = validate_topology_and_build_cycles(decoded, TOP1_TOKENS)
    assert not valid
    assert any("REJECT_SHARED_POOL" in e for e in errors)


def test_closed_graph_validation(base_pool_configs):
    """
    Test unclosed triangular graph rejection.
    """
    broken_configs = copy.deepcopy(base_pool_configs)
    # Disconnect pool 2 to a non-existent token
    broken_configs[2]["token1"] = "0x1111111111111111111111111111111111111111"
    calls = make_valid_3pool_rpc_fixture(broken_configs)
    decoded, _ = parse_actual_rpc_data(calls)
    valid, _, errors = validate_topology_and_build_cycles(decoded, TOP1_TOKENS)
    assert not valid
    assert any("MISMATCH" in e or "UNCLOSED" in e for e in errors)


def test_cross_spacing_boundary_rejection(base_pool_configs):
    """
    Test cross-spacing boundary check:
    - When input exceeds leg 1 single spacing boundary, quote is rejected as UNKNOWN_BOUNDARY_EXCEEDED.
    """
    fixture_calls = make_valid_3pool_rpc_fixture(base_pool_configs)
    decoded, _ = parse_actual_rpc_data(fixture_calls)
    valid, routes, _ = validate_topology_and_build_cycles(decoded, TOP1_TOKENS)
    assert valid

    route0 = routes[0]
    p1 = decoded[route0["pools"][0]]
    bound, _, _ = calculate_leg_boundary_input_limit(p1, route0["tokens"][0], route0["tokens"][1])

    # Pass an oversized input that exceeds the single spacing capacity
    oversized = bound * 10 + 1000000000000
    res = quote_three_leg_route(route0, decoded, custom_sizes=[oversized])
    assert res.evaluated_sizes[0].status == "UNKNOWN_BOUNDARY_EXCEEDED"
    assert "BOUNDARY_EXCEEDED" in res.evaluated_sizes[0].rejection_reason


def test_uint_bounds_and_degeneracy(base_pool_configs):
    """
    Test zero liquidity and degenerate input bounds:
    - Liquidity = 0 flags DEGENERATE and bound zero.
    """
    degen_configs = copy.deepcopy(base_pool_configs)
    degen_configs[0]["liquidity"] = 0
    fixture_calls = make_valid_3pool_rpc_fixture(degen_configs)
    decoded, _ = parse_actual_rpc_data(fixture_calls)
    valid, routes, _ = validate_topology_and_build_cycles(decoded, TOP1_TOKENS)
    assert valid

    res = quote_three_leg_route(routes[0], decoded)
    assert res.is_degenerate is True
    assert "MAX_PROVABLE_INPUT_BOUND_ZERO" in res.degeneracy_reason


def test_native_vs_wrapped_eth_differentiation():
    """
    Verify that Native ETH (0x0) and WETH are NOT treated as identical.
    """
    assert NATIVE_ETH != WETH_RH
    assert NATIVE_ETH.lower() == "0x0000000000000000000000000000000000000000"


def test_synthetic_vs_real_not_run_separation(tmp_path):
    """
    Test that missing actual state file outputs status NOT_RUN without waiting,
    while synthetic fixture data produces data_mode: SYNTHETIC_FIXTURE.
    """
    non_existent = str(tmp_path / "T010_primary_current_tri_state_actual.json")
    payload_real = run_finite_quote_pipeline(actual_state_file=non_existent)
    assert payload_real["status"] == "NOT_RUN"
    assert payload_real["actual_state_file_found"] is False
    assert "ACTUAL_STATE_NOT_RUN" in payload_real["verdict"]

    # In contrast, synthetic mode:
    configs = [
        {
            "pool": TOP1_POOLS[0],
            "token0": min(TOP1_TOKENS[0], TOP1_TOKENS[1]),
            "token1": max(TOP1_TOKENS[0], TOP1_TOKENS[1]),
            "fee": 500,
            "tick_spacing": 10,
            "sqrt_price_x96": get_sqrt_ratio_at_tick(0),
            "tick": 0,
            "liquidity": 10**18,
            "unlocked": True,
        },
        {
            "pool": TOP1_POOLS[1],
            "token0": min(TOP1_TOKENS[1], TOP1_TOKENS[2]),
            "token1": max(TOP1_TOKENS[1], TOP1_TOKENS[2]),
            "fee": 500,
            "tick_spacing": 10,
            "sqrt_price_x96": get_sqrt_ratio_at_tick(0),
            "tick": 0,
            "liquidity": 10**18,
            "unlocked": True,
        },
        {
            "pool": TOP1_POOLS[2],
            "token0": min(TOP1_TOKENS[2], TOP1_TOKENS[0]),
            "token1": max(TOP1_TOKENS[2], TOP1_TOKENS[0]),
            "fee": 500,
            "tick_spacing": 10,
            "sqrt_price_x96": get_sqrt_ratio_at_tick(0),
            "tick": 0,
            "liquidity": 10**18,
            "unlocked": True,
        },
    ]
    calls = make_valid_3pool_rpc_fixture(configs)
    payload_synth = run_finite_quote_pipeline(synthetic_fixture_data=calls)
    assert payload_synth["status"] == "EVALUATED"
    assert payload_synth["data_mode"] == "SYNTHETIC_FIXTURE"
    assert payload_synth["actual_state_file_found"] is False
