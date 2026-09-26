#!/usr/bin/env python3
"""
tools/shadow/provider.py -- R16-SHADOW0: pluggable JSON-RPC(+WS) provider
config for the LIVE shadow runner (tools/shadow/runner.py). Works with any
JSON-RPC+WS endpoint -- Alchemy, Chainstack, dRPC, a self-hosted node -- this
module has no provider-specific branching.

Hard rule (per the task's security constraints): the endpoint URL and any
embedded API key are read ONLY from the process environment or from a
--secrets-file dotenv-style file, NEVER from a CLI flag, and are never
written to a log line, an exception message, a repr(), or any record this
package writes to disk (ShadowOrder never carries a URL field). ProviderConfig
deliberately overrides __repr__/__str__ so an accidental `print(config)` or
f-string in a log statement cannot leak it either.

For the replay mode's quoting calls specifically (R16-SHADOW0 requirement 5:
"回放期间报价用 Alchemy key1 ... 只 source 用，绝不打印"), tools/shadow/replay.py
does NOT use this module -- it reuses tools.alchemy_audit_client.AlchemyAuditClient
directly, which already implements this exact same never-print convention plus
CU accounting (see that module's own _load_key()).
"""
from __future__ import annotations

import json
import os
import random
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

from tools.shadow.safety import guard_rpc_method

ENV_HTTP_URL = "RH_SHADOW_RPC_HTTP_URL"
ENV_WS_URL = "RH_SHADOW_RPC_WS_URL"
ENV_SECRETS_FILE = "RH_SHADOW_SECRETS_FILE"

REDACTED = "<redacted>"

# R17-FLOWCONTROL (2026-09-26): default global RPS ceiling shared by every
# eth_call/eth_getLogs/etc. request this process makes, regardless of which
# thread issues it (quote worker threads, the eager-bootstrap pass, the
# closing-watch tx-sender lookup on the event-loop thread -- ALL of them go
# through one JsonRpcHttpClient instance's call_raw(), so one TokenBucket
# here is enough to cap the whole process's RPS against the provider, not
# just the quoting hot path). Chosen well under Chainstack free-plan's ~25
# RPS ceiling (see R17_SHADOW_403_RCA_CN.md experiment (e)) to leave
# headroom for bursts from concurrent workers.
DEFAULT_RATE_LIMIT_RPS = 15.0
DEFAULT_MAX_429_RETRIES = 3
DEFAULT_RETRY_BASE_DELAY_S = 0.25


class TokenBucket:
    """
    Simple thread-safe token bucket: capacity == rate (a 1-second burst
    allowance), refilled continuously from a monotonic clock. acquire()
    blocks (via time.sleep, called WITHOUT holding the internal lock) until
    a token is available, then consumes it. Safe to share across multiple
    worker threads calling acquire() concurrently -- each call takes the
    lock only for the brief check-and-maybe-consume, never while sleeping.
    """

    def __init__(self, rate_per_sec: float, capacity: Optional[float] = None) -> None:
        if rate_per_sec <= 0:
            raise ValueError("rate_per_sec must be > 0")
        self.rate = rate_per_sec
        self.capacity = capacity if capacity is not None else rate_per_sec
        self._tokens = self.capacity
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self) -> float:
        """Blocks until one token is available; returns the seconds waited
        (0.0 if none)."""
        waited = 0.0
        while True:
            with self._lock:
                now = time.monotonic()
                elapsed = now - self._last
                if elapsed > 0:
                    self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
                    self._last = now
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return waited
                deficit = 1.0 - self._tokens
                sleep_for = deficit / self.rate
            time.sleep(sleep_for)
            waited += sleep_for


def _read_dotenv(path: Path) -> dict:
    out: dict = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip("'").strip('"')
    return out


@dataclass
class ProviderConfig:
    http_url: str
    ws_url: Optional[str] = None

    def __repr__(self) -> str:  # never reveal the URL (usually key-bearing)
        return f"ProviderConfig(http_url={REDACTED}, ws_url={REDACTED if self.ws_url else None})"

    __str__ = __repr__


def load_provider_config(secrets_file: Optional[Path] = None) -> ProviderConfig:
    """
    Resolution order: process env first (ENV_HTTP_URL / ENV_WS_URL), then the
    given secrets_file (or ENV_SECRETS_FILE) as a fallback for whichever the
    environment didn't already supply.
    """
    http_url = os.environ.get(ENV_HTTP_URL)
    ws_url = os.environ.get(ENV_WS_URL)

    if not http_url or not ws_url:
        sec_path = secrets_file
        if sec_path is None and os.environ.get(ENV_SECRETS_FILE):
            sec_path = Path(os.environ[ENV_SECRETS_FILE])
        if sec_path is not None:
            env_from_file = _read_dotenv(sec_path)
            http_url = http_url or env_from_file.get(ENV_HTTP_URL)
            ws_url = ws_url or env_from_file.get(ENV_WS_URL)

    if not http_url:
        raise RuntimeError(
            f"Missing RPC endpoint: set {ENV_HTTP_URL} (and optionally {ENV_WS_URL}) in the "
            f"environment, or point {ENV_SECRETS_FILE} / --secrets-file at a dotenv file "
            f"containing them. Never pass the URL on the command line."
        )
    return ProviderConfig(http_url=http_url, ws_url=ws_url)


class JsonRpcHttpClient:
    """
    Minimal generic JSON-RPC HTTP client used by the live runner's detection
    layer (eth_getLogs fallback path) and quoting layer (eth_call). Exposes
    the same call_raw(method, params) -> {"ok": bool, "result"|"error": ...}
    shape tools.alchemy_audit_client.AlchemyAuditClient uses, so
    tools/shadow/quote.py's quote_signal() works unmodified against either.
    """

    def __init__(
        self,
        config: ProviderConfig,
        timeout: float = 15.0,
        rate_limit_rps: float = DEFAULT_RATE_LIMIT_RPS,
        max_429_retries: int = DEFAULT_MAX_429_RETRIES,
        retry_base_delay_s: float = DEFAULT_RETRY_BASE_DELAY_S,
    ) -> None:
        self._url = config.http_url  # never logged; only used to open the connection
        self.timeout = timeout
        self._id = 0
        self.request_count = 0
        # R17-FLOWCONTROL: per-method request counters + status-class
        # counters, both thread-safe (call_raw is now invoked concurrently
        # from quote-worker threads, not just the event-loop thread) -- see
        # tools/shadow/pipeline.py's worker pool and runner.py's final
        # summary print, which report these every run.
        self.request_count_by_method: Dict[str, int] = {}
        self.status_counts: Dict[str, int] = {}  # "OK" | "HTTP_403" | "HTTP_429" | "HTTP_<n>" | "CONNECTION_ERROR" | "JSONRPC_ERROR"
        self.retries_429 = 0
        self._counter_lock = threading.Lock()
        self._id_lock = threading.Lock()
        # Shared across every caller/thread of this client instance -- see
        # DEFAULT_RATE_LIMIT_RPS docstring above for why one bucket per
        # client (not per-thread) is the correct scope.
        self._bucket = TokenBucket(rate_limit_rps)
        self.max_429_retries = max_429_retries
        self.retry_base_delay_s = retry_base_delay_s
        self.rate_limit_waited_s_total = 0.0

    def _record(self, method: str, status: str) -> None:
        with self._counter_lock:
            self.request_count_by_method[method] = self.request_count_by_method.get(method, 0) + 1
            self.status_counts[status] = self.status_counts.get(status, 0) + 1

    def _next_id(self) -> int:
        with self._id_lock:
            self._id += 1
            return self._id

    def _send_once(self, method: str, params: list) -> dict:
        req_id = self._next_id()
        body = json.dumps(
            {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        ).encode("utf-8")
        req = urllib.request.Request(
            self._url, data=body, headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return {"ok": False, "error": f"HTTP {e.code}", "_status": f"HTTP_{e.code}"}
        except urllib.error.URLError as e:
            return {"ok": False, "error": f"connection error ({type(e.reason).__name__})", "_status": "CONNECTION_ERROR"}
        except (TimeoutError, ConnectionError) as e:
            return {"ok": False, "error": f"connection error ({type(e).__name__})", "_status": "CONNECTION_ERROR"}
        if "error" in payload:
            return {"ok": False, "error": payload["error"], "_status": "JSONRPC_ERROR"}
        return {"ok": True, "result": payload.get("result"), "_status": "OK"}

    def call_raw(self, method: str, params: list) -> dict:
        """
        R17-FLOWCONTROL: unchanged external contract ({"ok": bool,
        "result"|"error": ...}) -- three things added around the same single
        HTTP POST:
          1. every call blocks on self._bucket.acquire() first, so the
             GLOBAL request rate across every thread sharing this client
             instance never exceeds rate_limit_rps (default 15/s, see class
             docstring);
          2. an HTTP 429 (rate-limited) response is retried up to
             max_429_retries times with exponential backoff + jitter
             (base_delay * 2**attempt + random jitter) -- a 403 is NOT
             retried (R17_SHADOW_403_RCA_CN.md: Chainstack free-plan 403s
             are a permanent per-request policy rejection -- archive/debug
             request shape or a stale block outside the free window --
             retrying the identical request cannot change that verdict);
          3. every attempt is classified into self.status_counts and
             self.request_count_by_method (per-method), regardless of
             whether it succeeded, was retried, or ultimately failed.
        """
        guard_rpc_method(method)
        self.request_count += 1
        attempt = 0
        while True:
            self.rate_limit_waited_s_total += self._bucket.acquire()
            result = self._send_once(method, params)
            status = result.pop("_status", "OK" if result.get("ok") else "UNKNOWN_ERROR")
            self._record(method, status)
            if status == "HTTP_429" and attempt < self.max_429_retries:
                attempt += 1
                self.retries_429 += 1
                delay = self.retry_base_delay_s * (2 ** (attempt - 1)) + random.uniform(0, self.retry_base_delay_s)
                time.sleep(delay)
                continue
            return {k: v for k, v in result.items()}
