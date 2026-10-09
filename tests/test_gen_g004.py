#!/usr/bin/env python3
"""Tests for G-004 liquidation evaluation module."""
import os
import sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools", "onchain_research"))
from gen_g004_eval import (
    compute_lif,
    evaluate_liquidation,
    evaluate_sensitivity_matrix,
    LiquidationParams,
)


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
    # When DEX depth is 0 and price impact 1.0, DEX route loses repaid amount + gas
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
    assert "UNKNOWN" in res["dex_quote_status"]


def test_evaluate_with_hypothetical_otc_sensitivity():
    # Actual redemption fee and capital cost are UNKNOWN; evaluate sensitivity instead of blanket negative
    cases = [
        {"name": "LowFee", "redemption_fee_pct": 0.005, "capital_cost_pct": 0.002},
        {"name": "MidFee", "redemption_fee_pct": 0.015, "capital_cost_pct": 0.005},
        {"name": "HighFee", "redemption_fee_pct": 0.025, "capital_cost_pct": 0.010},
    ]
    res = evaluate_sensitivity_matrix(0.915, 100.0, 102.62, 0.05, cases)

    # LowFee: 102.62 - (102.62*0.005) - (100*0.002) - 100 - 0.05 = 102.62 - 0.5131 - 0.2 - 100.05 = +1.8569
    assert res[0]["is_profitable"]
    assert round(res[0]["otc_net_profit_usd"], 2) == 1.86

    # MidFee: 102.62 - (102.62*0.015) - (100*0.005) - 100 - 0.05 = 102.62 - 1.5393 - 0.5 - 100.05 = +0.5307
    # Note: flashloan_fee is 0.0 here
    assert res[1]["is_profitable"]
    assert round(res[1]["otc_net_profit_usd"], 2) == 0.53

    # HighFee: 102.62 - (102.62*0.025) - (100*0.010) - 100 - 0.05 = 102.62 - 2.5655 - 1.0 - 100.05 = -0.9955
    assert not res[2]["is_profitable"]
    assert round(res[2]["otc_net_profit_usd"], 2) == -1.00


def test_staged_trade_limitation_and_single_eval():
    p = LiquidationParams(
        lltv=0.915,
        repaid_usd=100.0,
        oracle_collateral_usd=102.62,
        dex_depth_usd=0.0,
        dex_price_impact_pct=1.0,
        gas_cost_usd=0.05,
        flashloan_fee_pct=0.0005,
        hypothetical_redemption_fee_pct=0.015,
        hypothetical_capital_cost_pct=0.005,
    )
    res = evaluate_liquidation(p)
    otc = res["otc"]
    assert otc["status"].startswith("HYPOTHETICAL_SCENARIO")
    # Net profit: 102.62 - 1.5393 - 0.5 - 100 - 0.05 - 0.05 = +0.4807
    assert otc["is_otc_profitable"]
    assert round(otc["otc_net_profit_usd"], 2) == 0.48

