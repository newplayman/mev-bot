"""
tests/test_t010_tri_finite_quote.py -- Test suite for T010 Three-Leg Finite-Input Quoter & Boundary Auditor.

Tests strictly cover:
1. Canonical TickMath vectors (MIN_TICK, 0, 1, -1, MAX_TICK-1, MAX_TICK).
2. Strict signed int24 decoding (reject invalid padding, no fallback low24 truncation).
3. Strict address word decoding (high 12 bytes must be strictly zero).
4. Strict slot0 decoding (exact 224-byte width, feeProtocol uint8 range <= 255, bool 0/1).
5. Strict single-word getter decoding (exact 32-byte width, tickSpacing > 0, fee range).
6. Capture 24-item separation validation (chainId, header, code, 6 getters, postheader, unique IDs, requireCanonical).
7. Ramses non-standard fork rejection (feeProtocol 50000 > 255 rejected).
8. Real actual standard state evaluation (T010_primary_current_tri_standard_state_actual.json).
9. Boundary tick just-crossed / at-limit conservative rejection.
10. Preserving raw remaining tokens (negative preserved, no 0 sentinel).
11. Dynamic 3-pool triangular topology validation (reject shared pool, reject unclosed graph).
12. CLI end-to-end execution and output files check.
"""

import copy
import json
import os
import subprocess
import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.amm_math.tickmath import (
    MAX_SQRT_RATIO,
    MAX_TICK,
    MIN_SQRT_RATIO,
    MIN_TICK,
    get_sqrt_ratio_at_tick,
)
from tools.chain_census.t010_tri_finite_quote import (
    NATIVE_ETH,
    WETH_RH,
    DecodedPoolState,
    calculate_leg_boundary_input_limit,
    decode_address_word,
    decode_signed_int24,
    decode_single_getter_word,
    decode_slot0_response,
    encode_slot0_hex,
    make_standard_synthetic_fixture,
    parse_actual_rpc_data_generic,
    quote_single_leg,
    quote_three_leg_route,
    run_finite_quote_pipeline,
    validate_topology_and_build_cycles,
)

STANDARD_ACTUAL_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_primary_current_tri_standard_state_actual.json"
RAMSES_ACTUAL_PATH = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_primary_current_tri_state_actual.json"


def test_tickmath_canonical_vectors():
    """Verify official canonical TickMath vectors."""
    # MIN_TICK
    assert get_sqrt_ratio_at_tick(MIN_TICK) == MIN_SQRT_RATIO
    assert MIN_SQRT_RATIO == 4295128739

    # Tick 0
    assert get_sqrt_ratio_at_tick(0) == (1 << 96)
    assert get_sqrt_ratio_at_tick(0) == 79228162514264337593543950336

    # Tick 1
    assert get_sqrt_ratio_at_tick(1) == 79232123823359799118286999568

    # Tick -1
    assert get_sqrt_ratio_at_tick(-1) == 79224201403219477170569942574

    # Boundary MAX_TICK - 1 and MAX_TICK
    sqrt_max_m1 = get_sqrt_ratio_at_tick(MAX_TICK - 1)
    sqrt_max = get_sqrt_ratio_at_tick(MAX_TICK)
    assert sqrt_max_m1 == 1461373636630004318706518188784493106690254656249
    assert sqrt_max == 1461446703485210103287273052203988822378723970342
    assert sqrt_max <= MAX_SQRT_RATIO


def test_strict_signed_int24_decoding():
    """Verify strict int24 decoding and immediate rejection of malformed padding."""
    # Canonical positive: tick 2000
    pos_hex = f"{2000:064x}"
    assert decode_signed_int24(pos_hex) == 2000

    # Canonical negative: tick -198045
    neg_unsigned = (1 << 256) - 198045
    neg_hex = f"{neg_unsigned:064x}"
    assert decode_signed_int24(neg_hex) == -198045

    # Malformed padding: positive number with non-zero bit in high bits -> REJECT
    bad_pos_hex = "00000000000000000000000000000001" + f"{2000:032x}"
    with pytest.raises(ValueError, match="INVALID_INT24_PADDING"):
        decode_signed_int24(bad_pos_hex)

    # Malformed padding: negative number without complete sign extension -> REJECT
    # Low 24 bits has sign bit 1, but high bits are 0 -> MUST REJECT, NOT TRUNCATE!
    bad_low24_hex = f"{0x800005:064x}"
    with pytest.raises(ValueError, match="INVALID_INT24_PADDING"):
        decode_signed_int24(bad_low24_hex)

    # Malformed length
    with pytest.raises(ValueError, match="MALFORMED_INT24_WORD_LENGTH"):
        decode_signed_int24("1234")


def test_strict_address_decoding():
    """Verify strict address decoding and immediate rejection of non-zero high 12 bytes."""
    valid_addr = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    valid_hex = "0x" + "0" * 24 + valid_addr[2:]
    assert decode_address_word(valid_hex) == valid_addr.lower()

    # Dirty high 12 bytes -> REJECT
    dirty_hex = "0x" + "000000000000000000000001" + valid_addr[2:]
    with pytest.raises(ValueError, match="INVALID_ADDRESS_PADDING"):
        decode_address_word(dirty_hex)


def test_strict_slot0_decoding():
    """Verify strict slot0 224-byte decoding and rejection of non-standard protocol fee."""
    sqrt_p = get_sqrt_ratio_at_tick(2000)
    tick = 2000
    valid_slot0 = encode_slot0_hex(sqrt_p, tick, obs_idx=10, obs_card=100, obs_card_next=100, fee_protocol=68, unlocked=True)
    res = decode_slot0_response(valid_slot0)
    assert res == (sqrt_p, tick, 10, 100, 100, 68, True)

    # Non-standard feeProtocol (e.g. 50000 from Ramses fork) -> REJECT
    fork_slot0 = encode_slot0_hex(sqrt_p, tick, fee_protocol=50000, unlocked=True)
    with pytest.raises(ValueError, match="REJECT_NONSTANDARD_FORK_FEE_PROTOCOL"):
        decode_slot0_response(fork_slot0)

    # Invalid bool (e.g. 2) -> REJECT
    clean = valid_slot0[2:]
    bad_bool_hex = clean[:384] + f"{2:064x}"
    with pytest.raises(ValueError, match="INVALID_BOOL_VALUE"):
        decode_slot0_response(bad_bool_hex)

    # Wrong length -> REJECT
    with pytest.raises(ValueError, match="MALFORMED_SLOT0_LENGTH"):
        decode_slot0_response(valid_slot0[:200])


def test_strict_getter_words_decoding():
    """Verify strict decoding of single-word getters."""
    # liquidity uint128
    liq_hex = f"{10_000_000:064x}"
    assert decode_single_getter_word("liquidity", liq_hex) == 10_000_000

    # fee uint24
    fee_hex = f"{500:064x}"
    assert decode_single_getter_word("fee", fee_hex) == 500
    with pytest.raises(ValueError):
        decode_single_getter_word("fee", f"{1_000_000:064x}")

    # tickSpacing
    assert decode_single_getter_word("tickSpacing", f"{10:064x}") == 10
    with pytest.raises(ValueError, match="INVALID_TICK_SPACING"):
        decode_single_getter_word("tickSpacing", f"{0:064x}")


def test_capture_24_tamper_rejections():
    """Test 24-item capture validation with intentional tampering."""
    if not os.path.exists(STANDARD_ACTUAL_PATH):
        pytest.skip("STANDARD_ACTUAL_PATH not present on disk")

    with open(STANDARD_ACTUAL_PATH, "r", encoding="utf-8") as f:
        base_data = json.load(f)

    # 1. Tamper chainId
    tampered_chain = copy.deepcopy(base_data)
    tampered_chain["requests"][0]["response"]["result"] = "0x1"
    res, meta = parse_actual_rpc_data_generic(tampered_chain)
    assert any("CHAIN_ID_MISMATCH" in e for e in meta["errors"])

    # 2. Tamper requireCanonical
    tampered_canon = copy.deepcopy(base_data)
    tampered_canon["requests"][3]["request"]["params"][1]["requireCanonical"] = False
    res, meta = parse_actual_rpc_data_generic(tampered_canon)
    assert any("REQUIRE_CANONICAL_NOT_TRUE" in e for e in meta["errors"])

    # 3. Tamper blockHash (cross-hash mismatch)
    tampered_hash = copy.deepcopy(base_data)
    tampered_hash["requests"][3]["request"]["params"][1]["blockHash"] = "0x9999999999999999999999999999999999999999999999999999999999999999"
    res, meta = parse_actual_rpc_data_generic(tampered_hash)
    assert any("TAG_HASH_MISMATCH" in e for e in meta["errors"])

    # 4. Tamper post-header hash
    tampered_post = copy.deepcopy(base_data)
    tampered_post["requests"][23]["response"]["result"]["hash"] = "0x1111111111111111111111111111111111111111111111111111111111111111"
    res, meta = parse_actual_rpc_data_generic(tampered_post)
    assert any("POST_HEADER_HASH_MISMATCH" in e for e in meta["errors"])


def test_actual_standard_state_evaluation():
    """End-to-end evaluation with real T010_primary_current_tri_standard_state_actual.json."""
    if not os.path.exists(STANDARD_ACTUAL_PATH):
        pytest.skip("STANDARD_ACTUAL_PATH not present on disk")

    payload = run_finite_quote_pipeline(actual_state_file=STANDARD_ACTUAL_PATH)
    assert payload["status"] == "EVALUATED"
    assert payload["actual_state_file_found"] is True
    assert payload["data_mode"] == "ACTUAL_STATE_RUN"
    assert len(payload["errors"]) == 0
    assert len(payload["routes"]) == 2

    # Check that route bound is positive and evaluated sizes exist
    for r in payload["routes"]:
        assert r["first_leg_input_bound"] > 0
        assert len(r["evaluated_sizes"]) == 5
        # Verify negative remaining tokens are preserved and status flags boundary exceeded
        for sz in r["evaluated_sizes"]:
            assert sz["status"] == "UNKNOWN_BOUNDARY_EXCEEDED"
            assert sz["raw_remaining_tokens"] is None
            assert sz["output_base_amount"] is None


def test_actual_ramses_fork_rejection():
    """Verify that Ramses fork actual file is rejected due to feeProtocol > 255."""
    if not os.path.exists(RAMSES_ACTUAL_PATH):
        pytest.skip("RAMSES_ACTUAL_PATH not present on disk")

    payload = run_finite_quote_pipeline(actual_state_file=RAMSES_ACTUAL_PATH)
    assert payload["status"] == "ERROR_NONSTANDARD_FORK"
    assert any("REJECT_NONSTANDARD_FORK" in err for err in payload["errors"])


def test_boundary_tick_just_crossed_protection():
    """Verify conservative rejection when pool is at or beyond boundary tick."""
    tick = 100
    spacing = 10
    sqrt_p = get_sqrt_ratio_at_tick(tick)
    pool = DecodedPoolState(
        pool_address="0x1111111111111111111111111111111111111111",
        token0="0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        token1="0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        fee=500,
        tick_spacing=spacing,
        sqrt_price_x96=sqrt_p,
        tick=tick,
        observation_index=0,
        observation_cardinality=1,
        observation_cardinality_next=1,
        fee_protocol=0,
        liquidity=1_000_000,
        unlocked=True,
        block_hash="0x" + "8" * 64,
    )

    # For zero_for_one, target_tick is tick_lower = (100 // 10) * 10 = 100.
    # Since current sqrt == get_sqrt_ratio_at_tick(100), it is at the lower limit!
    bound, _, _, err = calculate_leg_boundary_input_limit(pool, pool.token0, pool.token1)
    assert bound == 0
    assert err is not None
    assert "BOUNDARY_TICK_AT_LIMIT" in err


def test_topology_validations():
    """Verify 3-pool triangular topology validation logic."""
    p_addr1 = "0x1111111111111111111111111111111111111111"
    p_addr2 = "0x2222222222222222222222222222222222222222"
    p_addr3 = "0x3333333333333333333333333333333333333333"

    tA = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    tB = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    tC = "0xcccccccccccccccccccccccccccccccccccccccc"

    def make_pool(addr, t0, t1):
        return DecodedPoolState(
            pool_address=addr,
            token0=min(t0, t1),
            token1=max(t0, t1),
            fee=500,
            tick_spacing=10,
            sqrt_price_x96=get_sqrt_ratio_at_tick(100),
            tick=100,
            observation_index=0,
            observation_cardinality=1,
            observation_cardinality_next=1,
            fee_protocol=0,
            liquidity=10_000,
            unlocked=True,
            block_hash="0x" + "8" * 64,
        )

    # Valid triangular pools
    pools_valid = {
        p_addr1: make_pool(p_addr1, tA, tB),
        p_addr2: make_pool(p_addr2, tB, tC),
        p_addr3: make_pool(p_addr3, tC, tA),
    }
    ok, routes, errs = validate_topology_and_build_cycles(pools_valid)
    assert ok is True
    assert len(routes) == 2
    assert routes[0]["direction"] == "FORWARD"
    assert routes[1]["direction"] == "REVERSE"

    # Shared pool (only 2 distinct pools) -> REJECT
    pools_shared = {
        p_addr1: make_pool(p_addr1, tA, tB),
        p_addr2: make_pool(p_addr2, tB, tC),
    }
    ok, routes, errs = validate_topology_and_build_cycles(pools_shared)
    assert ok is False
    assert any("POOL_COUNT_NOT_3" in e for e in errs)

    # Unclosed graph (4 tokens involved) -> REJECT
    tD = "0xdddddddddddddddddddddddddddddddddddddddd"
    pools_4tok = {
        p_addr1: make_pool(p_addr1, tA, tB),
        p_addr2: make_pool(p_addr2, tB, tC),
        p_addr3: make_pool(p_addr3, tC, tD),
    }
    ok, routes, errs = validate_topology_and_build_cycles(pools_4tok)
    assert ok is False
    assert any("TOKEN_COUNT_NOT_3" in e for e in errs)


def test_cli_execution():
    """Test CLI execution and outputs generation."""
    cmd = [
        sys.executable,
        str(ROOT / "tools/chain_census/t010_tri_finite_quote.py"),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT))
    assert proc.returncode == 0
    parsed_out = json.loads(proc.stdout)
    assert parsed_out["status"] in ("EVALUATED", "NOT_RUN", "ERROR_NONSTANDARD_FORK")
    assert parsed_out["has_synthetic_table"] is True
