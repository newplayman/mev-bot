"""Core liquidation timing predictor for wsNET / USDG (and PONS) on Morpho Blue (Robinhood chain).
Strictly implements discrete TWAP steps at S0 = lastObs + 1800 and visible observation-based TWAP math.
STRICTLY PROHIBITS FABRICATED DRIFT SLOPES (-0.000005) OR FROZEN-PRICE MODELS.
Uses Morpho Blue pure integer Taylor compounding interest (wTaylorCompounded), no float exp.
Provides full compatibility with T8 top[] schema expected by the timer.
"""

from __future__ import annotations

import datetime
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Union

# Standard constants
WAD: int = 10 ** 18
PERIOD: int = 1800          # TWAP observation interval in seconds
KEEPER_CYCLE: int = 1875    # Median keeper cadence (observed 1832-1923s)
DUST_DEBT_USD: float = 0.05 # Dust debt threshold (<$0.05)


def muldiv_up(a: int, b: int, c: int) -> int:
    """Solidity Math.mulDiv with ceil rounding."""
    if c == 0:
        raise ZeroDivisionError("muldiv_up: division by zero")
    return (a * b + c - 1) // c


def w_mul_down(x: int, y: int) -> int:
    """Solidity WAD multiplication with floor rounding: (x * y) / 1e18."""
    return (x * y) // WAD


def w_taylor_compounded(rate_per_sec_wad: int, elapsed_seconds: int) -> int:
    """Morpho Blue MathLib.wTaylorCompounded pure integer 3rd-order Taylor expansion:
    Calculates e^(rate * dt) - 1 in WAD:
    x = rate * dt
    return x + (x^2 / 2*WAD) + (x^3 / 6*WAD^2)
    Zero float approximations used.
    """
    if rate_per_sec_wad <= 0 or elapsed_seconds <= 0:
        return 0
    x = rate_per_sec_wad * elapsed_seconds
    x2 = w_mul_down(x, x)
    x3 = w_mul_down(x2, x)
    return x + (x2 // 2) + (x3 // 6)


def max_borrow(collateral: int, price: int, lltv: int) -> int:
    """Morpho Blue max borrowable assets given collateral, 1e36 oracle price, and WAD lltv."""
    if collateral <= 0 or price <= 0 or lltv <= 0:
        return 0
    collateral_value = (collateral * price) // (10 ** 36)
    return (collateral_value * lltv) // WAD


def debt(borrow_shares: int, total_borrow_assets: int, total_borrow_shares: int) -> int:
    """Calculate user debt assets from borrow shares and market state using ceil division."""
    if borrow_shares <= 0:
        return 0
    return muldiv_up(borrow_shares, total_borrow_assets + 1, total_borrow_shares + 10 ** 6)


@dataclass
class MarketSnapshot:
    """Morpho Blue market state at a given block."""
    market_id: str
    total_supply_assets: int
    total_supply_shares: int
    total_borrow_assets: int
    total_borrow_shares: int
    last_update: int
    fee: int
    lltv: int
    borrow_rate_per_sec: int  # in WAD (1e18)
    loan_token: str = "0x0000000000000000000000000000000000000000"
    collateral_token: str = "0x0000000000000000000000000000000000000000"


@dataclass
class PositionSnapshot:
    """Morpho Blue user position state at a given block."""
    user: str
    supply_shares: int
    borrow_shares: int
    collateral: int


@dataclass
class OracleObservationSnapshot:
    """Oracle state and TWAP curve points."""
    oracle_address: str
    last_obs_timestamp: int
    price_now: int                  # Price at current block evaluation timestamp
    price_at_S0_minus_1: Optional[int] = None
    price_at_S0: Optional[int] = None          # Price immediately after window step at S0
    future_points: List[Tuple[int, int]] = field(default_factory=list) # Additional verified (timestamp, price) points
    is_reverted: bool = False
    revert_reason: Optional[str] = None


def accrue_morpho(market: MarketSnapshot, rate_per_sec_wad: int, to_timestamp: int) -> MarketSnapshot:
    """Simulate borrow interest accrual to timestamp t using pure integer Morpho Taylor compound.
    fee == 0 standard for target pair, but handles fee if present.
    """
    dt = max(0, to_timestamp - market.last_update)
    if dt == 0 or rate_per_sec_wad == 0:
        return market

    interest_factor = w_taylor_compounded(rate_per_sec_wad, dt)
    interest_amount = w_mul_down(market.total_borrow_assets, interest_factor)

    new_tba = market.total_borrow_assets + interest_amount
    new_tbs = market.total_borrow_shares
    new_tsa = market.total_supply_assets + interest_amount
    new_tss = market.total_supply_shares

    if market.fee > 0 and market.total_supply_assets > 0:
        fee_amount = w_mul_down(interest_amount, market.fee)
        fee_shares = (fee_amount * market.total_supply_shares) // market.total_supply_assets
        new_tss += fee_shares

    return MarketSnapshot(
        market_id=market.market_id,
        total_supply_assets=new_tsa,
        total_supply_shares=new_tss,
        total_borrow_assets=new_tba,
        total_borrow_shares=new_tbs,
        last_update=to_timestamp,
        fee=market.fee,
        lltv=market.lltv,
        borrow_rate_per_sec=rate_per_sec_wad,
        loan_token=market.loan_token,
        collateral_token=market.collateral_token,
    )


class OraclePriceTrajectory:
    """Piecewise-linear TWAP price curve constructed strictly from verified observation points.
    Matches t8_shadow.py / t8_q2b_rev.py TWAP interpolation.
    NEVER FABRICATES UNVERIFIED LINEAR DRIFT (-0.000005) OR CONSTANT DECLINE SLOPES.
    """

    def __init__(
        self,
        t0: int,
        S0: int,
        price_now: Optional[int],
        price_S0_m1: Optional[int] = None,
        price_S0: Optional[int] = None,
        additional_points: Optional[List[Tuple[int, int]]] = None,
    ):
        self.t0 = t0
        self.S0 = S0
        self.is_valid = (price_now is not None and price_now > 0)
        
        pts: List[Tuple[int, int]] = []
        if self.is_valid:
            pts.append((t0, price_now))
            if price_S0_m1 is not None and S0 - 1 > t0:
                pts.append((S0 - 1, price_S0_m1))
            if price_S0 is not None and S0 >= t0:
                pts.append((S0, price_S0))
            if additional_points:
                for pt_t, pt_p in additional_points:
                    if pt_t > t0 and pt_p is not None and pt_p > 0:
                        pts.append((pt_t, pt_p))
        
        # Sort points by timestamp and eliminate duplicates
        sorted_dict = dict(sorted(pts, key=lambda x: x[0]))
        self.curve: List[Tuple[int, int]] = sorted(sorted_dict.items(), key=lambda x: x[0])

    def price_at(self, t: int) -> Optional[int]:
        """Evaluate TWAP price at second t using observation piecewise linear interpolation.
        If t is beyond the last verified observation point, returns the last verified boundary price.
        If oracle was reverted, returns None.
        """
        if not self.is_valid or not self.curve:
            return None

        if t <= self.curve[0][0]:
            return self.curve[0][1]

        # Search for interval [ta, tb]
        for i in range(len(self.curve) - 1):
            ta, pa = self.curve[i]
            tb, pb = self.curve[i + 1]
            if ta <= t <= tb:
                if tb == ta:
                    return pa
                return pa + (pb - pa) * (t - ta) // (tb - ta)

        # Beyond last verified point: boundary holding, strictly no made-up negative drift slope
        return self.curve[-1][1]


@dataclass
class PositionPrediction:
    """Standardized prediction result for a single borrower position."""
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
    trigger_kind: str             # "oracle_step_S0" | "interest_tick" | "liquidatable_now" | "safe_in_horizon" | "oracle_revert" | "NO_PREDICTION"
    is_liquidatable_now: bool
    position_metrics: Dict[str, Any]
    liquidatable_amount: Dict[str, Any]
    oracle_state: Dict[str, Any]
    uncertainty: Dict[str, Any]
    rate_source: str = "Morpho.borrowRateView"
    assumptions: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_json(self, indent: Optional[int] = None) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    def to_t8_top_entry(self) -> Dict[str, Any]:
        """Format as an individual entry in the T8 top[] array."""
        return {
            "u": self.borrower.lower(),
            "ratio_now": self.position_metrics.get("health_ratio_now", 0.0),
            "debt_usd": self.position_metrics.get("debt_usd", 0.0),
            "T": self.T_star,
            "kind": self.trigger_kind,
            "repay_assets": self.liquidatable_amount.get("repay_assets_raw", 0),
            "seize_assets": self.liquidatable_amount.get("seize_assets_raw", 0),
            "loan_asset": self.liquidatable_amount.get("loan_asset"),
            "collateral_asset": self.liquidatable_amount.get("collateral_asset"),
        }


def format_t8_predictions_row(
    market_id: str,
    predictions: List[PositionPrediction],
    eval_timestamp: int,
    eval_block_number: int,
    rate_apr: float,
    S0: int,
    last_obs: int,
    oracle_revert_now: bool = False,
) -> Dict[str, Any]:
    """Generates a row compliant with T8 predictions.jsonl schema consumed by timer.py."""
    if oracle_revert_now:
        return {
            "t": eval_timestamp,
            "block": eval_block_number,
            "ts": eval_timestamp,
            "market": market_id,
            "S0": S0,
            "last_obs": last_obs,
            "oracle_revert_now": True,
            "rate_apr": rate_apr,
            "top": [],
        }

    # Sort top positions by health ratio descending (closest to or beyond liquidation first)
    top_entries = [p.to_t8_top_entry() for p in predictions if p.trigger_kind != "oracle_revert"]
    top_entries.sort(key=lambda x: -x["ratio_now"])

    return {
        "t": eval_timestamp,
        "block": eval_block_number,
        "ts": eval_timestamp,
        "market": market_id,
        "S0": S0,
        "last_obs": last_obs,
        "oracle_revert_now": False,
        "rate_apr": rate_apr,
        "top": top_entries,
    }


def predict_position(
    market: MarketSnapshot,
    position: PositionSnapshot,
    oracle: OracleObservationSnapshot,
    eval_block_number: int,
    eval_block_hash: str,
    eval_timestamp: int,
    horizon_seconds: int = 3600,
) -> PositionPrediction:
    """Predicts liquidation timestamp T* and seizable amounts strictly using state visible at eval_timestamp.
    - Pure integer Morpho compounding interest.
    - True observation-based TWAP without artificial negative drift slopes.
    - Reverts map strictly to NO_PREDICTION / oracle_revert.
    """
    predict_wall_time = datetime.datetime.fromtimestamp(eval_timestamp, tz=datetime.timezone.utc).isoformat()
    S0 = oracle.last_obs_timestamp + PERIOD

    assumptions = [
        "MORPHO_TAYLOR_INTEREST_EXACT_INTEGER",
        "NO_SYNTHETIC_LINEAR_DRIFT_APPLIED",
        "UNMODIFIED_POSITION_IN_HORIZON",
    ]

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
                "seize_assets_raw": 0,
                "repay_assets_raw": 0,
                "loan_asset": market.loan_token,
                "collateral_asset": market.collateral_token,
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
            assumptions=["ORACLE_REVERT_PROHIBITS_PREDICTION"],
        )

    # Initial state evaluation at eval_timestamp
    mkt_accrued = accrue_morpho(market, market.borrow_rate_per_sec, eval_timestamp)
    d_now = debt(position.borrow_shares, mkt_accrued.total_borrow_assets, mkt_accrued.total_borrow_shares)
    mb_now = max_borrow(position.collateral, oracle.price_now, market.lltv)
    ratio_now = (d_now / max(1, mb_now))

    debt_usd = round(d_now / 1e6, 2)
    col_usd_now = round(((position.collateral * oracle.price_now // 10 ** 36)) / 1e6, 2)

    # Calculate seizable and repay amounts in true assets
    # Morpho Blue liquidation incentive factor (LIF) on wsNET LLTV=0.625 is 1 / (1 - 0.625 * (1 - 0.625) / ...) = ~1.1268
    # max_seizable = min(collateral, (debt * 1e36 // price) * lif)
    seize_assets_raw = min(position.collateral, (d_now * 10 ** 36 // oracle.price_now) * 11268 // 10000)
    repay_assets_raw = d_now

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
                "seize_assets_raw": seize_assets_raw,
                "repay_assets_raw": repay_assets_raw,
                "loan_asset": market.loan_token,
                "collateral_asset": market.collateral_token,
                "recommended_repay_assets": repay_assets_raw,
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
            assumptions=assumptions + ["ALREADY_LIQUIDATABLE_AT_EVAL_TIME"],
        )

    # Trajectory forecasting strictly from observation points
    trajectory = OraclePriceTrajectory(
        t0=eval_timestamp,
        S0=S0,
        price_now=oracle.price_now,
        price_S0_m1=oracle.price_at_S0_minus_1,
        price_S0=oracle.price_at_S0,
        additional_points=oracle.future_points,
    )

    def is_liq_at(t: int) -> Tuple[bool, Optional[int]]:
        m_t = accrue_morpho(market, market.borrow_rate_per_sec, t)
        d_t = debt(position.borrow_shares, m_t.total_borrow_assets, m_t.total_borrow_shares)
        p_t = trajectory.price_at(t)
        if p_t is None:
            return False, None
        mb_t = max_borrow(position.collateral, p_t, market.lltv)
        return (d_t > mb_t), p_t

    # Trigger evaluation
    T_star = None
    trigger_kind = "safe_in_horizon"
    uncertainty_s: Optional[int] = None

    # Step 1: Check prior to S0 step (interest tick under pre-step price)
    liq_s0_m1, p_s0_m1 = is_liq_at(S0 - 1) if eval_timestamp < S0 - 1 else (False, None)
    if eval_timestamp < S0 - 1 and liq_s0_m1:
        lo = eval_timestamp
        hi = S0 - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            is_l, _ = is_liq_at(mid)
            if is_l:
                hi = mid
            else:
                lo = mid
        T_star = hi
        trigger_kind = "interest_tick"
        uncertainty_s = 1

    # Step 2: Check precisely at discrete step S0
    elif eval_timestamp <= S0:
        liq_s0, _ = is_liq_at(S0)
        if liq_s0:
            T_star = S0
            trigger_kind = "oracle_step_S0"
            uncertainty_s = 0
        else:
            # Check horizon end
            horizon_end = eval_timestamp + horizon_seconds
            liq_end, _ = is_liq_at(horizon_end)
            if liq_end:
                lo = S0
                hi = horizon_end
                while hi - lo > 1:
                    mid = (lo + hi) // 2
                    is_l, _ = is_liq_at(mid)
                    if is_l:
                        hi = mid
                    else:
                        lo = mid
                T_star = hi
                trigger_kind = "interest_tick"
                uncertainty_s = 2
            else:
                T_star = None
                trigger_kind = "safe_in_horizon"
                uncertainty_s = None
    else:
        # Already past S0
        horizon_end = eval_timestamp + horizon_seconds
        liq_end, _ = is_liq_at(horizon_end)
        if liq_end:
            lo = eval_timestamp
            hi = horizon_end
            while hi - lo > 1:
                mid = (lo + hi) // 2
                is_l, _ = is_liq_at(mid)
                if is_l:
                    hi = mid
                else:
                    lo = mid
            T_star = hi
            trigger_kind = "interest_tick"
            uncertainty_s = 2
        else:
            T_star = None
            trigger_kind = "safe_in_horizon"
            uncertainty_s = None

    time_to_liq = (T_star - eval_timestamp) if T_star is not None else None

    # Uncertainty & Confidence
    confidence = "none"
    if trigger_kind == "oracle_step_S0":
        confidence = "high"
    elif trigger_kind == "interest_tick":
        confidence = "medium"
    elif trigger_kind == "safe_in_horizon":
        confidence = "moderate_horizon"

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
            "seize_assets_raw": seize_assets_raw,
            "repay_assets_raw": repay_assets_raw,
            "loan_asset": market.loan_token,
            "collateral_asset": market.collateral_token,
            "recommended_repay_assets": repay_assets_raw,
        },
        oracle_state={
            "oracle_revert": False,
            "price_now": oracle.price_now,
            "price_at_S0": oracle.price_at_S0,
            "stale_oracle": S0 <= eval_timestamp,
        },
        uncertainty={
            "uncertainty_seconds": uncertainty_s,
            "confidence_level": confidence,
            "risk_factors": ["TWAP_OBSERVATION_STABILITY"] if trigger_kind == "interest_tick" else [],
        },
        assumptions=assumptions,
    )
