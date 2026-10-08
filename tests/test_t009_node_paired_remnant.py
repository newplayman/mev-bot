#!/usr/bin/env python3
"""
Test suite for T009 Node Paired Remnant Ledger
==============================================
Validates:
1. required != min
2. positiveflip (verdict flips dynamically with data, no hardcoded conclusions)
3. noncelessIDwrong (nonce uncleared / used rejected as UNKNOWN)
4. hashmixed (block / head_hash mismatch rejected)
5. incompletebitmap (spacing boundary contact / exceedance rejected, no zero L assumption)
6. amountwidth (uint256 boundary checks)
7. negativeactualrawremaining (negative difference cleanly accepted without sugarcoating)
8. recipientaggregate (multi-recipient isolation, no mixing different tokens or gas wei)
9. nativevswrapped (native 0x0 vs WETH without withdrawTo proof rejected as UNKNOWN)
10. missingtaxdefault0拒 (missing tax metadata rejected as UNKNOWN, never default to 0)
11. actual4nonfabrication (current 4 actual orders output None / NO_ACTUAL_AMM_STATE without fake quotes)
12. degenerate_detection (explicit DEGENERATE tag on zero/near-zero liquidity)
"""

import os
import json
import tempfile
import pytest
from pathlib import Path

from tools.chain_census.t009_node_paired_remnant import (
    compute_order_remnant,
    process_remnant_cohort,
    quote_in_spacing_exact_input,
    get_sqrt_ratio_at_tick,
    assemble_verdict_sentence,
    WETH_ADDR,
    NATIVE_ADDR,
    MAX_UINT256,
)

# Paths
REPO_ROOT = Path(__file__).resolve().parent.parent
ACTUAL_4_PATH = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_actual_quoter_resolved_success_final_1244Z.json")

# External persistent tempdir for test fixtures (NO REMOVAL)
SYNTHETIC_DIR = Path(tempfile.mkdtemp(prefix="t009_fixtures_retained_"))

TOKEN_A = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
TOKEN_B = "0x45242320dbb855eea8fd36804c6487e10e97fcf9"
TOKEN_C = "0x56910d4409f3a0c78c64dd8d0545ff0705389870"
RECIPIENT_1 = "0x55e1d60c15174e9e06d7e125169933feace1de46"
RECIPIENT_2 = "0xa69376f6cc35d911741f7e8c0659480a551cd1bc"


def create_synthetic_fixture(name: str, data: dict) -> Path:
    p = SYNTHETIC_DIR / f"SYNTHETIC_{name}.json"
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    return p


@pytest.fixture(scope="session")
def actual_4_data():
    assert ACTUAL_4_PATH.exists(), f"Missing actual4 file at {ACTUAL_4_PATH}"
    with open(ACTUAL_4_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def test_1_required_not_equal_min():
    """Verify remnant strictly uses actualResolved recipient required amount, not minamount or baseAPI output."""
    order = {
        "order_hash": "0x1111111111111111111111111111111111111111111111111111111111111111",
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "nonce_clear_at_pinned_head": True,
        "input": {"token": TOKEN_A, "amount": "1000000"},
        "outputs": [
            {
                "recipient": RECIPIENT_1,
                "token": TOKEN_B,
                "amount": "800000",  # actualResolved required amount
            }
        ],
        "min_amount": "500000",   # synthetic min amount that MUST BE IGNORED
    }
    pool_state = {
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "token0": TOKEN_A,
        "token1": TOKEN_B,
        "fee": 500,
        "tick_spacing": 60,
        "tick": 30,
        "sqrt_price_x96": get_sqrt_ratio_at_tick(30),
        "liquidity": 10**16,
        "tax_info": {"tax_verified": True},
    }
    res = compute_order_remnant(order, pool_state)
    assert res["status"] == "SUCCESS"
    assert res["verdict_variables"]["required_raw"] == 800000
    assert res["verdict_variables"]["required_raw"] != 500000


def test_2_positive_flip():
    """Verify verdict variables and sentence dynamically flip positive/negative based on data."""
    order = {
        "order_hash": "0x2222222222222222222222222222222222222222222222222222222222222222",
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "nonce_clear_at_pinned_head": True,
        "input": {"token": TOKEN_A, "amount": "1000000"},
        "outputs": [
            {
                "recipient": RECIPIENT_1,
                "token": TOKEN_B,
                "amount": "900000",
            }
        ],
    }
    pool_state = {
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "token0": TOKEN_A,
        "token1": TOKEN_B,
        "fee": 500,
        "tick_spacing": 60,
        "tick": 30,
        "sqrt_price_x96": get_sqrt_ratio_at_tick(30),
        "liquidity": 10**16,
        "tax_info": {"tax_verified": True},
    }
    # 1. Output > required -> positive
    res_pos = compute_order_remnant(order, pool_state)
    assert res_pos["status"] == "SUCCESS"
    assert res_pos["rawremaining"]["is_positive"] is True
    assert "is_positive=True" in res_pos["verdict_text"]
    assert res_pos["rawremaining"]["delta_raw"] > 0

    # 2. Output < required -> negative
    order_neg = dict(order)
    order_neg["outputs"] = [
        {
            "recipient": RECIPIENT_1,
            "token": TOKEN_B,
            "amount": "1500000",  # Requires more than AMM can deliver
        }
    ]
    res_neg = compute_order_remnant(order_neg, pool_state)
    assert res_neg["status"] == "SUCCESS"
    assert res_neg["rawremaining"]["is_positive"] is False
    assert "is_positive=False" in res_neg["verdict_text"]
    assert res_neg["rawremaining"]["delta_raw"] < 0


def test_3_nonceless_id_wrong():
    """Verify uncleared nonce results in UNKNOWN without fake quote."""
    order = {
        "order_hash": "0x3333333333333333333333333333333333333333333333333333333333333333",
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "nonce_clear_at_pinned_head": False,  # Nonce uncleared
        "input": {"token": TOKEN_A, "amount": "1000000"},
        "outputs": [{"recipient": RECIPIENT_1, "token": TOKEN_B, "amount": "800000"}],
    }
    pool_state = {
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "token0": TOKEN_A,
        "token1": TOKEN_B,
        "fee": 500,
        "tick_spacing": 60,
        "tick": 30,
        "sqrt_price_x96": get_sqrt_ratio_at_tick(30),
        "liquidity": 10**16,
        "tax_info": {"tax_verified": True},
    }
    res = compute_order_remnant(order, pool_state)
    assert res["status"] == "NONCE_NOT_CLEAR"
    assert res["rawremaining"]["value"] is None
    assert "nonce_cleared=False" in res["verdict_text"]


def test_4_hash_mixed():
    """Verify mismatched head_hash / head_number rejects cohort mixing."""
    order = {
        "order_hash": "0x4444444444444444444444444444444444444444444444444444444444444444",
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "nonce_clear_at_pinned_head": True,
        "input": {"token": TOKEN_A, "amount": "1000000"},
        "outputs": [{"recipient": RECIPIENT_1, "token": TOKEN_B, "amount": "800000"}],
    }
    pool_state = {
        "head_number": 83299776,  # Different head number!
        "head_hash": "0x9999999999999999999999999999999999999999999999999999999999999999",  # Different head hash!
        "token0": TOKEN_A,
        "token1": TOKEN_B,
        "fee": 500,
        "tick_spacing": 60,
        "tick": 30,
        "sqrt_price_x96": get_sqrt_ratio_at_tick(30),
        "liquidity": 10**16,
        "tax_info": {"tax_verified": True},
    }
    res = compute_order_remnant(order, pool_state)
    assert res["status"] == "HASH_MISMATCH_REJECT"
    assert res["rawremaining"]["value"] is None
    assert "hash_matched=False" in res["verdict_text"]


def test_5_incomplete_bitmap():
    """Verify input exceeding current spacing boundary is rejected without assuming zero liquidity."""
    # When input is huge or liquidity is very small, boundary is reached
    order = {
        "order_hash": "0x5555555555555555555555555555555555555555555555555555555555555555",
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "nonce_clear_at_pinned_head": True,
        "input": {"token": TOKEN_A, "amount": "100000000000000000000"},
        "outputs": [{"recipient": RECIPIENT_1, "token": TOKEN_B, "amount": "800000"}],
    }
    pool_state = {
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "token0": TOKEN_A,
        "token1": TOKEN_B,
        "fee": 500,
        "tick_spacing": 60,
        "tick": 30,
        "sqrt_price_x96": get_sqrt_ratio_at_tick(30),
        "liquidity": 10**12,  # Insufficient liquidity for huge input
        "tax_info": {"tax_verified": True},
    }
    res = compute_order_remnant(order, pool_state)
    assert res["status"] == "REJECT_EXCEEDS_SPACING_BOUNDARY"
    assert res["rawremaining"]["value"] is None
    assert "REJECT_EXCEEDS_SPACING_BOUNDARY" in res["verdict_text"]


def test_6_amount_width():
    """Verify uint256 width boundary and overflow handling."""
    with pytest.raises(ValueError):
        get_sqrt_ratio_at_tick(900000)

    sp_min = get_sqrt_ratio_at_tick(-887272)
    sp_max = get_sqrt_ratio_at_tick(887272)
    assert sp_min > 0
    assert sp_max > 0


def test_7_negative_actual_rawremaining():
    """Verify negative rawremaining is cleanly reported without sugarcoating."""
    order = {
        "order_hash": "0x7777777777777777777777777777777777777777777777777777777777777777",
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "nonce_clear_at_pinned_head": True,
        "input": {"token": TOKEN_A, "amount": "1000000"},
        "outputs": [
            {
                "recipient": RECIPIENT_1,
                "token": TOKEN_B,
                "amount": "2000000",  # Requires 2M, AMM delivers less than 1M
            }
        ],
    }
    pool_state = {
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "token0": TOKEN_A,
        "token1": TOKEN_B,
        "fee": 500,
        "tick_spacing": 60,
        "tick": 30,
        "sqrt_price_x96": get_sqrt_ratio_at_tick(30),
        "liquidity": 10**16,
        "tax_info": {"tax_verified": True},
    }
    res = compute_order_remnant(order, pool_state)
    assert res["status"] == "SUCCESS"
    assert res["rawremaining"]["is_positive"] is False
    delta_val = res["rawremaining"]["delta_raw"]
    assert delta_val < 0
    assert str(delta_val) == res["rawremaining"]["value"]


def test_8_recipient_aggregate():
    """Verify multi-recipient requirements are aggregated by same token only, never mixed with gas wei."""
    order = {
        "order_hash": "0x8888888888888888888888888888888888888888888888888888888888888888",
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "nonce_clear_at_pinned_head": True,
        "input": {"token": TOKEN_A, "amount": "1000000"},
        "outputs": [
            {
                "recipient": "0x1111111111111111111111111111111111111111",
                "token": TOKEN_B,
                "amount": "400000",
            },
            {
                "recipient": "0x2222222222222222222222222222222222222222",
                "token": TOKEN_B,
                "amount": "400000",
            },
        ],
    }
    pool_state = {
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "token0": TOKEN_A,
        "token1": TOKEN_B,
        "fee": 500,
        "tick_spacing": 60,
        "tick": 30,
        "sqrt_price_x96": get_sqrt_ratio_at_tick(30),
        "liquidity": 10**16,
        "tax_info": {"tax_verified": True},
    }
    res = compute_order_remnant(order, pool_state)
    assert res["status"] == "SUCCESS"
    assert res["verdict_variables"]["required_raw"] == 800000


def test_9_native_vs_wrapped():
    """Verify native ETH (0x0) vs WETH without explicit withdrawTo proof is rejected as UNKNOWN."""
    order = {
        "order_hash": "0x9999999999999999999999999999999999999999999999999999999999999999",
        "head_number": 83299897,
        "head_hash": "0xb4134c48a78abed3b0fa57cec73da60e85203a9f8c6a9b3138f4acc1ae111d86",
        "nonce_clear_at_pinned_head": True,
        "input": {"token": TOKEN_C, "amount": "1000000"},
        "outputs": [
            {
                "recipient": RECIPIENT_2,
                "token": NATIVE_ADDR,  # Native ETH 0x0
                "amount": "900000",
            }
        ],
    }
    # Pool output is WETH, without withdrawTo proof
    pool_state_no_proof = {
        "head_number": 83299897,
        "head_hash": "0xb4134c48a78abed3b0fa57cec73da60e85203a9f8c6a9b3138f4acc1ae111d86",
        "token0": TOKEN_C,
        "token1": WETH_ADDR,
        "fee": 500,
        "tick_spacing": 60,
        "tick": 30,
        "sqrt_price_x96": get_sqrt_ratio_at_tick(30),
        "liquidity": 10**16,
        "tax_info": {"tax_verified": True},
        "withdraw_proof": False,  # No withdraw proof
    }
    res_no_proof = compute_order_remnant(order, pool_state_no_proof)
    assert res_no_proof["status"] == "NATIVE_WRAPPED_UNPROVEN_UNKNOWN"
    assert res_no_proof["rawremaining"]["value"] is None
    assert "native_wrapped_proven=False" in res_no_proof["verdict_text"]

    # With explicit withdraw proof -> SUCCESS
    pool_state_with_proof = dict(pool_state_no_proof)
    pool_state_with_proof["withdraw_proof"] = True
    res_with_proof = compute_order_remnant(order, pool_state_with_proof)
    assert res_with_proof["status"] == "SUCCESS"
    assert res_with_proof["rawremaining"]["value"] is not None


def test_10_missing_tax_default_zero_reject():
    """Verify missing tax metadata is rejected as UNKNOWN rather than defaulting to 0."""
    order = {
        "order_hash": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "nonce_clear_at_pinned_head": True,
        "input": {"token": TOKEN_A, "amount": "1000000"},
        "outputs": [{"recipient": RECIPIENT_1, "token": TOKEN_B, "amount": "800000"}],
    }
    pool_state = {
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "token0": TOKEN_A,
        "token1": TOKEN_B,
        "fee": 500,
        "tick_spacing": 60,
        "tick": 30,
        "sqrt_price_x96": get_sqrt_ratio_at_tick(30),
        "liquidity": 10**16,
        "tax_info": None,  # Missing tax metadata
    }
    res = compute_order_remnant(order, pool_state)
    assert res["status"] == "UNKNOWN_TAX_KEY"
    assert res["rawremaining"]["value"] is None
    assert "tax_known=False" in res["verdict_text"]


def test_11_actual4_non_fabrication(actual_4_data):
    """Verify current 4 actual orders without AMM state correctly output None / NO_ACTUAL_AMM_STATE."""
    ledger_entries, summary = process_remnant_cohort(actual_4_data)

    assert len(ledger_entries) == 4
    assert summary["total_orders"] == 4
    assert summary["count_no_amm"] == 4
    assert summary["count_success"] == 0

    for entry in ledger_entries:
        assert entry["status"] == "NO_ACTUAL_AMM_STATE"
        assert entry["rawremaining"]["value"] is None
        assert "NO_ACTUAL_AMM_STATE" in entry["verdict_text"]
        assert entry["amm_quote"]["quoted_raw"] is None

    create_synthetic_fixture("actual4_non_fabrication_check", summary)


def test_12_degenerate_detection():
    """Verify zero liquidity or degenerate denominator triggers DEGENERATE flag and is excluded."""
    order = {
        "order_hash": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "nonce_clear_at_pinned_head": True,
        "input": {"token": TOKEN_A, "amount": "1000000"},
        "outputs": [{"recipient": RECIPIENT_1, "token": TOKEN_B, "amount": "800000"}],
    }
    pool_state = {
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "token0": TOKEN_A,
        "token1": TOKEN_B,
        "fee": 500,
        "tick_spacing": 60,
        "tick": 30,
        "sqrt_price_x96": get_sqrt_ratio_at_tick(30),
        "liquidity": 0,  # Zero liquidity -> DEGENERATE
        "tax_info": {"tax_verified": True},
    }
    res = compute_order_remnant(order, pool_state)
    assert res["status"] == "DEGENERATE_AMM_STATE"
    assert res["is_degenerate"] is True
    assert "DEGENERATE" in res["verdict_text"]
