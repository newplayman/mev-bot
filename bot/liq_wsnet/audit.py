"""Evidence-based event acceptance and first-day cash-flow reconciliation."""
from __future__ import annotations

from pathlib import Path
from typing import Any
import argparse
import json
import sys
from datetime import datetime, timezone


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


def reconcile(path: Path) -> dict[str, Any]:
    rows = [r for r in load_jsonl(path) if r.get("mode") == "REAL"]
    successes = [r for r in rows if r.get("success") is True]
    failures = [r for r in rows if r.get("success") is False]
    gas = sum(float(r.get("fee_usd") or 0) for r in rows)
    gross = sum(float(r.get("gross_profit_usd") or 0) for r in successes)
    winners: dict[str, int] = {}
    for row in rows:
        winner = row.get("counterparty") or "UNKNOWN"
        winners[winner] = winners.get(winner, 0) + 1
    return {"mode": "REAL", "attempts": len(rows), "successes": len(successes),
            "failures": len(failures), "gas_usd": round(gas, 8),
            "gross_profit_usd": round(gross, 8), "net_profit_usd": round(gross - gas, 8),
            "tx_index_distribution": {str(i): sum(1 for r in rows if r.get("tx_index") == i)
                                      for i in sorted({r.get("tx_index") for r in rows if r.get("tx_index") is not None})},
            "counterparties": winners, "input": str(path)}


def _jsonl_bytes_after(path: Path, offset: int) -> list[dict[str, Any]]:
    raw = path.read_bytes()
    if offset < 0 or offset > len(raw):
        raise ValueError(f"invalid byte offset for {path}")
    rows = []
    for number, line in enumerate(raw[offset:].decode("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid window JSON at {path}:line {number}") from exc
        if not isinstance(row, dict):
            raise ValueError(f"expected object in window input {path}:line {number}")
        rows.append(row)
    return rows


def accept_observation(events_path: Path, predictions_path: Path, minimum: int = 3,
                       timer_events_path: Path | None = None,
                       run_start_path: Path | None = None,
                       timer_heartbeat_path: Path | None = None) -> dict[str, Any]:
    """Accept only post-offset real events, strict prior predictions and timer intents."""
    if not run_start_path or not timer_events_path or not timer_heartbeat_path:
        raise ValueError("window baseline, timer events and timer heartbeat are required")
    try:
        run_start = json.loads(run_start_path.read_text(encoding="utf-8"))
        started = int(datetime.fromisoformat(
            str(run_start["started_utc"]).replace("Z", "+00:00")).timestamp())
        duration = int(run_start["acceptance_window_seconds"])
        event_offset = int(run_start["event_offset_bytes"])
        prediction_offset = int(run_start["prediction_offset_bytes"])
        clock_status = str(run_start.get("clock_offset_calibration_status", "UNKNOWN"))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("run-start baseline is incomplete or invalid") from exc
    if duration < 21_600:
        raise ValueError("C2 observation window must be at least 21600 seconds")
    if clock_status != "REVIEWED":
        raise ValueError("chain-relative clock offset is UNKNOWN or CALIBRATION_PENDING")
    end_required = started + duration
    heartbeats = load_jsonl(timer_heartbeat_path)
    timestamps = [int(row["at_ns"]) / 1e9 for row in heartbeats
                  if isinstance(row.get("at_ns"), (int, float))]
    if len(timestamps) < 2 or min(timestamps) > started + 10 or max(timestamps) < end_required:
        raise ValueError("timer heartbeat evidence does not prove the full C2 window")
    if any(int(row.get("broadcasts", 0)) != 0 for row in heartbeats):
        raise ValueError("nonzero broadcast count in timer heartbeat evidence")
    window_end = max(timestamps)
    observed = _jsonl_bytes_after(events_path, event_offset)
    predictions = _jsonl_bytes_after(predictions_path, prediction_offset)
    timeline_rows = load_jsonl(timer_events_path)
    actual_events = []
    seen = set()
    for event in observed:
        if not all(key in event for key in ("market", "borrower", "block", "ts", "txIndex")):
            continue
        event_ts = int(event["ts"])
        if not started <= event_ts <= window_end:
            continue
        unique = (str(event["market"]).lower(), str(event["borrower"]).lower(),
                  str(event["block"]), str(event["txIndex"]))
        if unique not in seen:
            seen.add(unique)
            actual_events.append(event)
    matched = []
    unmatched = []
    for event in actual_events:
        borrower, market, event_ts = str(event["borrower"]).lower(), str(event["market"]).lower(), int(event["ts"])
        candidates = []
        for prediction in predictions:
            pred_ts = int(prediction.get("ts", prediction.get("t", 0)) or 0)
            if not started <= pred_ts < event_ts or str(prediction.get("market", "")).lower() != market:
                continue
            for pos in prediction.get("top", []):
                if str(pos.get("u", "")).lower() == borrower and pos.get("T") is not None:
                    candidates.append((pred_ts, int(pos["T"])))
        if not candidates:
            unmatched.append({"market": event["market"], "borrower": event["borrower"],
                              "block": event["block"], "tx_index": event["txIndex"]})
            continue
        pred_ts, t_star = max(candidates, key=lambda pair: pair[0])
        prefix = f"{market}:{borrower}:"
        signed = [row for row in timeline_rows
                  if str(row.get("event_id", "")).lower().startswith(prefix)
                  and row.get("phase") == "intent" and row.get("signed_tx_hash")
                  and row.get("dispatch") == "DISABLED"
                  and started <= int(row.get("attempted_at_ns", 0)) / 1e9 <= window_end]
        if not signed:
            unmatched.append({"market": event["market"], "borrower": event["borrower"],
                              "block": event["block"], "tx_index": event["txIndex"],
                              "reason": "no signed zero-send timer intent in C2 window"})
            continue
        matched.append({"market": event["market"], "borrower": event["borrower"],
                        "block": event["block"], "tx_index": event["txIndex"],
                        "observed_ts": event_ts, "prediction_ts": pred_ts,
                        "predicted_t_star": t_star, "prediction_error_s": t_star - event_ts,
                        "signed_timer_intents": len(signed)})
    if len(matched) < minimum:
        raise ValueError(f"need {minimum} in-window real events with prior T* and signed timer intent; matched={len(matched)}, actual_window_events={len(actual_events)}, unmatched={len(unmatched)}")
    errors = sorted(item["prediction_error_s"] for item in matched)
    return {"status": "ACCEPTED", "clock_offset_calibration_status": clock_status,
            "window_started_utc": run_start["started_utc"],
            "window_seconds": duration, "window_end_utc": datetime.fromtimestamp(window_end, timezone.utc).isoformat(),
            "actual_events_in_window": len(actual_events), "matched_predictions": len(matched),
            "unmatched_predictions": unmatched, "median_prediction_error_s": errors[len(errors) // 2],
            "timeline": matched, "events_input": str(events_path),
            "predictions_input": str(predictions_path), "timer_events_input": str(timer_events_path),
            "timer_heartbeat_input": str(timer_heartbeat_path)}


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    accept = sub.add_parser("accept-events")
    accept.add_argument("events", type=Path)
    accept.add_argument("--minimum", type=int, default=3)
    observation = sub.add_parser("accept-observation")
    observation.add_argument("shadow_events", type=Path)
    observation.add_argument("predictions", type=Path)
    observation.add_argument("--timer-events", type=Path, required=True)
    observation.add_argument("--timer-heartbeat", type=Path, required=True)
    observation.add_argument("--run-start", type=Path, required=True)
    observation.add_argument("--minimum", type=int, default=3)
    cash = sub.add_parser("reconcile-cashflow")
    cash.add_argument("events", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "accept-events":
            result = accept_events(args.events, args.minimum)
        elif args.command == "accept-observation":
            result = accept_observation(args.shadow_events, args.predictions, args.minimum,
                                        args.timer_events, args.run_start, args.timer_heartbeat)
        else:
            result = reconcile(args.events)
    except (OSError, ValueError) as exc:
        print(f"NOT_ACCEPTED: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
