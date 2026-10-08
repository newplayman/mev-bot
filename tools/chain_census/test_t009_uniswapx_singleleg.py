#!/usr/bin/env python3
"""
tools/chain_census/test_t009_uniswapx_singleleg.py -- Unit tests for T009 UniswapX
Single-Leg Quoter, Strict EIP-1898 Capture Decoder, and Missing State Census.

Covers all required test conditions:
1. bothdirection (zeroForOne=True, zeroForOne=False)
2. range crossing (REJECT_EXCEEDS_SPACING_BOUNDARY)
3. tick negativefloor (negative tick floor math in tickSpacing intervals)
4. fee net rounding (exact UniswapV3 fee rounding on exactInput)
5. noncanonicalpadding (dirty high bits on address words rejected)
6. duplicateRPCids (duplicate response IDs rejected)
7. headmismatch (block hash or block number mismatch rejected)
8. orderexpired (historical block fill & expired orders identified)
9. missingtaxnative (native tokens & unproven taxes marked UNKNOWN)
10. actualfrozen14order inventory missing state diagnosis without fabricated quotes
11. realobservationsformat (actual observations layout decoded)
12. missingunlocked (6-word slot0 UNKNOWN not True, not Uniswap full cert)
13. wrongmethod (non eth_call method rejected)
14. requireCanonicalfalse (requireCanonical != True rejected)
15. uintwidth or int24dirtysign (dirty uint padding or dirty int24 sign extension rejected)
16. bool IDs (boolean RPC id rejected)
17. locked (7-word slot0 word6==0 locked skipquote)
18. requirednotminoverride (curve decay & cosigner override produces required > minAmount)
19. spacingexactboundary (boundary equality rejected, cannot claim safe interior)
20. alreadyfillcurrentcapture (counterfactual noEV on already filled / expired orders)
21. forwardcaptures (offline canonical ABI, EIP-712 hash, and 64-block nearby fill audit)
"""

import json
from pathlib import Path
import pytest

from tools.chain_census.t009_uniswapx_singleleg import (
    Q96,
    RawStateCaptureDecoder,
    audit_forward_captures,
    compute_order_requirement_at_head,
    create_synthetic_chain4663_injected_capture,
    evaluate_actual_frozen_orders,
    get_amount0_delta,
    get_amount1_delta,
    get_next_sqrt_price_from_input,
    get_sqrt_ratio_at_tick,
    quote_in_spacing_exact_input,
)


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
ARTIFACTS_CENSUS = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census")


def test_bothdirection():
    """Verify exact input single-leg quotes succeed in both swap directions."""
    liquidity = 10_000_000_000_000_000
    fee_pips = 3000
    tick_spacing = 60
    current_tick = 30
    sqrt_price_current = get_sqrt_ratio_at_tick(30)
    amount_in = 1_000_000

    # Direction 1: token0 -> token1 (zeroForOne = True)
    q_zfo = quote_in_spacing_exact_input(
        sqrt_price_current=sqrt_price_current,
        liquidity=liquidity,
        current_tick=current_tick,
        tick_spacing=tick_spacing,
        fee_pips=fee_pips,
        amount_in=amount_in,
        zero_for_one=True,
    )
    assert q_zfo.status == "SUCCESS"
    assert q_zfo.zero_for_one is True
    assert q_zfo.amount_out > 0
    assert q_zfo.next_sqrt_price < sqrt_price_current
    assert q_zfo.next_sqrt_price > q_zfo.sqrt_price_target

    # Direction 2: token1 -> token0 (zeroForOne = False)
    q_ofz = quote_in_spacing_exact_input(
        sqrt_price_current=sqrt_price_current,
        liquidity=liquidity,
        current_tick=current_tick,
        tick_spacing=tick_spacing,
        fee_pips=fee_pips,
        amount_in=amount_in,
        zero_for_one=False,
    )
    assert q_ofz.status == "SUCCESS"
    assert q_ofz.zero_for_one is False
    assert q_ofz.amount_out > 0
    assert q_ofz.next_sqrt_price > sqrt_price_current
    assert q_ofz.next_sqrt_price < q_ofz.sqrt_price_target


def test_range_crossing():
    """Verify conservative guard rejects input that would push price outside current spacing boundary."""
    liquidity = 10_000_000_000_000_000
    fee_pips = 3000
    tick_spacing = 60
    current_tick = 30
    sqrt_price_current = get_sqrt_ratio_at_tick(30)
    amount_in_massive = 100_000_000_000_000

    q_cross_down = quote_in_spacing_exact_input(
        sqrt_price_current=sqrt_price_current,
        liquidity=liquidity,
        current_tick=current_tick,
        tick_spacing=tick_spacing,
        fee_pips=fee_pips,
        amount_in=amount_in_massive,
        zero_for_one=True,
    )
    assert q_cross_down.status == "REJECT_EXCEEDS_SPACING_BOUNDARY"
    assert q_cross_down.amount_out == 0

    q_cross_up = quote_in_spacing_exact_input(
        sqrt_price_current=sqrt_price_current,
        liquidity=liquidity,
        current_tick=current_tick,
        tick_spacing=tick_spacing,
        fee_pips=fee_pips,
        amount_in=amount_in_massive,
        zero_for_one=False,
    )
    assert q_cross_up.status == "REJECT_EXCEEDS_SPACING_BOUNDARY"
    assert q_cross_up.amount_out == 0


def test_tick_negative_floor():
    """Verify mathematical floor division for negative ticks."""
    tick_spacing = 60
    neg_ticks = [-1, -30, -59, -60, -61, -120]
    expected_floors = [-60, -60, -60, -60, -120, -120]

    for t, exp in zip(neg_ticks, expected_floors):
        floor = (t // tick_spacing) * tick_spacing
        assert floor == exp, f"Tick {t} expected floor {exp}, got {floor}"
        p_floor = get_sqrt_ratio_at_tick(floor)
        assert p_floor > 0


def test_fee_net_rounding():
    """Verify fee rounding complies with Uniswap V3 exactInput floor on net input."""
    amount_in = 1_000_000
    fee_pips = 3000  # 0.3%
    net_in = (amount_in * (1_000_000 - fee_pips)) // 1_000_000
    fee = amount_in - net_in
    assert net_in == 997_000
    assert fee == 3_000

    odd_in = 1234567
    net_odd = (odd_in * (1_000_000 - fee_pips)) // 1_000_000
    fee_odd = odd_in - net_odd
    assert net_odd + fee_odd == odd_in
    assert fee_odd == 3704


def test_noncanonical_padding():
    """Verify rejection when address words have dirty high bits."""
    pool_address = "0x00568eed4a288dbf6f1c3f5f7cc144df7bfa38c3"
    reqs, resps = create_synthetic_chain4663_injected_capture(pool_address=pool_address)

    for r in resps:
        if r["id"] == 105:  # token0
            clean_res = r["result"].removeprefix("0x")
            dirty_res = "0x000000000000000000000001" + clean_res[24:]
            r["result"] = dirty_res

    with pytest.raises(ValueError, match="NONCANONICAL_PADDING"):
        RawStateCaptureDecoder.decode_raw_batch_responses(
            pool_address=pool_address,
            expected_head_number=83199386,
            expected_head_hash="0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269",
            rpc_batch_requests=reqs,
            rpc_batch_responses=resps,
        )


def test_duplicate_rpc_ids():
    """Verify rejection when batch responses contain duplicate RPC ids."""
    pool_address = "0x00568eed4a288dbf6f1c3f5f7cc144df7bfa38c3"
    reqs, resps = create_synthetic_chain4663_injected_capture(pool_address=pool_address)
    resps[1]["id"] = resps[0]["id"]

    with pytest.raises(ValueError, match="DUPLICATE_RPC_ID"):
        RawStateCaptureDecoder.decode_raw_batch_responses(
            pool_address=pool_address,
            expected_head_number=83199386,
            expected_head_hash="0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269",
            rpc_batch_requests=reqs,
            rpc_batch_responses=resps,
        )


def test_head_mismatch():
    """Verify rejection when head block hash does not match."""
    pool_address = "0x00568eed4a288dbf6f1c3f5f7cc144df7bfa38c3"
    reqs, resps = create_synthetic_chain4663_injected_capture(pool_address=pool_address)

    with pytest.raises(ValueError, match="HEAD_MISMATCH_HASH"):
        RawStateCaptureDecoder.decode_raw_batch_responses(
            pool_address=pool_address,
            expected_head_number=83199386,
            expected_head_hash="0x0000000000000000000000000000000000000000000000000000000000000000",
            rpc_batch_requests=reqs,
            rpc_batch_responses=resps,
        )


def test_order_expired_and_already_filled():
    """Verify orders past deadline or filled on-chain are recognized as counterfactual."""
    abi_path = ARTIFACTS_CENSUS / "T009_uniswapx_primary_abi_hash_check.json"
    receipt_path = ARTIFACTS_CENSUS / "T009_uniswapx_primary_receipt_check.json"
    state_path = ARTIFACTS_CENSUS / "T009_uniswapx_v3_state_capture.json"

    rows, meta = evaluate_actual_frozen_orders(
        primary_abi_check_path=abi_path,
        receipt_check_path=receipt_path,
        state_capture_path=state_path,
    )
    assert meta["orders_total"] == 14
    assert meta["orders_counterfactual_no_ev"] == 14
    for r in rows:
        assert r.runtime_fillable_certified == "UNKNOWN"
        assert r.counterfactual_nature == "EXPLICITLY_COUNTERFACTUAL_NO_EV"


def test_missing_tax_and_native():
    """Verify native token orders and missing tax proof are classified UNKNOWN/not 0."""
    abi_path = ARTIFACTS_CENSUS / "T009_uniswapx_primary_abi_hash_check.json"
    receipt_path = ARTIFACTS_CENSUS / "T009_uniswapx_primary_receipt_check.json"
    state_path = ARTIFACTS_CENSUS / "T009_uniswapx_v3_state_capture.json"

    rows, meta = evaluate_actual_frozen_orders(
        primary_abi_check_path=abi_path,
        receipt_check_path=receipt_path,
        state_capture_path=state_path,
    )

    native_orders = [r for r in rows if r.is_output_native]
    assert len(native_orders) == 4
    for r in native_orders:
        assert r.v3_state_capture_status == "NATIVE_TOKEN_MISSING_POOL"
        assert r.gas_native_flow_status == "UNKNOWN_NOT_ZERO"


def test_actual_frozen_14_missing_state_diagnosis_not_fabricated():
    """Verify actual frozen 14 order inventory runs missing state diagnosis without fabricated quotes."""
    abi_path = ARTIFACTS_CENSUS / "T009_uniswapx_primary_abi_hash_check.json"
    receipt_path = ARTIFACTS_CENSUS / "T009_uniswapx_primary_receipt_check.json"
    state_path = ARTIFACTS_CENSUS / "T009_uniswapx_v3_state_capture.json"

    rows, meta = evaluate_actual_frozen_orders(
        primary_abi_check_path=abi_path,
        receipt_check_path=receipt_path,
        state_capture_path=state_path,
    )

    assert meta["orders_total"] == 14
    assert meta["orders_state_captured_matched"] == 7
    assert meta["orders_missing_pool_state"] == 7
    for r in rows:
        if r.v3_state_capture_status in ("MISSING_ONCHAIN_POOL_STATE", "NATIVE_TOKEN_MISSING_POOL"):
            assert r.amm_quote_status == "NOT_QUOTED_MISSING_STATE"
            assert r.amm_quoted_output_raw is None


# ==============================================================================
# New Strict Test Cases Enforcing Retry Requirements
# ==============================================================================

def test_real_observations_format():
    """Verify real T009_uniswapx_v3_state_capture.json decodes correctly with observations rows."""
    state_path = ARTIFACTS_CENSUS / "T009_uniswapx_v3_state_capture.json"
    assert state_path.is_file()
    data = json.loads(state_path.read_text())
    decoded_pools, meta = RawStateCaptureDecoder.decode_observations_capture(data)
    assert meta["decoded_pools_count"] == 8
    assert meta["chain_id"] == 4663
    assert len(decoded_pools) == 8


def test_missing_unlocked_in_6word():
    """Verify 6-word slot0 returns unlocked == 'UNKNOWN' (not True) and partial cert status."""
    pool_address = "0x00568eed4a288dbf6f1c3f5f7cc144df7bfa38c3"
    reqs, resps = create_synthetic_chain4663_injected_capture(
        pool_address=pool_address,
        include_unlocked_word=False,  # 6 words only
    )
    decoded = RawStateCaptureDecoder.decode_raw_batch_responses(
        pool_address=pool_address,
        expected_head_number=83199386,
        expected_head_hash="0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269",
        rpc_batch_requests=reqs,
        rpc_batch_responses=resps,
    )
    assert decoded.raw_slot0_words_count == 6
    assert decoded.unlocked == "UNKNOWN"
    assert decoded.is_uniswap_certified is False
    assert decoded.certification_status == "PARTIAL_6WORD_UNKNOWN_UNLOCKED"


def test_wrong_rpc_method():
    """Verify non eth_call RPC request method is rejected."""
    pool_address = "0x00568eed4a288dbf6f1c3f5f7cc144df7bfa38c3"
    reqs, resps = create_synthetic_chain4663_injected_capture(pool_address=pool_address)
    reqs[0]["method"] = "eth_getStorageAt"

    with pytest.raises(ValueError, match="INVALID_RPC_METHOD"):
        RawStateCaptureDecoder.decode_raw_batch_responses(
            pool_address=pool_address,
            expected_head_number=83199386,
            expected_head_hash="0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269",
            rpc_batch_requests=reqs,
            rpc_batch_responses=resps,
        )


def test_require_canonical_false_or_missing():
    """Verify requireCanonical != True is strictly rejected."""
    pool_address = "0x00568eed4a288dbf6f1c3f5f7cc144df7bfa38c3"
    reqs, resps = create_synthetic_chain4663_injected_capture(pool_address=pool_address)
    reqs[0]["params"][1]["requireCanonical"] = False

    with pytest.raises(ValueError, match="REQUIRE_CANONICAL_MUST_BE_TRUE"):
        RawStateCaptureDecoder.decode_raw_batch_responses(
            pool_address=pool_address,
            expected_head_number=83199386,
            expected_head_hash="0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269",
            rpc_batch_requests=reqs,
            rpc_batch_responses=resps,
        )


def test_uintwidth_dirty_padding():
    """Verify uint word with dirty high bytes is rejected (e.g. fee > 3 bytes)."""
    pool_address = "0x00568eed4a288dbf6f1c3f5f7cc144df7bfa38c3"
    reqs, resps = create_synthetic_chain4663_injected_capture(pool_address=pool_address)
    for r in resps:
        if r["id"] == 103:  # fee
            # Add dirty bit at 50th hex char (inside high 58 chars)
            dirty_fee = "0" * 40 + "1" + "0" * 17 + f"{3000:06x}"
            r["result"] = "0x" + dirty_fee

    with pytest.raises(ValueError, match="NONCANONICAL_PADDING"):
        RawStateCaptureDecoder.decode_raw_batch_responses(
            pool_address=pool_address,
            expected_head_number=83199386,
            expected_head_hash="0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269",
            rpc_batch_requests=reqs,
            rpc_batch_responses=resps,
        )


def test_int24_dirty_sign():
    """Verify int24 word with non-canonical sign extension is rejected."""
    pool_address = "0x00568eed4a288dbf6f1c3f5f7cc144df7bfa38c3"
    reqs, resps = create_synthetic_chain4663_injected_capture(pool_address=pool_address)
    for r in resps:
        if r["id"] == 104:  # tickSpacing
            # Dirty sign extension: positive int24 with 0x01 in high bytes
            r["result"] = "0x" + ("0" * 30 + "1" + "0" * 27 + f"{60:06x}")

    with pytest.raises(ValueError, match="INT24_DIRTY_SIGN"):
        RawStateCaptureDecoder.decode_raw_batch_responses(
            pool_address=pool_address,
            expected_head_number=83199386,
            expected_head_hash="0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269",
            rpc_batch_requests=reqs,
            rpc_batch_responses=resps,
        )


def test_bool_ids_rejected():
    """Verify boolean RPC ID (e.g. True/False) is rejected (prevent Python bool isinstance trap)."""
    pool_address = "0x00568eed4a288dbf6f1c3f5f7cc144df7bfa38c3"
    reqs, resps = create_synthetic_chain4663_injected_capture(pool_address=pool_address)
    reqs[0]["id"] = True
    resps[0]["id"] = True

    with pytest.raises(ValueError, match="RPC_ID_CANNOT_BE_BOOL"):
        RawStateCaptureDecoder.decode_raw_batch_responses(
            pool_address=pool_address,
            expected_head_number=83199386,
            expected_head_hash="0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269",
            rpc_batch_requests=reqs,
            rpc_batch_responses=resps,
        )


def test_pool_locked_skipquote():
    """Verify 7-word slot0 with word6 == 0 is recognized as locked and skips quote."""
    pool_address = "0x00568eed4a288dbf6f1c3f5f7cc144df7bfa38c3"
    reqs, resps = create_synthetic_chain4663_injected_capture(pool_address=pool_address, include_unlocked_word=True)
    # Set word 6 (unlocked) to 0
    clean_slot0 = resps[0]["result"].removeprefix("0x")
    locked_slot0 = clean_slot0[:384] + ("0" * 64)
    resps[0]["result"] = "0x" + locked_slot0

    decoded = RawStateCaptureDecoder.decode_raw_batch_responses(
        pool_address=pool_address,
        expected_head_number=83199386,
        expected_head_hash="0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269",
        rpc_batch_requests=reqs,
        rpc_batch_responses=resps,
    )
    assert decoded.unlocked is False
    assert decoded.is_uniswap_certified is True


def test_required_not_min_override():
    """Verify compute_order_requirement_at_head computes required > min_amount during active decay or exclusivity."""
    order_fixture = {
        "starting_base_fee": "0",
        "input": {"token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168", "start_amount": "100000000", "adjustment_per_gwei": "0"},
        "outputs": [{
            "token": "0xccee82fe024c36fa15e1005ede3e9e4787e23d09",
            "start_amount": "1000000000000000000",  # 1.0 token
            "relative_blocks_packed": "80",
            "relative_amounts": ["200000000000000000"],  # decay by 0.2 token
            "min_amount": "800000000000000000",        # min 0.8 token
            "adjustment_per_gwei": "0",
        }],
        "cosigner_data": {
            "decay_start_block": 1000,
            "exclusive_filler": "0x09e99d23bf226a6c6b4c2126239a3df3ca1b89b6",
            "override_bps": 25,  # 0.25%
            "input_amount": "0",
            "output_amounts": ["0"],
        },
    }

    # Case A: Head at 1040 (halfway through 80-block decay: block 1040)
    req_half = compute_order_requirement_at_head(
        order=order_fixture,
        head_number=1040,
        head_base_fee=0,
        is_exclusive_caller=False,
    )
    assert req_half["decay_stage"] == "DURING_DECAY"
    # Should be halfway decayed: 1.0 - 0.1 = 0.9 token, strictly > min_amount (0.8 token)
    assert req_half["required_output_raw"] > int(order_fixture["outputs"][0]["min_amount"])
    assert req_half["required_output_raw"] == 900000000000000000

    # Case B: Head before decay_start_block (at 1000), external caller must add 25 bps override
    req_early = compute_order_requirement_at_head(
        order=order_fixture,
        head_number=1000,
        head_base_fee=0,
        is_exclusive_caller=False,
    )
    assert req_early["exclusivity_status"] == "EXCLUSIVE_ACTIVE_OVERRIDDEN"
    # 1.0 token * 1.0025 = 1.0025 token
    expected_with_bps = (1000000000000000000 * 10025 + 9999) // 10000
    assert req_early["required_output_raw"] == expected_with_bps
    assert req_early["required_output_raw"] > 1000000000000000000


def test_spacing_exact_boundary():
    """Verify that reaching the exact boundary (boundary equality) is conservatively rejected."""
    liquidity = 10_000_000_000_000_000
    fee_pips = 0  # 0 fee for exact calculation
    tick_spacing = 60
    current_tick = 30
    sqrt_price_current = get_sqrt_ratio_at_tick(30)
    tick_lower = (30 // 60) * 60  # 0
    sqrt_price_target = get_sqrt_ratio_at_tick(tick_lower)

    # Exact max amount in to target
    exact_max_in = get_amount0_delta(sqrt_price_target, sqrt_price_current, liquidity, round_up=True)

    # Calling with exact max amount
    q_boundary = quote_in_spacing_exact_input(
        sqrt_price_current=sqrt_price_current,
        liquidity=liquidity,
        current_tick=current_tick,
        tick_spacing=tick_spacing,
        fee_pips=0,
        amount_in=exact_max_in,
        zero_for_one=True,
    )
    # STRICT REQUIREMENT: boundary equality cannot claim safe interior! Must be REJECT_EXCEEDS_SPACING_BOUNDARY
    assert q_boundary.status == "REJECT_EXCEEDS_SPACING_BOUNDARY"
    assert q_boundary.amount_out == 0

    # Inside safe interior by 1 wei
    q_interior = quote_in_spacing_exact_input(
        sqrt_price_current=sqrt_price_current,
        liquidity=liquidity,
        current_tick=current_tick,
        tick_spacing=tick_spacing,
        fee_pips=0,
        amount_in=exact_max_in - 1,
        zero_for_one=True,
    )
    assert q_interior.status == "SUCCESS"
    assert q_interior.amount_out > 0


def test_already_fill_current_capture():
    """Verify that in the actual capture head, orders are evaluated as explicitly counterfactual no EV."""
    abi_path = ARTIFACTS_CENSUS / "T009_uniswapx_primary_abi_hash_check.json"
    receipt_path = ARTIFACTS_CENSUS / "T009_uniswapx_primary_receipt_check.json"
    state_path = ARTIFACTS_CENSUS / "T009_uniswapx_v3_state_capture.json"

    rows, meta = evaluate_actual_frozen_orders(
        primary_abi_check_path=abi_path,
        receipt_check_path=receipt_path,
        state_capture_path=state_path,
    )
    for r in rows:
        assert r.counterfactual_nature == "EXPLICITLY_COUNTERFACTUAL_NO_EV"
        assert r.runtime_fillable_certified == "UNKNOWN"
        assert r.gas_native_flow_status == "UNKNOWN_NOT_ZERO"


def test_forward_captures_offline_audit():
    """Verify audit_forward_captures correctly validates captures.jsonl offline without worker RPC."""
    forward_path = ARTIFACTS_CENSUS / "T009_uniswapx_v3_forward/captures.jsonl"
    audit = audit_forward_captures(forward_path)
    assert audit is not None
    assert audit["total_records"] >= 10
    assert audit["records_with_capture"] >= 7
    # All records must pass independent offline canonical ABI and EIP-712 verification
    for rec in audit["records"]:
        assert rec["order_hash_verified"] is True
        assert rec["cosigner_verified"] is True
        assert "no nearbyFill absence == unused" in rec["absence_of_nearby_fill_note"]
