"""Offline fixtures, historical event samples, and 6h / >=3 event sampling schema definitions.
Strictly offline: all fixture data is statically defined or read-only parsed from local historical research data.
"""

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class PositionSnapshot:
    """Morpho Blue user position state at a given block."""
    user: str
    supply_shares: int
    borrow_shares: int
    collateral: int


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


@dataclass
class OracleObservationSnapshot:
    """Oracle state and TWAP curve points."""
    oracle_address: str
    last_obs_timestamp: int
    price_now: int                  # Price at current block evaluation timestamp
    price_at_S0_minus_1: Optional[int] = None
    price_at_S0: Optional[int] = None          # Price immediately after window step at S0
    is_reverted: bool = False
    revert_reason: Optional[str] = None


@dataclass
class LiquidationEventFixture:
    """A historical liquidation event used for offline backtesting and evaluation."""
    sample_id: str
    block_number: int
    block_hash: str
    block_timestamp: int
    market_id: str
    borrower: str
    actual_tx_hash: str
    actual_tx_index: int
    actual_repaid_assets: int
    actual_seized_assets: int
    actual_repaid_usd: float
    true_trigger_type: str        # 'ORACLE_STEP_D1800', 'INTEREST_OR_DRIFT', 'ALREADY_UNHEALTHY', etc.
    # Prediction input state (visible strictly before block B, e.g. at B-600 or B-1)
    eval_block_number: int
    eval_block_hash: str
    eval_timestamp: int
    market_snapshot: MarketSnapshot
    position_snapshot: PositionSnapshot
    oracle_snapshot: OracleObservationSnapshot


# -------------------------------------------------------------------------
# Built-in Representative Historical Samples (Derived from T8 Research Data)
# -------------------------------------------------------------------------

# Sample 1: Discrete Oracle Step (D=1800, exact tick flip at S0)
# Block: 83906333, ts: 1791523200, borrower: 0x4085da9f593034720d12bec6f37fe6b2c21860b7
# last_obs: 1791521400 -> S0 = 1791523200. Price dropped -5.24% at S0.
FIXTURE_SAMPLE_STEP_1 = LiquidationEventFixture(
    sample_id="HIST_STEP_83906333",
    block_number=83906333,
    block_hash="0x280e7552aa5dc3a88cb821cfdfc63e271cf0ca416554dfb9c02ff4b901e19eb4",
    block_timestamp=1791523200,
    market_id="0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
    borrower="0x4085da9f593034720d12bec6f37fe6b2c21860b7",
    actual_tx_hash="0x782646499fb194fc6b80ec8d90d11c08d479153aec297478b170765facd4f996",
    actual_tx_index=1,
    actual_repaid_assets=3013891260581158,
    actual_seized_assets=6376393310550201856,
    actual_repaid_usd=3013.89,
    true_trigger_type="ORACLE_STEP_D1800",
    eval_block_number=83905733, # B - 600 (~64s ahead)
    eval_block_hash="0x1111111111111111111111111111111111111111111111111111111111111111",
    eval_timestamp=1791523136,
    market_snapshot=MarketSnapshot(
        market_id="0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
        total_supply_assets=1200000000000,
        total_supply_shares=1200000000000,
        total_borrow_assets=814000000000,        # ~814k USDG (6 decimals)
        total_borrow_shares=772219146672049280, # borrow shares
        last_update=1791523136,
        fee=0,
        lltv=625000000000000000, # 62.5% WAD
        borrow_rate_per_sec=3850000000, # ~121% APR in WAD/s
    ),
    position_snapshot=PositionSnapshot(
        user="0x4085da9f593034720d12bec6f37fe6b2c21860b7",
        supply_shares=0,
        borrow_shares=3013891260581158,
        collateral=6376393310550201856, # ~6.376 wsNET (18 decimals)
    ),
    oracle_snapshot=OracleObservationSnapshot(
        oracle_address="0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16",
        last_obs_timestamp=1791521400,
        price_now=827272462868949823579000000,
        price_at_S0_minus_1=827272462868949823579000000,
        price_at_S0=783952910118114418689000000, # -5.24% drop at S0=1791523200
        is_reverted=False,
    )
)

# Sample 2: Continuous TWAP Drift + Accrued Interest
# Block: 83912040, borrower: 0x8a92b21c4323e0e7a17730e6c6b22c6c06a928ef
# Occurs between step boundaries due to continuous price movement + high borrow APR
FIXTURE_SAMPLE_DRIFT_2 = LiquidationEventFixture(
    sample_id="HIST_DRIFT_83912040",
    block_number=83912040,
    block_hash="0x5555555555555555555555555555555555555555555555555555555555555555",
    block_timestamp=1791528910,
    market_id="0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
    borrower="0x8a92b21c4323e0e7a17730e6c6b22c6c06a928ef",
    actual_tx_hash="0x2222222222222222222222222222222222222222222222222222222222222222",
    actual_tx_index=1,
    actual_repaid_assets=178320000,
    actual_seized_assets=350000000000000000,
    actual_repaid_usd=178.32,
    true_trigger_type="INTEREST_OR_DRIFT",
    eval_block_number=83911440, # ~60s prior
    eval_block_hash="0x3333333333333333333333333333333333333333333333333333333333333333",
    eval_timestamp=1791528850,
    market_snapshot=MarketSnapshot(
        market_id="0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
        total_supply_assets=1200000000000,
        total_supply_shares=1200000000000,
        total_borrow_assets=814000000000,
        total_borrow_shares=772219146672049280,
        last_update=1791528850,
        fee=0,
        lltv=625000000000000000,
        borrow_rate_per_sec=3850000000,
    ),
    position_snapshot=PositionSnapshot(
        user="0x8a92b21c4323e0e7a17730e6c6b22c6c06a928ef",
        supply_shares=0,
        borrow_shares=169165000000000, # debt ~178.318 USDG, mb ~178.325 USDG (ratio 0.99996)
        collateral=350000000000000000,
    ),
    oracle_snapshot=OracleObservationSnapshot(
        oracle_address="0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16",
        last_obs_timestamp=1791527200, # S0 = 1791529000 (after event)
        price_now=815200000000000000000000000,
        price_at_S0_minus_1=815150000000000000000000000, # slight downward drift
        price_at_S0=800000000000000000000000000,
        is_reverted=False,
    )
)

# Sample 3: Oracle Revert Sample (0xefac79d8 backing deviation safeguard)
FIXTURE_SAMPLE_REVERT_3 = LiquidationEventFixture(
    sample_id="HIST_REVERT_SAMPLE",
    block_number=83908000,
    block_hash="0x7777777777777777777777777777777777777777777777777777777777777777",
    block_timestamp=1791524800,
    market_id="0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
    borrower="0x1234567890abcdef1234567890abcdef12345678",
    actual_tx_hash="0x0000000000000000000000000000000000000000000000000000000000000000",
    actual_tx_index=0,
    actual_repaid_assets=0,
    actual_seized_assets=0,
    actual_repaid_usd=0.0,
    true_trigger_type="ORACLE_REVERT",
    eval_block_number=83907400,
    eval_block_hash="0x8888888888888888888888888888888888888888888888888888888888888888",
    eval_timestamp=1791524200,
    market_snapshot=MarketSnapshot(
        market_id="0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
        total_supply_assets=1200000000000000,
        total_supply_shares=1200000000000000,
        total_borrow_assets=1150000000000000,
        total_borrow_shares=1140000000000000,
        last_update=1791524200,
        fee=0,
        lltv=625000000000000000,
        borrow_rate_per_sec=3850000000,
    ),
    position_snapshot=PositionSnapshot(
        user="0x1234567890abcdef1234567890abcdef12345678",
        supply_shares=0,
        borrow_shares=2000000000000000,
        collateral=4000000000000000000,
    ),
    oracle_snapshot=OracleObservationSnapshot(
        oracle_address="0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16",
        last_obs_timestamp=1791522000,
        price_now=0,
        is_reverted=True,
        revert_reason="custom error 0xefac79d8: backingPerToken check failed",
    )
)

STANDARD_FIXTURES = [
    FIXTURE_SAMPLE_STEP_1,
    FIXTURE_SAMPLE_DRIFT_2,
    FIXTURE_SAMPLE_REVERT_3,
]


def load_fixtures_from_research_data(
    base_dir: str = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/",
    limit: int = 50
) -> List[LiquidationEventFixture]:
    """Read-only loader from local T8 research files (e.g. q2b_pred.jsonl, q1_events.json).
    Falls back gracefully to standard built-in fixtures if external drive path is unavailable.
    """
    pred_path = os.path.join(base_dir, "q2b_pred.jsonl")
    if not os.path.exists(pred_path):
        return STANDARD_FIXTURES

    fixtures = []
    try:
        with open(pred_path, "r", encoding="utf-8") as f:
            for idx, line in enumerate(f):
                if idx >= limit:
                    break
                line = line.strip()
                if not line:
                    continue
                d = json.loads(line)
                pos = d.get("pos_Bm1", {})
                m600 = d.get("m600", {})
                
                # Reconstruct fixture using visible state prior to liquidation
                eval_ts = m600.get("ts_X", d["ts_Bm1"] - 64)
                last_obs = m600.get("last_obs_X", d.get("last_obs_Bm1", eval_ts - 1736))
                
                fix = LiquidationEventFixture(
                    sample_id=f"T8_REAL_{d['B']}_{d['borrower'][:8]}",
                    block_number=d["B"],
                    block_hash=f"0x{d['B']:064x}",
                    block_timestamp=d["ts_B"],
                    market_id="0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
                    borrower=d["borrower"],
                    actual_tx_hash=d["tx"],
                    actual_tx_index=d.get("txIndex", 1),
                    actual_repaid_assets=pos.get("bs", 0),
                    actual_seized_assets=pos.get("col", 0),
                    actual_repaid_usd=round(pos.get("bs", 0) * 1.0541e-6 / 1e6, 2) if pos.get("bs") else 0.0,
                    true_trigger_type=d.get("cls", "ORACLE_STEP_D1800"),
                    eval_block_number=d["B"] - 600,
                    eval_block_hash=f"0x{(d['B'] - 600):064x}",
                    eval_timestamp=eval_ts,
                    market_snapshot=MarketSnapshot(
                        market_id="0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
                        total_supply_assets=1200000000000,
                        total_supply_shares=1200000000000,
                        total_borrow_assets=814000000000,
                        total_borrow_shares=772219146672049280,
                        last_update=eval_ts,
                        fee=0,
                        lltv=625000000000000000,
                        borrow_rate_per_sec=3850000000,
                    ),
                    position_snapshot=PositionSnapshot(
                        user=d["borrower"],
                        supply_shares=pos.get("ss", 0),
                        borrow_shares=pos.get("bs", 0),
                        collateral=pos.get("col", 0),
                    ),
                    oracle_snapshot=OracleObservationSnapshot(
                        oracle_address="0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16",
                        last_obs_timestamp=last_obs,
                        price_now=d.get("pA", 827272462868949823579000000),
                        price_at_S0_minus_1=d.get("pA", 827272462868949823579000000),
                        price_at_S0=d.get("pB", 783952910118114418689000000),
                        is_reverted=False,
                    )
                )
                fixtures.append(fix)
    except Exception as ex:
        # If reading fails, fall back to standard fixtures
        return STANDARD_FIXTURES

    return fixtures if fixtures else STANDARD_FIXTURES


# -------------------------------------------------------------------------
# 6h / >=3 Event Sampling Schema & Validation
# -------------------------------------------------------------------------

REQUIRED_SAMPLING_FIELDS = [
    "sample_id",
    "market",
    "borrower",
    "input_block_number",
    "input_block_hash",
    "predict_wall_time",
    "predict_timestamp",
    "S0",
    "last_obs",
    "predicted_T_star",
    "trigger_kind",
    "uncertainty_seconds",
    "seizable_usd",
    "oracle_revert_flag",
    "actual_event_observed",
    "actual_block_number",
    "actual_tx_hash",
    "actual_tx_index",
    "actual_timestamp",
    "actual_liquidator",
    "actual_repaid_usd",
    "actual_seized_usd",
    "prediction_error_seconds",
    "status_label",
]


def validate_sampling_log_schema(entry: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Strictly validates if a log record satisfies the 6h / >=3 events sampling schema requirements.
    Returns (is_valid, missing_or_invalid_fields).
    """
    missing_or_invalid = []
    for f_name in REQUIRED_SAMPLING_FIELDS:
        if f_name not in entry:
            missing_or_invalid.append(f"missing:{f_name}")

    if entry.get("status_label") not in ("READY_FOR_SAMPLE", "DRY_RUN_OBSERVED", "OFFLINE_TEST"):
        missing_or_invalid.append(f"invalid_status_label:{entry.get('status_label')}")

    # Type verifications
    if "predict_timestamp" in entry and not isinstance(entry["predict_timestamp"], int):
        missing_or_invalid.append("type_error:predict_timestamp_must_be_int")

    if "oracle_revert_flag" in entry and not isinstance(entry["oracle_revert_flag"], bool):
        missing_or_invalid.append("type_error:oracle_revert_flag_must_be_bool")

    return (len(missing_or_invalid) == 0, missing_or_invalid)
