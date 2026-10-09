#!/usr/bin/env python3
"""Tests for G-004 liquidation evaluation module."""
import pytest
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools", "onchain_research"))
from gen_g004_eval import compute_lif, evaluate_liquidation, LiquidationParams

def test_compute_lif():
    # LLTV = 0.915 => 1 / (1 - 0.3 * (1 - 0.915)) = 1 / (1 - 0.0255) = 1 / 0.9745 ≈ 1.026167
    lif_915 = compute_lif(0.915)
    assert round(lif_915, 4) == 1.0262

    # LLTV = 0.625 => 1 / (1 - 0.3 * (1 - 0.625)) = 1 / (1 - 0.1125) = 1 / 0.8875 ≈ 1.12676
    lif_625 = compute_lif(0.625)
    assert round(lif_625, 4) == 1.1268

    # LLTV = 0.0 => capped at 1.15
    lif_0 = compute_lif(0.0)
    assert lif_0 == 1.15

def test_evaluate_zero_dex_depth():
    # When DEX depth is 0, net profit on DEX must be negative (loss of repaid amount + gas)
    p = LiquidationParams(
        lltv=0.915,
        repaid_usd=100.0,
        oracle_collateral_usd=102.62,
        dex_depth_usd=0.0,
        dex_price_impact_pct=1.0,
        gas_cost_usd=0.05,
        flashloan_fee_pct=0.0,
    )
    res = evaluate_liquidation(p)
    assert not res["is_dex_profitable"]
    assert res["dex_net_profit_usd"] == -100.05
    assert res["realized_dex_sale_usd"] == 0.0
    assert res["theoretical_bonus_usd"] > 0.0

def test_evaluate_with_otc():
    # Even if theoretical bonus is +$2.62, fees and capital cost reduce it
    p = LiquidationParams(
        lltv=0.915,
        repaid_usd=100.0,
        oracle_collateral_usd=102.62,
        dex_depth_usd=0.0,
        dex_price_impact_pct=1.0,
        gas_cost_usd=0.05,
        flashloan_fee_pct=0.0005,  # 0.05%
        redemption_fee_pct=0.015,  # 1.5% fee
        capital_cost_pct=0.005,    # 0.5% capital cost
    )
    res = evaluate_liquidation(p)
    otc = res["otc"]
    # Net profit: 102.62 - (102.62*0.015) - 0.5 - 100 - 0.05 - 0.05
    # = 102.62 - 1.5393 - 0.5 - 100 - 0.1 = 0.4807
    assert otc["is_otc_profitable"]
    assert round(otc["otc_net_profit_usd"], 2) == 0.48
