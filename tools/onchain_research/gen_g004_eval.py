#!/usr/bin/env python3
"""G-004: Staged liquidation and economics evaluation model.
Pure calculation / research model with non-zero unknown components.
"""
from dataclasses import dataclass
from typing import Optional


@dataclass
class LiquidationParams:
    lltv: float  # e.g. 0.915
    repaid_usd: float  # debt to repay
    oracle_collateral_usd: float  # seized collateral at oracle price
    dex_depth_usd: float  # actual available DEX liquidity for collateral
    dex_price_impact_pct: float  # slippage percentage (e.g. 100% if no pool)
    gas_cost_usd: float  # gas fee
    flashloan_fee_pct: float = 0.0  # Morpho flashloan is 0%, external may be >0
    redemption_fee_pct: Optional[float] = None  # OTC/issuer redemption fee
    capital_cost_pct: Optional[float] = None  # time value of capital during redemption


def compute_lif(lltv: float) -> float:
    """Morpho Liquidation Incentive Factor: min(1.15, 1 / (1 - 0.3 * (1 - LLTV)))."""
    denom = 1.0 - 0.3 * (1.0 - lltv)
    if denom <= 0:
        return 1.15
    return min(1.15, 1.0 / denom)


def evaluate_liquidation(p: LiquidationParams) -> dict:
    lif = compute_lif(p.lltv)
    theoretical_bonus_usd = p.repaid_usd * (lif - 1.0)

    # DEX liquidation route
    if p.dex_depth_usd <= 0.0 or p.dex_price_impact_pct >= 1.0:
        realized_dex_sale_usd = 0.0
        dex_slippage_usd = p.oracle_collateral_usd
    else:
        # sell up to dex depth
        sellable = min(p.oracle_collateral_usd, p.dex_depth_usd)
        realized_dex_sale_usd = sellable * (1.0 - p.dex_price_impact_pct)
        dex_slippage_usd = p.oracle_collateral_usd - realized_dex_sale_usd

    flashloan_cost_usd = p.repaid_usd * p.flashloan_fee_pct
    dex_net_profit_usd = (
        realized_dex_sale_usd - p.repaid_usd - p.gas_cost_usd - flashloan_cost_usd
    )

    # OTC/Redemption route (if exit is via protocol/issuer redemption)
    otc_eval = {}
    if p.redemption_fee_pct is not None and p.capital_cost_pct is not None:
        redemption_fee_usd = p.oracle_collateral_usd * p.redemption_fee_pct
        capital_cost_usd = p.repaid_usd * p.capital_cost_pct
        otc_net_profit_usd = (
            p.oracle_collateral_usd
            - redemption_fee_usd
            - capital_cost_usd
            - p.repaid_usd
            - p.gas_cost_usd
            - flashloan_cost_usd
        )
        otc_eval = {
            "redemption_fee_usd": redemption_fee_usd,
            "capital_cost_usd": capital_cost_usd,
            "otc_net_profit_usd": otc_net_profit_usd,
            "is_otc_profitable": otc_net_profit_usd > 0,
        }

    return {
        "lif": lif,
        "theoretical_bonus_usd": theoretical_bonus_usd,
        "realized_dex_sale_usd": realized_dex_sale_usd,
        "dex_slippage_usd": dex_slippage_usd,
        "gas_cost_usd": p.gas_cost_usd,
        "flashloan_cost_usd": flashloan_cost_usd,
        "dex_net_profit_usd": dex_net_profit_usd,
        "is_dex_profitable": dex_net_profit_usd > 0,
        "otc": otc_eval,
    }


if __name__ == "__main__":
    # Test AVLT single position liquidation evaluation
    avlt_params = LiquidationParams(
        lltv=0.915,
        repaid_usd=5.81,
        oracle_collateral_usd=5.96,
        dex_depth_usd=0.0,  # zero DEX depth on HyperEVM
        dex_price_impact_pct=1.0,  # 100% loss if dumped on DEX
        gas_cost_usd=0.03,  # HyperEVM L2 gas
        flashloan_fee_pct=0.0,
        redemption_fee_pct=0.01,  # 1% hypothetical redemption fee
        capital_cost_pct=0.005,  # 0.5% capital cost
    )
    res = evaluate_liquidation(avlt_params)
    print("AVLT DEX evaluation:", res)
