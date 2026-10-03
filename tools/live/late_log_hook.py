#!/usr/bin/env python3
"""
tools/live/late_log_hook.py -- Neutral, dependency-free definitions for late-log invalidation.

Defines the shared LateLogInvalidation exception and order_id_for generator.
Neither tools.shadow nor live_runner is imported here.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Mapping, Optional


class LateLogInvalidation(Exception):
    """Raised before signing or before send_raw when an order was invalidated by a late log."""

    def __init__(
        self,
        info: Optional[Dict[str, Any]] = None,
        *,
        block: Optional[int] = None,
        log_index: Optional[int] = None,
        pool_key: Optional[str] = None,
        late_ms: Optional[float] = None,
    ) -> None:
        self.info: Dict[str, Any] = dict(info) if info is not None else {}
        self.block: Optional[int] = block if block is not None else self.info.get("late_log_block")
        self.log_index: Optional[int] = log_index if log_index is not None else self.info.get("late_log_index")
        self.pool_key: Optional[str] = pool_key if pool_key is not None else self.info.get("late_log_pool_key")
        self.late_ms: Optional[float] = late_ms if late_ms is not None else self.info.get("late_ms")

        if self.block is not None and "late_log_block" not in self.info:
            self.info["late_log_block"] = self.block
        if self.log_index is not None and "late_log_index" not in self.info:
            self.info["late_log_index"] = self.log_index
        if self.pool_key is not None and "late_log_pool_key" not in self.info:
            self.info["late_log_pool_key"] = self.pool_key
        if self.late_ms is not None and "late_ms" not in self.info:
            self.info["late_ms"] = self.late_ms

        oid = self.info.get("order_id")
        msg = f"order {oid} invalidated by late log at ({self.block}, {self.log_index})"
        super().__init__(msg)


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
