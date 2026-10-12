#!/usr/bin/env python3
"""Fail-closed Morpho liquidation burst gate for Base S1 submissions."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from eth_utils import keccak
from s1_gates import S1GateError

MORPHO_BLUE_ADDRESS = "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb"
BASE_MORPHO_BLUE = MORPHO_BLUE_ADDRESS.lower()
LIQUIDATE_TOPIC = "0x" + keccak(
    text="Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)"
).hex()
WINDOW_SECONDS = 60
BURST_LIMIT = 3  # trigger only when count is strictly greater than 3
HIGH_GAS_LIMIT = 500_000  # fixed ceiling for same-day recovery; config cannot raise it


def _event_identity(row: dict[str, Any]) -> str:
    tx_hash = str(row.get("transactionHash", row.get("txHash", ""))).lower()
    log_index = row.get("logIndex")
    if not tx_hash or log_index is None:
        raise ValueError("Morpho liquidation event requires tx hash and logIndex")
    return f"{tx_hash}:{int(log_index, 16) if isinstance(log_index, str) and log_index.startswith('0x') else int(log_index)}"


def is_recorded_liquidation(row: Any) -> bool:
    """Recognize a normalized event row or a real RPC log emitted by Morpho Blue."""
    if not isinstance(row, dict):
        return False
    if row.get("type") == "Liquidation":
        return bool(row.get("txHash") and row.get("blockNumber") is not None and row.get("timestamp") is not None)
    topics = row.get("topics") or []
    return (str(row.get("address", "")).lower() == BASE_MORPHO_BLUE and bool(topics)
            and str(topics[0]).lower() == LIQUIDATE_TOPIC
            and row.get("blockNumber") is not None)


def _timestamp(row: dict[str, Any], observed_at: float) -> float:
    if row.get("type") == "Liquidation":
        return float(row["timestamp"])
    if row.get("block_timestamp") is not None:
        return float(row["block_timestamp"])
    if row.get("blockTimestamp") is not None:
        value = row["blockTimestamp"]
        return float(int(value, 16) if isinstance(value, str) and value.startswith("0x") else value)
    return observed_at


class MorphoCrashGate:
    """Persisted S1 pause latch driven by Morpho Blue Liquidate events."""
    def __init__(self, state_path: Path, events_path: Path,
                 notifier: Callable[[str], None] | None = None,
                 clock: Callable[[], float] = time.time):
        self.state_path = Path(state_path)
        self.events_path = Path(events_path)
        self.notifier = notifier
        self.clock = clock
        self.lock = threading.RLock()
        state = {}
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
        except (OSError, json.JSONDecodeError):
            # Corrupt state must not silently re-enable S1.
            state = {"paused": True, "reason": "crash gate state unreadable", "crash_day": None}
        self.paused = state.get("paused") is True
        self.crash_day = state.get("crash_day")
        self.reason = state.get("reason")
        self.last_scanned_block = int(state.get("last_scanned_block", 0) or 0)
        self.events: deque[tuple[float, str]] = deque()
        for item in state.get("window_events", []):
            try:
                self.events.append((float(item["timestamp"]), str(item["id"])))
            except (KeyError, TypeError, ValueError):
                self.paused = True
                self.reason = "crash gate state has malformed event history"

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"paused": self.paused, "crash_day": self.crash_day,
                   "reason": self.reason, "last_scanned_block": self.last_scanned_block,
                   "window_events": [{"timestamp": ts, "id": ident} for ts, ident in self.events],
                   "updated_utc": datetime.now(timezone.utc).isoformat()}
        tmp = self.state_path.with_name(self.state_path.name + ".tmp")
        tmp.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, self.state_path)

    def _append_event(self, row: dict[str, Any]) -> None:
        self.events_path.parent.mkdir(parents=True, exist_ok=True)
        with self.events_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")

    def set_last_scanned_block(self, block: int) -> None:
        with self.lock:
            self.last_scanned_block = max(self.last_scanned_block, int(block))
            self._save()

    def ingest(self, rows: list[dict[str, Any]], *, observed_at: float | None = None) -> dict[str, Any]:
        now = self.clock() if observed_at is None else float(observed_at)
        with self.lock:
            while self.events and now - self.events[0][0] > WINDOW_SECONDS:
                self.events.popleft()
            existing = {ident for _, ident in self.events}
            ingested = []
            for row in rows:
                if not is_recorded_liquidation(row):
                    continue
                ident = _event_identity(row)
                if ident in existing:
                    continue
                ts = _timestamp(row, now)
                # RPC rows are stamped at observation time. Recorded fixture rows retain
                # their original block timestamp, which keeps the fixture historically faithful.
                self.events.append((ts, ident)); existing.add(ident); ingested.append((row, ident, ts))
            count = sum(1 for ts, _ in self.events if now - ts <= WINDOW_SECONDS)
            if ingested:
                self._append_event({"kind": "morpho_liquidations_observed", "count_60s": count,
                    "event_ids": [ident for _, ident, _ in ingested], "utc": datetime.now(timezone.utc).isoformat()})
            triggered = count > BURST_LIMIT and not self.paused
            if triggered:
                self.paused = True
                self.crash_day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
                self.reason = f"Morpho Liquidate burst: {count} events in {WINDOW_SECONDS}s (> {BURST_LIMIT})"
                event = {"kind": "morpho_crash_pause", "count_60s": count,
                         "threshold": BURST_LIMIT, "window_seconds": WINDOW_SECONDS,
                         "crash_day": self.crash_day, "event_ids": [ident for _, ident in self.events],
                         "reason": self.reason, "utc": datetime.now(timezone.utc).isoformat()}
                self._append_event(event)
                self._save()
                if self.notifier:
                    self.notifier("[BLOCKED] P7 Morpho 清算事件 60 秒窗口超过 3 笔，S1 已锁停；需用户决定恢复")
            elif ingested:
                self._save()
            return {"count_60s": count, "paused": self.paused, "triggered": triggered,
                    "crash_day": self.crash_day, "event_ids": [ident for _, ident, _ in ingested]}

    def require_s1_allowed(self, gas_limit: int, *, today_utc: str | None = None) -> None:
        with self.lock:
            if self.paused:
                raise S1GateError(f"Morpho crash pause is latched: {self.reason or 'manual review required'}")
            day = today_utc or datetime.now(timezone.utc).date().isoformat()
            if self.crash_day == day and int(gas_limit) >= HIGH_GAS_LIMIT:
                raise S1GateError(f"high-gas S1 tier is disabled on crash day (gas_limit >= {HIGH_GAS_LIMIT})")

    def resume_after_user_decision(self, *, acknowledged: bool) -> None:
        if acknowledged is not True:
            raise S1GateError("explicit user decision is required to resume after crash pause")
        with self.lock:
            self.paused = False
            self.reason = None
            self._save()
            self._append_event({"kind": "morpho_crash_pause_resumed_by_user", "crash_day": self.crash_day,
                                "utc": datetime.now(timezone.utc).isoformat()})


def t2_notify_cgen(message: str) -> None:
    """Call the configured t2-notify helper without including credentials or key material."""
    configured = os.environ.get("C112_T2_NOTIFY", "")
    candidate = configured or shutil.which("t2-notify")
    if not candidate:
        t2_root = os.environ.get("T2_ROOT", "")
        if t2_root:
            candidate = str(Path(t2_root) / "bin" / "t2-notify")
    if candidate and Path(candidate).is_file():
        subprocess.run([candidate, message], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
