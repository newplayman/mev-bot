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
CRASH_TIER_CLEAR_SECONDS = 10 * 60
CRASH_TIER_COOLDOWN_SECONDS = 30 * 60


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
        self.crash_tier = str(state.get("crash_tier", "off"))
        if self.crash_tier not in {"off", "armed", "active", "cooling"}:
            self.paused = True
            self.crash_tier = "off"
            self.reason = "crash tier state invalid"
        self.crash_window_id = state.get("crash_window_id")
        self.cooldown_until = float(state.get("cooldown_until", 0) or 0)
        self.below_burst_since = (None if state.get("below_burst_since") is None
                                  else float(state["below_burst_since"]))
        self.crash_tier_reverts = int(state.get("crash_tier_reverts", 0) or 0)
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
                   "crash_tier": self.crash_tier, "crash_window_id": self.crash_window_id,
                   "cooldown_until": self.cooldown_until,
                   "below_burst_since": self.below_burst_since,
                   "crash_tier_reverts": self.crash_tier_reverts,
                   "window_events": [{"timestamp": ts, "id": ident} for ts, ident in self.events],
                   "updated_utc": datetime.now(timezone.utc).isoformat()}
        tmp = self.state_path.with_name(self.state_path.name + ".tmp")
        tmp.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, self.state_path)

    def _append_event(self, row: dict[str, Any]) -> None:
        self.events_path.parent.mkdir(parents=True, exist_ok=True)
        with self.events_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")

    def _sync_persisted_state(self) -> None:
        """Honor revocation and tier transitions written by a one-shot control command."""
        try:
            state=json.loads(self.state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError,json.JSONDecodeError):
            self.paused=True;self.crash_tier="off";self.reason="crash gate state unreadable"
            return
        self.paused=state.get("paused") is True
        self.crash_day=state.get("crash_day")
        self.reason=state.get("reason")
        tier=str(state.get("crash_tier","off"))
        if tier not in {"off","armed","active","cooling"}:
            tier="off";self.paused=True;self.reason="crash tier state invalid"
        self.crash_tier=tier
        self.crash_window_id=state.get("crash_window_id")
        self.cooldown_until=float(state.get("cooldown_until",0) or 0)
        self.below_burst_since=(None if state.get("below_burst_since") is None
                                else float(state["below_burst_since"]))
        self.crash_tier_reverts=int(state.get("crash_tier_reverts",0) or 0)
        self.last_scanned_block=max(self.last_scanned_block,int(state.get("last_scanned_block",0) or 0))
        self.events=deque()
        for item in state.get("window_events",[]):
            try:self.events.append((float(item["timestamp"]),str(item["id"])))
            except (KeyError,TypeError,ValueError):
                self.paused=True;self.reason="crash gate state has malformed event history"
                self.events.clear();break

    def set_last_scanned_block(self, block: int) -> None:
        with self.lock:
            self._sync_persisted_state()
            self.last_scanned_block = max(self.last_scanned_block, int(block))
            self._save()

    def ingest(self, rows: list[dict[str, Any]], *, observed_at: float | None = None) -> dict[str, Any]:
        now = self.clock() if observed_at is None else float(observed_at)
        with self.lock:
            self._sync_persisted_state()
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
            if self.crash_tier in {"armed", "active"}:
                if count <= BURST_LIMIT:
                    if self.below_burst_since is None:
                        self.below_burst_since = now
                    elif now - self.below_burst_since >= CRASH_TIER_CLEAR_SECONDS:
                        self._exit_crash_tier_locked("60 秒清算数回落至 ≤3 并持续 10 分钟")
                else:
                    self.below_burst_since = None
                if self.crash_tier in {"armed", "active"}:
                    self._save()
            elif ingested:
                self._save()
            return {"count_60s": count, "paused": self.paused, "triggered": triggered,
                    "crash_day": self.crash_day, "event_ids": [ident for _, ident, _ in ingested]}

    def _notify_transition(self, message: str) -> None:
        if self.notifier:
            self.notifier(message)

    def _exit_crash_tier_locked(self, reason: str) -> None:
        if self.crash_tier == "off":
            return
        previous = self.crash_tier
        window_id = self.crash_window_id
        self.crash_tier = "off"
        self.paused = True
        self.reason = f"crash tier exited: {reason}; P7 pause remains latched"
        self.cooldown_until = 0
        self.below_burst_since = None
        self.crash_tier_reverts = 0
        self._append_event({"kind": "crash_tier_exited", "from": previous,
            "window_id": window_id, "reason": reason,
            "utc": datetime.now(timezone.utc).isoformat()})
        self._save()
        self._notify_transition(f"[BLOCKED] 崩盘档已退出并回到 P7 锁停：{reason}；需用户决定是否恢复")

    def _finish_cooldown_locked(self) -> None:
        if self.crash_tier=="cooling" and self.cooldown_until>0 and self.clock()>=self.cooldown_until:
            self._exit_crash_tier_locked("30 分钟冷却结束；P7 锁停继续")

    def arm_crash_tier(self, window_id: str, *, user_ack: bool) -> None:
        if user_ack is not True:
            raise S1GateError("explicit crash-tier user acknowledgment is required")
        window_id = str(window_id).strip()
        if not window_id or len(window_id) > 128:
            raise S1GateError("crash-tier window id is required and must be at most 128 characters")
        with self.lock:
            self._sync_persisted_state()
            if not self.paused or not self.crash_day or not self.reason:
                raise S1GateError("crash tier requires an existing P7 Morpho-burst pause")
            if self.crash_tier in {"armed", "active"}:
                if self.crash_window_id == window_id:
                    return
                raise S1GateError("another crash-tier window is already armed or active")
            if self.crash_tier == "cooling":
                raise S1GateError("crash tier is cooling; user must wait for cooldown and decide")
            self.crash_tier = "armed"
            self.crash_window_id = window_id
            self.cooldown_until = 0
            self.below_burst_since = None
            self.crash_tier_reverts = 0
            self.reason = f"P7 pause acknowledged for crash window {window_id}"
            self._append_event({"kind": "crash_tier_armed", "window_id": window_id,
                "utc": datetime.now(timezone.utc).isoformat()})
            self._save()
            self._notify_transition(f"[DONE] 崩盘档已按用户确认进入 armed：窗口 {window_id}")

    def tier_status(self) -> dict[str, Any]:
        with self.lock:
            self._sync_persisted_state()
            self._finish_cooldown_locked()
            now = self.clock()
            remaining = max(0.0, self.cooldown_until - now) if self.crash_tier == "cooling" else 0.0
            return {"crash_tier": self.crash_tier, "window_id": self.crash_window_id,
                    "paused": self.paused, "cooldown_remaining_s": remaining,
                    "revert_streak": self.crash_tier_reverts,
                    "below_burst_since": self.below_burst_since}

    def revoke_crash_tier(self, window_id: str, *, acknowledged: bool) -> None:
        if acknowledged is not True:
            raise S1GateError("explicit user revocation is required")
        with self.lock:
            self._sync_persisted_state()
            if self.crash_tier == "off":
                raise S1GateError("no crash tier is active to revoke")
            if str(window_id).strip()!=str(self.crash_window_id):
                raise S1GateError("crash-tier revocation window id does not match active window")
            self._exit_crash_tier_locked("user revoked crash-tier authorization")

    def record_crash_tier_result(self, *, status: int, net_pnl_usd: float | None,
                                 tx_hash: str, gas_cost_usd: float) -> bool:
        with self.lock:
            self._sync_persisted_state()
            if self.crash_tier != "active":
                return False
            if status == 0:
                self.crash_tier_reverts += 1
            else:
                self.crash_tier_reverts = 0
            reason = None
            if status == 1 and net_pnl_usd is not None and float(net_pnl_usd) < 0:
                reason = "one realized net-loss receipt"
            elif self.crash_tier_reverts >= 2:
                reason = "two consecutive reverted receipts"
            self._append_event({"kind": "crash_tier_result", "window_id": self.crash_window_id,
                "tx_hash": tx_hash, "status": status, "net_pnl_usd": net_pnl_usd,
                "gas_cost_usd": gas_cost_usd, "consecutive_reverts": self.crash_tier_reverts,
                "utc": datetime.now(timezone.utc).isoformat()})
            if reason:
                self.crash_tier = "cooling"
                self.cooldown_until = self.clock() + CRASH_TIER_COOLDOWN_SECONDS
                self.paused = True
                self.reason = f"crash tier cooldown: {reason}"
                self._append_event({"kind": "crash_tier_cooling_started", "window_id": self.crash_window_id,
                    "cooldown_seconds": CRASH_TIER_COOLDOWN_SECONDS,
                    "cooldown_until": self.cooldown_until, "reason": reason,
                    "utc": datetime.now(timezone.utc).isoformat()})
                self._save()
                self._notify_transition(f"[BLOCKED] 崩盘档触发 30 分钟冷却：{reason}；S1 保持暂停")
                return True
            self._save()
            return False

    def require_s1_allowed(self, gas_limit: int = 0, *, today_utc: str | None = None,
                           tier: str = "normal") -> None:
        with self.lock:
            self._sync_persisted_state()
            self._finish_cooldown_locked()
            if tier == "crash":
                if not self.paused or not self.crash_day:
                    raise S1GateError("crash tier requires an existing P7 Morpho-burst pause")
                if self.crash_tier == "cooling":
                    remaining = max(0.0, self.cooldown_until - self.clock())
                    raise S1GateError(f"crash tier cooling for {remaining:.0f}s; P7 pause remains latched")
                if self.crash_tier == "off":
                    raise S1GateError("crash tier requires user acknowledgment while P7 pause is latched")
                if self.crash_tier == "armed":
                    self.crash_tier = "active"
                    self._append_event({"kind": "crash_tier_activated", "window_id": self.crash_window_id,
                        "utc": datetime.now(timezone.utc).isoformat()})
                    self._save()
                    self._notify_transition(f"[DONE] 崩盘档窗口 {self.crash_window_id} 已 active")
                return
            if self.paused:
                raise S1GateError(f"Morpho crash pause is latched: {self.reason or 'manual review required'}")

    def resume_after_user_decision(self, *, acknowledged: bool) -> None:
        if acknowledged is not True:
            raise S1GateError("explicit user decision is required to resume after crash pause")
        with self.lock:
            self._sync_persisted_state()
            self.paused = False
            self.reason = None
            self.crash_tier = "off"
            self.crash_window_id = None
            self.cooldown_until = 0
            self.below_burst_since = None
            self.crash_tier_reverts = 0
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
