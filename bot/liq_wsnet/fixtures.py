"""Offline fixtures, historical research log inspector, and evidence validation schemas.
STRICT EVIDENCE PROTOCOL:
- Distinguishes SYNTHETIC_UNIT_ONLY fixtures from actual chain history.
- Strictly forbids causality inversion (e.g. using B-1 positions or synthetic fallbacks for B-600 backtesting).
- Strictly rejects forged block hashes (e.g. 0x{block_number:064x} or 0x1111...).
- Explicitly flags previous falsified metrics as REJECTED_PREVIOUS_METRICS.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from bot.liq_wsnet.predict import (
    MarketSnapshot,
    OracleObservationSnapshot,
    PositionSnapshot,
)

# Marker for previous invalidated results
REJECTED_PREVIOUS_METRICS = {
    "status": "REJECTED_PREVIOUS_METRICS",
    "reason": "Previous 11/11 accuracy and frozen baseline claims relied on causality-violating inputs (pos_Bm1 substituted for B-600, forged block hashes, and hardcoded market parameters).",
    "invalidated_claims": [
        "11/11 historical events evaluated with zero error",
        "frozen baseline falsified by orders of magnitude via synthetic inputs",
    ],
    "corrective_action": "Strict snapshot structure checks reject incomplete input; chain membership and historical replay remain unverified and NOT_RUN.",
}


def validate_block_hash(block_number: int, block_hash: str) -> Tuple[bool, str]:
    """Checks hash syntax and obvious placeholders; it cannot verify chain membership."""
    if not isinstance(block_hash, str) or not block_hash.startswith("0x") or len(block_hash) != 66:
        return False, "INVALID_FORMAT_OR_LENGTH"

    hex_part = block_hash[2:].lower()
    if not re.fullmatch(r"[0-9a-f]{64}", hex_part):
        return False, "NON_HEX_CHARACTERS"

    # Check for trivial block number padding (0x000...{B})
    trivial_hex = f"{block_number:064x}".lower()
    if hex_part == trivial_hex:
        return False, "FORGED_HASH_PADDED_BLOCK_NUMBER"

    # Check for obvious dummy patterns (e.g. 0x1111..., 0x0000...)
    if len(set(hex_part)) <= 2:
        return False, "FORGED_HASH_DUMMY_REPEATED_CHARS"

    # This is only syntax/anti-placeholder validation. It cannot establish that
    # the hash belongs to this chain or block number.
    return True, "FORMAT_VALID_NOT_CHAIN_VERIFIED"


@dataclass
class LiquidationEventFixture:
    """Fixture container for liquidation testing with strict data tier labeling."""
    sample_id: str
    data_tier: str                # Strictly 'SYNTHETIC_UNIT_ONLY' or 'VERIFIED_CHAIN_SNAPSHOT'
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
    true_trigger_type: str
    eval_block_number: int
    eval_block_hash: str
    eval_timestamp: int
    market_snapshot: MarketSnapshot
    position_snapshot: PositionSnapshot
    oracle_snapshot: OracleObservationSnapshot

    def is_synthetic(self) -> bool:
        return self.data_tier == "SYNTHETIC_UNIT_ONLY"


# -------------------------------------------------------------------------
# Synthetic Unit Test Fixtures (Strictly labeled SYNTHETIC_UNIT_ONLY)
# -------------------------------------------------------------------------

FIXTURE_SYNTHETIC_STEP = LiquidationEventFixture(
    sample_id="SYNTHETIC_STEP_UNIT_TEST",
    data_tier="SYNTHETIC_UNIT_ONLY",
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
    eval_block_number=83905733,
    eval_block_hash="0x34567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef12",
    eval_timestamp=1791523136,
    market_snapshot=MarketSnapshot(
        market_id="0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
        total_supply_assets=1200000000000,
        total_supply_shares=1200000000000,
        total_borrow_assets=814000000000,
        total_borrow_shares=772219146672049280,
        last_update=1791523136,
        fee=0,
        lltv=625000000000000000,
        borrow_rate_per_sec=3850000000,
        loan_token="0x6969696969696969696969696969696969696969",
        collateral_token="0x7070707070707070707070707070707070707070",
    ),
    position_snapshot=PositionSnapshot(
        user="0x4085da9f593034720d12bec6f37fe6b2c21860b7",
        supply_shares=0,
        borrow_shares=3013891260581158,
        collateral=6376393310550201856,
    ),
    oracle_snapshot=OracleObservationSnapshot(
        oracle_address="0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16",
        last_obs_timestamp=1791521400,
        price_now=827272462868949823579000000,
        price_at_S0_minus_1=827272462868949823579000000,
        price_at_S0=783952910118114418689000000,
        is_reverted=False,
    ),
)

FIXTURE_SYNTHETIC_REVERT = LiquidationEventFixture(
    sample_id="SYNTHETIC_REVERT_UNIT_TEST",
    data_tier="SYNTHETIC_UNIT_ONLY",
    block_number=83907000,
    block_hash="0x555566667777888899990000aaaabbbbccccddddeeeeffff0000111122223333",
    block_timestamp=1791523800,
    market_id="0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
    borrower="0x9999999999999999999999999999999999999999",
    actual_tx_hash="0x4444444444444444444444444444444444444444444444444444444444444444",
    actual_tx_index=2,
    actual_repaid_assets=100000000,
    actual_seized_assets=200000000000000000,
    actual_repaid_usd=100.0,
    true_trigger_type="ORACLE_REVERT",
    eval_block_number=83906400,
    eval_block_hash="0x66667777888899990000aaaabbbbccccddddeeeeffff00001111222233334444",
    eval_timestamp=1791523736,
    market_snapshot=MarketSnapshot(
        market_id="0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
        total_supply_assets=1200000000000,
        total_supply_shares=1200000000000,
        total_borrow_assets=814000000000,
        total_borrow_shares=772219146672049280,
        last_update=1791523736,
        fee=0,
        lltv=625000000000000000,
        borrow_rate_per_sec=3850000000,
    ),
    position_snapshot=PositionSnapshot(
        user="0x9999999999999999999999999999999999999999",
        supply_shares=0,
        borrow_shares=100000000,
        collateral=200000000000000000,
    ),
    oracle_snapshot=OracleObservationSnapshot(
        oracle_address="0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16",
        last_obs_timestamp=1791522000,
        price_now=0,
        is_reverted=True,
        revert_reason="custom error 0xefac79d8: backingPerToken check failed",
    ),
)

SYNTHETIC_UNIT_FIXTURES = [
    FIXTURE_SYNTHETIC_STEP,
    FIXTURE_SYNTHETIC_REVERT,
]


# -------------------------------------------------------------------------
# Historical Research Data Review (ReadOnly Inspector)
# -------------------------------------------------------------------------

def inspect_historical_research_log(
    base_dir: str = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/",
) -> Dict[str, Any]:
    """Reviews existing T8 research log files (e.g. q2b_pred.jsonl) purely as an audit of prior research notes.
    DOES NOT RE-EXECUTE OR CLAIM REPRODUCTION OF PREVIOUS ALGORITHM RUNS.
    """
    pred_path = os.path.join(base_dir, "q2b_pred.jsonl")
    if not os.path.exists(pred_path):
        return {"status": "FILE_NOT_FOUND", "path": pred_path, "records": []}

    records = []
    with open(pred_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            records.append({
                "block": d.get("B"),
                "borrower": d.get("borrower"),
                "cls": d.get("cls"),
                "research_step_err_s": (d.get("m600") or {}).get("err_s"),
                "has_b600_market_state": False, # Explicit note: research log did not store B-600 market slots
            })

    return {
        "status": "HISTORICAL_AUDIT_LOG_LOADED",
        "record_count": len(records),
        "evaluation_eligibility": "INSUFFICIENT_HISTORICAL_SNAPSHOT_FOR_OFFLINE_REPLAY",
        "records": records,
    }


def attempt_historical_replay(
    event_dict: Dict[str, Any],
) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
    """Validate B-600 replay input structure; never claims chain authenticity or replay."""
    block_num = event_dict.get("B")
    block_hash = event_dict.get("block_hash", "")
    if type(block_num) is not int or block_num <= 0 or type(event_dict.get("ts_B")) is not int:
        return False, "INSUFFICIENT_HISTORICAL_SNAPSHOT: invalid event block/time", None
    is_valid_hash, hash_msg = validate_block_hash(block_num or 0, block_hash)
    if not is_valid_hash:
        return False, f"REJECTED_INPUT: {hash_msg}", None

    m600 = event_dict.get("m600")
    required_meta = ("ts_X", "block_number", "block_hash", "ref_source", "market_state", "position_state")
    if not isinstance(m600, dict) or any(key not in m600 for key in required_meta):
        return False, "INSUFFICIENT_HISTORICAL_SNAPSHOT: Missing B-600 metadata or state", None
    market_state = m600["market_state"]
    position_state = m600["position_state"]
    if not isinstance(market_state, dict) or not isinstance(position_state, dict) or not market_state or not position_state:
        return False, "INSUFFICIENT_HISTORICAL_SNAPSHOT: Empty or invalid B-600 state", None
    market_fields = ("market_id", "total_supply_assets", "total_supply_shares", "total_borrow_assets", "total_borrow_shares", "last_update", "fee", "lltv", "borrow_rate_per_sec")
    position_fields = ("user", "supply_shares", "borrow_shares", "collateral")
    if any(key not in market_state for key in market_fields) or any(key not in position_state for key in position_fields):
        return False, "INSUFFICIENT_HISTORICAL_SNAPSHOT: Incomplete B-600 market or position fields", None
    if any(type(market_state[key]) is not int or market_state[key] < 0 for key in market_fields[1:]) or any(type(position_state[key]) is not int or position_state[key] < 0 for key in position_fields[1:]):
        return False, "INSUFFICIENT_HISTORICAL_SNAPSHOT: Invalid B-600 field type/value", None
    if not isinstance(market_state["market_id"], str) or not market_state["market_id"] or not isinstance(position_state["user"], str) or not position_state["user"]:
        return False, "INSUFFICIENT_HISTORICAL_SNAPSHOT: Empty B-600 market/user reference", None
    if type(m600["ts_X"]) is not int or type(m600["block_number"]) is not int or m600["block_number"] <= 0:
        return False, "INSUFFICIENT_HISTORICAL_SNAPSHOT: Invalid B-600 block/time types", None
    if not isinstance(m600["block_hash"], str) or not isinstance(m600["ref_source"], str) or not m600["ref_source"].strip():
        return False, "INSUFFICIENT_HISTORICAL_SNAPSHOT: Missing B-600 block reference/source", None
    hash_ok, _ = validate_block_hash(m600["block_number"], m600["block_hash"])
    if not hash_ok:
        return False, "INSUFFICIENT_HISTORICAL_SNAPSHOT: Invalid B-600 block hash format", None
    eval_ts = m600["ts_X"]
    event_ts = event_dict.get("ts_B", 0)
    if eval_ts <= 0 or eval_ts >= event_ts or m600["block_number"] != block_num - 600 or market_state["last_update"] > eval_ts:
        return False, "CAUSALITY_VIOLATION: B-600 block/time/reference mismatch", None

    # A structurally complete fixture still needs independent chain verification
    # before any historical replay can be called real.
    return True, "STRUCTURE_VALID_ONLY_NOT_CHAIN_VERIFIED", {"replay_status": "NOT_RUN"}


# -------------------------------------------------------------------------
# 6h / >=3 Event Sampling Schema & Causality Leak Validation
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
    """Strictly validates if a log record satisfies the sampling schema and enforces causality."""
    issues = []
    for f_name in REQUIRED_SAMPLING_FIELDS:
        if f_name not in entry:
            issues.append(f"missing:{f_name}")

    if entry.get("status_label") not in ("READY_FOR_SAMPLE", "SYNTHETIC_UNIT_TEST"):
        issues.append(f"invalid_status_label:{entry.get('status_label')}")

    # Causality check: prediction timestamp must be strictly before actual event timestamp
    pred_ts = entry.get("predict_timestamp")
    actual_ts = entry.get("actual_timestamp")
    if isinstance(pred_ts, int) and isinstance(actual_ts, int):
        if pred_ts >= actual_ts:
            issues.append("causality_violation:predict_timestamp_must_be_strictly_before_actual_timestamp")

    # Anti-forgery check on input block hash
    inp_blk = entry.get("input_block_number")
    inp_hash = entry.get("input_block_hash")
    if isinstance(inp_blk, int) and isinstance(inp_hash, str):
        is_ok, reason = validate_block_hash(inp_blk, inp_hash)
        if not is_ok:
            issues.append(f"forged_hash_detected:{reason}")

    return (len(issues) == 0, issues)
