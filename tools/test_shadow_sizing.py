#!/usr/bin/env python3
"""
tools/test_shadow_sizing.py -- zero-network unit tests for
tools/shadow/sizing.py's USD net-profit conversion + flashloan-cap check.
Uses synthetic QuoteResult objects only -- no eth_call, no file I/O.
"""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import USDG_ADDR, WETH_ADDR
from tools.shadow.quote import QuoteResult
from tools.shadow.sizing import compute_net_profit_usd, default_flashloan_caps_wei


def test_net_profit_usd_stable_quote_asset():
    quote = QuoteResult(
        ok=True, reason="OK", size_quote_units=1000 * 10**6, direction=0,
        gross_profit_quote_units=10 * 10**6,  # 10 USDG gross
        tok_quote=USDG_ADDR, tok_base="0xbase", tok_quote_decimals=6,
    )
    result = compute_net_profit_usd(
        quote=quote, eth_price_usd=None, base_fee_wei=1_000_000_000,  # base fee irrelevant if eth_price None... see below
        flashloan_cap_wei_by_asset=default_flashloan_caps_wei(),
    )
    # eth_price_usd is required to price GAS even for a USD-stable quote asset.
    assert not result.ok
    assert "MISSING_ETH_PRICE" in result.reason


def test_net_profit_usd_stable_quote_asset_with_eth_price():
    quote = QuoteResult(
        ok=True, reason="OK", size_quote_units=1000 * 10**6, direction=0,
        gross_profit_quote_units=10 * 10**6,  # 10 USDG gross
        tok_quote=USDG_ADDR, tok_base="0xbase", tok_quote_decimals=6,
    )
    base_fee_wei = 1_000_000_000  # 1 gwei
    eth_price = 2500.0
    result = compute_net_profit_usd(
        quote=quote, eth_price_usd=eth_price, base_fee_wei=base_fee_wei,
        flashloan_cap_wei_by_asset=default_flashloan_caps_wei(),
    )
    assert result.ok
    assert abs(result.gross_profit_usd - 10.0) < 1e-9
    expected_gas_cost = (474834 * base_fee_wei / 1e18) * eth_price
    assert abs(result.gas_cost_usd - expected_gas_cost) < 1e-6
    assert abs(result.net_profit_usd - (10.0 - expected_gas_cost)) < 1e-6
    assert result.size_asset == "USDG"
    assert result.within_flashloan_cap


def test_net_profit_weth_quote_asset_uses_eth_price_for_gross():
    quote = QuoteResult(
        ok=True, reason="OK", size_quote_units=1 * 10**18, direction=0,
        gross_profit_quote_units=int(0.01 * 10**18),  # 0.01 WETH gross
        tok_quote=WETH_ADDR, tok_base="0xbase", tok_quote_decimals=18,
    )
    eth_price = 2500.0
    result = compute_net_profit_usd(
        quote=quote, eth_price_usd=eth_price, base_fee_wei=1_000_000_000,
        flashloan_cap_wei_by_asset=default_flashloan_caps_wei(),
    )
    assert result.ok
    assert abs(result.gross_profit_usd - (0.01 * eth_price)) < 1e-6
    assert result.size_asset == "WETH"


def test_flashloan_cap_violation_is_flagged_not_silently_dropped():
    quote = QuoteResult(
        ok=True, reason="OK", size_quote_units=100 * 10**18, direction=0,  # 100 WETH >> ~19 WETH cap
        gross_profit_quote_units=int(0.01 * 10**18),
        tok_quote=WETH_ADDR, tok_base="0xbase", tok_quote_decimals=18,
    )
    result = compute_net_profit_usd(
        quote=quote, eth_price_usd=2500.0, base_fee_wei=1_000_000_000,
        flashloan_cap_wei_by_asset=default_flashloan_caps_wei(),
    )
    assert result.ok  # this module reports the cap breach; it does not itself resize the trade
    assert not result.within_flashloan_cap


def test_quote_not_ok_propagates_reason():
    quote = QuoteResult(ok=False, reason="QUOTER_REVERT_OR_ZERO_SIZE")
    result = compute_net_profit_usd(
        quote=quote, eth_price_usd=2500.0, base_fee_wei=1_000_000_000,
        flashloan_cap_wei_by_asset=default_flashloan_caps_wei(),
    )
    assert not result.ok
    assert "QUOTE_NOT_OK" in result.reason
