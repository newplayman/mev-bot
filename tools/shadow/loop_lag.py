"""R20-LOOPSTALL: asyncio event-loop latency probe (purely local, zero RPC).

The shadow runner is a single-threaded asyncio process: the Chainstack logs
WS reader, the public sequencer-feed reader (the --block-clock feed source of
feed_head) and every synchronous pipeline callback share ONE event loop, so
anything that blocks the loop starves the feed reader and surfaces as
FEED_STALLED_LAG (2026-09-30 S3: lag_feed_stalled=656 in 52 min). This probe
is the direct measurement of that: a task that asks for `sleep(interval)` and
records how long it REALLY took to get control back. Healthy: ~interval.
Anything much larger is time the loop was blocked by somebody else.

Reported (see LoopLagProbe.summary, written into the stats snapshots and
run_summary.json under "event_loop_lag"):
  max_interval_ms / p50_interval_ms / p99_interval_ms, count_gt_250ms,
  count_gt_1000ms  -- all over the ACTUAL measured interval (not interval
  minus the requested sleep). max/count_* cover the whole run; p50/p99 cover
  the last `window` samples (a bounded ring, so memory never grows).
"""
from __future__ import annotations

import asyncio
import time
import types
from collections import deque
from typing import Any, Deque, Dict, Optional

DEFAULT_PROBE_INTERVAL_SECONDS = 0.1
DEFAULT_WINDOW_SAMPLES = 20000  # ~33 minutes at 100 ms


@types.coroutine
def yield_to_loop():
    """`await yield_to_loop()` == one bare event-loop turn, exactly what
    `await asyncio.sleep(0)` does -- but it does not go through
    asyncio.sleep, so tests (and callers) that monkeypatch asyncio.sleep to
    observe/skip the feeds' backoff sleeps are not affected by the R20
    per-frame yield points."""
    yield


class LoopLagProbe:
    def __init__(
        self, interval_seconds: float = DEFAULT_PROBE_INTERVAL_SECONDS, window: int = DEFAULT_WINDOW_SAMPLES,
    ) -> None:
        self.interval_seconds = interval_seconds
        self._window: Deque[float] = deque(maxlen=max(1, window))
        self.samples = 0
        self.max_interval_s = 0.0
        self.count_gt_250ms = 0
        self.count_gt_1000ms = 0

    def record(self, interval_s: float) -> None:
        """Records one measured interval (seconds). Pure -- unit-testable."""
        self.samples += 1
        self._window.append(interval_s)
        if interval_s > self.max_interval_s:
            self.max_interval_s = interval_s
        if interval_s > 0.25:
            self.count_gt_250ms += 1
        if interval_s > 1.0:
            self.count_gt_1000ms += 1

    async def run(self) -> None:
        """Runs until cancelled."""
        prev = time.monotonic()
        while True:
            await asyncio.sleep(self.interval_seconds)
            now = time.monotonic()
            self.record(now - prev)
            prev = now

    def summary(self) -> Dict[str, Any]:
        try:
            window = sorted(list(self._window))
        except RuntimeError:  # deque mutated by the loop thread mid-copy (watchdog thread only)
            window = []

        def _pct(q: float) -> Optional[float]:
            if not window:
                return None
            return round(window[min(len(window) - 1, int(len(window) * q))] * 1000.0, 3)

        return {
            "probe_interval_ms": round(self.interval_seconds * 1000.0, 3),
            "samples": self.samples,
            "window_samples": len(window),
            "max_interval_ms": round(self.max_interval_s * 1000.0, 3),
            "p50_interval_ms": _pct(0.50),
            "p99_interval_ms": _pct(0.99),
            "count_gt_250ms": self.count_gt_250ms,
            "count_gt_1000ms": self.count_gt_1000ms,
        }
