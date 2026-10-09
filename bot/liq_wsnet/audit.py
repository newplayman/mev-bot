"""Evidence-based event acceptance and first-day cash-flow reconciliation."""
from __future__ import annotations

from pathlib import Path
from typing import Any
import argparse
import json
import sys


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSON at {path}:{number}") from exc
        if not isinstance(item, dict):
            raise ValueError(f"expected object at {path}:{number}")
        rows.append(item)
    return rows


def accept_events(path: Path, minimum: int = 3) -> dict[str, Any]:
    rows = load_jsonl(path)
    actual = [r for r in rows if r.get("mode") == "REAL" and r.get("included_block") is not None]
    if len(actual) < minimum:
        raise ValueError(f"need at least {minimum} included REAL events; found {len(actual)}")
    required = ("t_star", "attempted_at_ns", "tx_index", "counterparty", "fee_usd", "success", "reason")
    missing = [i for i, row in enumerate(actual) if any(key not in row for key in required)]
    if missing:
        raise ValueError(f"event rows missing required audit fields: {missing}")
    return {"status": "ACCEPTED", "actual_events": len(actual), "input": str(path)}


def reconcile(path: Path, expected_executor: str) -> dict[str, Any]:
    from .cashflow import reconcile_cashflow_event
    if (not isinstance(expected_executor, str) or len(expected_executor) != 42
            or not expected_executor.startswith("0x")):
        raise ValueError("expected_executor must be a configured 20-byte address")
    try:
        bytes.fromhex(expected_executor[2:])
    except ValueError as exc:
        raise ValueError("expected_executor must be a configured 20-byte address") from exc
    rows = [r for r in load_jsonl(path) if r.get("mode") == "REAL"]
    outcomes = [reconcile_cashflow_event(row, expected_executor) for row in rows]
    successes = [r for r in outcomes if r["liquidation_outcome"] == "SUCCESS"]
    failures = [r for r in outcomes if r["liquidation_outcome"] == "FAIL"]
    unknowns = [r for r in outcomes if r["liquidation_outcome"] == "UNKNOWN"]
    gas_values = [r["gas_paid_wei"] for r in outcomes if r["gas_paid_wei"] is not None]
    gas_subtotal = sum(gas_values) if gas_values else None
    winners: dict[str, int] = {}
    for row in rows:
        winner = row.get("counterparty") or "UNKNOWN"
        winners[winner] = winners.get(winner, 0) + 1
    return {"mode": "REAL", "attempts": len(rows), "successes": len(successes),
            "failures": len(failures), "unknowns": len(unknowns),
            "verification_scope": "structural receipt/log matching only; not chain verification",
            "rpc_status": "NOT_RUN",
            "gas_paid_wei_known_subtotal": gas_subtotal,
            "gas_usd": None, "gross_profit_usd": None, "net_profit_usd": None,
            "actual_usd_cost_status": "UNKNOWN",
            "observed_usdg_transfer_net_raw": [r["observed_usdg_transfer_net_raw"] for r in outcomes],
            "reported_or_model_values": [r["reported_or_model_values"] for r in outcomes],
            "event_evidence": outcomes,
            "tx_index_distribution": {str(i): sum(1 for r in rows if r.get("tx_index") == i)
                                      for i in sorted({r.get("tx_index") for r in rows if r.get("tx_index") is not None})},
            "counterparties": winners, "input": str(path),
            "expected_executor": expected_executor.lower()}


def accept_observation(events_path: Path, predictions_path: Path, minimum: int = 3,
                       timer_events_path: Path | None = None) -> dict[str, Any]:
    """Compare actual T8 Liquidate logs against the latest prior T* prediction per borrower."""
    observed = load_jsonl(events_path)
    predictions = load_jsonl(predictions_path)
    matched = []
    unmatched = []
    for event in observed:
        if not all(key in event for key in ("market", "borrower", "block", "ts", "txIndex")):
            continue
        borrower = str(event["borrower"]).lower()
        market = str(event["market"]).lower()
        candidates = []
        for prediction in predictions:
            if str(prediction.get("market", "")).lower() != market:
                continue
            if int(prediction.get("ts", prediction.get("t", 0)) or 0) > int(event["ts"]):
                continue
            for pos in prediction.get("top", []):
                if str(pos.get("u", "")).lower() == borrower and pos.get("T") is not None:
                    candidates.append((int(prediction.get("ts", prediction.get("t", 0)) or 0), int(pos["T"])))
        if candidates:
            _, t_star = max(candidates, key=lambda pair: pair[0])
            matched.append({"market": event["market"], "borrower": event["borrower"],
                            "block": event["block"], "tx_index": event["txIndex"],
                            "observed_ts": event["ts"], "predicted_t_star": t_star,
                            "prediction_error_s": t_star - int(event["ts"])})
        else:
            unmatched.append({"market": event["market"], "borrower": event["borrower"],
                              "block": event["block"], "tx_index": event["txIndex"]})
    if len(matched) < minimum:
        raise ValueError(f"need {minimum} actual Liquidate events matched to prior T*; matched={len(matched)}, unmatched={len(unmatched)}")
    errors = sorted(item["prediction_error_s"] for item in matched)
    timer_timeline = []
    if timer_events_path is not None:
        for item in load_jsonl(timer_events_path):
            event_id = str(item.get("event_id", "")).lower()
            if any(event_id.startswith(f"{row['market'].lower()}:{row['borrower'].lower()}:")
                   for row in matched):
                timer_timeline.append(item)
    return {"status": "ACCEPTED", "actual_events": len(matched) + len(unmatched),
            "matched_predictions": len(matched), "unmatched_predictions": unmatched,
            "median_prediction_error_s": errors[len(errors) // 2],
            "timeline": matched, "timer_attempt_timeline": timer_timeline,
            "events_input": str(events_path),
            "predictions_input": str(predictions_path)}


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    accept = sub.add_parser("accept-events")
    accept.add_argument("events", type=Path)
    accept.add_argument("--minimum", type=int, default=3)
    observation = sub.add_parser("accept-observation")
    observation.add_argument("shadow_events", type=Path)
    observation.add_argument("predictions", type=Path)
    observation.add_argument("--timer-events", type=Path)
    observation.add_argument("--minimum", type=int, default=3)
    cash = sub.add_parser("reconcile-cashflow")
    cash.add_argument("events", type=Path)
    cash.add_argument("--expected-executor", required=True,
                      help="independent executor address configured outside event rows")
    args = parser.parse_args()
    try:
        if args.command == "accept-events":
            result = accept_events(args.events, args.minimum)
        elif args.command == "accept-observation":
            result = accept_observation(args.shadow_events, args.predictions, args.minimum,
                                        args.timer_events)
        else:
            result = reconcile(args.events, args.expected_executor)
    except (OSError, ValueError) as exc:
        print(f"NOT_ACCEPTED: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
