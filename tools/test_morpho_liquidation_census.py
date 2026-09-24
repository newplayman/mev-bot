#!/usr/bin/env python3
"""
Test Suite: Morpho Blue Liquidation Census & Capital Capacity Ledger (Round 2)
Conforms strictly to Audit 11 Anti-Fabrication Specification & R14 Round 2 Requirements:
1. Topic verification against config/topics.toml and MORPHO_SCAN_SUMMARY.json byte-for-byte.
2. Event decoding for Liquidate, Borrow, Supply, CreateMarket, AccrueInterest with synthetic fixtures.
3. Hand-calculated unit tests for Health Factor (HF) and Liquidation Incentive Factor (LIF).
4. idToMarketParams decoding: (loanToken, collateralToken, oracle, irm, lltv).
5. Token decimals conversion: converts raw balance to token units, asserting raw/1e6 is not used for 18-dec tokens.
6. Unpriced tokens: verify USD fields evaluate to None (null) and status is UNPRICED without guessing 1e6.
7. CORRELATED_HIGH_LLTV classification: lltv >= 0.86 and same asset family (stablecoins or ETH derivatives).
8. Historical liquidation pricing: seized * P_coll - repaid * P_loan with DEX price sources; unpriced excluded.
9. Capacity bucketing and DEGENERATE isolation.
10. RPC budget exhaustion truncation (mock) with categorized call breakdown.
Zero network access, zero host paths (/home/ or /Users/).
"""

from __future__ import annotations

import json
import pytest
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent

from tools.morpho_liquidation_census import (
    MORPHO_EVENT_SIGNATURES,
    USDG_CANONICAL_DECIMAL_FACTOR,
    compute_keccak256,
    compute_selector,
    compute_liquidation_incentive_factor,
    compute_health_factor,
    compute_debt_from_shares,
    convert_raw_to_tokens,
    decode_id_to_market_params,
    decode_erc20_decimals,
    decode_erc20_symbol,
    classify_market,
    decode_morpho_log,
    verify_topic_signatures,
    price_historical_liquidations,
    run_online_position_census,
    DEXPriceResolver,
    RPCCallTracker,
    pad32_addr,
    pad32_bytes,
)


# ---------------------------------------------------------------------------
# Test 1: Topic Signatures match config byte-for-byte
# ---------------------------------------------------------------------------
def test_topic_signatures_match_config():
    """Verifies that all Morpho event signatures compute to canonical topics matching config/topics.toml."""
    topics_file = ROOT / "config" / "topics.toml"
    summary_file = ROOT / "reports" / "audit8" / "MORPHO_SCAN_SUMMARY.json"

    computed = verify_topic_signatures(topics_file, summary_file)
    assert len(computed) >= 9

    liq_sig = "Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)"
    expected_liq_hash = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
    assert compute_keccak256(liq_sig).lower() == expected_liq_hash.lower()
    assert computed["Liquidate"] == expected_liq_hash.lower()

    cm_sig = "CreateMarket(bytes32,(address,address,address,address,uint256))"
    expected_cm_hash = "0xac4b2400f169220b0c0afdde7a0b32e775ba727ea1cb30b35f935cdaab8683ac"
    assert compute_keccak256(cm_sig).lower() == expected_cm_hash.lower()
    assert computed["CreateMarket"] == expected_cm_hash.lower()

    borrow_sig = "Borrow(bytes32,address,address,address,uint256,uint256)"
    expected_borrow_hash = "0x570954540bed6b1304a87dfe815a5eda4a648f7097a16240dcd85c9b5fd42a43"
    assert compute_keccak256(borrow_sig).lower() == expected_borrow_hash.lower()
    assert computed["Borrow"] == expected_borrow_hash.lower()

    accrue_sig = "AccrueInterest(bytes32,uint256,uint256,uint256)"
    expected_accrue_hash = "0x9d9bd501d0657d7dfe415f779a620a62b78bc508ddc0891fbbd8b7ac0f8fce87"
    assert compute_keccak256(accrue_sig).lower() == expected_accrue_hash.lower()
    assert computed["AccrueInterest"] == expected_accrue_hash.lower()


# ---------------------------------------------------------------------------
# Test 2: Event Decoding with Synthetic Test Fixtures
# ---------------------------------------------------------------------------
def test_event_decoding_synthetic_fixtures():
    """Decodes synthetic test fixtures for CreateMarket, Borrow, SupplyCollateral, Liquidate, AccrueInterest."""
    topic_map = {compute_keccak256(sig).lower(): name for name, sig in MORPHO_EVENT_SIGNATURES.items()}

    synthetic_market_id = "0x" + "11" * 32
    synthetic_loan_token = "0x" + "aa" * 20
    synthetic_col_token = "0x" + "bb" * 20
    synthetic_oracle = "0x" + "cc" * 20
    synthetic_irm = "0x" + "dd" * 20
    synthetic_lltv = 860000000000000000  # 86% WAD

    create_market_data = (
        pad32_addr(synthetic_loan_token)
        + pad32_addr(synthetic_col_token)
        + pad32_addr(synthetic_oracle)
        + pad32_addr(synthetic_irm)
        + hex(synthetic_lltv)[2:].zfill(64)
    )
    raw_log_cm = {
        "synthetic_test_fixture": True,
        "address": "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010",
        "topics": [topic_map_get("CreateMarket", topic_map), synthetic_market_id],
        "data": "0x" + create_market_data,
        "blockNumber": "0x100",
        "transactionHash": "0x" + "ee" * 32,
        "logIndex": "0x1",
    }
    decoded_cm = decode_morpho_log(raw_log_cm, topic_map)
    assert decoded_cm is not None
    assert decoded_cm["event_name"] == "CreateMarket"
    assert decoded_cm["market_id"] == synthetic_market_id.lower()
    assert decoded_cm["loanToken"] == synthetic_loan_token.lower()
    assert decoded_cm["collateralToken"] == synthetic_col_token.lower()
    assert decoded_cm["oracle"] == synthetic_oracle.lower()
    assert decoded_cm["lltv"] == synthetic_lltv

    synthetic_caller = "0x" + "22" * 20
    synthetic_receiver = "0x" + "33" * 20
    synthetic_on_behalf = "0x" + "44" * 20
    synthetic_borrow_assets = 5000 * 10**6
    synthetic_borrow_shares = 4900 * 10**6

    borrow_data = (
        pad32_addr(synthetic_on_behalf)
        + hex(synthetic_borrow_assets)[2:].zfill(64)
        + hex(synthetic_borrow_shares)[2:].zfill(64)
    )
    raw_log_borrow = {
        "synthetic_test_fixture": True,
        "address": "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010",
        "topics": [
            topic_map_get("Borrow", topic_map),
            synthetic_market_id,
            pad32_addr(synthetic_caller),
            pad32_addr(synthetic_receiver),
        ],
        "data": "0x" + borrow_data,
        "blockNumber": "0x105",
        "transactionHash": "0x" + "ef" * 32,
        "logIndex": "0x2",
    }
    decoded_borrow = decode_morpho_log(raw_log_borrow, topic_map)
    assert decoded_borrow is not None
    assert decoded_borrow["event_name"] == "Borrow"
    assert decoded_borrow["onBehalf"] == synthetic_on_behalf.lower()
    assert decoded_borrow["assets"] == synthetic_borrow_assets
    assert decoded_borrow["shares"] == synthetic_borrow_shares

    synthetic_liquidator = "0x" + "55" * 20
    synthetic_borrower = "0x" + "66" * 20
    synthetic_repaid_assets = 1000 * 10**6
    synthetic_repaid_shares = 980 * 10**6
    synthetic_seized_assets = 5 * 10**17
    synthetic_bad_debt_assets = 0
    synthetic_bad_debt_shares = 0

    liq_data = (
        hex(synthetic_repaid_assets)[2:].zfill(64)
        + hex(synthetic_repaid_shares)[2:].zfill(64)
        + hex(synthetic_seized_assets)[2:].zfill(64)
        + hex(synthetic_bad_debt_assets)[2:].zfill(64)
        + hex(synthetic_bad_debt_shares)[2:].zfill(64)
    )
    raw_log_liq = {
        "synthetic_test_fixture": True,
        "address": "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010",
        "topics": [
            topic_map_get("Liquidate", topic_map),
            synthetic_market_id,
            pad32_addr(synthetic_liquidator),
            pad32_addr(synthetic_borrower),
        ],
        "data": "0x" + liq_data,
        "blockNumber": "0x110",
        "transactionHash": "0x" + "f1" * 32,
        "logIndex": "0x3",
    }
    decoded_liq = decode_morpho_log(raw_log_liq, topic_map)
    assert decoded_liq is not None
    assert decoded_liq["event_name"] == "Liquidate"
    assert decoded_liq["caller"] == synthetic_liquidator.lower()
    assert decoded_liq["borrower"] == synthetic_borrower.lower()
    assert decoded_liq["repaidAssets"] == synthetic_repaid_assets
    assert decoded_liq["repaidShares"] == synthetic_repaid_shares
    assert decoded_liq["seizedAssets"] == synthetic_seized_assets

    synthetic_rate = 15000000000000000
    synthetic_interest = 125 * 10**6
    synthetic_fee_shares = 12 * 10**6
    accrue_data = (
        hex(synthetic_rate)[2:].zfill(64)
        + hex(synthetic_interest)[2:].zfill(64)
        + hex(synthetic_fee_shares)[2:].zfill(64)
    )
    raw_log_accrue = {
        "synthetic_test_fixture": True,
        "address": "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010",
        "topics": [
            topic_map_get("AccrueInterest", topic_map),
            synthetic_market_id,
        ],
        "data": "0x" + accrue_data,
        "blockNumber": "0x115",
        "transactionHash": "0x" + "f2" * 32,
        "logIndex": "0x4",
    }
    decoded_accrue = decode_morpho_log(raw_log_accrue, topic_map)
    assert decoded_accrue is not None
    assert decoded_accrue["event_name"] == "AccrueInterest"
    assert decoded_accrue["prevBorrowRate"] == synthetic_rate
    assert decoded_accrue["interest"] == synthetic_interest
    assert decoded_accrue["feeShares"] == synthetic_fee_shares


def topic_map_get(event_name: str, topic_map: Dict[str, str]) -> str:
    for h, name in topic_map.items():
        if name == event_name:
            return h
    raise KeyError(event_name)


# ---------------------------------------------------------------------------
# Test 3: HF and LIF Hand-Calculated Examples
# ---------------------------------------------------------------------------
def test_hf_and_lif_hand_calculated_samples():
    """
    Verifies Health Factor (HF) and Liquidation Incentive Factor (LIF)
    using hand-calculated exact mathematical reference values.
    """
    # LLTV = 86% = 0.86 -> LIF = 1.0 / (0.3 * 0.86 + 0.7) = 1.0 / 0.958 = 1.0438413361169102
    lltv_86 = 860000000000000000
    lif_86 = compute_liquidation_incentive_factor(lltv_86)
    expected_86 = 1.0 / (0.3 * 0.86 + 0.7)
    assert abs(lif_86 - expected_86) < 1e-12
    assert abs(lif_86 - 1.0438413361169102) < 1e-12

    # LLTV = 91.5% = 0.915 -> 0.3 * 0.915 + 0.7 = 0.9745 -> LIF = 1 / 0.9745 = 1.026167265264238
    lltv_915 = 915000000000000000
    lif_915 = compute_liquidation_incentive_factor(lltv_915)
    expected_915 = 1.0 / (0.3 * 0.915 + 0.7)
    assert abs(lif_915 - expected_915) < 1e-12
    assert abs(lif_915 - 1.026167) < 1e-5

    # LLTV = 50% -> min(1.15, 1 / 0.85) = 1.15
    lltv_50 = 500000000000000000
    lif_50 = compute_liquidation_incentive_factor(lltv_50)
    assert lif_50 == 1.15

    # Hand-calculated HF:
    # collateral = 10 WETH = 10 * 10^18
    # price = 2000 * 10^24 (1 WETH = 2000 USDG in 1e36 oracle scale)
    # lltv = 80% = 800000000000000000
    # maxBorrow = 10e18 * 2000e24 * 0.8e18 / 1e54 = 16000 * 10^6
    col_raw = 10 * 10**18
    price_1e36 = 2000 * 10**24
    lltv_80 = 800000000000000000

    # Exactly at liquidation threshold: debt = 16000 * 10^6 -> HF = 1.0
    debt_threshold = 16000 * 10**6
    hf_1, deg_1 = compute_health_factor(col_raw, price_1e36, lltv_80, debt_threshold)
    assert not deg_1
    assert hf_1 is not None
    assert abs(hf_1 - 1.0) < 1e-9

    # Underwater (immediately liquidatable): debt = 20000 * 10^6 -> HF = 16000 / 20000 = 0.8
    debt_underwater = 20000 * 10**6
    hf_under, deg_under = compute_health_factor(col_raw, price_1e36, lltv_80, debt_underwater)
    assert not deg_under
    assert hf_under is not None
    assert abs(hf_under - 0.80) < 1e-9

    # Degenerate zero debt
    hf_zero_debt, deg_zero = compute_health_factor(col_raw, price_1e36, lltv_80, 0)
    assert deg_zero is True
    assert hf_zero_debt is None


# ---------------------------------------------------------------------------
# Test 4: idToMarketParams and ERC20 Metadata Decoding
# ---------------------------------------------------------------------------
def test_id_to_market_params_decoding():
    """Verifies ABI decoding of Morpho.idToMarketParams(bytes32), decimals(), and symbol()."""
    loan_tok = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    col_tok = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
    oracle = "0x1111111111111111111111111111111111111111"
    irm = "0x2222222222222222222222222222222222222222"
    lltv = 915000000000000000  # 91.5%

    hex_data = (
        pad32_addr(loan_tok)
        + pad32_addr(col_tok)
        + pad32_addr(oracle)
        + pad32_addr(irm)
        + hex(lltv)[2:].zfill(64)
    )

    decoded = decode_id_to_market_params(hex_data)
    assert decoded is not None
    assert decoded["loanToken"].lower() == loan_tok.lower()
    assert decoded["collateralToken"].lower() == col_tok.lower()
    assert decoded["oracle"].lower() == oracle.lower()
    assert decoded["irm"].lower() == irm.lower()
    assert decoded["lltv"] == lltv

    # ERC20 decimals decoding (uint8 = 18)
    dec_hex = hex(18)[2:].zfill(64)
    assert decode_erc20_decimals(dec_hex) == 18

    # ERC20 dynamic string symbol "USDG"
    sym_hex = (
        hex(32)[2:].zfill(64)  # offset 0x20
        + hex(4)[2:].zfill(64)  # length 4
        + "55534447".ljust(64, "0")  # "USDG" in UTF-8 hex
    )
    assert decode_erc20_symbol(sym_hex) == "USDG"


# ---------------------------------------------------------------------------
# Test 5: Token Decimals Conversion & Anti-Fabrication Assertion
# ---------------------------------------------------------------------------
def test_token_decimals_conversion_and_anti_fabrication():
    """
    Verifies that raw balances are converted strictly using verified ERC20 decimals,
    asserting that debt_raw is NOT blindly divided by 1e6 for 18-decimal tokens.
    """
    # Sample from prompt:
    # market 0xc845da65... borrower 0x2e3dc205... debt_raw = 23,140,649,395,303
    # collateral_raw = 2.579485888e25 (25,794,858,880,000,000,000,000,000)
    debt_raw_18dec = 23140649395303
    col_raw_18dec = 25794858880000000000000000

    # 1. Correct conversion using verified 18 decimals:
    debt_tokens = convert_raw_to_tokens(debt_raw_18dec, 18)
    col_tokens = convert_raw_to_tokens(col_raw_18dec, 18)

    assert debt_tokens is not None
    assert col_tokens is not None
    # 23,140,649,395,303 / 1e18 = ~0.000023140649 tokens
    assert abs(debt_tokens - 0.000023140649395303) < 1e-18
    # 25,794,858,880,000,000,000,000,000 / 1e18 = 25,794,858.88 tokens
    assert abs(col_tokens - 25794858.88) < 1e-6

    # 2. Strict Anti-Fabrication Assertion:
    # Blindly dividing debt_raw / 1e6 yields 23,140,649.40 "USDG", which is completely fabricated!
    bogus_blind_1e6_debt = debt_raw_18dec / 1e6
    assert debt_tokens != bogus_blind_1e6_debt
    assert abs(debt_tokens - bogus_blind_1e6_debt) > 23000000.0

    # 3. Verified 6 decimals (USDG/USDC canonical):
    debt_raw_6dec = 5000 * 10**6
    assert convert_raw_to_tokens(debt_raw_6dec, 6) == 5000.0

    # 4. Unknown decimals returns None (never guesses):
    assert convert_raw_to_tokens(debt_raw_18dec, None) is None


# ---------------------------------------------------------------------------
# Test 6: Unpriced Tokens Return null + UNPRICED and Never Guess 1e6
# ---------------------------------------------------------------------------
def test_unpriced_token_null_and_no_blind_1e6():
    """
    Verifies that positions with unpriced tokens evaluate to None (null in JSON)
    with pricing_status='UNPRICED', and asserts debt_usd != debt_raw / 1e6.
    """
    class MockClientUnpriced:
        def eth_call(self, to: str, data: str, block_ref: str) -> Dict[str, Any]:
            sel = data[:10].lower()
            if sel == compute_selector("idToMarketParams(bytes32)"):
                # Market with unpriced token: loanToken=0x9999..., colToken=0x8888...
                raw = (
                    pad32_addr("0x9999999999999999999999999999999999999999")
                    + pad32_addr("0x8888888888888888888888888888888888888888")
                    + pad32_addr("0x7777777777777777777777777777777777777777")
                    + pad32_addr("0x6666666666666666666666666666666666666666")
                    + hex(800000000000000000)[2:].zfill(64)
                )
                return {"ok": True, "result": "0x" + raw}
            elif sel == compute_selector("decimals()"):
                return {"ok": True, "result": "0x" + hex(18)[2:].zfill(64)}
            elif sel == compute_selector("symbol()"):
                return {"ok": True, "result": "0x" + "UNKN".encode().hex().ljust(64, "0")}
            elif sel == compute_selector("market(bytes32)"):
                # 1:1 totalBorrowAssets / totalBorrowShares
                raw_m = hex(10**24)[2:].zfill(64) * 4
                return {"ok": True, "result": "0x" + raw_m}
            elif sel == compute_selector("price()"):
                # 1:1 oracle price
                return {"ok": True, "result": "0x" + hex(10**36)[2:].zfill(64)}
            elif sel == compute_selector("position(bytes32,address)"):
                # supplyShares=0, borrowShares=23140649395303, collateral=25794858880000000000000000
                d_shares = 23140649395303
                c_raw = 25794858880000000000000000
                raw_p = (
                    "00" * 32
                    + hex(d_shares)[2:].zfill(64)
                    + hex(c_raw)[2:].zfill(64)
                )
                return {"ok": True, "result": "0x" + raw_p}
            # DEX pools return error / empty so tokens remain unpriced
            return {"ok": False, "error": "pool_not_found"}

    contracts_cfg = {"tokens": {}, "protocols": {}}
    markets = [{"market_id": "0x" + "a1" * 32, "status": "PARAMS_UNKNOWN"}]
    borrowers = [{"market_id": "0x" + "a1" * 32, "borrower": "0x" + "b1" * 20}]

    res = run_online_position_census(
        markets=markets,
        borrowers=borrowers,
        client=MockClientUnpriced(),
        morpho_address="0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010",
        contracts_cfg=contracts_cfg,
        pool_registry={},  # Empty pool registry -> UNPRICED
        max_calls=50,
    )

    positions = res["positions"]
    assert len(positions) == 1
    pos = positions[0]

    # USD fields must be None and status UNPRICED
    assert pos["pricing_status"] == "UNPRICED"
    assert pos["debt_usd"] is None
    assert pos["debt_usdg"] is None
    assert pos["collateral_usd"] is None
    assert pos["collateral_usdg"] is None
    assert pos["theoretical_liquidator_reward_usd"] is None

    # Strict anti-fabrication check: must never be debt_raw / 1e6
    assert pos["debt_usd"] != pos["debt_raw"] / 1e6

    # Capacity bucket verification: unpriced position is counted separately and does NOT pollute debt_usdg
    buckets = res["buckets"]
    b_key = pos["bucket"]
    assert buckets[b_key]["count"] == 1
    assert buckets[b_key]["priced_count"] == 0
    assert buckets[b_key]["unpriced_count"] == 1
    assert buckets[b_key]["debt_usdg"] == 0.0
    assert buckets[b_key]["collateral_usdg"] == 0.0


# ---------------------------------------------------------------------------
# Test 7: CORRELATED_HIGH_LLTV Classification
# ---------------------------------------------------------------------------
def test_correlated_high_lltv_classification():
    """
    Verifies CORRELATED_HIGH_LLTV identification:
    lltv >= 0.86 AND (both in STABLECOIN_FAMILY or both in ETH_DERIVATIVE_FAMILY).
    """
    # Case 1: High LLTV (91.5% >= 86%) between USDG and USDC -> CORRELATED_HIGH_LLTV
    lltv_915 = 915000000000000000
    res_stable = classify_market(lltv_915, "USDG", "USDC")
    assert res_stable["is_correlated_high_lltv"] is True
    assert res_stable["market_classification"] == "CORRELATED_HIGH_LLTV"
    assert res_stable["correlation_family"] == "STABLECOIN_FAMILY"
    assert "只有预言机价格偏离时才可能被清算" in res_stable["correlation_rule_note"]
    assert abs(res_stable["lif"] - 1.026167) < 1e-4

    # Case 2: High LLTV (86%) between WETH and wstETH -> CORRELATED_HIGH_LLTV
    lltv_86 = 860000000000000000
    res_eth = classify_market(lltv_86, "WETH", "wstETH")
    assert res_eth["is_correlated_high_lltv"] is True
    assert res_eth["market_classification"] == "CORRELATED_HIGH_LLTV"
    assert res_eth["correlation_family"] == "ETH_DERIVATIVE_FAMILY"

    # Case 3: Moderate LLTV (80% < 86%) between USDG and USDC -> STANDARD
    lltv_80 = 800000000000000000
    res_low = classify_market(lltv_80, "USDG", "USDC")
    assert res_low["is_correlated_high_lltv"] is False
    assert res_low["market_classification"] == "STANDARD"

    # Case 4: High LLTV (90% >= 86%) between USDG (stable) and WETH (ETH) -> STANDARD (different families)
    lltv_90 = 900000000000000000
    res_cross = classify_market(lltv_90, "USDG", "WETH")
    assert res_cross["is_correlated_high_lltv"] is False
    assert res_cross["market_classification"] == "STANDARD"


# ---------------------------------------------------------------------------
# Test 8: Historical Liquidation Pricing
# ---------------------------------------------------------------------------
def test_historical_liquidation_pricing():
    """
    Verifies that historical liquidations are converted to token units via decimals
    and priced via DEX prices, with gross profit = seized * P_coll - repaid * P_loan.
    """
    contracts_cfg = {
        "tokens": {
            "usdg": {"address": "0x5fc5360d0400a0fd4f2af552add042d716f1d168", "symbol": "USDG", "decimals": 6},
            "weth": {"address": "0x0bd7d308f8e1639fab988df18a8011f41eacad73", "symbol": "WETH", "decimals": 18},
        }
    }
    market_map = {
        "0x" + "11" * 32: {
            "market_id": "0x" + "11" * 32,
            "loanToken": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "loan_token_symbol": "USDG",
            "loan_token_decimals": 6,
            "collateralToken": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
            "collateral_token_symbol": "WETH",
            "collateral_token_decimals": 18,
        }
    }

    # Liquidation event:
    # repaid 4000 USDG (4000 * 10^6 raw units)
    # seized 2 WETH (2 * 10^18 raw units)
    raw_liqs = [{
        "block_number": 1000,
        "block_hash": "0x" + "ab" * 32,
        "tx_hash": "0x" + "cd" * 32,
        "log_index": 1,
        "market_id": "0x" + "11" * 32,
        "caller": "0x" + "12" * 20,
        "borrower": "0x" + "34" * 20,
        "repaid_assets": 4000 * 10**6,
        "repaid_shares": 3900 * 10**6,
        "seized_assets": 2 * 10**18,
        "bad_debt_assets": 0,
        "bad_debt_shares": 0,
    }]

    # Mock price resolver providing P_coll (WETH) = 2500.0 USD, P_loan (USDG) = 1.0 USD
    class MockPriceResolver:
        def get_price_usd(self, token_addr: str, token_decimals: Optional[int], **kwargs):
            if token_addr.lower() == "0x0bd7d308f8e1639fab988df18a8011f41eacad73":
                return 2500.0, "mock_dex_pool:WETH/USDG"
            elif token_addr.lower() == "0x5fc5360d0400a0fd4f2af552add042d716f1d168":
                return 1.0, "canonical_stablecoin:USDG"
            return None, "UNPRICED"

    res = price_historical_liquidations(
        raw_liquidations=raw_liqs,
        market_map=market_map,
        price_resolver=MockPriceResolver(),
    )

    assert res["total_count"] == 1
    assert res["priced_count"] == 1
    assert res["unpriced_count"] == 0

    ev = res["events"][0]
    assert ev["repaid_tokens"] == 4000.0
    assert ev["seized_tokens"] == 2.0
    assert ev["collateral_price_usd"] == 2500.0
    assert ev["loan_price_usd"] == 1.0

    # Gross profit: 2 WETH * 2500 - 4000 USDG * 1.0 = 5000 - 4000 = 1000 USDG
    assert abs(ev["liquidator_gross_profit_usd"] - 1000.0) < 1e-6
    assert abs(res["total_liquidator_gross_profit_usdg"] - 1000.0) < 1e-6


# ---------------------------------------------------------------------------
# Test 9: Capacity Bucketing and Anti-Fabrication Flagging
# ---------------------------------------------------------------------------
def test_capacity_bucketing_and_degeneration():
    """Tests HF bucketing (<1.0, 1.0-1.02, 1.02-1.05, 1.05-1.10, >1.10) and DEGENERATE isolation."""
    class MockClient:
        def eth_call(self, to: str, data: str, block_ref: str) -> Dict[str, Any]:
            return {"ok": True, "result": "0x" + "00" * 96}

    contracts_cfg = {"protocols": {}, "tokens": {}}
    markets = [{
        "market_id": "0x" + "11" * 32,
        "loanToken": "0x" + "aa" * 20,
        "collateralToken": "0x" + "bb" * 20,
        "oracle": "0x" + "cc" * 20,
        "irm": "0x" + "dd" * 20,
        "lltv": 800000000000000000,
        "status": "PARAMS_DISCOVERED",
    }]
    borrowers = [
        {"market_id": "0x" + "11" * 32, "borrower": "0x" + "01" * 20},
    ]

    client = MockClient()
    res = run_online_position_census(
        markets=markets,
        borrowers=borrowers,
        client=client,
        morpho_address="0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010",
        contracts_cfg=contracts_cfg,
        max_calls=10,
    )

    buckets = res["buckets"]
    assert buckets["degenerate_zero_debt"]["count"] == 1
    assert buckets["degenerate_zero_debt"]["is_degenerate"] is True
    assert "DEGENERATE" in buckets["degenerate_zero_debt"]["verdict"]

    assert buckets["<1.0"]["count"] == 0
    assert buckets["<1.0"]["is_degenerate"] is True


# ---------------------------------------------------------------------------
# Test 10: Budget Truncation & Categorized Call Counts
# ---------------------------------------------------------------------------
def test_budget_exhaustion_truncation_mock():
    """Verifies that exceeding max_calls halts further RPC dispatch and records categorized calls."""
    call_log: List[str] = []

    class MockBudgetExhaustClient:
        def eth_call(self, to: str, data: str, block_ref: str) -> Dict[str, Any]:
            call_log.append(data[:10])
            return {"ok": True, "result": "0x" + "00" * 96}

    contracts_cfg = {"protocols": {}, "tokens": {}}
    markets = [{
        "market_id": "0x" + "22" * 32,
        "status": "PARAMS_UNKNOWN",
    }]
    borrowers = [
        {"market_id": "0x" + "22" * 32, "borrower": f"0x{i:02x}" + "00" * 19}
        for i in range(1, 10)
    ]

    client = MockBudgetExhaustClient()
    max_budget = 3
    res = run_online_position_census(
        markets=markets,
        borrowers=borrowers,
        client=client,
        morpho_address="0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010",
        contracts_cfg=contracts_cfg,
        max_calls=max_budget,
    )

    assert res["status"] == "BUDGET_EXHAUSTED"
    assert res["calls_consumed"] == max_budget
    assert len(call_log) == max_budget
    assert res["budget_truncated_count"] > 0
    assert isinstance(res["calls_by_category"], dict)
    assert sum(res["calls_by_category"].values()) == max_budget
