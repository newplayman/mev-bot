"""
bot/slow_arb/rate_limiter.py -- Rate Limiter and 429 Exponential Backoff Controller.

Guarantees:
- Default budget 0.3 rps with zero burst (strict leaky-bucket spacing min_interval = 3.33s).
- Total RPC budget strictly <= 2.0 requests per second (hard cap).
- Exponential backoff on HTTP 429 / Rate Limit errors without double counting.
- Shared single instance across transport, poller, and heartbeat reporting.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class BackoffStats:
    total_requests: int = 0
    total_429_hits: int = 0
    current_backoff_delay_sec: float = 0.0
    consecutive_backoffs: int = 0
    max_backoff_delay_sec: float = 0.0
    backoff_events: List[Dict[str, Any]] = field(default_factory=list)


class RpcRateLimiter:
    """Strict leaky-bucket rate limiter coupled with exponential backoff (zero burst)."""

    def __init__(
        self,
        max_rps: float = 0.3,
        initial_backoff_sec: float = 1.0,
        backoff_multiplier: float = 2.0,
        max_backoff_sec: float = 16.0,
    ) -> None:
        if max_rps > 2.0:
            raise ValueError(f"Hard safety constraint: max_rps ({max_rps}) cannot exceed 2.0 rps.")
        self.max_rps = max_rps
        # Strict spacing: zero burst allowed
        self.min_interval = 1.0 / max_rps if max_rps > 0 else 3.3333333333333335
        self.last_request_time: float = 0.0

        self.initial_backoff_sec = initial_backoff_sec
        self.backoff_multiplier = backoff_multiplier
        self.max_backoff_sec = max_backoff_sec

        self.stats = BackoffStats()

    def acquire(self, mock_time: Optional[float] = None) -> float:
        """Wait if necessary to obey max_rps and active backoff delay. Returns sleep duration."""
        now = time.time() if mock_time is None else mock_time

        sleep_needed = 0.0

        # Backoff check
        if self.stats.current_backoff_delay_sec > 0:
            sleep_needed = max(sleep_needed, self.stats.current_backoff_delay_sec)

        # Strict spacing check: enforce minimum interval from last request (no burst)
        elapsed = now - self.last_request_time
        if elapsed < self.min_interval:
            interval_wait = self.min_interval - elapsed
            sleep_needed = max(sleep_needed, interval_wait)

        if sleep_needed > 0 and mock_time is None:
            time.sleep(sleep_needed)

        # Update last request time based on when the request actually occurs
        self.last_request_time = (time.time() if mock_time is None else mock_time) + sleep_needed
        self.stats.total_requests += 1

        # Clear one-shot backoff delay after waiting it out
        self.stats.current_backoff_delay_sec = 0.0
        return sleep_needed

    def handle_rate_limit_error(
        self,
        error_context: str = "HTTP 429 Too Many Requests",
        timestamp: Optional[float] = None,
    ) -> float:
        """Called when a 429 response is received. Updates exponential backoff."""
        now = time.time() if timestamp is None else timestamp
        self.stats.total_429_hits += 1
        self.stats.consecutive_backoffs += 1

        if self.stats.consecutive_backoffs == 1:
            delay = self.initial_backoff_sec
        else:
            delay = min(
                self.max_backoff_sec,
                self.initial_backoff_sec * (self.backoff_multiplier ** (self.stats.consecutive_backoffs - 1)),
            )

        self.stats.current_backoff_delay_sec = delay
        self.stats.max_backoff_delay_sec = max(self.stats.max_backoff_delay_sec, delay)

        event = {
            "timestamp": now,
            "consecutive_count": self.stats.consecutive_backoffs,
            "backoff_delay_sec": delay,
            "context": error_context,
        }
        self.stats.backoff_events.append(event)
        return delay

    def handle_success(self) -> None:
        """Called after a successful response. Resets consecutive backoffs."""
        self.stats.consecutive_backoffs = 0
        self.stats.current_backoff_delay_sec = 0.0

    def get_stats_dict(self) -> Dict[str, Any]:
        return {
            "max_rps": self.max_rps,
            "min_interval_sec": self.min_interval,
            "total_requests": self.stats.total_requests,
            "total_429_hits": self.stats.total_429_hits,
            "current_backoff_sec": self.stats.current_backoff_delay_sec,
            "consecutive_backoffs": self.stats.consecutive_backoffs,
            "max_backoff_delay_sec": self.stats.max_backoff_delay_sec,
            "recent_events": self.stats.backoff_events[-10:],
        }
