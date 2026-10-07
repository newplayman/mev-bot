#!/usr/bin/env python3
"""Bounded, node-local read-only JSON-RPC transport for the S5 cache probe."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set


class BudgetExceeded(RuntimeError):
    """The next network attempt would exceed the configured hard cap."""


class DisallowedRpcMethodError(PermissionError):
    """A method outside the narrow read-only allowlist was requested."""


class PauseMarkerError(OSError):
    """Pause-marker state could not be read safely; no request was sent."""


class ProbeInterrupted(RuntimeError):
    """Cancellation or a hard deadline interrupted a pending request."""


class TransportFailure(RuntimeError):
    """A prior transport/RPC failure stops further calls in this probe round."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, _request, _response, _code, _message, _headers, _new_url):
        return None


ALLOWED_READONLY_METHODS: Set[str] = {
    "eth_call", "eth_blockNumber", "eth_chainId", "eth_getCode",
    "eth_getStorageAt", "eth_getBlockByNumber", "net_version", "debug_traceCall",
}
DISALLOWED_WRITE_METHODS: Set[str] = {
    "eth_sendTransaction", "eth_sendRawTransaction", "eth_sign",
    "eth_signTransaction", "eth_signTypedData", "eth_signTypedData_v3",
    "eth_signTypedData_v4", "personal_sign", "personal_sendTransaction",
}
CU_ESTIMATES = {"eth_call": 26, "eth_getBlockByNumber": 20, "eth_blockNumber": 10, "eth_chainId": 10, "net_version": 10, "eth_getCode": 26, "eth_getStorageAt": 26, "debug_traceCall": 100}
DEFAULT_RPC_URL = "http://127.0.0.1:8547"
DEFAULT_PAUSE_MARKER = "/data/census_work/P4_WINDOW"
DEFAULT_RATE_LIMIT = 10.0


def sanitize_url_for_logging(url: str) -> str:
    """Return a credential-safe URL; callers should prefer not logging endpoints at all."""
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    if parts.port:
        host += f":{parts.port}"
    return urllib.parse.urlunsplit((parts.scheme, host, parts.path, "", ""))


def _validate_local_http_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "http" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("RPC endpoint must be a credential-free local http URL")
    host = parts.hostname.lower()
    is_localhost = host == "localhost"
    try:
        is_loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = False
    if not (is_localhost or is_loopback):
        raise ValueError("RPC endpoint must resolve by literal name to loopback (localhost/127.0.0.0/8/::1)")
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("RPC endpoint has an invalid port") from exc
    if port is None or not 1 <= port <= 65535:
        raise ValueError("RPC endpoint must specify a valid port")
    return url


class NodeReadOnlyRpcClient:
    """Serialized, capped RPC client; failed HTTP/socket sends consume the hard cap."""

    def __init__(
        self,
        rpc_url: Optional[str] = None,
        rate_limit: Optional[float] = DEFAULT_RATE_LIMIT,
        pause_marker_path: Optional[str | Path] = None,
        pause_check_interval: float = 0.5,
        cap: Optional[int] = None,
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
        timeout: float = 15.0,
        cancel_event: Optional[threading.Event] = None,
        deadline_monotonic: Optional[float] = None,
        pre_send_check: Optional[Callable[[str], None]] = None,
    ) -> None:
        raw_url = rpc_url or os.environ.get("RH_NODE_RPC_URL") or DEFAULT_RPC_URL
        self.rpc_url = _validate_local_http_url(raw_url.strip())
        if rate_limit is not None and (not isinstance(rate_limit, (int, float)) or not math.isfinite(float(rate_limit)) or float(rate_limit) <= 0):
            raise ValueError("rate_limit must be a positive finite number")
        if not isinstance(timeout, (int, float)) or not math.isfinite(float(timeout)) or float(timeout) <= 0:
            raise ValueError("timeout must be a positive finite number")
        if not isinstance(pause_check_interval, (int, float)) or not math.isfinite(float(pause_check_interval)) or float(pause_check_interval) <= 0:
            raise ValueError("pause_check_interval must be a positive finite number")
        if cap is not None and (isinstance(cap, bool) or not isinstance(cap, int) or cap <= 0):
            raise ValueError("cap must be a positive integer")

        self.rate_limit = float(rate_limit) if rate_limit is not None else None
        self.min_interval = 1.0 / self.rate_limit if self.rate_limit is not None else 0.0
        marker = pause_marker_path if pause_marker_path is not None else os.environ.get("RH_PAUSE_MARKER", DEFAULT_PAUSE_MARKER)
        self.pause_marker_path = Path(marker) if marker else None
        self.pause_check_interval = float(pause_check_interval)
        self.cap = int(cap) if cap is not None else None
        self.timeout = float(timeout)
        self._clock = clock_fn
        self._sleep = sleep_fn
        self._cancel_event = cancel_event or threading.Event()
        self._deadline_monotonic = deadline_monotonic
        self._pre_send_check = pre_send_check
        self._send_lock = threading.Lock()

        self.last_call_monotonic: Optional[float] = None
        self.req_counter = 0
        self.attempts_count = 0
        self.lane_cu_consumed = 0  # estimated CU only; this client never writes a ledger
        self.cu_cost_is_estimate = True
        self.transport_failures = 0
        self.last_call_ok: Optional[bool] = None
        self.pause_events = 0
        self.pause_duration_sec = 0.0
        self.calls_history: List[Dict[str, Any]] = []
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def _check_interrupted(self) -> None:
        if self._cancel_event.is_set():
            raise ProbeInterrupted("CANCELLED")
        if self._deadline_monotonic is not None and self._clock() >= self._deadline_monotonic:
            raise ProbeInterrupted("DEADLINE_REACHED")

    def _marker_present(self) -> bool:
        if self.pause_marker_path is None:
            return False
        try:
            self.pause_marker_path.stat()
            return True
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise PauseMarkerError("PAUSE_MARKER_UNREADABLE; refusing to send RPC") from exc

    def _wait_if_paused(self) -> None:
        if not self._marker_present():
            return
        self.pause_events += 1
        start = self._clock()
        while self._marker_present():
            self._check_interrupted()
            self._sleep(self.pause_check_interval)
        self.pause_duration_sec += max(0.0, self._clock() - start)

    def _wait_rate(self) -> None:
        self._check_interrupted()
        if self.last_call_monotonic is None:
            return
        while True:
            if self._marker_present():
                return
            remaining = self.min_interval - (self._clock() - self.last_call_monotonic)
            if remaining <= 0:
                return
            self._sleep(remaining)
            self._check_interrupted()
            if self._marker_present():
                return

    def _wait_until_send_allowed(self) -> None:
        # Looping matters: a marker can appear during rate wait. After it clears, rate
        # limiting and the marker stat are both performed again before the actual send.
        while True:
            self._check_interrupted()
            self._wait_if_paused()
            self._wait_rate()
            if self._marker_present():
                continue
            self._check_interrupted()
            return

    def call_raw(self, method: str, params: list, timeout: Optional[float] = None) -> Dict[str, Any]:
        if method in DISALLOWED_WRITE_METHODS or method not in ALLOWED_READONLY_METHODS:
            raise DisallowedRpcMethodError(f"RPC method '{method}' is not permitted in read-only node client")
        if method == "debug_traceCall":
            if (not isinstance(params, list) or len(params) != 3 or not isinstance(params[0], dict)
                    or set(params[0]) != {"to", "data"}
                    or not isinstance(params[0].get("to"), str) or not isinstance(params[0].get("data"), str)
                    or not isinstance(params[1], dict) or not isinstance(params[2], dict)
                    or set(params[1]) != {"blockHash", "requireCanonical"}
                    or params[1].get("requireCanonical") is not True
                    or not isinstance(params[1].get("blockHash"), str)
                    or not isinstance(params[2], dict)
                    or params[2] != {"disableMemory": True, "disableStorage": True, "disableStack": False}):
                raise DisallowedRpcMethodError("debug_traceCall requires a fixed EIP-1898 block and stack-only structLogs options")
        eff_timeout = float(timeout) if timeout is not None else self.timeout
        if not math.isfinite(eff_timeout) or eff_timeout <= 0:
            raise ValueError("timeout must be a positive finite number")

        # The lock covers rate/pause checks and the whole HTTP exchange, guaranteeing
        # serialized sends and preventing parallel callers from bypassing the limiter.
        with self._send_lock:
            if self.cap is not None and self.attempts_count >= self.cap:
                raise BudgetExceeded(f"HARD_CAP_EXCEEDED: attempts={self.attempts_count}, cap={self.cap}")
            if self.transport_failures:
                raise TransportFailure("RPC_FAILURE_STOP: no further requests after a transport failure")
            self._wait_until_send_allowed()
            if self.cap is not None and self.attempts_count >= self.cap:
                raise BudgetExceeded(f"HARD_CAP_EXCEEDED: attempts={self.attempts_count}, cap={self.cap}")
            # Final marker check is adjacent to the counted HTTP attempt.
            if self._marker_present():
                self._wait_until_send_allowed()
                if self.cap is not None and self.attempts_count >= self.cap:
                    raise BudgetExceeded(f"HARD_CAP_EXCEEDED: attempts={self.attempts_count}, cap={self.cap}")
            self._check_interrupted()
            if self._pre_send_check is not None:
                self._pre_send_check(method)
                # A local health check can take time; repeat all stop gates adjacent
                # to the counted HTTP attempt.
                self._check_interrupted()
                if self._marker_present():
                    raise PauseMarkerError("P4_WINDOW appeared during pre-send health check")
                if self.cap is not None and self.attempts_count >= self.cap:
                    raise BudgetExceeded(f"HARD_CAP_EXCEEDED: attempts={self.attempts_count}, cap={self.cap}")
            if self._deadline_monotonic is not None:
                remaining = self._deadline_monotonic - self._clock()
                if remaining <= 0:
                    raise ProbeInterrupted("DEADLINE_REACHED")
                eff_timeout = min(eff_timeout, remaining)
            self.attempts_count += 1
            self.req_counter += 1
            self.last_call_monotonic = self._clock()
            cu_cost = CU_ESTIMATES[method]
            self.lane_cu_consumed += cu_cost

            payload = json.dumps({"jsonrpc": "2.0", "id": self.req_counter, "method": method, "params": params}).encode("utf-8")
            request = urllib.request.Request(self.rpc_url, data=payload, headers={"Content-Type": "application/json", "User-Agent": "NodeReadOnlyRpcClient/1.0"})
            started = time.monotonic()
            http_status, result_data, error_data, raw_bytes = 200, None, None, b""
            transport_failed = False
            try:
                with self._opener.open(request, timeout=eff_timeout) as response:
                    http_status = getattr(response, "status", 200)
                    raw_bytes = response.read()
                    try:
                        parsed = json.loads(raw_bytes.decode("utf-8"))
                        result_data, error_data = parsed.get("result"), parsed.get("error")
                    except Exception as exc:
                        transport_failed = True
                        error_data = f"JSON decode error: {type(exc).__name__}"
            except urllib.error.HTTPError as exc:
                http_status = exc.code
                transport_failed = True
                try:
                    raw_bytes = exc.read()
                    parsed = json.loads(raw_bytes.decode("utf-8", errors="replace"))
                    error_data = parsed.get("error") or str(exc)
                except Exception:
                    error_data = str(exc)
            except Exception as exc:
                http_status = 0
                transport_failed = True
                error_data = f"{type(exc).__name__}: {exc}"
                raw_bytes = error_data.encode("utf-8", errors="replace")

            latency_ms = (time.monotonic() - started) * 1000.0
            ok = http_status == 200 and error_data is None
            self.last_call_ok = ok
            # A valid HTTP 200 JSON-RPC error is an application result. Existing
            # slot-search logic deliberately continues to later slots on such errors.
            if transport_failed or http_status != 200:
                self.transport_failures += 1
            self.calls_history.append({"n": self.req_counter, "method": method, "http_status": http_status, "ok": ok})
            return {"ok": ok, "http_status": http_status, "latency_ms": latency_ms, "result": result_data,
                    "error": error_data, "sha256": hashlib.sha256(raw_bytes).hexdigest(), "cu_cost": cu_cost}
