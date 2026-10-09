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



def _valid_tx_hash(value: Any) -> bool:
    return (isinstance(value, str) and len(value) == 66 and value.startswith("0x")
            and all(char in "0123456789abcdef" for char in value[2:].lower()))

def accept_observation(events_path: Path, predictions_path: Path, minimum: int = 3,
                       timer_events_path: Path | None = None,
                       run_start_path: Path | None = None,
                       timer_heartbeat_path: Path | None = None,
                       clock_observations_path: Path | None = None,
                       clock_calibration_path: Path | None = None) -> dict[str, Any]:
    """Accept only post-offset real events, strict prior predictions and timer intents."""
    if (not run_start_path or not timer_events_path or not timer_heartbeat_path
            or not clock_observations_path or not clock_calibration_path):
        raise ValueError("window baseline, timer events, heartbeat and clock observer artifacts are required")
    try:
        run_start = json.loads(run_start_path.read_text(encoding="utf-8"))
        started = int(datetime.fromisoformat(
            str(run_start["started_utc"]).replace("Z", "+00:00")).timestamp())
        duration = int(run_start["acceptance_window_seconds"])
        event_offset = int(run_start["event_offset_bytes"])
        prediction_offset = int(run_start["prediction_offset_bytes"])
        clock_observation_offset = int(run_start["clock_observations_offset_bytes"])
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("run-start baseline is incomplete or invalid") from exc
    if duration < 21_600:
        raise ValueError("C2 observation window must be at least 21600 seconds")
    from .clock_calibration import calibrate_observations, verify_calibration_proof
    try:
        observation_raw = clock_observations_path.read_bytes()
        if not 0 <= clock_observation_offset <= len(observation_raw):
            raise ValueError("invalid clock observer byte offset")
        observation_window = observation_raw[clock_observation_offset:]
        clock_rows = []
        for number, line in enumerate(observation_window.decode("utf-8").splitlines(), 1):
            if not line.strip():
                continue
            item = json.loads(line)
            if isinstance(item, dict):
                clock_rows.append(item)
        producer_summary = json.loads(clock_calibration_path.read_text(encoding="utf-8"))
        learned = calibrate_observations(clock_rows, max_uncertainty_ms=1000.0,
                                         min_samples=30, min_span_seconds=max(60, duration - 60))
        import hashlib
        observer_hash = hashlib.sha256(observation_window).hexdigest()
        latest_valid_ns = learned.get("latest_valid_observation_ns")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError, KeyError) as exc:
        raise ValueError("clock observer evidence is missing or invalid") from exc
    if (learned.get("status") != "LEARNED" or producer_summary.get("status") != "LEARNED"
            or producer_summary.get("method") != "pooled_latest_block_plus_chrony_tracking"
            or producer_summary.get("observations_sha256") != observer_hash
            or producer_summary.get("observations_offset_bytes") != clock_observation_offset
            or producer_summary.get("clock_offset_ms") != learned.get("clock_offset_ms")
            or producer_summary.get("uncertainty_ms") != learned.get("uncertainty_ms")
            or producer_summary.get("latest_valid_observation_ns") != latest_valid_ns
            or learned.get("uncertainty_ms", float("inf")) > 1000.0):
        raise ValueError("observer-derived chain clock calibration is UNKNOWN or exceeds 1000 ms")
    if not isinstance(latest_valid_ns, int) or latest_valid_ns / 1e9 < started + duration - 60:
        raise ValueError("clock observer samples do not cover the six-hour C2 window")
    clock_status = "LEARNED"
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
        tx_hash = str(event.get("tx", event.get("transactionHash", ""))).lower()
        if (len(tx_hash) != 66 or not tx_hash.startswith("0x")
                or any(char not in "0123456789abcdef" for char in tx_hash[2:])):
            continue
        try:
            int(event["txIndex"])
        except (TypeError, ValueError):
            continue
        market_value = str(event["market"]).lower()
        if market_value not in allowed_markets:
            continue
        event_ts = int(event["ts"])
        if not started <= event_ts <= window_end:
            continue
        # T8 does not emit logIndex; conservatively count at most one event per true tx.
        unique = tx_hash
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
        signed_rows = [row for row in timeline_rows
                       if row.get("phase") == "intent" and str(row.get("event_id", "")).lower().startswith(f"{market}:{borrower}:")]
        for prediction in predictions:
            prediction_time = _epoch_seconds(prediction.get("t"))
            prediction_block = _block_number(prediction.get("block"))
            if (prediction_time is None or str(prediction.get("market", "")).lower() != market
                    or event_block is None or prediction_block is None or prediction_block >= event_block):
                continue
            for pos in prediction.get("top", []):
                if str(pos.get("u", "")).lower() != borrower or pos.get("T") is None:
                    continue
                t_star = int(pos["T"])
                expected_id = f"{market}:{borrower}:{t_star}".lower()
                readers = [row for row in signed_rows
                           if str(row.get("event_id", "")).lower() == expected_id
                           and isinstance(row.get("prediction_t"), (int, float))
                           and isinstance(row.get("reader_received_at_ns"), (int, float))
                           and abs(float(row["prediction_t"]) - prediction_time) < 1]
                if not readers:
                    continue
                reader_time = max(int(row["reader_received_at_ns"]) / 1e9 for row in readers)
                available_at = max(prediction_time, reader_time)
                if started <= available_at < event_ts:
                    candidates.append((available_at, t_star))
        if not candidates:
            unmatched.append({"market": event["market"], "borrower": event["borrower"],
                              "block": event["block"], "tx_index": event["txIndex"]})
            continue
        pred_ts, t_star = max(candidates, key=lambda pair: pair[0])
        event_id = f"{market}:{borrower}:{t_star}".lower()
        signed = [row for row in timeline_rows
                  if str(row.get("event_id", "")).lower() == event_id
                  and row.get("phase") == "intent" and _valid_tx_hash(row.get("signed_tx_hash"))
                  and isinstance(row.get("attempt"), int)
                  and row.get("dispatch") == "DISABLED"
                  and row.get("clock_calibration_status") == "LEARNED"
                  and isinstance(row.get("clock_offset_uncertainty_ms"), (int, float))
                  and isinstance(row.get("signed_at_ns"), (int, float))
                  and started <= int(row["signed_at_ns"]) / 1e9 <= window_end
                  and isinstance(row.get("clock_calibration_proof"), dict)
                  and row["clock_calibration_proof"].get("clock_offset_ms") == row.get("clock_offset_ms")
                  and row["clock_calibration_proof"].get("uncertainty_ms") == row.get("clock_offset_uncertainty_ms")
                  and verify_calibration_proof(row["clock_calibration_proof"], observation_raw,
                      clock_observation_offset, int(row["signed_at_ns"]))]
        dispatched = []
        for intent in signed:
            for row in timeline_rows:
                if (str(row.get("event_id", "")).lower() != event_id
                        or row.get("attempt") != intent.get("attempt")
                        or row.get("phase") != "would_dispatch"
                        or row.get("dispatch") != "DISABLED"
                        or not _valid_tx_hash(row.get("signed_tx_hash"))
                        or row.get("signed_tx_hash") != intent.get("signed_tx_hash")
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
            "clock_offset_ms": learned["clock_offset_ms"],
            "clock_offset_uncertainty_ms": learned["uncertainty_ms"],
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
    observation.add_argument("--clock-observations", type=Path, required=True)
    observation.add_argument("--clock-calibration", type=Path, required=True)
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
                                        args.timer_events, args.run_start, args.timer_heartbeat,
                                        args.clock_observations, args.clock_calibration)
        else:
            result = reconcile(args.events, args.expected_executor)
    except (OSError, ValueError) as exc:
        print(f"NOT_ACCEPTED: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
