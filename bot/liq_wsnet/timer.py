"""Prediction-file scheduler; it deliberately has no RPC or feed client."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
import json
import time

from .safety import Guard, SafetyStop, check_live_stop


@dataclass(frozen=True)
class TimerConfig:
    live_stop: Path = Path("LIVE_STOP")
    daily_gas_budget_usd: float = 2.0
    event_attempt_limit: int = 3
    consecutive_failure_limit: int = 3
    nonce_accounts: int = 1
    wall_clock_offset_ms: float = 0.0
    rpc_budget_rps: float = 1.5
    first_send_offset_ms: float = 0.0
    retry_delays_ms: tuple[int, ...] = (100, 200, 300)
    drift_window_ms: int = 2500
    block_interval_ms: int = 1000
    approved_contract_address: str | None = None
    expected_runtime_code_hash: str | None = None
    expected_owner_address: str | None = None
    simulation_runtime_code: str | None = None
    simulation_state_override: dict[str, Any] | None = None
    simulation_block_selector: dict[str, Any] | str | None = None
    simulation_verify_executor_count: bool = True
    expected_executor_addresses: tuple[str, ...] = ()
    simulation_required: bool = False
    simulation_dependency_reason: str | None = None
    quote_max_age_seconds: float = 60.0
    clock_calibration_status: str = "UNKNOWN"
    clock_offset_uncertainty_ms: float | None = None

    def __post_init__(self) -> None:
        if (not 1 <= self.nonce_accounts <= 3 or self.rpc_budget_rps < 0 or self.rpc_budget_rps > 1.5
                or self.block_interval_ms < 1 or self.drift_window_ms < 0 or self.quote_max_age_seconds <= 0):
            raise ValueError("invalid nonce, RPC, or timing configuration")


def read_predictions(path: Path, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    """Read only complete JSONL rows, allowing the shadow writer to append."""
    if not path.exists():
        return [], offset
    rows: list[dict[str, Any]] = []
    with path.open("rb") as stream:
        stream.seek(offset)
        while line := stream.readline():
            if not line.endswith(b"\n"):
                stream.seek(-len(line), 1)
                break
            try:
                obj = json.loads(line)
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if isinstance(obj, dict):
                rows.append(obj)
        return rows, stream.tell()


def eligible_events(prediction: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Yield positions in the predictor's T8 top[] schema with normalized fields."""
    market = str(prediction.get("market", "unknown"))
    s0 = prediction.get("S0")
    for position in prediction.get("top", []):
        if not isinstance(position, dict):
            continue
        t_star = position.get("T", position.get("T*", position.get("t_star")))
        if t_star is None:
            continue
        try:
            target = int(t_star)
        except (TypeError, ValueError):
            continue
        kind = str(position.get("kind", "unknown"))
        yield {"event_id": f"{market}:{position.get('u', 'unknown')}:{target}",
               "market": market, "borrower": position.get("u"), "t_star": target,
               "s0": s0, "trigger_kind": kind, "debt_usd": position.get("debt_usd")}


def wait_until(target_epoch_s: float, wall_clock_offset_ms: float = 0.0,
               clock: Any = time.time, sleeper: Any = time.sleep) -> int:
    """Wait against wall clock corrected by configured observed offset; return ns timestamp."""
    corrected_target = target_epoch_s - wall_clock_offset_ms / 1000
    while True:
        remaining = corrected_target - clock()
        if remaining <= 0:
            return time.time_ns()
        sleeper(min(remaining, 0.25))


def make_event_record(event: dict[str, Any], *, attempted_ns: int,
                      simulation: str = "SIMULATED", tx_index: int | None = None,
                      counterparty: str | None = None, fee_usd: float | None = None) -> dict[str, Any]:
    return {"event_id": event["event_id"], "market": event.get("market"),
            "borrower": event.get("borrower"), "t_star": event.get("t_star"),
            "attempted_at_ns": attempted_ns, "mode": simulation,
            "tx_index": tx_index, "counterparty": counterparty, "fee_usd": fee_usd,
            "trigger_kind": event.get("trigger_kind"),
            "prediction_t": event.get("prediction_t"),
            "reader_received_at_ns": event.get("reader_received_at_ns"),
            "clock_calibration_status": event.get("clock_calibration_status", "UNKNOWN"),
            "clock_offset_ms": event.get("clock_offset_ms"),
            "clock_offset_uncertainty_ms": event.get("clock_offset_uncertainty_ms"),
            "clock_calibration_proof": event.get("clock_calibration_proof"),
            "rpc_result": None,
            "included_block": None, "success": None, "reason": "dry_run_intent_only"}


def plan_attempts(event: dict[str, Any], config: TimerConfig,
                  max_attempts: int | None = None) -> list[dict[str, Any]]:
    """Return an auditable zero-send plan; endpoint labels never dispatch requests."""
    limit = max_attempts or config.event_attempt_limit
    if limit < 1:
        raise ValueError("max_attempts must be positive")
    if event.get("trigger_kind") == "oracle_step_S0":
        schedule = [("blockrazor", config.first_send_offset_ms)]
        schedule.extend(("official_rpc", config.first_send_offset_ms + delay)
                        for delay in config.retry_delays_ms)
    else:
        offsets = list(range(-config.drift_window_ms, config.drift_window_ms + 1,
                             config.block_interval_ms))
        offsets.sort(key=lambda value: (abs(value), value))
        schedule = [("official_rpc", config.first_send_offset_ms + value) for value in offsets]
    return [{"attempt": index, "endpoint": endpoint, "offset_ms": offset,
             "nonce_slot": (index - 1) % config.nonce_accounts, "dispatch": "DISABLED"}
            for index, (endpoint, offset) in enumerate(schedule[:limit], start=1)]


def scheduled_epoch(t_star: int, offset_ms: float, wall_clock_offset_ms: float = 0.0) -> float:
    """Translate target seconds and configured send offset to corrected wall-clock time."""
    return t_star + (offset_ms - wall_clock_offset_ms) / 1000


def is_stale_schedule(now_epoch: float, due_epoch: float, max_lateness_ms: float) -> bool:
    if max_lateness_ms < 0:
        raise ValueError("max_lateness_ms cannot be negative")
    return now_epoch - due_epoch > max_lateness_ms / 1000


def enforce_preflight(config: TimerConfig, guard: Guard, event_id: str) -> None:
    check_live_stop(config.live_stop)
    guard.authorize_attempt(event_id)
