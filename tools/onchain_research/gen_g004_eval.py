#!/usr/bin/env python3
"""G-004: Staged liquidation and economics evaluation model.
Pure calculation / research model with non-zero unknown components.
Removes invented real-world fee conclusions; provides hypothetical sensitivity cases.
"""
from dataclasses import dataclass
from typing import Dict, List, Optional


@dataclass
class LiquidationParams:
    lltv: float  # e.g. 0.915
    repaid_usd: float  # debt to repay
    oracle_collateral_usd: float  # seized collateral at oracle price
    dex_depth_usd: float  # inspected DEX liquidity for collateral (if any)
    dex_price_impact_pct: float  # estimated slippage percentage (e.g. 1.0 if no inspected pool)
    gas_cost_usd: float  # estimated gas fee
    flashloan_fee_pct: float = 0.0  # Morpho flashloan is 0%, external may be >0
    hypothetical_redemption_fee_pct: Optional[float] = None  # HYPOTHETICAL ONLY; actual UNKNOWN
    hypothetical_capital_cost_pct: Optional[float] = None  # HYPOTHETICAL ONLY; actual UNKNOWN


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
    # NOTE: DEX depth number does NOT automatically equal maximum total proceeds for staged multiple trades.
    # Without an actual executable orderbook or AMM curve quote, realized proceeds remain an estimate.
    if p.dex_depth_usd <= 0.0 or p.dex_price_impact_pct >= 1.0:
        realized_dex_sale_usd = 0.0
        dex_slippage_usd = p.oracle_collateral_usd
    else:
        sellable = min(p.oracle_collateral_usd, p.dex_depth_usd)
        realized_dex_sale_usd = sellable * (1.0 - p.dex_price_impact_pct)
        dex_slippage_usd = p.oracle_collateral_usd - realized_dex_sale_usd

    flashloan_cost_usd = p.repaid_usd * p.flashloan_fee_pct
    dex_net_profit_usd = (
        realized_dex_sale_usd - p.repaid_usd - p.gas_cost_usd - flashloan_cost_usd
    )

    # Hypothetical OTC/Redemption route evaluation
    otc_eval = {}
    if (
        p.hypothetical_redemption_fee_pct is not None
        and p.hypothetical_capital_cost_pct is not None
    ):
        redemption_fee_usd = p.oracle_collateral_usd * p.hypothetical_redemption_fee_pct
        capital_cost_usd = p.repaid_usd * p.hypothetical_capital_cost_pct
        otc_net_profit_usd = (
            p.oracle_collateral_usd
            - redemption_fee_usd
            - capital_cost_usd
            - p.repaid_usd
            - p.gas_cost_usd
            - flashloan_cost_usd
        )
        otc_eval = {
            "status": "HYPOTHETICAL_SCENARIO (actual fees/quotes UNKNOWN)",
            "hypothetical_redemption_fee_pct": p.hypothetical_redemption_fee_pct,
            "hypothetical_capital_cost_pct": p.hypothetical_capital_cost_pct,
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
        "dex_quote_status": "ESTIMATE (executable multi-staged depth UNKNOWN)",
        "otc": otc_eval,
    }


def evaluate_sensitivity_matrix(
    lltv: float,
    repaid_usd: float,
    oracle_collateral_usd: float,
    gas_cost_usd: float,
    cases: List[Dict[str, float]],
) -> List[dict]:
    """Evaluates multiple hypothetical scenarios instead of asserting blanket negative conclusions."""
    results = []
    for c in cases:
        p = LiquidationParams(
            lltv=lltv,
            repaid_usd=repaid_usd,
            oracle_collateral_usd=oracle_collateral_usd,
            dex_depth_usd=0.0,
            dex_price_impact_pct=1.0,
            gas_cost_usd=gas_cost_usd,
            flashloan_fee_pct=c.get("flashloan_fee_pct", 0.0),
            hypothetical_redemption_fee_pct=c["redemption_fee_pct"],
            hypothetical_capital_cost_pct=c["capital_cost_pct"],
        )
        eval_res = evaluate_liquidation(p)
        results.append({
            "case_name": c.get("name", "unnamed"),
            "redemption_fee_pct": c["redemption_fee_pct"],
            "capital_cost_pct": c["capital_cost_pct"],
            "otc_net_profit_usd": eval_res["otc"]["otc_net_profit_usd"],
            "is_profitable": eval_res["otc"]["is_otc_profitable"],
        })
    return results


if __name__ == "__main__":
    # Sensitivity cases for LLTV 91.5% with theoretical collateral 102.62 against 100 debt
    test_cases = [
        {"name": "LowFee_Case", "redemption_fee_pct": 0.005, "capital_cost_pct": 0.002},
        {"name": "MidFee_Case", "redemption_fee_pct": 0.015, "capital_cost_pct": 0.005},
        {"name": "HighFee_Case", "redemption_fee_pct": 0.025, "capital_cost_pct": 0.010},
    ]
    sens = evaluate_sensitivity_matrix(0.915, 100.0, 102.62, 0.05, test_cases)
    print("Sensitivity matrix results:")
    for s in sens:
        print(f"  {s['case_name']:<14}: fee={s['redemption_fee_pct']:.1%}, cap={s['capital_cost_pct']:.1%} => profit=${s['otc_net_profit_usd']:+.4f} (profitable={s['is_profitable']})")

