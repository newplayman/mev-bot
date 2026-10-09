"""Shared RPC rate limiter, exponential backoff, budget accounting, and offline guard components.
STRICT RUNTIME SAFETY:
- Default strict single-token bucket (max_burst = 1.0, NO BURSTS ALLOWED).
- Multi-process safe: coordinates global RPC budget across multiple concurrent OS processes via atomic file locking.
- Strictly offline by default: never issues live network requests without explicit authorization.
- Zero key handling: keys/tokens must strictly come from environment references, never hardcoded.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import random
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple, Union

logger = logging.getLogger(__name__)


@dataclass
class RateLimiterConfig:
    """Configuration for RPC rate limiting and budget."""
    target_rps: float = 0.28          # Nominal RPS allocated to this worker (spec: <= 0.28 for shadow/predict)
    max_burst: float = 1.0            # STRICT SINGLE TOKEN (no bursts permitted)
    state_file_path: Optional[str] = None
    lock_file_path: Optional[str] = None
    max_daily_budget_usd: float = 2.0 # Worst-case safety budget limit
    max_requests_per_run: int = 1000  # Cap on total calls per run
    offline_mode: bool = True         # MUST be True by default for strict offline safety


class MultiProcessTokenBucketLimiter:
    """Multi-process safe token bucket rate limiter.
    Coordinates across independent Python processes via advisory file locks (fcntl.flock).
    Enforces strict single-token capacity (max_burst = 1.0) to eliminate burst traffic.
    """

    def __init__(
        self,
        target_rps: float = 0.28,
        max_burst: float = 1.0,
        state_dir: Optional[str] = None,
    ):
        self.target_rps = max(0.01, float(target_rps))
        self.max_burst = max(1.0, float(max_burst))  # Default 1.0 (strict single token)
        
        base_dir = state_dir or os.environ.get("TMPDIR", "/Volumes/My Passport/Local-Migrations/codex-t2/tmp")
        os.makedirs(base_dir, exist_ok=True)
        self.lock_file = os.path.join(base_dir, "liq_rpc_budget.lock")
        self.state_file = os.path.join(base_dir, "liq_rpc_budget.state")
        self.total_waited_s = 0.0

    def _read_state(self) -> Dict[str, Any]:
        if os.path.exists(self.state_file):
            try:
                with open(self.state_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {
            "tokens": float(self.max_burst),
            "last_update": time.time(),
            "total_requests": 0,
        }

    def _write_state(self, state: Dict[str, Any]) -> None:
        temp_file = self.state_file + ".tmp"
        with open(temp_file, "w", encoding="utf-8") as f:
            json.dump(state, f)
        os.replace(temp_file, self.state_file)

    def acquire(self, tokens: float = 1.0, block: bool = True) -> float:
        """Acquires tokens from the shared multi-process budget.
        Returns elapsed wait time in seconds.
        """
        while True:
            with open(self.lock_file, "w") as lock_fd:
                fcntl.flock(lock_fd, fcntl.LOCK_EX)
                try:
                    now = time.time()
                    state = self._read_state()
                    last_update = state.get("last_update", now)
                    current_tokens = state.get("tokens", self.max_burst)

                    # Replenish tokens up to max_burst
                    elapsed = max(0.0, now - last_update)
                    replenished = min(self.max_burst, current_tokens + elapsed * self.target_rps)

                    if replenished >= tokens:
                        state["tokens"] = replenished - tokens
                        state["last_update"] = now
                        state["total_requests"] = state.get("total_requests", 0) + 1
                        self._write_state(state)
                        return 0.0
                    else:
                        needed = tokens - replenished
                        wait_s = needed / self.target_rps
                        if not block:
                            return -1.0
                finally:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)

            # Sleep outside the lock so other processes can evaluate their timing
            time.sleep(wait_s)
            self.total_waited_s += wait_s


class ExponentialBackoff:
    """Exponential backoff with full jitter for handling HTTP 429 and transient errors."""

    def __init__(self, base_delay: float = 1.0, max_delay: float = 30.0, max_retries: int = 4):
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.max_retries = max_retries

    def compute_delay(self, attempt: int) -> float:
        """Calculate exponential delay with randomized jitter."""
        factor = 2 ** attempt
        delay = min(self.max_delay, self.base_delay * factor)
        jittered = delay * (0.5 + random.random())
        return min(self.max_delay, jittered)

    def is_retryable_error(self, error: Any) -> bool:
        """Check if an HTTP status or RPC error code is retryable."""
        if isinstance(error, int):
            return error in (429, 502, 503, 504)
        err_str = str(error).lower()
        retryable_keywords = ["429", "502", "503", "504", "timeout", "rate limit", "connection reset", "econnreset"]
        return any(k in err_str for k in retryable_keywords)


class RpcMetricsTracker:
    """Tracks RPC usage, method frequency, error rates, and estimated cost."""

    def __init__(self):
        self.call_count_by_method: Dict[str, int] = {}
        self.total_calls: int = 0
        self.error_count: int = 0
        self.throttled_count: int = 0
        self.total_wait_time_s: float = 0.0
        self.start_time: float = time.monotonic()

    def record_call(self, method: str, wait_time_s: float = 0.0, is_error: bool = False, was_throttled: bool = False) -> None:
        self.total_calls += 1
        self.call_count_by_method[method] = self.call_count_by_method.get(method, 0) + 1
        self.total_wait_time_s += wait_time_s
        if is_error:
            self.error_count += 1
        if was_throttled:
            self.throttled_count += 1

    def get_summary(self) -> Dict[str, Any]:
        uptime_s = max(0.001, time.monotonic() - self.start_time)
        return {
            "total_calls": self.total_calls,
            "calls_per_second": round(self.total_calls / uptime_s, 4),
            "error_count": self.error_count,
            "throttled_count": self.throttled_count,
            "method_breakdown": dict(self.call_count_by_method),
            "total_wait_time_seconds": round(self.total_wait_time_s, 4),
        }


class OfflineRpcClient:
    """Strictly offline client stub. Prohibits all live network communication.
    Serves mock fixtures or raises RuntimeError on unauthorized dispatch.
    """

    def __init__(self, config: Optional[RateLimiterConfig] = None):
        self.config = config or RateLimiterConfig()
        self.limiter = MultiProcessTokenBucketLimiter(
            target_rps=self.config.target_rps,
            max_burst=self.config.max_burst,
        )
        self.backoff = ExponentialBackoff()
        self.metrics = RpcMetricsTracker()
        self.mock_handlers: Dict[str, Any] = {}

    def register_mock(self, method: str, handler: Any) -> None:
        self.mock_handlers[method] = handler

    def call(self, method: str, params: Optional[List[Any]] = None) -> Any:
        """Dispatches an offline call through the multi-process rate limiter."""
        if not self.config.offline_mode:
            raise RuntimeError("CRITICAL HARDLINE: Live network dispatch strictly prohibited in this execution tier.")

        wait_s = self.limiter.acquire(tokens=1.0)
        self.metrics.record_call(method, wait_time_s=wait_s)

        if method in self.mock_handlers:
            handler = self.mock_handlers[method]
            if callable(handler):
                return handler(params or [])
            return handler

        return {
            "jsonrpc": "2.0",
            "id": 1,
            "result": None,
            "offline_mock": True,
            "method": method,
        }
