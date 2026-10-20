from typing import Dict, Any, Optional

def calculate_pnl_entry(
    repay_usd: float,
    seized_usd: float,
    gas_usd: float,
    flash_fee_usd: float,
    exchange_rate_seize: float,
    exchange_rate_redeem: Optional[float],
    holding_hours: float,
    funding_type: str
) -> Dict[str, Any]:
    """
    Calculate PnL metrics for a single liquidation transaction.
    - Actual gross value: if redeemed, seized_usd * (exchange_rate_redeem / exchange_rate_seize)
                          if not redeemed yet, seized_usd based on latest rate.
    - Interest gain: holding period mToken exchange rate growth: (rate_redeem / rate_seize - 1) * seized_usd
    - Net profit = gross_value - repay_usd - gas_usd - flash_fee_usd
    - Capital-hours = repay_usd * holding_hours (if INVENTORY)
    - Annualized return (APR) = net_profit / (repay_usd * (holding_hours / 8760))
    """
    if exchange_rate_redeem and exchange_rate_seize > 0:
        rate_ratio = exchange_rate_redeem / exchange_rate_seize
        interest_gain_usd = max(0.0, (rate_ratio - 1.0) * seized_usd)
        gross_value_usd = seized_usd * rate_ratio
    else:
        interest_gain_usd = 0.0
        gross_value_usd = seized_usd

    net_profit_usd = gross_value_usd - repay_usd - gas_usd - flash_fee_usd

    if funding_type == "INVENTORY" and holding_hours > 0:
        capital_hours = repay_usd * holding_hours
        years = holding_hours / 8760.0
        apr = net_profit_usd / (repay_usd * years) if repay_usd > 0 else 0.0
    else:
        capital_hours = 0.0
        apr = None # Zero capital constraint / flashloan

    return {
        "repay_usd": round(repay_usd, 4),
        "seized_usd": round(seized_usd, 4),
        "gross_value_usd": round(gross_value_usd, 4),
        "interest_gain_usd": round(interest_gain_usd, 4),
        "gas_usd": round(gas_usd, 4),
        "flash_fee_usd": round(flash_fee_usd, 4),
        "net_profit_usd": round(net_profit_usd, 4),
        "funding_type": funding_type,
        "holding_hours": round(holding_hours, 2),
        "capital_hours": round(capital_hours, 2),
        "apr": round(apr, 6) if apr is not None else None
    }
