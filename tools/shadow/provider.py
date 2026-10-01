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

import http.client
import json
import os
import socket
import ssl
import sys
import threading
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

    def __init__(self, config: ProviderConfig, timeout: float = 15.0, keepalive: bool = True) -> None:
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

    def call_raw(self, method: str, params: list) -> dict:
        guard_rpc_method(method)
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
                return {"ok": False, "error": f"HTTP {e.code}"}
            except urllib.error.URLError as e:
                return {"ok": False, "error": f"connection error ({type(e.reason).__name__})"}
            except (TimeoutError, ConnectionError) as e:
                return {"ok": False, "error": f"connection error ({type(e).__name__})"}
        if "error" in payload:
            return {"ok": False, "error": payload["error"]}
        return {"ok": True, "result": payload.get("result")}
