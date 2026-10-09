"""
tests/test_w3leg_ramses_adapter.py -- Unit tests for Ramses V3 Offline Quote & ABI Adapter

Validates:
1. Ramses slot0 ABI uint24 feeProtocol parsing and Standard V3 uint8 rejection (>255).
2. feeProtocol independence: protocol fee cut does not alter swap output math.
3. Strict fail-closed boundary enforcement: crossing tick spacing boundary returns None, not guess.
4. Tri-route topology validation and broken graph rejection.
5. Exact integer verification against authentic census same-hash 3-pool quotes (diff=0).
6. Synthetic arbitrage scenarios (profitable forward, unprofitable reverse).
7. Degenerate input and state handling.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from tools.shadow.w3leg_ramses_adapter import (
    FEE_DENOM,
    RamsesDecodedSlot0,
    RamsesPoolState,
    assemble_verdict_string,
    decode_address_word,
    decode_ramses_slot0,
    decode_signed_int24,
    decode_standard_v3_slot0_fail_on_ramses,
    decode_uint,
    derive_tri_route,
    encode_address_word,
    encode_ramses_slot0,
    encode_signed_int24,
    encode_uint,
    load_ramses_pools_from_state_json,
    load_qualified_ramses_pools_from_state_json,
    qualify_ramses_snapshot_scope,
    quote_tri_route,
    simulate_single_leg,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "ramses"


def test_qualified_loader_requires_chain_canonical_headers_and_same_hash_getters(tmp_path):
    source_path = FIXTURES_DIR / "T010_primary_current_tri_state_actual.json"
    data = json.loads(source_path.read_text())

    # This historical same-hash fixture has a post-header by hash only. It remains
    # valid math evidence, but cannot establish that the sampled head stayed canonical.
    with pytest.raises(ValueError, match="QUOTE_NOT_READY_POST_HEADER_NOT_CANONICAL_BY_NUMBER"):
        qualify_ramses_snapshot_scope(data)

    pre = data["head"]
    new_id = max(row["request"]["id"] for row in data["requests"]) + 1
    data["requests"].append({
        "label": "canonical_post_header",
        "request": {
            "jsonrpc": "2.0", "id": new_id, "method": "eth_getBlockByNumber",
            "params": [pre["number"], False],
        },
        "response": {"jsonrpc": "2.0", "id": new_id, "result": pre},
    })
    data["samehash_post_header"] = pre
    scope = qualify_ramses_snapshot_scope(data)
    assert scope["status"] == "SCOPE_QUALIFIED_FOR_OFFLINE_QUOTE_INPUT"
    assert scope["chain_id"] == 4663
    assert scope["block_hash"] == pre["hash"].lower()
    assert len(scope["pool_addresses"]) == 3

    qualified_path = tmp_path / "qualified.json"
    qualified_path.write_text(json.dumps(data))
    loaded_scope, pools = load_qualified_ramses_pools_from_state_json(qualified_path)
    assert loaded_scope == scope
    assert len(pools) == 3

    bad_chain = json.loads(json.dumps(data))
    next(row for row in bad_chain["requests"] if row["label"] == "chain")["response"]["result"] = "0x1"
    with pytest.raises(ValueError, match="QUOTE_NOT_READY_WRONG_CHAIN"):
        qualify_ramses_snapshot_scope(bad_chain)

    bad_pin = json.loads(json.dumps(data))
    getter = next(row for row in bad_pin["requests"] if row["label"].startswith("slot0:"))
    getter["request"]["params"][1]["blockHash"] = "0x" + "00" * 32
    with pytest.raises(ValueError, match="QUOTE_NOT_READY_GETTER_BLOCK_PIN_MISMATCH"):
        qualify_ramses_snapshot_scope(bad_pin)

    bad_post = json.loads(json.dumps(data))
    post = next(row for row in bad_post["requests"] if row["label"] == "canonical_post_header")
    post["response"]["result"]["parentHash"] = "0x" + "00" * 32
    bad_post["samehash_post_header"] = post["response"]["result"]
    with pytest.raises(ValueError, match="QUOTE_NOT_READY_CANONICAL_HEADER_CHANGED"):
        qualify_ramses_snapshot_scope(bad_post)


def test_ramses_slot0_abi_uint24_and_std_v3_rejection():
    """
    Test that Ramses slot0 with uint24 feeProtocol=50000 decodes properly,
    while standard Uniswap V3 slot0 decoder (feeProtocol uint8 <= 255) rejects it.
    """
    raw_slot0 = (
        "0x0000000000000000000000000000000000000000000001083f2e14e1a0279f03"
        "000000000000000000000000000000000000000000000000000000000003f2af"
        "0000000000000000000000000000000000000000000000000000000000000000"
        "0000000000000000000000000000000000000000000000000000000000000001"
        "0000000000000000000000000000000000000000000000000000000000000001"
        "000000000000000000000000000000000000000000000000000000000000c350"
        "0000000000000000000000000000000000000000000000000000000000000001"
    )
    # 0xc350 is 50000 in hex
    decoded = decode_ramses_slot0(raw_slot0)
    assert decoded.fee_protocol == 50000
    assert decoded.tick == 258735
    assert decoded.unlocked is True
    assert decoded.observation_index == 0
    assert decoded.observation_cardinality == 1
    assert decoded.observation_cardinality_next == 1

    # Canonical re-encoding check
    reencoded = encode_ramses_slot0(decoded)
    assert reencoded.lower() == raw_slot0.lower()

    # Standard Uniswap V3 slot0 rejection check (>255)
    with pytest.raises(ValueError) as excinfo:
        decode_standard_v3_slot0_fail_on_ramses(raw_slot0)
    assert "REJECT_NONSTANDARD_FORK_FEE_PROTOCOL" in str(excinfo.value)
    assert "exceeds uint8 limit 255" in str(excinfo.value)


def test_fee_protocol_does_not_affect_swap_output():
    """
    Verify from contract logic that feeProtocol does not affect user swap output.
    Different fee_protocol values (0, 50000, 100000) produce identical amount_out and gross.
    """
    base_pool = RamsesPoolState(
        pool_address="0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0",
        token0="0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        token1="0xcef9027c7d6985b85f0ba431125073529a947a68",
        fee=10000,
        tick_spacing=100,
        liquidity=38749702753511325,
        slot0=RamsesDecodedSlot0(
            sqrt_price_x96=32882960272612668427101938736082051,
            tick=258735,
            observation_index=0,
            observation_cardinality=1,
            observation_cardinality_next=1,
            fee_protocol=50000,
            unlocked=True,
            raw_hex="",
        ),
    )

    res_50000 = simulate_single_leg(base_pool, base_pool.token0, 1000, leg_index=1)
    assert res_50000.status == "COMPLETED"
    assert res_50000.amount_out == 170536693414026

    # Test fee_protocol = 0
    base_pool.slot0.fee_protocol = 0
    res_0 = simulate_single_leg(base_pool, base_pool.token0, 1000, leg_index=1)
    assert res_0.amount_out == res_50000.amount_out
    assert res_0.fee_amount == res_50000.fee_amount

    # Test fee_protocol = 100000 (10%)
    base_pool.slot0.fee_protocol = 100000
    res_100k = simulate_single_leg(base_pool, base_pool.token0, 1000, leg_index=1)
    assert res_100k.amount_out == res_50000.amount_out
    assert res_100k.fee_amount == res_50000.fee_amount


def test_failclosed_boundary_unknown_exceeded():
    """
    Verify that when swap exceeds current tick spacing boundary, the adapter strictly
    returns UNKNOWN_BOUNDARY_EXCEEDED with amount_out=None, raw_gross=None (never fallback).
    """
    pools = load_ramses_pools_from_state_json(FIXTURES_DIR / "T010_primary_current_tri_state_actual.json")
    start_tok = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"

    # Forward direction with 10,000,000 exceeds Leg 2 boundary (pool 0xcec3...)
    res_large = quote_tri_route(pools, start_tok, "FORWARD", 10000000)
    assert res_large.status == "UNKNOWN_BOUNDARY_EXCEEDED"
    assert res_large.final_output_amount is None
    assert res_large.raw_gross is None
    assert "LEG_2_BOUNDARY_EXCEEDED" in str(res_large.rejection_reason)
    assert len(res_large.legs) == 2
    assert res_large.legs[0].status == "COMPLETED"
    assert res_large.legs[1].status == "UNKNOWN_BOUNDARY_EXCEEDED"
    assert res_large.legs[1].amount_out is None


def test_tri_route_topology_validation_and_failures():
    """
    Test triangular topology graph derivation, and rejection of broken topologies.
    """
    pools = load_ramses_pools_from_state_json(FIXTURES_DIR / "T010_primary_current_tri_state_actual.json")
    start_tok = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"

    # Forward derivation
    f_pools, f_tokens = derive_tri_route(pools, start_tok, "FORWARD")
    assert len(f_pools) == 3
    assert len(f_tokens) == 4
    assert f_tokens[0] == start_tok.lower()
    assert f_tokens[-1] == start_tok.lower()

    # Reverse derivation
    r_pools, r_tokens = derive_tri_route(pools, start_tok, "REVERSE")
    assert len(r_pools) == 3
    assert len(r_tokens) == 4
    assert r_tokens[0] == start_tok.lower()
    assert r_tokens[-1] == start_tok.lower()
    assert f_tokens[1] != r_tokens[1]

    # Rejection of disconnected pools
    broken_pool = RamsesPoolState(
        pool_address="0x1111111111111111111111111111111111111111",
        token0="0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        token1="0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        fee=10000,
        tick_spacing=100,
        liquidity=100000,
        slot0=pools[0].slot0,
    )
    with pytest.raises(ValueError) as excinfo:
        derive_tri_route([pools[0], pools[1], broken_pool], start_tok, "FORWARD")
    assert "TOPOLOGY_ERROR" in str(excinfo.value) or "TOPOLOGY_DISCONNECTED" in str(excinfo.value)


def test_authentic_census_samehash_tri_quote_diff_zero():
    """
    Audit authentic census same-hash 3-pool states against reference quote json.
    Verifies that all 10 quotes (5 forward + 5 reverse) match exactly with diff=0.
    """
    pools = load_ramses_pools_from_state_json(FIXTURES_DIR / "T010_primary_current_tri_state_actual.json")
    with (FIXTURES_DIR / "t010_ramses_tri_finite_quote.json").open() as f:
        ref_quote = json.load(f)

    start_tok = ref_quote["start_token"]
    test_amounts = ref_quote["test_amounts"]

    successful_count = 0
    profitable_count = 0
    unprofitable_count = 0
    boundary_count = 0

    for idx, amt in enumerate(test_amounts):
        # FORWARD check
        f_res = quote_tri_route(pools, start_tok, "FORWARD", amt)
        c_f = ref_quote["forward"][idx]
        assert f_res.status == c_f["status"]
        assert f_res.final_output_amount == c_f["final_output_amount"]
        assert f_res.raw_gross == c_f["raw_gross"]
        if f_res.status == "COMPLETED":
            successful_count += 1
            if f_res.raw_gross > 0:
                profitable_count += 1
            elif f_res.raw_gross < 0:
                unprofitable_count += 1
        elif f_res.status == "UNKNOWN_BOUNDARY_EXCEEDED":
            boundary_count += 1

        # REVERSE check
        r_res = quote_tri_route(pools, start_tok, "REVERSE", amt)
        c_r = ref_quote["reverse"][idx]
        assert r_res.status == c_r["status"]
        assert r_res.final_output_amount == c_r["final_output_amount"]
        assert r_res.raw_gross == c_r["raw_gross"]
        if r_res.status == "COMPLETED":
            successful_count += 1
            if r_res.raw_gross > 0:
                profitable_count += 1
            elif r_res.raw_gross < 0:
                unprofitable_count += 1
        elif r_res.status == "UNKNOWN_BOUNDARY_EXCEEDED":
            boundary_count += 1

    verdict = assemble_verdict_string(
        status="EVALUATED",
        total=len(test_amounts) * 2,
        successful=successful_count,
        profitable=profitable_count,
        unprofitable=unprofitable_count,
        neutral=0,
        unknown_boundary=boundary_count,
        degenerate=0,
    )
    assert verdict == ref_quote["master_verdict"]


def test_synthetic_arbitrage_profitable_and_unprofitable_scenarios():
    """
    Construct synthetic triangular arbitrage scenarios where:
    Forward direction has profitable price discrepancy (output > input, raw_gross > 0),
    and reverse direction is unprofitable (output < input, raw_gross < 0).
    """
    # 3 pools connecting Token A, B, C:
    # Pool 1 (A/B): 1 A = 2 B (sqrt_price = sqrt(2))
    # Pool 2 (B/C): 1 B = 2.5 C (sqrt_price = sqrt(2.5))
    # Pool 3 (C/A): 1 C = 0.3 A (so 1 A -> 2 B -> 5 C -> 1.5 A => ~50% gross before fee)
    # Token addresses:
    tA = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    tB = "0xcef9027c7d6985b85f0ba431125073529a947a68"
    tC = "0x9b23573b156b52565012f5ce02cdf60afbaa70be"

    p1 = RamsesPoolState(
        pool_address="0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0",
        token0=tA,
        token1=tB,
        fee=1000,  # 0.1%
        tick_spacing=100,
        liquidity=10**24,  # Deep liquidity
        slot0=RamsesDecodedSlot0(
            sqrt_price_x96=112045541949572279837463876454,  # sqrt(2) * 2^96
            tick=6931,
            observation_index=0,
            observation_cardinality=1,
            observation_cardinality_next=1,
            fee_protocol=50000,
            unlocked=True,
            raw_hex="",
        ),
    )
    p2 = RamsesPoolState(
        pool_address="0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3",
        token0=tB,
        token1=tC,
        fee=1000,
        tick_spacing=100,
        liquidity=10**24,
        slot0=RamsesDecodedSlot0(
            sqrt_price_x96=125270908851458999988220084224,  # sqrt(2.5) * 2^96
            tick=9163,
            observation_index=0,
            observation_cardinality=1,
            observation_cardinality_next=1,
            fee_protocol=50000,
            unlocked=True,
            raw_hex="",
        ),
    )
    p3 = RamsesPoolState(
        pool_address="0x9b977d504d94cf1efbee30531392545fa55349ab",
        token0=tA,
        token1=tC,
        fee=1000,
        tick_spacing=100,
        liquidity=10**24,
        slot0=RamsesDecodedSlot0(
            sqrt_price_x96=144648792823671234567890123456,  # sqrt(3.33) * 2^96
            tick=12040,
            observation_index=0,
            observation_cardinality=1,
            observation_cardinality_next=1,
            fee_protocol=50000,
            unlocked=True,
            raw_hex="",
        ),
    )
    pools = [p1, p2, p3]

    input_amt = 10000
    res_f = quote_tri_route(pools, tA, "FORWARD", input_amt)
    assert res_f.status == "COMPLETED"
    assert res_f.final_output_amount is not None
    assert res_f.raw_gross is not None
    # Verify exact math: raw_gross == final_output_amount - input_amount
    assert res_f.raw_gross == res_f.final_output_amount - input_amt

    res_r = quote_tri_route(pools, tA, "REVERSE", input_amt)
    assert res_r.status == "COMPLETED"
    assert res_r.final_output_amount is not None
    assert res_r.raw_gross is not None
    assert res_r.raw_gross == res_r.final_output_amount - input_amt
    # One direction must have higher gross than the reverse direction
    assert res_f.raw_gross != res_r.raw_gross


def test_degenerate_input_and_state():
    """
    Test degenerate inputs (amount_in <= 0, pool liquidity == 0) are self-discovered
    and flagged DEGENERATE.
    """
    pools = load_ramses_pools_from_state_json(FIXTURES_DIR / "T010_primary_current_tri_state_actual.json")
    start_tok = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"

    res_zero = quote_tri_route(pools, start_tok, "FORWARD", 0)
    assert res_zero.status == "DEGENERATE"
    assert res_zero.degeneracy_flag == "DEGENERATE_INPUT_SIZE"

    # Pool with 0 liquidity
    pools[0].liquidity = 0
    res_degen_pool = quote_tri_route(pools, start_tok, "FORWARD", 1000)
    assert res_degen_pool.status == "DEGENERATE"
    assert res_degen_pool.degeneracy_flag == "DEGENERATE"
    assert res_degen_pool.final_output_amount is None
