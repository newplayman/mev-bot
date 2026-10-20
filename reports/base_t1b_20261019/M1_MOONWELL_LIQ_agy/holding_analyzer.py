from typing import Dict, Any, Optional

def calculate_holding_duration(liq_block: int, disposal_block: Optional[int], window_end_block: int) -> Dict[str, Any]:
    """
    Calculate holding blocks and hours from liquidation block to disposal block or window end.
    Base block time is 2 seconds per block.
    """
    if disposal_block is not None:
        holding_blocks = max(0, disposal_block - liq_block)
        is_still_holding = False
    else:
        holding_blocks = max(0, window_end_block - liq_block)
        is_still_holding = True

    holding_hours = round(holding_blocks * 2.0 / 3600.0, 4)

    return {
        "holding_blocks": holding_blocks,
        "holding_hours": holding_hours,
        "is_still_holding": is_still_holding,
        "status": "STILL_HOLDING" if is_still_holding else "DISPOSED"
    }

def calculate_capital_exposure(repay_usd: float, holding_hours: float) -> float:
    """
    Calculate capital exposure in USD-hours = repay_usd * holding_hours
    """
    return round(repay_usd * holding_hours, 4)

def calculate_annualized_return(profit_usd: float, repay_usd: float, holding_hours: float) -> Optional[float]:
    """
    Calculate annualized return (APR) for inventory-based liquidations.
    APR = profit_usd / (repay_usd * (holding_hours / 8760.0))
    If holding_hours == 0 (flashloan / same-block), returns None (infinite / not capital-constrained).
    """
    if repay_usd <= 0:
        return 0.0
    if holding_hours <= 0:
        return None # Flashloan / 0 duration
    
    years = holding_hours / 8760.0
    apr = profit_usd / (repay_usd * years)
    return round(apr, 6)
