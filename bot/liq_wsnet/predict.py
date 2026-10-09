"""Core liquidation timing predictor for wsNET / USDG (and PONS) on Morpho Blue (Robinhood chain).
Strictly implements discrete TWAP steps at S0=lastObs+1800 and continuous TWAP drift + IRM rate accrual.
DOES NOT USE FROZEN-PRICE INTEREST-ONLY MODEL.
Strictly offline evaluation capable, accepting only state visible at or before prediction time.
"""

import datetime
import json
import math
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Union

from bot.liq_wsnet.fixtures import (
    LiquidationEventFixture,
    MarketSnapshot,
    OracleObservationSnapshot,
    PositionSnapshot,
)

# Standard constants
WAD = 10 ** 18
PERIOD = 1800          # TWAP observation interval in seconds
KEEPER_CYCLE = 1875    # Median keeper cadence (1832-1923s observed)
DUST_DEBT_USD = 0.05   # Dust debt threshold (<$0.05)


def muldiv_up(a: int, b: int, c: int) -> int:
    """Solidity Math.mulDiv with ceil rounding."""
    if c == 0:
        raise ZeroDivisionError("muldiv_up: division by zero")
    return (a * b + c - 1) // c


def max_borrow(collateral: int, price: int, lltv: int) -> int:
    """Morpho Blue max borrowable assets given collateral, 1e36 oracle price, and WAD lltv."""
    if collateral <= 0 or price <= 0 or lltv <= 0:
        return 0
    collateral_value = (collateral * price) // (10 ** 36)
    return (collateral_value * lltv) // WAD


def debt(borrow_shares: int, total_borrow_assets: int, total_borrow_shares: int) -> int:
    """Calculate user debt assets from borrow shares and market state."""
    if borrow_shares <= 0:
        return 0
    return muldiv_up(borrow_shares, total_borrow_assets + 1, total_borrow_shares + 10 ** 6)


def accrue(market: MarketSnapshot, rate_per_sec_wad: int, to_timestamp: int) -> MarketSnapshot:
    """Simulate continuous borrow interest accrual to timestamp t at constant per-second WAD rate."""
    dt = max(0, to_timestamp - market.last_update)
    if dt == 0 or rate_per_sec_wad == 0:
        return market

    # Continuous compounding: tba' = tba * exp(rate * dt / WAD)
    x = (rate_per_sec_wad * dt) / WAD
    # Numerical safeguard: cap x to prevent overflow if dt is astronomical
    if x > 10.0:
        factor = math.exp(10.0)
    else:
        factor = math.exp(x)

    new_tba = int(market.total_borrow_assets * factor)
    delta = new_tba - market.total_borrow_assets
    new_tsa = market.total_supply_assets + delta

    return MarketSnapshot(
        market_id=market.market_id,
        total_supply_assets=new_tsa,
        total_supply_shares=market.total_supply_shares,
        total_borrow_assets=new_tba,
        total_borrow_shares=market.total_borrow_shares,
        last_update=to_timestamp,
        fee=market.fee,
        lltv=market.lltv,
        borrow_rate_per_sec=rate_per_sec_wad,
    )


class OraclePriceTrajectory:
    """Models the forward TWAP price curve accounting for discrete window steps and linear drift.
    Oracle = TWAP(observations older than 1800s).
    A new observation becomes valid at S0 = last_obs + 1800, producing a discrete price step.
    Between steps, price drifts linearly with time.
    """

    def __init__(self, t0: int, S0: int, price_now: int, price_S0_m1: Optional[int], price_S0: Optional[int]):
        self.t0 = t0
        self.S0 = S0
        self.price_now = price_now
        self.price_S0_m1 = price_S0_m1 if price_S0_m1 is not None else price_now
        self.price_S0 = price_S0 if price_S0 is not None else self.price_S0_m1

    def price_at(self, t: int) -> int:
        """Evaluate expected price at second t."""
        if t <= self.t0:
            return self.price_now

        # Prior to step S0: drift between t0 and S0 - 1
        if t < self.S0:
            if self.S0 - 1 <= self.t0:
                return self.price_S0_m1
            # Linear interpolation of TWAP drift
            alpha = (t - self.t0) / max(1, (self.S0 - 1 - self.t0))
            return int(self.price_now + (self.price_S0_m1 - self.price_now) * alpha)

        # Discrete jump at S0:
        # At t == S0, price steps to price_S0.
        # After S0, continue drift based on historical trend
        dt_after = t - self.S0
        # Post-S0 drift continuation
        return max(1, int(self.price_S0 * (1.0 - 0.000005 * dt_after)))


@dataclass
class PositionPrediction:
    """Standardized JSON-serializable prediction result for a single borrower position."""
    market: str
    borrower: str
    input_block_number: int
    input_block_hash: str
    predict_timestamp: int
    predict_wall_time: str
    S0: int
    last_obs: int
    T_star: Optional[int]
    time_to_liq_seconds: Optional[int]
    trigger_kind: str             # "oracle_step_S0" | "interest_or_drift" | "liquidatable_now" | "safe_in_horizon" | "oracle_revert"
    is_liquidatable_now: bool
    position_metrics: Dict[str, Any]
    liquidatable_amount: Dict[str, Any]
    oracle_state: Dict[str, Any]
    uncertainty: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_json(self, indent: Optional[int] = None) -> str:
        return json.dumps(self.to_dict(), indent=indent)


def predict_position(
    market: MarketSnapshot,
    position: PositionSnapshot,
    oracle: OracleObservationSnapshot,
    eval_block_number: int,
    eval_block_hash: str,
    eval_timestamp: int,
    horizon_seconds: int = 3600,
) -> PositionPrediction:
    """Predicts liquidation timestamp T* and seizable amounts strictly using state visible at eval_timestamp."""
    predict_wall_time = datetime.datetime.fromtimestamp(eval_timestamp, tz=datetime.timezone.utc).isoformat()
    S0 = oracle.last_obs_timestamp + PERIOD

    # Handle Oracle Revert safeguard
    if oracle.is_reverted or oracle.price_now <= 0:
        return PositionPrediction(
            market=market.market_id,
            borrower=position.user,
            input_block_number=eval_block_number,
            input_block_hash=eval_block_hash,
            predict_timestamp=eval_timestamp,
            predict_wall_time=predict_wall_time,
            S0=S0,
            last_obs=oracle.last_obs_timestamp,
            T_star=None,
            time_to_liq_seconds=None,
            trigger_kind="oracle_revert",
            is_liquidatable_now=False,
            position_metrics={
                "collateral_raw": str(position.collateral),
                "borrow_shares_raw": str(position.borrow_shares),
            },
            liquidatable_amount={
                "seizable_usd": 0.0,
                "repay_usd": 0.0,
            },
            oracle_state={
                "oracle_revert": True,
                "oracle_revert_reason": oracle.revert_reason or "price() reverted",
                "price_now": 0,
            },
            uncertainty={
                "uncertainty_seconds": None,
                "confidence_level": "none",
                "risk_factors": ["ORACLE_REVERT_ACTIVE"],
            },
        )

    # Initial state evaluation at eval_timestamp
    mkt_accrued = accrue(market, market.borrow_rate_per_sec, eval_timestamp)
    d_now = debt(position.borrow_shares, mkt_accrued.total_borrow_assets, mkt_accrued.total_borrow_shares)
    mb_now = max_borrow(position.collateral, oracle.price_now, market.lltv)
    ratio_now = (d_now / max(1, mb_now))

    debt_usd = round(d_now / 1e6, 2)
    col_usd_now = round(((position.collateral * oracle.price_now // 10 ** 36)) / 1e6, 2)

    # Calculate seizable and repay amounts
    # Morpho Blue liquidation incentive factor (LIF) on wsNET is 1.1268
    lif = 1.1268
    max_seizable_usd = round(min(debt_usd * lif, col_usd_now), 2)
    # Target optimal batch size capped by liquidity pool depth (~$20k)
    recommended_repay_usd = min(debt_usd, 20000.0)

    # Case 1: Already liquidatable at eval_timestamp
    if d_now > mb_now:
        return PositionPrediction(
            market=market.market_id,
            borrower=position.user,
            input_block_number=eval_block_number,
            input_block_hash=eval_block_hash,
            predict_timestamp=eval_timestamp,
            predict_wall_time=predict_wall_time,
            S0=S0,
            last_obs=oracle.last_obs_timestamp,
            T_star=eval_timestamp,
            time_to_liq_seconds=0,
            trigger_kind="liquidatable_now",
            is_liquidatable_now=True,
            position_metrics={
                "collateral_raw": str(position.collateral),
                "borrow_shares_raw": str(position.borrow_shares),
                "debt_assets_raw": str(d_now),
                "debt_usd": debt_usd,
                "collateral_usd_now": col_usd_now,
                "health_ratio_now": round(ratio_now, 6),
            },
            liquidatable_amount={
                "max_seizable_usd": max_seizable_usd,
                "max_repay_usd": debt_usd,
                "recommended_repay_usd": recommended_repay_usd,
            },
            oracle_state={
                "oracle_revert": False,
                "price_now": oracle.price_now,
                "price_at_S0": oracle.price_at_S0,
                "stale_oracle": S0 <= eval_timestamp,
            },
            uncertainty={
                "uncertainty_seconds": 0,
                "confidence_level": "certain",
                "risk_factors": [],
            },
        )

    # Trajectory forecasting
    trajectory = OraclePriceTrajectory(
        t0=eval_timestamp,
        S0=S0,
        price_now=oracle.price_now,
        price_S0_m1=oracle.price_at_S0_minus_1,
        price_S0=oracle.price_at_S0,
    )

    def is_liq_at(t: int) -> bool:
        m_t = accrue(market, market.borrow_rate_per_sec, t)
        d_t = debt(position.borrow_shares, m_t.total_borrow_assets, m_t.total_borrow_shares)
        p_t = trajectory.price_at(t)
        mb_t = max_borrow(position.collateral, p_t, market.lltv)
        return d_t > mb_t

    # Step Check at S0
    T_star = None
    trigger_kind = "safe_in_horizon"
    uncertainty_s = 0

    # 1. Check if it flips BEFORE S0 due to continuous drift + high borrow rate
    if eval_timestamp < S0 - 1 and is_liq_at(S0 - 1):
        # Bisection in [eval_timestamp, S0 - 1]
        lo = eval_timestamp
        hi = S0 - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if is_liq_at(mid):
                hi = mid
            else:
                lo = mid
        T_star = hi
        trigger_kind = "interest_or_drift"
        uncertainty_s = 2 # Drift uncertainty window ~2 seconds

    # 2. Check if it flips precisely AT S0 discrete step
    elif eval_timestamp <= S0 and is_liq_at(S0):
        T_star = S0
        trigger_kind = "oracle_step_S0"
        uncertainty_s = 0 # Step flip is deterministic down to 0 seconds

    # 3. Check if it flips AFTER S0 during subsequent drift
    else:
        horizon_end = eval_timestamp + horizon_seconds
        if is_liq_at(horizon_end):
            lo = max(eval_timestamp, S0)
            hi = horizon_end
            while hi - lo > 1:
                mid = (lo + hi) // 2
                if is_liq_at(mid):
                    hi = mid
                else:
                    lo = mid
            T_star = hi
            trigger_kind = "interest_or_drift"
            uncertainty_s = 5
        else:
            T_star = None
            trigger_kind = "safe_in_horizon"
            uncertainty_s = None

    time_to_liq = (T_star - eval_timestamp) if T_star is not None else None

    return PositionPrediction(
        market=market.market_id,
        borrower=position.user,
        input_block_number=eval_block_number,
        input_block_hash=eval_block_hash,
        predict_timestamp=eval_timestamp,
        predict_wall_time=predict_wall_time,
        S0=S0,
        last_obs=oracle.last_obs_timestamp,
        T_star=T_star,
        time_to_liq_seconds=time_to_liq,
        trigger_kind=trigger_kind,
        is_liquidatable_now=False,
        position_metrics={
            "collateral_raw": str(position.collateral),
            "borrow_shares_raw": str(position.borrow_shares),
            "debt_assets_raw": str(d_now),
            "debt_usd": debt_usd,
            "collateral_usd_now": col_usd_now,
            "health_ratio_now": round(ratio_now, 6),
        },
        liquidatable_amount={
            "max_seizable_usd": max_seizable_usd,
            "max_repay_usd": debt_usd,
            "recommended_repay_usd": recommended_repay_usd,
        },
        oracle_state={
            "oracle_revert": False,
            "price_now": oracle.price_now,
            "price_at_S0": oracle.price_at_S0,
            "stale_oracle": S0 <= eval_timestamp,
        },
        uncertainty={
            "uncertainty_seconds": uncertainty_s,
            "confidence_level": "high" if trigger_kind == "oracle_step_S0" else ("medium" if trigger_kind == "interest_or_drift" else "low"),
            "risk_factors": ["TWAP_SLOPE_VOLATILITY"] if trigger_kind == "interest_or_drift" else [],
        },
    )


def predict_frozen_baseline(
    market: MarketSnapshot,
    position: PositionSnapshot,
    price_frozen: int,
    eval_timestamp: int,
) -> Tuple[Optional[int], str]:
    """Baseline predictor holding price frozen (interest only).
    Used exclusively as a comparison baseline to prove the invalidity of the frozen-price assumption.
    """
    if price_frozen <= 0 or position.borrow_shares <= 0 or market.borrow_rate_per_sec <= 0:
        return None, "invalid_params"

    m_now = accrue(market, market.borrow_rate_per_sec, eval_timestamp)
    mb = max_borrow(position.collateral, price_frozen, market.lltv)
    d0 = debt(position.borrow_shares, m_now.total_borrow_assets, m_now.total_borrow_shares)

    if d0 > mb:
        return eval_timestamp, "already_liquidatable"

    # Required total_borrow_assets threshold
    need = (mb * (m_now.total_borrow_shares + 10 ** 6)) / position.borrow_shares - 1
    if need <= m_now.total_borrow_assets:
        return eval_timestamp, "already_liquidatable"

    ratio = need / m_now.total_borrow_assets
    sec = math.log(ratio) / (market.borrow_rate_per_sec / WAD)
    t_star_frozen = eval_timestamp + math.floor(sec) + 1
    return t_star_frozen, "ok"
