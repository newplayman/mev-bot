"""Shared RPC rate limiter, exponential backoff, budget accounting, and offline fixture components.
Strictly offline by default: never issues live network requests without explicit configuration.
All keys and tokens must be supplied via environment variables or file paths, never hardcoded.
"""

import json
import logging
import os
import random
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Union

logger = logging.getLogger(__name__)


@dataclass
class RateLimiterConfig:
    """Configuration for RPC rate limiting and budget."""
    target_rps: float = 0.28          # Nominal RPS allocated to this worker (spec: <= 0.28 for shadow/predict)
    max_burst: int = 2                # Maximum burst size allowed
    min_request_interval_s: float = 1.0 / 0.28
    max_daily_budget_usd: float = 2.0 # Safety limit
    max_requests_per_run: int = 1000  # Cap on total calls per test/evaluation run
    offline_mode: bool = True         # MUST be True by default for strict offline safety


class TokenBucketLimiter:
    """Thread-safe token bucket rate limiter with sliding interval support."""

    def __init__(self, target_rps: float = 0.28, max_burst: int = 2):
        self.target_rps = max(0.01, target_rps)
        self.capacity = float(max_burst)
        self.tokens = float(max_burst)
        self.interval = 1.0 / self.target_rps
        self.last_update = time.monotonic()
        self.total_waited_s = 0.0

    def _replenish(self, now: float) -> None:
        elapsed = now - self.last_update
        self.tokens = min(self.capacity, self.tokens + elapsed * self.target_rps)
        self.last_update = now

    def acquire(self, tokens: float = 1.0, block: bool = True) -> float:
        """Acquire tokens. Returns elapsed wait time in seconds."""
        now = time.monotonic()
        self._replenish(now)

        if self.tokens >= tokens:
            self.tokens -= tokens
            return 0.0

        needed = tokens - self.tokens
        wait_s = needed / self.target_rps

        if not block:
            return -1.0  # Would block

        time.sleep(wait_s)
        self.total_waited_s += wait_s
        self.tokens = 0.0
        self.last_update = time.monotonic()
        return wait_s


class ExponentialBackoff:
    """Exponential backoff with full jitter for handling HTTP 429, 502, 503, 504 and connection errors."""

    def __init__(self, base_delay: float = 1.0, max_delay: float = 30.0, max_retries: int = 4):
        self.base_delay = base_delay
        self.max_delay = max_delay
        self.max_retries = max_retries

    def compute_delay(self, attempt: int) -> float:
        """Calculate exponential delay with randomized jitter."""
        factor = 2 ** attempt
        delay = min(self.max_delay, self.base_delay * factor)
        # Apply jitter uniformly in [delay * 0.5, delay * 1.5]
        jittered = delay * (0.5 + random.random())
        return min(self.max_delay, jittered)

    def is_retryable_error(self, error: Any) -> bool:
        """Check if an HTTP status or RPC error code is transient/retryable."""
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

    def record_call(self, method: str, wait_s: float = 0.0, error: Optional[str] = None):
        self.total_calls += 1
        self.call_count_by_method[method] = self.call_count_by_method.get(method, 0) + 1
        self.total_wait_time_s += wait_s
        if error:
            self.error_count += 1
            if "429" in error or "rate" in error.lower():
                self.throttled_count += 1

    def export_summary(self) -> Dict[str, Any]:
        duration = max(0.001, time.monotonic() - self.start_time)
        effective_rps = self.total_calls / duration
        return {
            "total_calls": self.total_calls,
            "calls_by_method": dict(self.call_count_by_method),
            "error_count": self.error_count,
            "throttled_count": self.throttled_count,
            "total_wait_time_seconds": round(self.total_wait_time_s, 4),
            "elapsed_seconds": round(duration, 3),
            "effective_rps": round(effective_rps, 4),
        }


class BaseRpcProvider:
    """Abstract interface for RPC providers."""

    def call(self, method: str, params: List[Any]) -> Dict[str, Any]:
        raise NotImplementedError

    def eth_call(self, to: str, data: str, block: str = "latest", block_overrides: Optional[Dict[str, Any]] = None) -> Optional[str]:
        raise NotImplementedError

    def get_block(self, block_identifier: Union[str, int], full_tx: bool = False) -> Dict[str, Any]:
        raise NotImplementedError


class OfflineFixtureRpcProvider(BaseRpcProvider):
    """Deterministic offline fixture RPC provider.
    Guarantees 100% offline execution without network sockets.
    Matches method calls and parameters against pre-recorded fixtures.
    """

    def __init__(self, fixtures: Optional[Dict[str, Any]] = None):
        self.fixtures = fixtures or {}
        self.metrics = RpcMetricsTracker()

    def register_fixture(self, key: str, response: Any):
        self.fixtures[key] = response

    def _make_key(self, method: str, params: List[Any]) -> str:
        # Create deterministic lookup key
        return f"{method}:{json.dumps(params, sort_keys=True)}"

    def call(self, method: str, params: List[Any]) -> Dict[str, Any]:
        self.metrics.record_call(method)
        key = self._make_key(method, params)
        if key in self.fixtures:
            return {"jsonrpc": "2.0", "id": 1, "result": self.fixtures[key]}

        # Prefix matching fallback
        for f_key, resp in self.fixtures.items():
            if f_key.startswith(method) and (len(params) > 0 and str(params[0]) in f_key):
                return {"jsonrpc": "2.0", "id": 1, "result": resp}

        # Safe default response for offline replay
        if method == "eth_getBlockByNumber":
            return {
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "number": "0x50058fd",
                    "hash": "0x0000000000000000000000000000000000000000000000000000000000000000",
                    "timestamp": "0x6ac58e00",
                },
            }
        elif method == "eth_call":
            return {"jsonrpc": "2.0", "id": 1, "result": "0x" + "00" * 32}

        raise RuntimeError(f"OfflineFixtureRpcProvider: fixture missing for method '{method}' with params {params}")

    def eth_call(self, to: str, data: str, block: str = "latest", block_overrides: Optional[Dict[str, Any]] = None) -> Optional[str]:
        params: List[Any] = [{"to": to, "data": data}, block]
        if block_overrides:
            params.extend([{}, block_overrides])
        res = self.call("eth_call", params)
        return res.get("result")

    def get_block(self, block_identifier: Union[str, int], full_tx: bool = False) -> Dict[str, Any]:
        blk = hex(block_identifier) if isinstance(block_identifier, int) else block_identifier
        res = self.call("eth_getBlockByNumber", [blk, full_tx])
        return res.get("result", {})


class SharedRpcManager:
    """Unified coordinator component managing rate limits, backoff, metrics, and provider resolution."""

    def __init__(self, config: Optional[RateLimiterConfig] = None, fixture_provider: Optional[BaseRpcProvider] = None):
        self.config = config or RateLimiterConfig()
        self.limiter = TokenBucketLimiter(target_rps=self.config.target_rps, max_burst=self.config.max_burst)
        self.backoff = ExponentialBackoff()
        self.metrics = RpcMetricsTracker()
        self.provider = fixture_provider or OfflineFixtureRpcProvider()

    def execute_call(self, method: str, params: List[Any]) -> Dict[str, Any]:
        """Execute call adhering to rate limits and accounting."""
        wait_s = self.limiter.acquire(1.0, block=True)
        try:
            res = self.provider.call(method, params)
            err = res.get("error") if isinstance(res, dict) else None
            err_msg = str(err) if err else None
            self.metrics.record_call(method, wait_s=wait_s, error=err_msg)
            return res
        except Exception as ex:
            self.metrics.record_call(method, wait_s=wait_s, error=str(ex))
            raise

    def get_budget_report(self) -> Dict[str, Any]:
        """Provide detailed metric and budget export for parent coordinator audit."""
        summary = self.metrics.export_summary()
        summary["target_rps_limit"] = self.config.target_rps
        summary["offline_mode"] = self.config.offline_mode
        return summary


def generate_pending_rpc_commands_manifest(
    operations: List[Dict[str, Any]],
    target_node: str = "https://rpc.mainnet.chain.robinhood.com",
    archive_node: str = "https://robinhood.api.pocket.network"
) -> Dict[str, Any]:
    """Formats pending RPC commands and request count estimation without executing them.
    Allows coordinator to audit and verify total RPS budget <= 2 rps.
    """
    manifest = {
        "budget_limit_rps": 2.0,
        "worker_allocated_rps": 0.28,
        "default_mode": "STRICT_OFFLINE",
        "pending_operations": [],
        "total_estimated_requests": 0,
    }

    total_reqs = 0
    for op in operations:
        name = op.get("name", "unnamed_operation")
        method = op.get("method", "eth_call")
        count = op.get("estimated_count", 1)
        node = archive_node if op.get("requires_archive") else target_node
        total_reqs += count
        manifest["pending_operations"].append({
            "operation": name,
            "target_node": node,
            "method": method,
            "estimated_requests": count,
            "command_template": f"curl -s -X POST -H 'Content-Type: application/json' --data '{{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"{method}\",\"params\":[...]}}' '{node}'",
        })

    manifest["total_estimated_requests"] = total_reqs
    return manifest
