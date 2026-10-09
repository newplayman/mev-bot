"""Fail-closed controls. This package has no network transport by design."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import json
import os


class SafetyStop(RuntimeError):
    pass


def check_live_stop(path: Path) -> None:
    if path.exists():
        raise SafetyStop(f"LIVE_STOP present: {path}")


@dataclass
class Guard:
    daily_gas_budget_usd: float = 2.0
    max_event_attempts: int = 3
    max_consecutive_failures: int = 3
    spent_by_day: dict[str, float] | None = None
    budget_basis_by_day: dict[str, str] | None = None
    attempts_by_event: dict[str, int] | None = None
    consecutive_failures: int = 0
    halted: bool = False
    known_failures: int = 0
    unknown_outcomes: int = 0
    skipped_attempts: int = 0
    successful_receipts: int = 0
    nonce_by_slot: dict[str, int] | None = None
    prediction_offset: int = 0
    seen_events: list[str] | None = None
    pending_attempts: dict[str, Any] | None = None
    save_sequence: int = 0

    def __post_init__(self) -> None:
        self.spent_by_day = self.spent_by_day or {}
        self.budget_basis_by_day = self.budget_basis_by_day or {}
        self.attempts_by_event = self.attempts_by_event or {}
        self.nonce_by_slot = self.nonce_by_slot or {}
        self.seen_events = self.seen_events or []
        self.pending_attempts = self.pending_attempts or {}
        if self.daily_gas_budget_usd <= 0 or self.max_event_attempts < 1 or self.max_consecutive_failures < 1:
            raise ValueError("budgets and safety limits must be positive")

    def authorize_attempt(self, event_id: str, now: datetime | None = None) -> None:
        if self.halted:
            raise SafetyStop("runner halted after consecutive failures")
        day = (now or datetime.now(timezone.utc)).date().isoformat()
        if self.spent_by_day.get(day, 0.0) >= self.daily_gas_budget_usd:
            raise SafetyStop("daily gas budget exhausted")
        count = self.attempts_by_event.get(event_id, 0)
        if count >= self.max_event_attempts:
            raise SafetyStop("event attempt limit reached")
        self.attempts_by_event[event_id] = count + 1

    def reserve_worst_case_gas(self, event_id: str, usd: float,
                               now: datetime | None = None,
                               budget_basis: str = "USD_REFERENCE") -> None:
        if usd <= 0:
            raise SafetyStop("unknown or nonpositive worst-case gas budget")
        day = (now or datetime.now(timezone.utc)).date().isoformat()
        if budget_basis not in {"USD_REFERENCE", "MODEL_USDG_USD_1"}:
            raise SafetyStop("unknown daily budget valuation basis")
        prior_basis = self.budget_basis_by_day.get(day)
        existing_spend = self.spent_by_day.get(day, 0.0)
        if existing_spend > 0 and prior_basis is None:
            raise SafetyStop("existing daily paper budget has unknown valuation basis")
        if prior_basis and prior_basis != budget_basis:
            raise SafetyStop("cannot mix real-reference and model gas budgets in one paper day")
        total = existing_spend + usd
        if total > self.daily_gas_budget_usd:
            raise SafetyStop("worst-case gas reserve would exceed daily paper budget")
        self.spent_by_day[day] = total
        self.budget_basis_by_day[day] = budget_basis

    def record_outcome(self, category: str) -> None:
        if category == "KNOWN_FAILURE":
            self.known_failures += 1
            self.consecutive_failures += 1
            if self.consecutive_failures >= self.max_consecutive_failures:
                self.halted = True
        elif category == "SUCCESS":
            self.successful_receipts += 1
            self.consecutive_failures = 0
        elif category == "UNKNOWN":
            self.unknown_outcomes += 1
        elif category == "SKIPPED":
            self.skipped_attempts += 1
        else:
            raise ValueError(f"unknown outcome category: {category}")

    def record_result(self, success: bool) -> None:
        """Compatibility helper; callers should prefer explicit outcome categories."""
        self.record_outcome("SUCCESS" if success else "KNOWN_FAILURE")

    def next_nonce(self, slot: int, initial_nonce: int, account_key: str | None = None) -> int:
        key = str(slot) if account_key is None else f"{slot}:{account_key.lower()}"
        nonce = self.nonce_by_slot.get(key, int(initial_nonce))
        self.nonce_by_slot[key] = nonce + 1
        return nonce

    def record_gas_cost(self, usd: float, now: datetime | None = None) -> None:
        if usd < 0:
            raise ValueError("gas cost cannot be negative")
        day = (now or datetime.now(timezone.utc)).date().isoformat()
        total = self.spent_by_day.get(day, 0.0) + usd
        if total > self.daily_gas_budget_usd:
            raise SafetyStop("gas cost would exceed daily budget")
        self.spent_by_day[day] = total

    @classmethod
    def load(cls, path: Path, **limits: Any) -> "Guard":
        if not path.exists():
            return cls(**limits)
        data = None
        for line in path.read_text().splitlines():
            try:
                candidate = json.loads(line)
            except json.JSONDecodeError:
                continue  # A torn final append leaves the previous durable snapshot usable.
            if isinstance(candidate, dict):
                data = candidate
        if data is None:
            raise SafetyStop("guard journal has no valid snapshot")
        return cls(**limits, spent_by_day=data.get("spent_by_day", {}),
                   attempts_by_event=data.get("attempts_by_event", {}),
                   consecutive_failures=int(data.get("consecutive_failures", 0)),
                   halted=bool(data.get("halted", False)),
                   known_failures=int(data.get("known_failures", 0)),
                   unknown_outcomes=int(data.get("unknown_outcomes", 0)),
                   skipped_attempts=int(data.get("skipped_attempts", 0)),
                   successful_receipts=int(data.get("successful_receipts", 0)),
                   budget_basis_by_day=data.get("budget_basis_by_day", {}),
                   nonce_by_slot=data.get("nonce_by_slot", {}),
                   prediction_offset=int(data.get("prediction_offset", 0)),
                   seen_events=data.get("seen_events", []),
                   pending_attempts=data.get("pending_attempts", {}),
                   save_sequence=int(data.get("save_sequence", 0)))

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.save_sequence += 1
        snapshot = {"schema": 1, "save_sequence": self.save_sequence,
                    "spent_by_day": self.spent_by_day,
                    "budget_basis_by_day": self.budget_basis_by_day,
                    "attempts_by_event": self.attempts_by_event,
                    "consecutive_failures": self.consecutive_failures,
                    "known_failures": self.known_failures,
                    "unknown_outcomes": self.unknown_outcomes,
                    "skipped_attempts": self.skipped_attempts,
                    "successful_receipts": self.successful_receipts,
                    "halted": self.halted, "nonce_by_slot": self.nonce_by_slot,
                    "prediction_offset": self.prediction_offset,
                    "seen_events": self.seen_events,
                    "pending_attempts": self.pending_attempts}
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(snapshot, sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())


def broadcast(*_args: Any, **_kwargs: Any) -> None:
    """Structural network-send boundary: always refuse, in every mode."""
    raise SafetyStop("broadcast transport is not implemented")
