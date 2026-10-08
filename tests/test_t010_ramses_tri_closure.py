#!/usr/bin/env python3
"""
tests/test_t010_ramses_tri_closure.py

Comprehensive test suite for T010 Ramses V3 3-Leg Triangular Swap Closure.
Tests:
1. Triangular closed-loop token linkage & directional derivation.
2. Bad sequence & broken topology rejection.
3. Complete positive/negative synthetic flipping.
4. Single-leg boundary crossing & strict None propagation (no 0 or negative input sentinel).
5. Same-hash tampering & ABI feeProtocol uint24 bounds.
6. Integer rounding & degeneracy checks.
7. Actual state audit & artifact verification.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import pytest

from tools.chain_census.t010_ramses_tri_closure import (
    CHAIN_ID_EXPECTED,
    CHAIN_ID_HEX_EXPECTED,
    FEE_DENOM,
    RamsesDecodedPool,
    RamsesDecodedSlot0,
    audit_three_actual_pools,
    decode_address_word,
    decode_ramses_slot0,
    decode_signed_int24,
    decode_standard_v3_slot0,
    decode_uint,
    derive_tri_route,
    encode_ramses_slot0,
    evaluate_three_leg_route,
    evaluate_tri_finite_quotes,
    simulate_single_leg,
)
from tools.shadow.amm_math.tickmath import get_sqrt_ratio_at_tick

CENSUS_DIR = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")
PRIMARY_IDENTITY_PATH = CENSUS_DIR / "T010_primary_fork_source_lookup_1402Z" / "primary_identity_and_sources.json"
ACTUAL_STATE_PATH = CENSUS_DIR / "T010_primary_current_tri_state_actual.json"
SOURCES_DIR = CENSUS_DIR / "T010_primary_fork_source_lookup_1402Z"

TOKEN_A = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
TOKEN_B = "0xcef9027c7d6985b85f0ba431125073529a947a68"
TOKEN_C = "0x9b23573b156b52565012f5ce02cdf60afbaa70be"


def helper_make_pool(
    addr: str,
    t0: str,
    t1: str,
    fee: int,
    ts: int,
    liq: int,
    tick: int,
    fee_protocol: int = 50000,
) -> RamsesDecodedPool:
    sqrt_p = get_sqrt_ratio_at_tick(tick)
    slot0 = RamsesDecodedSlot0(
        sqrt_price_x96=sqrt_p,
        tick=tick,
        observation_index=0,
        observation_cardinality=1,
        observation_cardinality_next=1,
        fee_protocol=fee_protocol,
        unlocked=True,
        raw_hex="",
    )
    return RamsesDecodedPool(
        pool_address=addr,
        token0=t0,
        token1=t1,
        fee=fee,
        tick_spacing=ts,
        liquidity=liq,
        slot0=slot0,
        compiler="0.8.30",
        runtime_code_sha256="",
        source_count=34,
    )


# ---------------------------------------------------------------------------
# 1. Closed-loop Token Linkage & Direction Derivation
# ---------------------------------------------------------------------------

def test_closure_token_linkage_and_direction_derivation():
    p0 = helper_make_pool("0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0", TOKEN_A, TOKEN_B, 10000, 100, 10**18, 10050)
    p1 = helper_make_pool("0x9b977d504d94cf1efbee30531392545fa55349ab", TOKEN_A, TOKEN_C, 10000, 200, 10**18, 10050)
    p2 = helper_make_pool("0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3", TOKEN_C, TOKEN_B, 10000, 500, 10**18, 10050)

    # Forward direction
    fwd_pools, fwd_tokens = derive_tri_route([p0, p1, p2], TOKEN_A, "FORWARD")
    assert len(fwd_pools) == 3
    assert fwd_tokens[0] == TOKEN_A.lower()
    assert fwd_tokens[1] == TOKEN_B.lower()
    assert fwd_tokens[2] == TOKEN_C.lower()
    assert fwd_tokens[3] == TOKEN_A.lower()
    assert fwd_pools[0].pool_address.lower() == p0.pool_address.lower()
    assert fwd_pools[1].pool_address.lower() == p2.pool_address.lower()
    assert fwd_pools[2].pool_address.lower() == p1.pool_address.lower()

    # Reverse direction
    rev_pools, rev_tokens = derive_tri_route([p0, p1, p2], TOKEN_A, "REVERSE")
    assert len(rev_pools) == 3
    assert rev_tokens[0] == TOKEN_A.lower()
    assert rev_tokens[1] == TOKEN_C.lower()
    assert rev_tokens[2] == TOKEN_B.lower()
    assert rev_tokens[3] == TOKEN_A.lower()
    assert rev_pools[0].pool_address.lower() == p1.pool_address.lower()
    assert rev_pools[1].pool_address.lower() == p2.pool_address.lower()
    assert rev_pools[2].pool_address.lower() == p0.pool_address.lower()


# ---------------------------------------------------------------------------
# 2. Bad Sequence & Broken Topology Rejection
# ---------------------------------------------------------------------------

def test_bad_sequence_and_topology_rejection():
    p0 = helper_make_pool("0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0", TOKEN_A, TOKEN_B, 10000, 100, 10**18, 10050)
    p1 = helper_make_pool("0x9b977d504d94cf1efbee30531392545fa55349ab", TOKEN_A, TOKEN_C, 10000, 200, 10**18, 10050)
    disconnected_pool = helper_make_pool("0x1111111111111111111111111111111111111111", "0xdead000000000000000000000000000000000001", "0xdead000000000000000000000000000000000002", 10000, 100, 10**18, 0)

    # Disconnected pool causes failure to find valid triangle
    with pytest.raises(ValueError) as exc:
        derive_tri_route([p0, p1, disconnected_pool], TOKEN_A, "FORWARD")
    assert "TOPOLOGY_ERROR" in str(exc.value)

    # Missing start token connection
    fake_token = "0x8888888888888888888888888888888888888888"
    with pytest.raises(ValueError) as exc2:
        derive_tri_route([p0, p1, disconnected_pool], fake_token, "FORWARD")
    assert "must connect to exactly 2 pools" in str(exc2.value)


# ---------------------------------------------------------------------------
# 3. Complete Positive / Negative Synthetic Flipping
# ---------------------------------------------------------------------------

def test_synthetic_positive_and_negative_gross_flipping():
    # Setup pools where FORWARD is profitable, REVERSE is unprofitable
    p0_fwd = helper_make_pool("0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0", TOKEN_A, TOKEN_B, 100, 100, 10**26, 20050)
    p1_fwd = helper_make_pool("0x9b977d504d94cf1efbee30531392545fa55349ab", TOKEN_A, TOKEN_C, 100, 100, 10**26, 10050)
    p2_fwd = helper_make_pool("0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3", TOKEN_C, TOKEN_B, 100, 100, 10**26, -5050)

    res_fwd_prof = evaluate_tri_finite_quotes([p0_fwd, p1_fwd, p2_fwd], TOKEN_A, [1000])
    fwd_quote = res_fwd_prof["forward"][0]
    rev_quote = res_fwd_prof["reverse"][0]

    assert fwd_quote["status"] == "COMPLETED"
    assert rev_quote["status"] == "COMPLETED"
    assert fwd_quote["raw_gross"] > 0, f"Expected positive gross, got {fwd_quote['raw_gross']}"
    assert rev_quote["raw_gross"] < 0, f"Expected negative gross, got {rev_quote['raw_gross']}"

    # Setup flipped pools where REVERSE is profitable, FORWARD is unprofitable
    p0_rev = helper_make_pool("0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0", TOKEN_A, TOKEN_B, 100, 100, 10**26, -20050)
    p1_rev = helper_make_pool("0x9b977d504d94cf1efbee30531392545fa55349ab", TOKEN_A, TOKEN_C, 100, 100, 10**26, -10050)
    p2_rev = helper_make_pool("0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3", TOKEN_C, TOKEN_B, 100, 100, 10**26, 5050)

    res_rev_prof = evaluate_tri_finite_quotes([p0_rev, p1_rev, p2_rev], TOKEN_A, [1000])
    fwd_quote_2 = res_rev_prof["forward"][0]
    rev_quote_2 = res_rev_prof["reverse"][0]

    assert fwd_quote_2["status"] == "COMPLETED"
    assert rev_quote_2["status"] == "COMPLETED"
    assert fwd_quote_2["raw_gross"] < 0, f"Expected negative gross, got {fwd_quote_2['raw_gross']}"
    assert rev_quote_2["raw_gross"] > 0, f"Expected positive gross, got {rev_quote_2['raw_gross']}"


# ---------------------------------------------------------------------------
# 4. Boundary Crossing & Strict None Propagation
# ---------------------------------------------------------------------------

def test_leg_boundary_crossing_none_propagation():
    # Make pool 0 have tiny liquidity so input easily crosses single interval
    p0_tiny = helper_make_pool("0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0", TOKEN_A, TOKEN_B, 100, 100, 1000, 20050)
    p1 = helper_make_pool("0x9b977d504d94cf1efbee30531392545fa55349ab", TOKEN_A, TOKEN_C, 100, 100, 10**24, 10050)
    p2 = helper_make_pool("0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3", TOKEN_C, TOKEN_B, 100, 100, 10**24, -5050)

    res = evaluate_three_leg_route([p0_tiny, p1, p2], TOKEN_A, "FORWARD", 50000000)

    assert res.status == "UNKNOWN_BOUNDARY_EXCEEDED"
    assert res.final_output_amount is None
    assert res.raw_gross is None
    assert "LEG_1_BOUNDARY_EXCEEDED" in str(res.rejection_reason)
    assert len(res.legs) == 1
    assert res.legs[0].boundary_crossed is True
    assert res.legs[0].amount_out is None


# ---------------------------------------------------------------------------
# 5. Same-hash Tampering & feeProtocol uint24 Bounds
# ---------------------------------------------------------------------------

def test_block_hash_tampering_detection(tmp_path: Path):
    # Load actual state and alter post_header hash
    with ACTUAL_STATE_PATH.open() as f:
        tampered_state = json.load(f)

    tampered_state["samehash_post_header"]["hash"] = "0xdeadbeef1111222233334444555566667777888899990000aaaabbbbccccdddd"
    tampered_file = tmp_path / "tampered_actual_state.json"
    with tampered_file.open("w") as f:
        json.dump(tampered_state, f)

    _, meta = audit_three_actual_pools(PRIMARY_IDENTITY_PATH, tampered_file)
    assert meta["block_hash_diff"] == 1
    assert any("BLOCK_HASH_MISMATCH_HEAD_VS_POST" in e for e in meta["errors"])


def test_abi_fee_protocol_semantics_and_boundary():
    # Valid uint24 feeProtocol up to 1_000_000
    valid_hex = "00" * 32
    # Set word 5 to 50000
    w0 = f"{10000:064x}"
    w1 = f"{0:064x}"
    w2 = f"{0:064x}"
    w3 = f"{1:064x}"
    w4 = f"{1:064x}"
    w5 = f"{50000:064x}"
    w6 = f"{1:064x}"
    slot0_hex = "0x" + w0 + w1 + w2 + w3 + w4 + w5 + w6

    decoded = decode_ramses_slot0(slot0_hex)
    assert decoded.fee_protocol == 50000

    # Test feeProtocol exceeding 1_000_000
    w5_overflow = f"{1000001:064x}"
    slot0_overflow = "0x" + w0 + w1 + w2 + w3 + w4 + w5_overflow + w6
    with pytest.raises(ValueError) as exc:
        decode_ramses_slot0(slot0_overflow)
    assert "UINT24_OVERFLOW" in str(exc.value)

    # Test standard Uniswap V3 decoder rejecting 50000 (> 255)
    with pytest.raises(ValueError) as exc_v3:
        decode_standard_v3_slot0(slot0_hex)
    assert "REJECT_NONSTANDARD_FORK_FEE_PROTOCOL" in str(exc_v3.value)


# ---------------------------------------------------------------------------
# 6. Integer Rounding & Degeneracy Checks
# ---------------------------------------------------------------------------

def test_integer_rounding_and_degeneracy():
    p0 = helper_make_pool("0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0", TOKEN_A, TOKEN_B, 10000, 100, 10**24, 258735)
    p1 = helper_make_pool("0x9b977d504d94cf1efbee30531392545fa55349ab", TOKEN_A, TOKEN_C, 10000, 200, 10**24, 233717)
    p2 = helper_make_pool("0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3", TOKEN_C, TOKEN_B, 10000, 500, 10**24, 24996)

    # Amount <= 0 flagged DEGENERATE
    res_degen = evaluate_three_leg_route([p0, p1, p2], TOKEN_A, "FORWARD", 0)
    assert res_degen.status == "DEGENERATE"
    assert res_degen.final_output_amount is None
    assert res_degen.degeneracy_flag == "AMOUNT_IN_NON_POSITIVE"

    res_neg = evaluate_three_leg_route([p0, p1, p2], TOKEN_A, "FORWARD", -5)
    assert res_neg.status == "DEGENERATE"
    assert res_neg.final_output_amount is None

    # Amount == 1 integer truncation
    res_one = evaluate_three_leg_route([p0, p1, p2], TOKEN_A, "FORWARD", 1)
    assert res_one.status == "COMPLETED"
    assert res_one.final_output_amount == 0
    assert res_one.raw_gross == -1


# ---------------------------------------------------------------------------
# 7. Actual State Audit & Artifact Verification
# ---------------------------------------------------------------------------

def test_actual_state_audit_and_pool_data():
    decoded_pools, meta = audit_three_actual_pools(
        PRIMARY_IDENTITY_PATH,
        ACTUAL_STATE_PATH,
        SOURCES_DIR,
    )

    assert len(decoded_pools) == 3
    assert meta["chain_id"] == 4663
    assert meta["block_hash_diff"] == 0
    assert meta["sources_identical_across_pools"] is True
    assert len(meta["errors"]) == 0

    # Check feeProtocol on each pool is 50000
    for p in decoded_pools:
        assert p.slot0.fee_protocol == 50000
        assert p.slot0.unlocked is True
        assert p.fee == 10000

    # Run quote on actual pools
    quote_res = evaluate_tri_finite_quotes(
        decoded_pools,
        TOKEN_A,
        [10, 100, 1000, 10000, 10000000],
    )

    assert quote_res["summary"]["successful_within_bound"] == 9
    assert quote_res["summary"]["unknown_boundary_count"] == 1
    assert quote_res["summary"]["degenerate_count"] == 0
    assert quote_res["summary"]["profitable_sizes"] == 0
    assert quote_res["summary"]["unprofitable_sizes"] == 9
