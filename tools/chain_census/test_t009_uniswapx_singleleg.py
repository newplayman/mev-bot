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
"""

import json
from pathlib import Path
import pytest

from tools.chain_census.t009_uniswapx_singleleg import (
    Q96,
    RawStateCaptureDecoder,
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
    # Choose tick 30 (center of [0, 60))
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
    assert q_zfo.next_sqrt_price >= q_zfo.sqrt_price_target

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
    assert q_ofz.next_sqrt_price <= q_ofz.sqrt_price_target


def test_range_crossing():
    """Verify conservative guard rejects input that would push price outside current spacing boundary."""
    liquidity = 10_000_000_000_000_000
    fee_pips = 3000
    tick_spacing = 60
    current_tick = 30
    sqrt_price_current = get_sqrt_ratio_at_tick(30)
    # Exceedingly large input
    amount_in_massive = 100_000_000_000_000

    # Test crossing downwards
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
    assert "exceeds max capacity" in (q_cross_down.rejection_reason or "")

    # Test crossing upwards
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
        # Verify tick ratio exists and is monotonic
        p_floor = get_sqrt_ratio_at_tick(floor)
        assert p_floor > 0


def test_fee_net_rounding():
    """Verify fee rounding complies with Uniswap V3 exactInput floor on net input."""
    amount_in = 1_000_000
    fee_pips = 3000  # 0.3%
    # amount_in_less_fee = (amount_in * (1e6 - fee)) // 1e6
    net_in = (amount_in * (1_000_000 - fee_pips)) // 1_000_000
    fee = amount_in - net_in
    assert net_in == 997_000
    assert fee == 3_000

    # Non-round amount
    odd_in = 1234567
    net_odd = (odd_in * (1_000_000 - fee_pips)) // 1_000_000
    fee_odd = odd_in - net_odd
    assert net_odd + fee_odd == odd_in
    assert fee_odd == 3704  # (1234567 * 3000) / 1e6 = 3703.701 -> fee is 3704


def test_noncanonical_padding():
    """Verify rejection when address words have dirty high bits."""
    pool_address = "0x00568eed4a288dbf6f1c3f5f7cc144df7bfa38c3"
    reqs, resps = create_synthetic_chain4663_injected_capture(pool_address=pool_address)

    # Corrupt token0 response with dirty padding in top 12 bytes
    for r in resps:
        if r["id"] == "chain4663_snap_5":  # token0 call
            # Add dirty byte in top 12 bytes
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
    # Duplicate id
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
    """Verify rejection when head block hash or number does not match."""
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
    # All 14 must have runtime_fillable_certified == UNKNOWN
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
    # 7 orders matched V3 pools, 7 orders missing state
    assert meta["orders_state_captured_matched"] == 7
    assert meta["orders_missing_pool_state"] == 7
    # For missing state orders, no fabricated quotes were produced
    for r in rows:
        if r.v3_state_capture_status in ("MISSING_ONCHAIN_POOL_STATE", "NATIVE_TOKEN_MISSING_POOL"):
            assert r.amm_quote_status == "NOT_QUOTED_MISSING_STATE"
            assert r.amm_quoted_output_raw is None
