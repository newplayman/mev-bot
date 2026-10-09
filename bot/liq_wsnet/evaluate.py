"""Offline backtesting and prediction error evaluation runner with strict evidence integrity.
STRICT EVIDENCE PROTOCOL:
- Synthetic fixtures are strictly designated as SYNTHETIC_UNIT_ONLY and never conflated with chain history.
- Historical replay requires verified pre-event snapshots. If incomplete, it reports INSUFFICIENT_HISTORICAL_SNAPSHOT / UNKNOWN.
- Falsified claims (previous 11/11, fabricated frozen baseline comparisons) are explicitly marked REJECTED_PREVIOUS_METRICS.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from typing import Any, Dict, List, Optional

from bot.liq_wsnet.fixtures import (
    REJECTED_PREVIOUS_METRICS,
    SYNTHETIC_UNIT_FIXTURES,
    LiquidationEventFixture,
    inspect_historical_research_log,
    validate_sampling_log_schema,
)
from bot.liq_wsnet.predict import (
    PositionPrediction,
    predict_position,
)

logger = logging.getLogger(__name__)


def evaluate_synthetic_fixture(fixture: LiquidationEventFixture) -> Dict[str, Any]:
    """Runs prediction on a synthetic unit fixture to verify predictor code paths and schemas.
    STRICTLY MARKED AS SYNTHETIC_UNIT_ONLY.
    """
    if fixture.data_tier != "SYNTHETIC_UNIT_ONLY":
        raise ValueError(f"Unverified data tier: {fixture.data_tier}")

    pred = predict_position(
        market=fixture.market_snapshot,
        position=fixture.position_snapshot,
        oracle=fixture.oracle_snapshot,
        eval_block_number=fixture.eval_block_number,
        eval_block_hash=fixture.eval_block_hash,
        eval_timestamp=fixture.eval_timestamp,
    )

    err_s = (pred.T_star - fixture.block_timestamp) if pred.T_star is not None else None

    # Construct sampling log entry
    sampling_log_entry = {
        "sample_id": fixture.sample_id,
        "market": fixture.market_id,
        "borrower": fixture.borrower,
        "input_block_number": fixture.eval_block_number,
        "input_block_hash": fixture.eval_block_hash,
        "predict_wall_time": pred.predict_wall_time,
        "predict_timestamp": fixture.eval_timestamp,
        "S0": pred.S0,
        "last_obs": pred.last_obs,
        "predicted_T_star": pred.T_star,
        "trigger_kind": pred.trigger_kind,
        "uncertainty_seconds": pred.uncertainty.get("uncertainty_seconds"),
        "seizable_usd": round(pred.liquidatable_amount.get("seize_assets_raw", 0) / 1e18 * 0.78, 2),
        "oracle_revert_flag": pred.oracle_state.get("oracle_revert", False),
        "actual_event_observed": True,
        "actual_block_number": fixture.block_number,
        "actual_tx_hash": fixture.actual_tx_hash,
        "actual_tx_index": fixture.actual_tx_index,
        "actual_timestamp": fixture.block_timestamp,
        "actual_liquidator": "0x1977174e924a350e932462e0d37e6f8812f88fa4",
        "actual_repaid_usd": fixture.actual_repaid_usd,
        "actual_seized_usd": round(fixture.actual_seized_assets / 1e18 * 0.78, 2),
        "prediction_error_seconds": err_s,
        "status_label": "SYNTHETIC_UNIT_TEST",
    }

    is_valid_schema, schema_issues = validate_sampling_log_schema(sampling_log_entry)

    return {
        "sample_id": fixture.sample_id,
        "data_tier": "SYNTHETIC_UNIT_ONLY",
        "borrower": fixture.borrower,
        "eval_ts": fixture.eval_timestamp,
        "lead_time_seconds": fixture.block_timestamp - fixture.eval_timestamp,
        "prediction": pred.to_dict(),
        "error_seconds": err_s,
        "sampling_log_entry": sampling_log_entry,
        "schema_valid": is_valid_schema,
        "schema_issues": schema_issues,
    }


def run_evaluation_suite(
    research_dir: str = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/",
) -> Dict[str, Any]:
    """Runs strict evaluation suite:
    1. Acknowledges REJECTED_PREVIOUS_METRICS for prior invalidated claims.
    2. Inspects historical research log without executing unverified backtests.
    3. Executes synthetic unit fixture validations under explicit SYNTHETIC_UNIT_ONLY labels.
    """
    # 1. Historical research review
    hist_review = inspect_historical_research_log(research_dir)

    # 2. Synthetic unit tests
    synthetic_results = [evaluate_synthetic_fixture(f) for f in SYNTHETIC_UNIT_FIXTURES]

    summary = {
        "previous_metrics_status": REJECTED_PREVIOUS_METRICS,
        "historical_backtest_status": {
            "execution_status": "NOT_RUN",
            "reason": "INSUFFICIENT_HISTORICAL_SNAPSHOT: Local research logs lack complete B-600 market storage slots and genuine block hashes. Backtesting skipped to prevent causality violations.",
            "historical_records_reviewed": hist_review.get("record_count", 0),
        },
        "synthetic_unit_evaluation": {
            "data_tier": "SYNTHETIC_UNIT_ONLY",
            "fixtures_run": len(synthetic_results),
            "all_schemas_valid": all(r["schema_valid"] for r in synthetic_results),
            "step_prediction_error_seconds": next(
                (r["error_seconds"] for r in synthetic_results if r["sample_id"] == "SYNTHETIC_STEP_UNIT_TEST"),
                None
            ),
            "revert_detected": any(
                r["prediction"]["trigger_kind"] == "oracle_revert" for r in synthetic_results
            ),
        },
        "synthetic_details": synthetic_results,
    }

    return summary


def main() -> None:
    summary = run_evaluation_suite()
    out_dir = os.environ.get("TMPDIR", "/Volumes/My Passport/Local-Migrations/codex-t2/tmp")
    os.makedirs(out_dir, exist_ok=True)
    out_file = os.path.join(out_dir, "predict_evaluation_summary.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(f"Strict evaluation summary written to {out_file}")
    print(json.dumps({
        "status": "EVALUATION_COMPLETE",
        "previous_metrics": summary["previous_metrics_status"]["status"],
        "historical_backtest": summary["historical_backtest_status"]["execution_status"],
        "synthetic_units_valid": summary["synthetic_unit_evaluation"]["all_schemas_valid"],
    }, indent=2))


if __name__ == "__main__":
    main()
