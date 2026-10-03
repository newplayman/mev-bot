#!/usr/bin/env python3
"""
tools/shadow/late_log.py -- R20-FEEDORDER: tracker and invalidation state for out-of-order logs across subscriptions.

Tracks active pending orders and invalidates them if a late-arriving log touches any leg
with (block, logIndex) <= (quote_block, trigger_log_index).
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from typing import Any, Dict, Mapping, Optional, Set

from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS


def order_id_for(order: Mapping[str, Any]) -> str:
    """Deterministic, ledger-safe id ([A-Za-z0-9_.:-]{1,80}) for a shadow order (they carry no order_id)."""
    run = "".join(c for c in str(order.get("run_id") or "run") if c.isalnum() or c in "_.-")[:30] or "run"
    idx = order.get("signal_log_index")
    ident = json.dumps(
        [order.get("run_id"), idx, order.get("detected_at_utc"), order.get("pool_cheap"), order.get("pool_expensive"),
         (order.get("arb_plan") or {}).get("amountIn")], sort_keys=True, default=str,
    )
    digest = hashlib.sha256(ident.encode()).hexdigest()[:10]
    return f"lr-{run}-{idx if isinstance(idx, int) else 'x'}-{digest}"


class LateLogInvalidation(BaseException):
    """Raised before signing or before send_raw when an order was invalidated by a late log."""
    def __init__(self, info: Dict[str, Any]) -> None:
        super().__init__(f"order {info.get('order_id')} invalidated by late log at ({info.get('late_log_block')}, {info.get('late_log_index')})")
        self.info = info


def extract_log_pool_key(log: Dict[str, Any], v4_manager_addr: Optional[str] = None) -> str:
    """Extract canonical pool key from a raw log:
    For V4 PoolManager: f'{manager_addr}:{pool_id}'
    For V2/V3: pool address (lowercase).
    """
    raw_addr = log.get("address")
    if not isinstance(raw_addr, str):
        return "unknown"
    addr = raw_addr.lower()
    mgr = (v4_manager_addr or V4_POOL_MANAGER_ADDRESS).lower()
    if addr == mgr:
        topics = log.get("topics")
        if isinstance(topics, list) and len(topics) > 1 and isinstance(topics[1], str):
            return f"{addr}:{topics[1].lower()}"
    return addr


def pool_key_for_leg(pool: str, meta: Optional[Dict[str, Any]] = None, v4_manager_addr: Optional[str] = None) -> str:
    """Extract canonical pool key for an order leg."""
    mgr = (v4_manager_addr or V4_POOL_MANAGER_ADDRESS).lower()
    if meta is not None and (meta.get("is_v4") or meta.get("venue") == "v4"):
        pid = meta.get("pool_id") or pool
        return f"{mgr}:{str(pid).lower()}"
    # If pool already contains the manager prefix or is a 64-char pool_id
    p_str = str(pool).lower()
    if p_str.startswith("0x") and len(p_str) == 66:
        # pool_id format
        return f"{mgr}:{p_str}"
    return p_str


class LateLogTracker:
    def __init__(self, enabled: bool = False) -> None:
        self.enabled = enabled
        self._lock = threading.Lock()
        self._active: Dict[str, Dict[str, Any]] = {}
        self.late_log_invalidated = 0
        self.late_log_seen_same_block = 0

    def register_order(
        self,
        order_id: str,
        quote_block: int,
        trigger_log_index: Optional[int],
        leg_pool_keys: Set[str],
        created_mono_ns: Optional[int] = None,
    ) -> None:
        if not self.enabled:
            return
        if created_mono_ns is None:
            created_mono_ns = time.monotonic_ns()
        with self._lock:
            # Keep active set bounded
            if len(self._active) > 256:
                oldest_k = next(iter(self._active))
                del self._active[oldest_k]
            self._active[order_id] = {
                "quote_block": int(quote_block),
                "trigger_log_index": int(trigger_log_index) if trigger_log_index is not None else -1,
                "leg_pool_keys": {k.lower() for k in leg_pool_keys},
                "created_mono_ns": created_mono_ns,
                "invalidated": False,
                "invalidation_info": None,
            }

    def on_log(
        self,
        pool_key: str,
        block: int,
        log_index: int,
        received_mono_ns: Optional[int] = None,
    ) -> None:
        if not self.enabled:
            return
        if not self._active:
            return
        pool_key = pool_key.lower()
        if received_mono_ns is None:
            received_mono_ns = time.monotonic_ns()
        with self._lock:
            for oid, entry in self._active.items():
                if entry["invalidated"]:
                    continue
                if pool_key not in entry["leg_pool_keys"]:
                    continue
                trig_idx = entry["trigger_log_index"]
                is_earlier_or_equal = (block < entry["quote_block"]) or (block == entry["quote_block"] and log_index <= trig_idx)
                if is_earlier_or_equal:
                    late_ms = max(0.0, (received_mono_ns - entry["created_mono_ns"]) / 1e6)
                    entry["invalidated"] = True
                    entry["invalidation_info"] = {
                        "order_id": oid,
                        "late_log_block": block,
                        "late_log_index": log_index,
                        "late_log_pool_key": pool_key,
                        "late_ms": round(late_ms, 3),
                    }
                    if block == entry["quote_block"]:
                        self.late_log_seen_same_block += 1

    def check_invalidation(self, order_id: str) -> Optional[Dict[str, Any]]:
        """Called by executor thread: thread-safe check if order was invalidated."""
        if not self.enabled:
            return None
        with self._lock:
            entry = self._active.get(order_id)
            if entry and entry["invalidated"]:
                return dict(entry["invalidation_info"])
            return None

    def mark_completed(self, order_id: str, invalidated: bool = False) -> None:
        """Called by executor thread when order finishes processing."""
        if not self.enabled:
            return
        with self._lock:
            if order_id in self._active:
                if invalidated:
                    self.late_log_invalidated += 1
                del self._active[order_id]
