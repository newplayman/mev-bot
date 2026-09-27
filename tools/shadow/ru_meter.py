#!/usr/bin/env python3
"""
tools/shadow/ru_meter.py -- R18-C3: per-method RU (Chainstack "Request
Unit") accounting + an hourly token-bucket budget, used by
tools/shadow/pipeline.py and tools/shadow/ws_feed.py to (a) make the
shadow runner's actual Chainstack spend VISIBLE (a line appended to
ru_meter.jsonl every --ru-meter-flush-interval-seconds, default 60s) and
(b) enforce --ru-budget-per-hour (default 80,000) by degrading optional,
RU-heavy features once the budget is exhausted, in a fixed priority order
that never touches the `logs` subscription itself (see
SignalPipeline._maybe_apply_ru_degradation in pipeline.py).

CHAINSTACK_RU_WEIGHTS IS AN ESTIMATE, NOT A BILLING GUARANTEE: Chainstack
does not publish a simple flat per-method RU table the way some other
providers do (their cost model varies by plan/tier and by response size for
some methods); these weights are this project's own best-effort operating
assumption, calibrated against the ballpark this package's other cost
constants already use elsewhere (e.g. tools/alchemy_audit_client.py's
CU_WEIGHTS, a DIFFERENT provider's own published compute-unit table, reused
here only as a plausible order-of-magnitude reference point -- Chainstack's
real RU cost per call is NOT identical to Alchemy's CU cost per call). Used
for internal RU-budget bookkeeping and degradation decisions only; never
presented anywhere as an exact Chainstack invoice figure.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

# See module docstring: an ASSUMED estimate for internal budget accounting,
# not a Chainstack-published rate card. "1 RU per WS push" (ws_log_push /
# ws_new_head_push) matches the free-plan assumption already documented in
# tools/shadow/runner.py's R17-SHADOW-FEEDCLOCK note (measured ~36,000
# RU/hour from a 24/7 newHeads subscription at ~9.92 blocks/s == ~1 RU per
# push). The eth_call/eth_getLogs/eth_getTransactionByHash weights below are
# this project's own placeholder for "a full JSON-RPC method call", not a
# per-provider-tier lookup.
CHAINSTACK_RU_WEIGHTS: Dict[str, int] = {
    "ws_log_push": 1,
    "ws_new_head_push": 1,
    "eth_subscribe": 1,
    "eth_call": 20,
    "eth_getLogs": 20,
    "eth_getTransactionByHash": 20,
    "eth_blockNumber": 10,
    # R18-C4: one cheap single-value read, used only to refresh base_fee_wei
    # every --market-refs-refresh-interval-seconds (default 60s) -- same
    # ballpark as eth_blockNumber, not a per-provider-tier lookup either.
    "eth_gasPrice": 10,
}
DEFAULT_RU_WEIGHT = 10  # any method not listed above


def ru_weight_for(method: str) -> int:
    return CHAINSTACK_RU_WEIGHTS.get(method, DEFAULT_RU_WEIGHT)


class RuMeter:
    """
    Per-method call counters, with a periodic (default 60s) JSONL flush to
    `out_path` (ru_meter.jsonl in the run's own output directory) --
    zero-cost / zero-I/O when out_path is None (the default, used by every
    unit test that does not care about this file).
    """

    def __init__(self, out_path: Optional[Path] = None, flush_interval_seconds: float = 60.0) -> None:
        self.out_path = Path(out_path) if out_path is not None else None
        self.flush_interval_seconds = flush_interval_seconds
        self.window_counts: Dict[str, int] = {}
        self.cumulative_counts: Dict[str, int] = {}
        self.flushes_written = 0
        self._fh = None
        if self.out_path is not None:
            self.out_path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(self.out_path, "a", encoding="utf-8")
        self._last_flush_monotonic = time.monotonic()

    def record(self, method: str, n: int = 1) -> float:
        """Counts n calls to `method`; returns the estimated RU cost of
        just this call (n * ru_weight_for(method)), for callers (e.g. an RU
        token bucket) that want to consume it immediately."""
        self.window_counts[method] = self.window_counts.get(method, 0) + n
        self.cumulative_counts[method] = self.cumulative_counts.get(method, 0) + n
        return n * ru_weight_for(method)

    @staticmethod
    def _ru_total(counts: Dict[str, int]) -> int:
        return sum(n * ru_weight_for(m) for m, n in counts.items())

    def maybe_flush(self, now_monotonic: Optional[float] = None) -> bool:
        now = time.monotonic() if now_monotonic is None else now_monotonic
        if now - self._last_flush_monotonic < self.flush_interval_seconds:
            return False
        self.flush(now_monotonic=now)
        return True

    def flush(self, now_monotonic: Optional[float] = None) -> Dict[str, Any]:
        record = {
            "schema_version": "r18-ru-meter/1.0",
            "ts_utc": time.time(),
            "window_seconds": self.flush_interval_seconds,
            "window_counts": dict(self.window_counts),
            "window_ru_estimate": self._ru_total(self.window_counts),
            "cumulative_counts": dict(self.cumulative_counts),
            "cumulative_ru_estimate": self._ru_total(self.cumulative_counts),
        }
        if self._fh is not None:
            self._fh.write(json.dumps(record, sort_keys=True) + "\n")
            self._fh.flush()
            os.fsync(self._fh.fileno())
            self.flushes_written += 1
        self.window_counts = {}
        self._last_flush_monotonic = time.monotonic() if now_monotonic is None else now_monotonic
        return record

    def write_event(self, event_type: str, **fields: Any) -> None:
        """Q1 review addition: an immediate (not waiting for the next
        periodic flush), out-of-band line for a discrete state-change event
        -- currently used for RU-budget degradation level changes (ts,
        level, tokens, direction, step), so a daily report can compute what
        fraction of session time ran degraded without having to interpolate
        between 60s-apart flush lines. A no-op when out_path was None (the
        default for unit tests)."""
        if self._fh is None:
            return
        record = {"schema_version": "r18-ru-meter-event/1.0", "event": event_type, "ts_utc": time.time(), **fields}
        self._fh.write(json.dumps(record, sort_keys=True, default=str) + "\n")
        self._fh.flush()
        os.fsync(self._fh.fileno())

    def close(self) -> None:
        if self._fh is not None:
            if self.window_counts:  # avoid writing a meaningless all-zero final line
                self.flush()
            self._fh.close()
            self._fh = None


class RuBudget:
    """
    A simple hourly token bucket: starts FULL (so a short-lived run, or a
    unit test, never spuriously appears "exhausted"), refills continuously
    at budget_per_hour / 3600 tokens/second, capped at budget_per_hour.
    """

    def __init__(self, budget_per_hour: int) -> None:
        self.budget_per_hour = float(budget_per_hour)
        self.rate_per_second = self.budget_per_hour / 3600.0
        self.tokens = self.budget_per_hour
        self._last_refill_monotonic = time.monotonic()

    def _refill(self, now_monotonic: Optional[float] = None) -> None:
        now = time.monotonic() if now_monotonic is None else now_monotonic
        elapsed = max(0.0, now - self._last_refill_monotonic)
        self.tokens = min(self.budget_per_hour, self.tokens + elapsed * self.rate_per_second)
        self._last_refill_monotonic = now

    def consume(self, ru: float, now_monotonic: Optional[float] = None) -> None:
        """Spends `ru` tokens (may drive the bucket negative -- deliberately
        NOT clamped at 0: a budget that is already exhausted should keep
        recording how far over it is, rather than hiding the overshoot).
        `now_monotonic` is exposed only for deterministic testing of the
        refill math; production callers omit it (uses time.monotonic())."""
        self._refill(now_monotonic)
        self.tokens -= ru

    def exhausted(self) -> bool:
        self._refill()
        return self.tokens <= 0.0
