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


def _epoch_seconds(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if number > 1e15:
            return number / 1e9
        if number > 1e12:
            return number / 1e3
        return number
    try:
        return float(value)
    except (TypeError, ValueError):
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None


def _block_number(value: Any) -> int | None:
    try:
        return int(value, 16) if isinstance(value, str) and value.startswith("0x") else int(value)
    except (TypeError, ValueError):
        return None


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
    ordered_beats = sorted(timestamps)
    if any(after - before > 60 for before, after in zip(ordered_beats, ordered_beats[1:])):
        raise ValueError("timer heartbeat gap exceeds 60 seconds")
    if any(int(row.get("broadcasts", 0)) != 0 for row in heartbeats):
        raise ValueError("nonzero broadcast count in timer heartbeat evidence")
    window_end = max(timestamps)
    observed = _jsonl_bytes_after(events_path, event_offset)
    predictions = _jsonl_bytes_after(predictions_path, prediction_offset)
    timeline_rows = load_jsonl(timer_events_path)
    actual_events = []
    seen = set()
    allowed_markets = {"0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589",
                       "0xf47c7a7a1ff6c7444e6fcfa20a71f439e4525f4f9640fe6ba5c080f6f2a9d33f"}
    for event in observed:
        if not all(key in event for key in ("market", "borrower", "block", "ts", "txIndex")):
            continue
        market_value = str(event["market"]).lower()
        if market_value not in allowed_markets:
            continue
        event_ts = int(event["ts"])
        if not started <= event_ts <= window_end:
            continue
        unique = (str(event.get("tx", event.get("transactionHash", ""))).lower(),
                  str(event.get("logIndex", "")), market_value,
                  str(event["borrower"]).lower(), str(event["block"]), str(event["txIndex"]))
        if unique not in seen:
            seen.add(unique)
            actual_events.append(event)
    matched = []
    unmatched = []
    max_lateness_ms = float(run_start.get("max_lateness_ms", 250))
    for event in actual_events:
        borrower, market, event_ts = str(event["borrower"]).lower(), str(event["market"]).lower(), int(event["ts"])
        event_block = _block_number(event["block"])
        candidates = []
        for prediction in predictions:
            prediction_time = _epoch_seconds(prediction.get("t"))
            mirror_received = _epoch_seconds(prediction.get("mirror_received_at"))
            available_at = max(value for value in (prediction_time, mirror_received) if value is not None) if (prediction_time is not None or mirror_received is not None) else None
            prediction_block = _block_number(prediction.get("block"))
            if (available_at is None or not started <= available_at < event_ts
                    or str(prediction.get("market", "")).lower() != market
                    or event_block is None or prediction_block is None or prediction_block >= event_block):
                continue
            for pos in prediction.get("top", []):
                if str(pos.get("u", "")).lower() == borrower and pos.get("T") is not None:
                    candidates.append((available_at, int(pos["T"])))
        if not candidates:
            unmatched.append({"market": event["market"], "borrower": event["borrower"],
                              "block": event["block"], "tx_index": event["txIndex"]})
            continue
        pred_ts, t_star = max(candidates, key=lambda pair: pair[0])
        event_id = f"{market}:{borrower}:{t_star}".lower()
        signed = [row for row in timeline_rows
                  if str(row.get("event_id", "")).lower() == event_id
                  and row.get("phase") == "intent" and row.get("signed_tx_hash")
                  and row.get("dispatch") == "DISABLED"
                  and isinstance(row.get("signed_at_ns"), (int, float))
                  and started <= int(row["signed_at_ns"]) / 1e9 <= window_end]
        dispatched = []
        for intent in signed:
            for row in timeline_rows:
                if (str(row.get("event_id", "")).lower() != event_id
                        or row.get("attempt") != intent.get("attempt")
                        or row.get("phase") != "would_dispatch"
                        or row.get("dispatch") != "DISABLED"
                        or not isinstance(row.get("would_dispatch_ns"), (int, float))
                        or not isinstance(row.get("scheduled_due_ns"), (int, float))
                        or int(intent["signed_at_ns"]) > int(row["would_dispatch_ns"])):
                    continue
                due = int(row["scheduled_due_ns"])
                dispatch = int(row["would_dispatch_ns"])
                if int(intent["signed_at_ns"]) > due:
                    continue
                if due <= dispatch <= due + int(max_lateness_ms * 1_000_000):
                    dispatched.append(row)
        if not dispatched:
            unmatched.append({"market": event["market"], "borrower": event["borrower"],
                              "block": event["block"], "tx_index": event["txIndex"],
                              "reason": "no signed zero-send timer intent in C2 window"})
            continue
        matched.append({"market": event["market"], "borrower": event["borrower"],
                        "block": event["block"], "tx_index": event["txIndex"],
                        "observed_ts": event_ts, "prediction_available_at": pred_ts,
                        "predicted_t_star": t_star, "prediction_error_s": t_star - event_ts,
                        "signed_timer_intents": len(signed), "would_dispatches": len(dispatched)})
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
    cash.add_argument("--expected-executor", required=True,
                      help="independent executor address configured outside event rows")
    args = parser.parse_args()
    try:
        if args.command == "accept-events":
            result = accept_events(args.events, args.minimum)
        elif args.command == "accept-observation":
            result = accept_observation(args.shadow_events, args.predictions, args.minimum,
                                        args.timer_events, args.run_start, args.timer_heartbeat)
        else:
            result = reconcile(args.events, args.expected_executor)
    except (OSError, ValueError) as exc:
        print(f"NOT_ACCEPTED: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
