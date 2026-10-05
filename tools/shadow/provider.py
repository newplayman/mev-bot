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

import asyncio
import collections
import http.client
import json
import os
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from tools.shadow.safety import guard_rpc_method

ENV_HTTP_URL = "RH_SHADOW_RPC_HTTP_URL"
ENV_WS_URL = "RH_SHADOW_RPC_WS_URL"
ENV_SECRETS_FILE = "RH_SHADOW_SECRETS_FILE"

REDACTED = "<redacted>"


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


def node_provider_config(node_read_http: Optional[str], node_read_ws: Optional[str], node_read_allow_host: Optional[str]) -> ProviderConfig:
    """NODE PROVIDER (engine --node-read-http/--node-read-ws/--node-read-allow-host): the shadow session's reads + log WS on the operator's OWN
    Nitro node instead of the env / --secrets-file endpoint. The URLs carry no key; they are validated here a second time (exact RFC1918 private
    IPv4 allow-host, plain http/ws only for that host) so a caller that bypassed the runner's config check still cannot point the feed elsewhere.
    Raises RuntimeError (never returns a half-configured provider)."""
    from tools.live.node_provider import NodeConfigError, validate_node_read_endpoints
    try:
        http_url, ws_url, _host = validate_node_read_endpoints(node_read_http, node_read_ws, node_read_allow_host)
    except NodeConfigError as exc:
        raise RuntimeError(f"node read endpoints: {exc}") from None
    if http_url is None or ws_url is None:
        raise RuntimeError("node read endpoints: --node-read-http and --node-read-ws are both required")
    return ProviderConfig(http_url=http_url, ws_url=ws_url)


class _ThreadConnStats:
    """R20-KEEPALIVE: per-thread transport counters. Only ever mutated by its
    owning thread (so no lock is needed for the increments); read, possibly
    slightly stale, by stats() from any thread."""

    __slots__ = ("name", "new_connections", "reused", "retries")

    def __init__(self, name: str) -> None:
        self.name = name
        self.new_connections = 0
        self.reused = 0
        self.retries = 0


# R20-KEEPALIVE: connection-level failures that mean "the server never gave us
# an HTTP response on this (possibly stale keep-alive) connection" -- the only
# class we retry, and only once, only when the connection had been REUSED.
_STALE_CONN_ERRORS = (
    http.client.RemoteDisconnected,
    http.client.IncompleteRead,
    http.client.BadStatusLine,
    http.client.CannotSendRequest,
    http.client.ResponseNotReady,
    ConnectionError,  # BrokenPipe / ConnectionReset / ConnectionAborted
    ssl.SSLEOFError,  # TLS peer closed the idle connection
    ssl.SSLZeroReturnError,
)

_USER_AGENT = f"Python-urllib/{sys.version_info[0]}.{sys.version_info[1]}"  # same UA as the legacy urlopen path


# ---------------------------------------------------------------------------
# R20-RPS: global token-bucket rate limiter shared by every thread that uses
# ONE JsonRpcHttpClient (Chainstack free tier ~25 RPS; beyond that the server
# answers HTTP 429). Opt-in: JsonRpcHttpClient(rate_limiter=None) (the
# default) runs the exact pre-R20-RPS code path.
# ---------------------------------------------------------------------------
RATE_LIMITED_LOCAL = "RATE_LIMITED_LOCAL"  # call_raw error string when the local limiter drops a request
PRIORITY_QUOTE = "quote"
PRIORITY_BOOTSTRAP = "bootstrap"
PRIORITY_SIDE = "side"
RPC_PRIORITIES = (PRIORITY_QUOTE, PRIORITY_BOOTSTRAP, PRIORITY_SIDE)
_WAIT_SAMPLES_MAX = 4096  # per-priority ring of wait times used for the p99


def is_local_rate_limited(res: object) -> bool:
    """R20-RPS: True iff `res` is a call_raw outcome the LOCAL limiter dropped
    (request never sent -> callers must not account RU for it)."""
    return isinstance(res, dict) and not res.get("ok") and res.get("error") == RATE_LIMITED_LOCAL


def call_with_priority(client: object, method: str, params: list, priority: str, block: bool = True) -> dict:
    """R20-RPS: call client.call_raw(...) tagging the request's priority, but only
    when the client is a rate-limit-aware JsonRpcHttpClient (supports_priority is
    True). Any other client (test fakes, AlchemyAuditClient, ...) is called with
    the plain (method, params) signature, exactly as before."""
    if getattr(client, "supports_priority", False) is True:
        return client.call_raw(method, params, priority=priority, block=block)  # type: ignore[attr-defined]
    return client.call_raw(method, params)  # type: ignore[attr-defined]


class PriorityClient:
    """R20-RPS: thin proxy that tags every call_raw with a fixed priority."""

    def __init__(self, inner: object, priority: str) -> None:
        self._inner = inner
        self._priority = priority

    def call_raw(self, method: str, params: list) -> dict:
        return call_with_priority(self._inner, method, params, self._priority)


def _on_event_loop_thread() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


class RpcRateLimiter:
    """
    R20-RPS: thread-safe token bucket(s) with priorities.

    * MAIN bucket: capacity `burst`, refill rate = effective RPS (<= max_rps).
      "quote" and "side" requests take ONE token each by RESERVATION: the
      token balance may go negative (= queued debt) and the calling thread
      time.sleep()s until its slot (-balance / rps seconds). If that wait
      would exceed max_wait_ms the reservation is refunded and the request is
      dropped (acquire() -> False), so debt never exceeds max_wait*rps.
    * "bootstrap" requests additionally need a SUB bucket (rate
      min(bootstrap_max_rps, effective RPS), capacity burst) AND must yield:
      they only proceed while the main bucket holds >= max(1, burst/2)
      tokens, so quote traffic always has first call on the budget. They do
      not reserve (a yielding bootstrap must not queue ahead of quotes): they
      sleep and re-check until they can proceed or the wait budget is spent.
    * No-wait callers (block=False, or any caller on a running asyncio event
      loop thread) NEVER sleep: they take a token even when none is left
      (balance floored at -max_wait*rps), counted in `overdraft_no_wait`.
    * Server HTTP 429 -> on_server_429(): effective RPS *= 0.8 (floor
      min_rps, never above max_rps; at most one step per backoff_min_interval_s
      so a burst of in-flight 429s is a single event); after recover_quiet_s
      without a 429 it climbs *1.1 every recover_step_s up to max_rps.
    time_fn/sleep_fn are injectable for tests.
    """

    def __init__(
        self,
        max_rps: float = 22.0,
        burst: int = 5,
        bootstrap_max_rps: float = 4.0,
        max_wait_ms: float = 2000.0,
        *,
        time_fn=time.monotonic,
        sleep_fn=time.sleep,
        min_rps: float = 10.0,
        backoff_factor: float = 0.8,
        backoff_min_interval_s: float = 1.0,
        recover_quiet_s: float = 60.0,
        recover_step_s: float = 30.0,
        recover_factor: float = 1.1,
    ) -> None:
        if max_rps <= 0 or burst < 1 or bootstrap_max_rps <= 0 or max_wait_ms < 0:
            raise ValueError("RpcRateLimiter: need max_rps>0, burst>=1, bootstrap_max_rps>0, max_wait_ms>=0")
        self.max_rps = float(max_rps)
        self.burst = float(burst)
        self.bootstrap_max_rps = float(bootstrap_max_rps)
        self.max_wait_s = float(max_wait_ms) / 1000.0
        self._time = time_fn
        self._sleep = sleep_fn
        self.min_rps = min(float(min_rps), self.max_rps)
        self.backoff_factor = backoff_factor
        self.backoff_min_interval_s = backoff_min_interval_s
        self.recover_quiet_s = recover_quiet_s
        self.recover_step_s = recover_step_s
        self.recover_factor = recover_factor
        self._sub_cap = max(1.0, self.burst)
        self._yield_threshold = max(1.0, self.burst / 2.0)
        self._lock = threading.Lock()
        self._eff_rps = self.max_rps
        self._min_eff_seen = self.max_rps
        self._tokens = self.burst
        self._sub_tokens = self._sub_cap
        self._last = float(time_fn())
        self._last_backoff_at: Optional[float] = None
        self._recover_at: Optional[float] = None
        self.server_429 = 0
        self.backoff_events = 0
        self.recover_events = 0
        self.overdraft_no_wait = 0
        self._req = {p: 0 for p in RPC_PRIORITIES}
        self._wait_total_s = {p: 0.0 for p in RPC_PRIORITIES}
        self._wait_max_s = {p: 0.0 for p in RPC_PRIORITIES}
        self._wait_samples = {p: collections.deque(maxlen=_WAIT_SAMPLES_MAX) for p in RPC_PRIORITIES}
        self._dropped = {p: 0 for p in RPC_PRIORITIES}
        self._s429 = {p: 0 for p in RPC_PRIORITIES}
        # R20-S8: per-thread accumulated blocking wait (seconds) since reset_thread_wait(); observation only
        # (lets a quote worker report how long ONE quote waited in the limiter). Never read by acquire().
        self._tls_wait = threading.local()

    # -- internals (call with self._lock held) -------------------------------
    def _refill(self, now: float) -> None:
        dt = now - self._last
        if dt > 0:
            self._tokens = min(self.burst, self._tokens + dt * self._eff_rps)
            self._sub_tokens = min(self._sub_cap, self._sub_tokens + dt * min(self.bootstrap_max_rps, self._eff_rps))
            self._last = now

    def _recover(self, now: float) -> None:
        if self._recover_at is None or now < self._recover_at or self._eff_rps >= self.max_rps:
            return
        self._refill(now)  # settle the elapsed time at the OLD rate first
        while self._recover_at is not None and now >= self._recover_at and self._eff_rps < self.max_rps:
            self._eff_rps = min(self.max_rps, self._eff_rps * self.recover_factor)
            self.recover_events += 1
            self._recover_at += self.recover_step_s
        if self._eff_rps >= self.max_rps:
            self._recover_at = None

    def _record(self, prio: str, waited_s: float) -> None:
        self._req[prio] += 1
        self._wait_total_s[prio] += waited_s
        if waited_s > self._wait_max_s[prio]:
            self._wait_max_s[prio] = waited_s
        self._wait_samples[prio].append(waited_s)

    # -- public ---------------------------------------------------------------
    def acquire(self, priority: str = PRIORITY_QUOTE, block: bool = True) -> bool:
        """Takes one request slot. Returns True (sleeping first if needed) or
        False when the request must be dropped (wait would exceed max_wait)."""
        if priority not in self._req:
            raise ValueError(f"unknown RPC priority {priority!r}; expected one of {RPC_PRIORITIES}")
        no_wait = (not block) or _on_event_loop_thread()
        if no_wait:
            with self._lock:
                now = self._time()
                self._refill(now)
                self._recover(now)
                if self._tokens < 1.0:
                    self.overdraft_no_wait += 1
                self._tokens = max(self._tokens - 1.0, -self.max_wait_s * self._eff_rps)
                self._record(priority, 0.0)
            return True
        if priority == PRIORITY_BOOTSTRAP:
            return self._acquire_bootstrap()
        with self._lock:
            now = self._time()
            self._refill(now)
            self._recover(now)
            self._tokens -= 1.0
            wait = (-self._tokens / self._eff_rps) if self._tokens < 0 else 0.0
            if wait > self.max_wait_s:
                self._tokens += 1.0  # refund: the request is never sent
                self._dropped[priority] += 1
                return False
        if wait > 0:
            self._sleep(wait)
        with self._lock:
            self._record(priority, wait)
        self._tls_wait.s = getattr(self._tls_wait, "s", 0.0) + wait  # R20-S8
        return True

    def reset_thread_wait(self) -> None:
        """R20-S8: zero the calling thread's accumulated wait."""
        self._tls_wait.s = 0.0

    def thread_wait_ms(self) -> float:
        """R20-S8: the calling thread's accumulated blocking wait (ms) since reset_thread_wait()."""
        return getattr(self._tls_wait, "s", 0.0) * 1000.0

    def _acquire_bootstrap(self) -> bool:
        start = self._time()
        deadline = start + self.max_wait_s
        while True:
            with self._lock:
                now = self._time()
                self._refill(now)
                self._recover(now)
                w_main = max(0.0, (self._yield_threshold - self._tokens) / self._eff_rps)
                w_sub = max(0.0, (1.0 - self._sub_tokens) / min(self.bootstrap_max_rps, self._eff_rps))
                w = max(w_main, w_sub)
                if w <= 1e-6:
                    self._tokens -= 1.0
                    self._sub_tokens -= 1.0
                    self._record(PRIORITY_BOOTSTRAP, max(0.0, now - start))
                    return True
                if now + w > deadline:
                    self._dropped[PRIORITY_BOOTSTRAP] += 1
                    return False
            self._sleep(max(w, 0.001))

    def on_server_429(self, priority: str = PRIORITY_QUOTE) -> None:
        with self._lock:
            now = self._time()
            self.server_429 += 1
            if priority in self._s429:
                self._s429[priority] += 1
            if self._last_backoff_at is not None and now - self._last_backoff_at < self.backoff_min_interval_s:
                self._recover_at = now + self.recover_quiet_s  # still 429ing: push recovery out
                return
            self._refill(now)
            self._eff_rps = max(self.min_rps, self._eff_rps * self.backoff_factor)
            self._min_eff_seen = min(self._min_eff_seen, self._eff_rps)
            self._tokens = min(self._tokens, self.burst)
            self._last_backoff_at = now
            self._recover_at = now + self.recover_quiet_s
            self.backoff_events += 1

    @property
    def effective_rps(self) -> float:
        with self._lock:
            self._recover(self._time())
            return self._eff_rps

    def stats(self) -> dict:
        with self._lock:
            self._recover(self._time())
            by_prio = {}
            for p in RPC_PRIORITIES:
                samples = sorted(self._wait_samples[p])
                p99 = samples[min(len(samples) - 1, int(len(samples) * 0.99))] if samples else 0.0
                by_prio[p] = {
                    "requests": self._req[p],
                    "wait_ms_total": round(self._wait_total_s[p] * 1000.0, 3),
                    "wait_ms_p99": round(p99 * 1000.0, 3),
                    "wait_ms_max": round(self._wait_max_s[p] * 1000.0, 3),
                    "local_dropped": self._dropped[p],
                    "server_429": self._s429[p],
                }
            return {
                "enabled": True,
                "max_rps": self.max_rps,
                "effective_rps": round(self._eff_rps, 4),
                "min_effective_rps_seen": round(self._min_eff_seen, 4),
                "burst": self.burst,
                "bootstrap_max_rps": self.bootstrap_max_rps,
                "max_wait_ms": self.max_wait_s * 1000.0,
                "server_429": self.server_429,
                "backoff_events": self.backoff_events,
                "recover_events": self.recover_events,
                "local_dropped": sum(self._dropped.values()),
                "overdraft_no_wait": self.overdraft_no_wait,
                "by_priority": by_prio,
            }


class JsonRpcHttpClient:
    """
    Minimal generic JSON-RPC HTTP client used by the live runner's detection
    layer (eth_getLogs fallback path) and quoting layer (eth_call). Exposes
    the same call_raw(method, params) -> {"ok": bool, "result"|"error": ...}
    shape tools.alchemy_audit_client.AlchemyAuditClient uses, so
    tools/shadow/quote.py's quote_signal() works unmodified against either.

    R20-KEEPALIVE: by default (keepalive=True) every thread keeps its OWN
    persistent http.client connection (threading.local) instead of the
    legacy urlopen's new TCP+TLS connection per call. keepalive=False
    (runner --rpc-keepalive off) runs the legacy urlopen path unchanged.
    """

    # R20-RPS: call_raw accepts priority=/block= (see call_with_priority()).
    supports_priority = True

    def __init__(
        self, config: ProviderConfig, timeout: float = 15.0, keepalive: bool = True,
        rate_limiter: Optional["RpcRateLimiter"] = None,
    ) -> None:
        # R20-RPS: optional global limiter shared by every thread of this instance;
        # None (default) = unlimited, byte-for-byte the pre-R20-RPS behaviour.
        self._rate_limiter = rate_limiter
        self._url = config.http_url  # never logged; only used to open the connection
        self.timeout = timeout
        self._id = 0
        self.request_count = 0
        # R18-C2 (H2): this client is now shared across the async quote-
        # worker thread pool (tools/shadow/pipeline.py's SignalPipeline,
        # when --async-quoting is on) in addition to the caller's own
        # thread -- a plain `+= 1` on these two counters is not atomic
        # across threads (read-modify-write can race), so both are now
        # guarded by a lock. The actual HTTP request itself needs no lock
        # (every thread uses its own connection in keep-alive mode;
        # urllib.request.urlopen is thread-safe in the legacy mode).
        self._counter_lock = threading.Lock()
        # R20-KEEPALIVE
        self.keepalive = bool(keepalive)
        self._tls = threading.local()
        self._all_thread_stats: list = []  # _ThreadConnStats of every thread that ever called
        self._ssl_context: Optional[ssl.SSLContext] = None  # lazily created; tests may inject
        self._target: Optional[tuple] = None
        if self.keepalive:
            parsed = urllib.parse.urlsplit(self._url)
            scheme = (parsed.scheme or "").lower()
            if scheme not in ("http", "https") or not parsed.hostname:
                self.keepalive = False  # unparseable -> legacy path reports its own error
            else:
                path = parsed.path or "/"
                if parsed.query:
                    path += "?" + parsed.query
                port = parsed.port or (443 if scheme == "https" else 80)
                self._target = (scheme, parsed.hostname, port, path)
                # urlopen honours *_proxy env vars; http.client does not. Stay on the
                # legacy path rather than silently bypassing a configured proxy.
                try:
                    if urllib.request.getproxies().get(scheme) and not urllib.request.proxy_bypass(parsed.hostname):
                        self.keepalive = False
                except Exception:
                    pass

    # -- R20-KEEPALIVE helpers ------------------------------------------------
    @property
    def transport_retries(self) -> int:
        """Keep-alive transport retries (NOT part of request_count / RU)."""
        return sum(t.retries for t in list(self._all_thread_stats))

    def stats(self) -> dict:
        """Per-thread + total connection stats, JSON-able (run_summary key rpc_http_conn)."""
        threads = {}
        new_c = reused = retries = 0
        for t in list(self._all_thread_stats):
            key = t.name
            n = 2
            while key in threads:
                key = f"{t.name}#{n}"
                n += 1
            threads[key] = {"new_connections": t.new_connections, "reused": t.reused, "retries": t.retries}
            new_c += t.new_connections
            reused += t.reused
            retries += t.retries
        return {
            "keepalive": self.keepalive,
            "new_connections": new_c,
            "reused": reused,
            "transport_retries": retries,
            "threads": threads,
        }

    def _thread_stats(self) -> _ThreadConnStats:
        ts = getattr(self._tls, "stats", None)
        if ts is None:
            th = threading.current_thread()
            ts = _ThreadConnStats(th.name)
            self._tls.stats = ts
            with self._counter_lock:
                self._all_thread_stats.append(ts)
        return ts

    def _get_ssl_context(self) -> ssl.SSLContext:
        if self._ssl_context is None:
            self._ssl_context = ssl.create_default_context()
        return self._ssl_context

    def _new_connection(self) -> http.client.HTTPConnection:
        scheme, host, port, _path = self._target
        if scheme == "https":
            return http.client.HTTPSConnection(host, port, timeout=self.timeout, context=self._get_ssl_context())
        return http.client.HTTPConnection(host, port, timeout=self.timeout)

    def _drop_connection(self) -> None:
        conn = getattr(self._tls, "conn", None)
        self._tls.conn = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def _post_keepalive(self, body: bytes) -> dict:
        """One POST over this thread's persistent connection. Returns
        {"status": int, "data": bytes} or {"error": "connection error (X)"}.
        Retries ONCE on a fresh connection iff the failure was a stale-
        keep-alive-class error on a REUSED connection (no HTTP response was
        received, so the request was not acknowledged)."""
        ts = self._thread_stats()
        headers = {"Content-Type": "application/json", "User-Agent": _USER_AGENT, "Connection": "keep-alive"}
        path = self._target[3]
        retried = False
        while True:
            conn = getattr(self._tls, "conn", None)
            reused = conn is not None and conn.sock is not None
            try:
                if conn is None:
                    conn = self._new_connection()
                    self._tls.conn = conn
                if conn.sock is None:
                    conn.connect()
                    try:
                        conn.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    except OSError:
                        pass
                    ts.new_connections += 1
                    reused = False
                conn.request("POST", path, body=body, headers=headers)
                resp = conn.getresponse()
                data = resp.read()  # MUST drain fully or the connection is unusable
                status = resp.status
                if reused:
                    ts.reused += 1
                if resp.will_close:
                    self._drop_connection()
                return {"status": status, "data": data}
            except (TimeoutError, socket.timeout) as e:
                self._drop_connection()  # state unknown after a timeout; never reuse
                return {"error": f"connection error ({type(e).__name__})"}
            except _STALE_CONN_ERRORS as e:
                self._drop_connection()
                if reused and not retried:
                    retried = True
                    ts.retries += 1
                    continue
                return {"error": f"connection error ({type(e).__name__})"}
            except (OSError, http.client.HTTPException) as e:
                self._drop_connection()
                return {"error": f"connection error ({type(e).__name__})"}
            except BaseException:
                self._drop_connection()
                raise

    def rate_limit_stats(self) -> dict:
        """R20-RPS: limiter counters (run_summary key rpc_rate_limit); {"enabled": False} when off."""
        if self._rate_limiter is None:
            return {"enabled": False}
        return self._rate_limiter.stats()

    def reset_thread_rate_limit_wait(self) -> None:
        """R20-S8: zero the calling thread's accumulated rate-limiter wait (no-op without a limiter)."""
        if self._rate_limiter is not None:
            self._rate_limiter.reset_thread_wait()

    def thread_rate_limit_wait_ms(self) -> Optional[float]:
        """R20-S8: the calling thread's accumulated rate-limiter wait (ms) since the last reset; None when this
        client has no limiter (wait unknowable)."""
        if self._rate_limiter is None:
            return None
        return self._rate_limiter.thread_wait_ms()

    def call_raw(self, method: str, params: list, priority: str = PRIORITY_QUOTE, block: bool = True) -> dict:
        guard_rpc_method(method)
        rl = self._rate_limiter
        if rl is not None and not rl.acquire(priority, block=block):
            # R20-RPS: dropped locally -- nothing is sent and request_count (RU) is untouched.
            return {"ok": False, "error": RATE_LIMITED_LOCAL}
        with self._counter_lock:
            self._id += 1
            request_id = self._id
            self.request_count += 1
        body = json.dumps(
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        ).encode("utf-8")
        if self.keepalive:
            # R20-KEEPALIVE: persistent per-thread connection (see _post_keepalive).
            out = self._post_keepalive(body)
            if "error" in out:
                return {"ok": False, "error": out["error"]}
            if not 200 <= out["status"] < 300:
                if out["status"] == 429 and rl is not None:
                    rl.on_server_429(priority)  # R20-RPS: back off; the 429 request itself is never retried
                return {"ok": False, "error": f"HTTP {out['status']}"}
            payload = json.loads(out["data"])
        else:
            req = urllib.request.Request(
                self._url, data=body, headers={"Content-Type": "application/json"}
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    payload = json.loads(resp.read())
            except urllib.error.HTTPError as e:
                if e.code == 429 and rl is not None:
                    rl.on_server_429(priority)  # R20-RPS
                return {"ok": False, "error": f"HTTP {e.code}"}
            except urllib.error.URLError as e:
                return {"ok": False, "error": f"connection error ({type(e.reason).__name__})"}
            except (TimeoutError, ConnectionError) as e:
                return {"ok": False, "error": f"connection error ({type(e).__name__})"}
        if "error" in payload:
            return {"ok": False, "error": payload["error"]}
        return {"ok": True, "result": payload.get("result")}
