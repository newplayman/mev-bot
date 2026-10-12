#!/usr/bin/env python3
"""Offline planner and guarded R011C benchmark runner."""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import os
import hashlib
import time
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib.request
import urllib.error
import urllib.parse
import http.client
import select
import socket
import ssl
from datetime import datetime, timezone
from pathlib import Path
from dataclasses import dataclass
from decimal import Decimal

CHAIN_ID = 4663
ROUTES = ("eira_az3", "blockrazor_us", "rh_official")
PAIRINGS = ((ROUTES[0], ROUTES[1]), (ROUTES[0], ROUTES[2]), (ROUTES[1], ROUTES[2]))
REDACT = re.compile(r"(?i)(api[-_]?key|token|authorization|secret|private[-_]?key|signature)(\s*[=:]\s*)[^\s,;]+")
# DNS calls cannot be cancelled portably. Keep their process-wide footprint fixed;
# a timed-out resolver retains its slot until the underlying lookup actually exits.
_DNS_RESOLVER_SLOTS = threading.BoundedSemaphore(2)
_EXPECTED_SEND_ONLY_400 = object()


class GateError(ValueError):
    def __init__(self, message, journal_ref=None, settled=False, **diagnostics):
        super().__init__(message)
        self.journal_ref = journal_ref
        self.settled = settled
        for name, value in diagnostics.items():
            setattr(self, name, value)


class SafetyJournal:
    """Exclusive, append-only, fsync'd audit ledger; never stores signed bytes."""
    def __init__(self, path, task_run_id):
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", task_run_id or ""):
            raise GateError("task run id must use 1..64 safe ASCII characters")
        self.path = Path(path)
        self.ref = "sha256:" + hashlib.sha256(os.fsencode(os.path.abspath(self.path))).hexdigest()
        self.task_run_id = task_run_id
        self.lock = threading.Lock()
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        try:
            exists = self.path.exists()
            records = []
            if exists:
                records = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line]
                unresolved = set()
                for rec in records:
                    key = (rec.get("task_run_id"), rec.get("nonce"))
                    if rec.get("status") in {"SETTLED", "CONFIRMED"}:
                        unresolved.discard(key)
                    elif rec.get("status") in {"INTENT", "SIGNED", "PENDING", "SEND_START", "UNKNOWN", "LOSS_ACK", "INVALID", "CANONICAL_WINNER", "RECEIPT"}:
                        unresolved.add(key)
                if unresolved:
                    raise GateError("journal has unresolved nonce; manual reconciliation required", self.ref)
            self.prior_spent = sum((Decimal(str(rec.get("spend_usd", "0"))) for rec in records
                                    if rec.get("status") == "SETTLED"), Decimal("0"))
            participation = {(rec.get("task_run_id"), rec.get("nonce"), rec.get("route"))
                             for rec in records if rec.get("status") in {
                                 "INTENT", "SIGNED", "PENDING", "SEND_START", "ACK", "LOSS_ACK",
                                 "UNKNOWN", "INVALID", "CANONICAL_WINNER", "RECEIPT", "SETTLED"
                             } and rec.get("route") in ROUTES}
            self.route_samples = {name: sum(1 for _, _, route in participation if route == name) for name in ROUTES}
            self.fd = os.open(self.path, flags, 0o600)
            os.fsync(self.fd)
            dir_fd = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except GateError:
            raise
        except Exception:
            raise GateError("journal could not be created safely", self.ref) from None

    def append(self, *, nonce, route, status, spend_usd="0", result="", errorclass="", **fields):
        record = {"task_run_id": self.task_run_id, "nonce": nonce, "route": route,
                  "status": status, "spend_usd": str(spend_usd), "result": result,
                  "errorclass": errorclass, **fields}
        try:
            payload = (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()
            with self.lock:
                view = memoryview(payload)
                while view:
                    view = view[os.write(self.fd, view):]
                os.fsync(self.fd)
        except Exception:
            raise GateError("journal flush failed; fail closed before send", self.ref) from None

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


@dataclass(frozen=True)
class Config:
    chain_id: int
    eoa: str
    gas_limit: int | None
    max_fee_gwei: Decimal | None
    eth_usd: Decimal | None
    usd_source: str | None
    pair_counts: tuple[int, int, int] = (10, 10, 10)
    budget_usd: Decimal = Decimal("1")


@dataclass(frozen=True)
class LiveRequest:
    acknowledged: bool
    key_file: str | None
    eira_endpoint: str | None
    blockrazor_endpoint: str | None
    rh_endpoint: str | None
    starting_nonce: int | None


class GlobalRateLimit:
    """Serializes all RPC/route calls to no more than 2 starts per second."""
    def __init__(self, clock=time.monotonic, sleeper=time.sleep):
        self.clock, self.sleeper = clock, sleeper
        self.lock = threading.Lock()
        self.starts = deque()

    def wait(self, deadline=None):
        with self.lock:
            started = self.clock()
            now = self.clock()
            while self.starts and now - self.starts[0] >= 1.0:
                self.starts.popleft()
            while len(self.starts) >= 2:
                remaining = deadline - now if deadline is not None else float("inf")
                if remaining <= 0:
                    raise TimeoutError("request deadline exceeded during rate limit wait")
                delay = max(0.001, 1.0 - (now - self.starts[0]))
                self.sleeper(min(delay, remaining))
                now = self.clock()
                while self.starts and now - self.starts[0] >= 1.0:
                    self.starts.popleft()
            if deadline is not None and now >= deadline:
                raise TimeoutError("request deadline exceeded during rate limit wait")
            self.starts.append(now)
            return max(0.0, now - started)


class JsonRpcTransport:
    def __init__(self, rate_limit=None, timeout=8, backoff_sleep=time.sleep, clock=time.monotonic,
                 resolver=socket.getaddrinfo, send_idle_reconnect_seconds=15.0):
        self.rate_limit = rate_limit
        self.rate_limits = {}
        self.timeout = timeout
        self.send_idle_reconnect_seconds = float(send_idle_reconnect_seconds)
        if not math.isfinite(self.send_idle_reconnect_seconds) or self.send_idle_reconnect_seconds < 0:
            raise ValueError("send idle reconnect threshold must be finite and nonnegative")
        self.backoff_sleep = backoff_sleep
        self.clock = clock
        self.resolver = resolver
        self.request_id = 0
        self.openers = {}
        self.connections = {}
        self.call_metadata = {}
        self.connection_state = {}
        self._metadata_local = threading.local()
        self._connections_lock = threading.RLock()
        self._prepared_threads = set()
        self.last_limiter_wait = 0.0

    @staticmethod
    def _endpoint_key(endpoint):
        parsed = urllib.parse.urlsplit(endpoint)
        host = (parsed.hostname or "").rstrip(".").encode("idna").decode("ascii").lower()
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
        return host, port

    def _limiter_for(self, endpoint):
        if self.rate_limit is not None:
            return self.rate_limit
        return self.rate_limits.setdefault(self._endpoint_key(endpoint), GlobalRateLimit(clock=self.clock))

    def _bounded_wait(self, limiter, deadline):
        if deadline is None:
            return limiter.wait()
        result = {}
        done = threading.Event()
        def wait_for_slot():
            try:
                try:
                    result["value"] = limiter.wait(deadline=deadline)
                except TypeError:
                    result["value"] = limiter.wait()
            except Exception as exc:
                result["error"] = exc
            finally:
                done.set()
        threading.Thread(target=wait_for_slot, daemon=True).start()
        remaining = deadline - self.clock()
        if remaining <= 0 or not done.wait(remaining):
            raise GateError("request deadline exceeded during rate limit wait")
        if "error" in result:
            raise result["error"]
        if self.clock() >= deadline:
            raise TimeoutError("request deadline exceeded during rate limit wait")
        return result["value"]

    def _resolve_bounded(self, host, port, deadline):
        remaining = deadline - self.clock()
        if remaining <= 0 or not _DNS_RESOLVER_SLOTS.acquire(timeout=remaining):
            raise TimeoutError("request deadline exceeded waiting for DNS resolver capacity")
        result = {}
        done = threading.Event()
        def resolve():
            try:
                result["value"] = self.resolver(host, port, type=socket.SOCK_STREAM)
            except Exception as exc:
                result["error"] = exc
            finally:
                _DNS_RESOLVER_SLOTS.release()
                done.set()
        worker = threading.Thread(target=resolve, name="r012-dns-resolver", daemon=True)
        try:
            worker.start()
        except Exception:
            _DNS_RESOLVER_SLOTS.release()
            raise
        remaining = deadline - self.clock()
        if remaining <= 0 or not done.wait(remaining):
            raise TimeoutError("request deadline exceeded during DNS resolution")
        if "error" in result:
            raise result["error"]
        if self.clock() >= deadline:
            raise TimeoutError("request deadline exceeded during DNS resolution")
        return result["value"]

    def prepare_send(self, route, deadline=None):
        wait = self._bounded_wait(self._limiter_for(route["endpoint"]), deadline)
        self.last_limiter_wait = wait
        thread_id = threading.get_ident()
        key = self._endpoint_key(route["endpoint"])
        with self._connections_lock:
            connection = self.connections.get(key)
            state = self.connection_state.get(key, {})
            socket = getattr(connection, "sock", None) if connection is not None else None
            alive = self._socket_identity(socket) is not None
            identity = self._socket_identity(socket)
            warm_seconds = self.clock() - state.get("warmed_at", self.clock())
            meta = {"route": route.get("name", ""), "thread_id": thread_id,
                    "connection_id": id(connection) if connection is not None else None,
                    "socket_identity": identity, "socket_alive": alive,
                    "connection_reused": bool(alive and identity == state.get("socket_identity")),
                    "reconnected": not bool(alive and identity == state.get("socket_identity")),
                    "warm_seconds": max(0.0, warm_seconds), "limiter_wait": wait}
            self._set_metadata(meta)
            self._prepared_threads.add(thread_id)
        return wait

    def reused_on_current_thread(self):
        return self.metadata_on_current_thread().get("connection_reused", False)

    def metadata_on_current_thread(self):
        return dict(getattr(self._metadata_local, "value", {}))

    @staticmethod
    def _socket_identity(sock):
        if sock is None:
            return None
        try:
            fd = sock.fileno()
            if fd < 0:
                return None
            return (id(sock), fd)
        except Exception:
            return None

    @staticmethod
    def _socket_is_usable(sock):
        """Nonblocking peek: EOF, pending socket errors, or unsupported probes force replacement."""
        if sock is None:
            return False
        original_timeout = None
        timeout_saved = False
        try:
            if sock.fileno() < 0 or sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR):
                return False
            pending = getattr(sock, "pending", None)
            if callable(pending) and pending() > 0:
                return False
            readable, _, _ = select.select([sock], [], [], 0)
            if not readable:
                return True
            original_timeout = sock.gettimeout()
            timeout_saved = True
            sock.settimeout(0.0)
            try:
                return sock.recv(1, socket.MSG_PEEK) != b""
            except (BlockingIOError, socket.timeout, ssl.SSLWantReadError):
                return True
            except (OSError, ValueError, ssl.SSLError):
                return False
        except Exception:
            return False
        finally:
            if timeout_saved:
                try: sock.settimeout(original_timeout)
                except Exception: pass

    def _set_metadata(self, metadata):
        self._metadata_local.value = dict(metadata)
        # Kept for compatibility with existing diagnostics; keyed by the exact
        # call thread, while decisions use thread-local metadata.
        self.call_metadata[threading.get_ident()] = dict(metadata)

    def _read_bounded(self, response, deadline, max_bytes=None):
        chunks = []
        total = 0
        while True:
            if max_bytes is not None and total >= max_bytes:
                break
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise TimeoutError("response deadline exceeded")
            # urllib's timeout is an idle timeout. Reset it to the remaining absolute
            # budget before each read so a slow-drip peer cannot extend the deadline.
            try:
                sock = response.fp.raw._sock
                sock.settimeout(remaining)
            except AttributeError:
                pass  # in-memory response fixture
            read_available = getattr(response, "read1", None)
            # HTTPResponse.read1 returns currently available bytes after one raw
            # read; read(n) may wait to fill n bytes while a peer keeps dripping.
            size = min(65536, max_bytes - total) if max_bytes is not None else 65536
            chunk = read_available(size) if callable(read_available) else response.read(min(1, size))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        if self.clock() > deadline:
            raise TimeoutError("response deadline exceeded")
        return b"".join(chunks)

    @staticmethod
    def _safe_response_head(raw, request_body, headers):
        text = bytes(raw[:512]).decode("utf-8", "replace")
        request_text = request_body.decode("utf-8", "replace")
        if request_text:
            text = text.replace(request_text, "[REDACTED_REQUEST]")
        for value in headers.values():
            if value:
                text = text.replace(str(value), "[REDACTED_AUTH]")
        text = re.sub(r"(?i)(authorization\s*:\s*)(?:bearer\s+)?[^\s,;]+",
                      r"\1[REDACTED_AUTH]", text)
        text = REDACT.sub(r"\1\2[REDACTED]", text)
        return re.sub(r"(?i)0x[0-9a-f]{64,}", "[REDACTED_HEX_DATA]", text)[:512]

    def call(self, route, method, params, deadline=None):
        endpoint = route["endpoint"]
        limiter = self._limiter_for(endpoint)
        auth = route.get("auth", {"type": "none"})
        headers = {"Content-Type": "application/json"}
        auth_type = auth.get("type", "none")
        if auth_type in {"bearer_env", "header_env"}:
            secret = os.environ.get(auth.get("env_var", ""))
            if not secret:
                raise GateError("configured route auth environment variable is empty")
            header = "Authorization" if auth_type == "bearer_env" else auth.get("header")
            headers[header] = "Bearer " + secret if auth_type == "bearer_env" else secret
        elif auth_type in {"bearer_file", "header_file"}:
            path = auth.get("path")
            if not path:
                raise GateError("configured route auth file reference is missing")
            secret = Path(path).read_text(encoding="utf-8").strip()
            if not secret:
                raise GateError("configured route auth file is empty")
            header = "Authorization" if auth_type == "bearer_file" else auth.get("header")
            headers[header] = "Bearer " + secret if auth_type == "bearer_file" else secret
        elif auth_type != "none":
            raise GateError("unsupported route auth type")
        self.request_id += 1
        body = json.dumps({"jsonrpc": "2.0", "id": self.request_id,
                           "method": method, "params": params}).encode()
        request = urllib.request.Request(route["endpoint"], data=body,
                                         headers=headers, method=route.get("http_method", "POST"))
        response_deadline = min(self.clock() + self.timeout, deadline or float("inf"))
        is_send = method == route.get("send_method")
        send_started_at = self.clock()
        attempts = 1 if is_send else 3
        for attempt in range(attempts):
            limiter_wait = (0.0 if threading.get_ident() in self._prepared_threads
                            else self._bounded_wait(limiter, response_deadline))
            self._prepared_threads.discard(threading.get_ident())
            self.last_limiter_wait = limiter_wait
            try:
                remaining = response_deadline - self.clock()
                if remaining <= 0:
                    raise TimeoutError("response deadline exceeded")
                parsed = urllib.parse.urlsplit(endpoint)
                key = self._endpoint_key(endpoint)
                with self._connections_lock:
                    connection = self.connections.get(key)
                    state = self.connection_state.get(key, {})
                    prior_socket = getattr(connection, "sock", None) if connection is not None else None
                    prior_identity = self._socket_identity(prior_socket)
                    socket_age = (max(0.0, self.clock() - state["warmed_at"])
                                  if state.get("warmed_at") is not None else None)
                    forced_reconnect = bool(is_send and connection is not None and
                        (not self._socket_is_usable(prior_socket) or
                         (socket_age is not None and socket_age > self.send_idle_reconnect_seconds)))
                    if forced_reconnect:
                        connection.close()
                        self.connections.pop(key, None)
                        self.connection_state.pop(key, None)
                        connection = None
                        prior_socket = None
                        prior_identity = None
                    prepared = self.metadata_on_current_thread()
                    metadata = {"route": route.get("name", ""), "thread_id": threading.get_ident(),
                        "connection_id": id(connection) if connection is not None else None,
                        "socket_identity": prior_identity, "socket_alive": prior_identity is not None,
                        "connection_reused": bool(prior_identity is not None and prior_identity == state.get("socket_identity")
                                                   and state.get("warmed_at") is not None
                                                   and self.clock() - state["warmed_at"] >= 1.0),
                        "reconnected": False, "warm_seconds": max(0.0, self.clock() - state.get("warmed_at", self.clock())),
                        "limiter_wait": limiter_wait, "socket_age_s": socket_age,
                        "idle_reconnect": forced_reconnect}
                    if prepared.get("route") == route.get("name") and prepared.get("thread_id") == threading.get_ident():
                        metadata["limiter_wait"] = prepared.get("limiter_wait", limiter_wait)
                    self._set_metadata(metadata)
                if connection is None:
                    connection = http.client.HTTPSConnection(parsed.hostname, parsed.port or 443,
                        timeout=remaining, context=ssl.create_default_context())
                    original_create = getattr(connection, "_create_connection", None)
                    if callable(original_create):
                        def bounded_create(address, timeout=None, source_address=None):
                            dns_deadline = min(response_deadline, self.clock() + (timeout or self.timeout))
                            infos = self._resolve_bounded(address[0], address[1], dns_deadline)
                            last_error = None
                            for family, socktype, proto, _, sockaddr in infos:
                                try:
                                    return socket.create_connection(sockaddr, timeout=max(0.001, dns_deadline - self.clock()),
                                                                    source_address=source_address)
                                except OSError as exc:
                                    last_error = exc
                            if last_error:
                                raise last_error
                            return original_create(address, timeout=timeout, source_address=source_address)
                        connection._create_connection = bounded_create
                    with self._connections_lock:
                        self.connections[key] = connection
                current_metadata = self.metadata_on_current_thread()
                current_metadata.update(connection_id=id(connection), socket_age_s=socket_age,
                                        reconnected=forced_reconnect)
                self._set_metadata(current_metadata)
                connection.timeout = remaining
                path = urllib.parse.urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
                connection.request(route.get("http_method", "POST"), path, body=body, headers=headers)
                response = connection.getresponse()
                if response.status >= 400:
                    if (response.status == 400 and method == "eth_chainId" and
                            route.get("read_methods") is False):
                        body_bytes = self._read_bounded(response, response_deadline)
                        body_text = body_bytes.decode("utf-8", "replace")
                        identity = self._socket_identity(getattr(connection, "sock", None))
                        if ("invalid json request method" in body_text.lower() and identity is not None
                                and not response.will_close):
                            with self._connections_lock:
                                self.connection_state[key] = {"socket_identity": identity,
                                                               "warmed_at": self.clock()}
                            self._set_metadata({"route": route.get("name", ""),
                                "thread_id": threading.get_ident(), "connection_id": id(connection),
                                "socket_identity": identity, "socket_alive": True,
                                "connection_reused": False, "reconnected": False,
                                "warm_seconds": 0.0, "limiter_wait": limiter_wait})
                            return _EXPECTED_SEND_ONLY_400
                    body_head = self._safe_response_head(
                        self._read_bounded(response, response_deadline, 512), body, headers)
                    error = urllib.error.HTTPError(endpoint, response.status, "HTTP error", response.headers, None)
                    error.response_body_head = body_head
                    error.elapsed_ms = max(0.0, (self.clock() - send_started_at) * 1000) if is_send else None
                    error.connection_reused = self.metadata_on_current_thread().get("connection_reused")
                    error.socket_age_s = self.metadata_on_current_thread().get("socket_age_s")
                    raise error
                payload = json.loads(self._read_bounded(response, response_deadline))
                after_identity = self._socket_identity(getattr(connection, "sock", None))
                current = self.metadata_on_current_thread()
                if is_send:
                    current["reconnected"] = bool(current.get("socket_identity") is None or
                                                  after_identity != current.get("socket_identity") or
                                                  current.get("connection_id") != id(connection))
                    current["connection_reused"] = bool(current.get("connection_reused") and
                                                        not current["reconnected"] and
                                                        current.get("warm_seconds", 0) >= 1.0)
                    current["socket_identity_after"] = after_identity
                    self._set_metadata(current)
                if after_identity is not None:
                    with self._connections_lock:
                        self.connection_state[key] = {"socket_identity": after_identity,
                                                      "warmed_at": self.clock()}
                if response.will_close:
                    connection.close()
                    self.connections.pop(key, None)
                break
            except urllib.error.HTTPError as exc:
                code = exc.code
                diagnostic = {"error_type": getattr(exc, "error_type", type(exc).__name__),
                    "http_status": code, "response_body_head": getattr(exc, "response_body_head", None),
                    "elapsed_ms": getattr(exc, "elapsed_ms", max(0.0, (self.clock()-send_started_at)*1000) if is_send else None),
                    "connection_reused": getattr(exc, "connection_reused", self.metadata_on_current_thread().get("connection_reused")),
                    "socket_age_s": getattr(exc, "socket_age_s", self.metadata_on_current_thread().get("socket_age_s"))}
                exc.close()
                connection = self.connections.pop(self._endpoint_key(endpoint), None)
                if connection is not None:
                    connection.close()
                if code == 429 and not is_send and attempt + 1 < attempts:
                    remaining = response_deadline - self.clock()
                    if remaining <= 0:
                        raise GateError("RPC response deadline/error; outcome UNKNOWN") from None
                    self.backoff_sleep(min(2.0, 0.25 * (2 ** attempt), remaining))
                    continue
                # A send is never repeated after any response ambiguity, including 429.
                raise GateError("route HTTP request failed; diagnostic redacted", **diagnostic) from None
            except Exception as exc:
                diagnostic = {"error_type": type(exc).__name__, "http_status": getattr(exc, "code", None),
                    "response_body_head": getattr(exc, "response_body_head", None),
                    "elapsed_ms": max(0.0, (self.clock()-send_started_at)*1000) if is_send else None,
                    "connection_reused": self.metadata_on_current_thread().get("connection_reused"),
                    "socket_age_s": self.metadata_on_current_thread().get("socket_age_s")}
                connection = self.connections.pop(self._endpoint_key(endpoint), None)
                if connection is not None:
                    connection.close()
                if deadline is not None:
                    raise GateError("RPC response deadline/error; outcome UNKNOWN", **diagnostic) from None
                raise GateError("route request failed; diagnostic redacted", **diagnostic) from None
        else:
            raise GateError("route request failed; diagnostic redacted")
        if "error" in payload:
            rpc_message = payload["error"].get("message", "") if isinstance(payload["error"], dict) else ""
            classification = classify_send_error(rpc_message)
            if is_send and classification == "LOSS_ACK":
                raise GateError("already known" if "known" in rpc_message.lower() else "nonce too low")
            response_head = self._safe_response_head(json.dumps(payload).encode(), body, headers)
            raise GateError("route RPC returned an error; diagnostic redacted",
                error_type="JsonRpcError", http_status=200 if is_send else None,
                response_body_head=response_head if is_send else None,
                elapsed_ms=max(0.0, (self.clock()-send_started_at)*1000) if is_send else None,
                connection_reused=self.metadata_on_current_thread().get("connection_reused") if is_send else None,
                socket_age_s=self.metadata_on_current_thread().get("socket_age_s") if is_send else None)
        return payload.get("result")


def _hex_int(value):
    return int(value, 16) if isinstance(value, str) else int(value)


def _strict_hex_int(value, label):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"0x[0-9a-fA-F]+", value):
        return int(value, 16)
    raise GateError(f"{label} is missing or malformed; outcome UNKNOWN")


def _require_hash(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", value):
        raise GateError(f"{label} is missing or malformed; outcome UNKNOWN")
    return value


def classify_send_error(error):
    """Only deterministic nonce deduplication responses are advisory losses."""
    message = str(error).lower()
    if re.search(r"\bnonce too low\b|\balready known\b|\bknown transaction\b|\btransaction already imported\b", message):
        return "LOSS_ACK"
    return "UNKNOWN"


def run_preflight(config, transport):
    """Read-only endpoint gate. Caller supplies transport; this function never loads keys."""
    canonical = config["canonical_rpc"]
    try:
        chain = _strict_hex_int(transport.call(canonical, "eth_chainId", []), "chainId")
        code = transport.call(canonical, "eth_getCode", [config["eoa"], "latest"])
        nonce = _strict_hex_int(transport.call(canonical, "eth_getTransactionCount", [config["eoa"], "pending"]), "nonce")
        block = transport.call(canonical, "eth_getBlockByNumber", ["latest", False])
        base_fee = _strict_hex_int(block.get("baseFeePerGas"), "baseFee")
        gas = _strict_hex_int(transport.call(canonical, "eth_estimateGas", [{"from": config["eoa"], "to": config["eoa"], "value": "0x0", "data": "0x"}, "latest"]), "estimateGas")
        if chain != CHAIN_ID or code != "0x":
            raise GateError("canonical preflight mismatch; outcome UNKNOWN")
        route_results = {}
        for name, route in config["routes"].items():
            try:
                if route.get("read_methods") is False:
                    result = transport.call(route, "eth_chainId", [])
                    if result is _EXPECTED_SEND_ONLY_400:
                        route_results[name] = {"identity": "SKIPPED_SEND_ONLY",
                                               "readonly_reachability": "HTTP400_EXPECTED",
                                               "send_support": "UNKNOWN"}
                    else:
                        route_results[name] = "UNKNOWN"
                    continue
                route_chain = _strict_hex_int(transport.call(route, "eth_chainId", []), "route chainId")
                route_results[name] = {"identity": "PASS" if route_chain == CHAIN_ID else "FAIL",
                                       "readonly_reachability": "PASS", "send_support": "UNKNOWN"}
            except Exception:
                route_results[name] = "UNKNOWN"
        return {"status": "READ_ONLY_PREFLIGHT", "chainId": chain, "code": "0x", "nonce": nonce,
                "baseFeePerGas": base_fee, "estimateGas": gas, "routes": route_results, "key_opened": False}
    except GateError:
        raise
    except Exception:
        raise GateError("preflight schema or endpoint failure; outcome UNKNOWN") from None


def _validate_receipt(receipt, tx_hash, expected_address):
    if not isinstance(receipt, dict):
        raise GateError("receipt is missing or malformed; outcome UNKNOWN")
    _require_hash(receipt.get("transactionHash"), "receipt transaction hash")
    _require_hash(receipt.get("blockHash"), "receipt block hash")
    _strict_hex_int(receipt.get("blockNumber"), "receipt block number")
    status = _strict_hex_int(receipt.get("status"), "receipt status")
    if status not in (0, 1):
        raise GateError("receipt status is outside schema; outcome UNKNOWN")
    _strict_hex_int(receipt.get("gasUsed"), "receipt gas used")
    _strict_hex_int(receipt.get("gasUsedForL1"), "receipt gasUsedForL1")
    _strict_hex_int(receipt.get("transactionIndex"), "receipt transaction index")
    _strict_hex_int(receipt.get("effectiveGasPrice"), "receipt effective gas price")
    for field in ("from", "to"):
        address = receipt.get(field)
        if not isinstance(address, str) or not re.fullmatch(r"0x[0-9a-fA-F]{40}", address):
            raise GateError(f"receipt {field} address is missing or malformed; outcome UNKNOWN")
        if address.lower() != expected_address.lower():
            raise GateError(f"receipt {field} address mismatch; outcome UNKNOWN")
    if receipt["transactionHash"].lower() != tx_hash.lower():
        raise GateError("receipt transaction hash mismatch; outcome UNKNOWN")


def _fill_params(template, raw_tx):
    if isinstance(template, str):
        return raw_tx if template == "$raw_tx" else template
    if isinstance(template, list):
        return [_fill_params(item, raw_tx) for item in template]
    if isinstance(template, dict):
        return {key: _fill_params(value, raw_tx) for key, value in template.items()}
    return template


def _rpc_data(raw_tx):
    """Encode signed bytes as strict JSON-RPC DATA (0x-prefixed hex)."""
    if not isinstance(raw_tx, (bytes, bytearray)) or not raw_tx:
        raise GateError("signed raw transaction is invalid; stop UNKNOWN")
    encoded = bytes(raw_tx).hex()
    if len(encoded) % 2 or not re.fullmatch(r"(?:[0-9a-f]{2})+", encoded):
        raise GateError("signed raw transaction is invalid; stop UNKNOWN")
    return "0x" + encoded


def validate_key_text(key_text):
    if not isinstance(key_text, str):
        raise GateError("key file could not be loaded by signer")
    normalized = key_text.strip()
    if not re.fullmatch(r"(?:0x)?[0-9a-fA-F]{64}", normalized):
        raise GateError("key file could not be loaded by signer")
    return normalized


def _transport_call(transport, route, method, params, deadline=None):
    if isinstance(transport, JsonRpcTransport) and deadline is not None:
        try:
            return transport.call(route, method, params, deadline=deadline)
        except Exception:
            raise GateError("RPC response deadline/error; outcome UNKNOWN") from None
    return transport.call(route, method, params)


def _contains_raw_tx(template):
    if template == "$raw_tx":
        return True
    if isinstance(template, list):
        return any(_contains_raw_tx(item) for item in template)
    if isinstance(template, dict):
        return any(_contains_raw_tx(item) for item in template.values())
    return False


def _send_diagnostic(exc):
    chain, seen = [], set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc)); chain.append(exc); exc = exc.__cause__ or exc.__context__
    return type(chain[-1]).__name__, next((item.code for item in chain
        if isinstance(item, urllib.error.HTTPError)), None)


def _send_diagnostic_fields(exc):
    chain, seen = [], set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc)); chain.append(exc); exc = exc.__cause__ or exc.__context__
    def first(name):
        return next((getattr(item, name) for item in chain if getattr(item, name, None) is not None), None)
    error_type = first("error_type") or type(chain[-1]).__name__
    http_status = first("http_status")
    if http_status is None:
        http_status = next((item.code for item in chain if isinstance(item, urllib.error.HTTPError)), None)
    return {"error_type": error_type, "http_status": http_status,
        "response_body_head": first("response_body_head"), "elapsed_ms": first("elapsed_ms"),
        "connection_reused": first("connection_reused"), "socket_age_s": first("socket_age_s")}


def _classify_send_exception(exc):
    return (classify_send_error(exc.args[0]) if type(exc) is GateError and exc.args
            and type(exc.args[0]) is str else "UNKNOWN")


def load_live_config(path):
    """Read an explicit live-only JSON configuration; callers must gate before calling."""
    try:
        config = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        raise GateError("live configuration could not be read or parsed") from None
    return config


def validate_live_config(config, acknowledged):
    if not acknowledged:
        raise GateError("live path requires explicit --ack-live-risk")
    if not isinstance(config, dict):
        raise GateError("live config must be a JSON object")
    interval = config.get("min_round_interval_seconds", 0)
    if type(interval) not in (int, float) or not math.isfinite(interval) or interval < 0:
        raise GateError("minimum round interval must be a finite nonnegative number")
    required = ("eoa", "key_file", "starting_nonce", "gas_limit", "max_fee_gwei",
                "max_priority_fee_gwei", "eth_usd", "usd_source", "fee_semantics_confirmed",
                "canonical_rpc", "confirmations", "timeout_seconds", "reorg_policy",
                "pair_counts", "routes", "eth_usd_asof_utc", "eth_usd_max_age_seconds",
                "eth_usd_sha256", "eth_usd_upper_bound", "reserve_factor")
    if any(key not in config or config[key] in (None, "") for key in required):
        raise GateError("live config is incomplete; READY is unavailable")
    if config["fee_semantics_confirmed"] is not True:
        raise GateError("chain fee semantics must be explicitly confirmed")
    if config.get("chain_id", CHAIN_ID) != CHAIN_ID:
        raise GateError("chainId must be 4663")
    if config["reorg_policy"] != "halt_on_reorg":
        raise GateError("reorg policy must halt the benchmark")
    if set(config["routes"]) != set(ROUTES):
        raise GateError("live config must define all three routes")
    for name, route in config["routes"].items():
        if not isinstance(route, dict):
            raise GateError("route configuration must be an object")
        if "read_methods" in route and type(route["read_methods"]) is not bool:
            raise GateError("route read_methods must be a boolean")
        auth = route.get("auth", {})
        if not isinstance(auth, dict):
            raise GateError("route auth configuration must be an object")
        auth_type = auth.get("type")
        auth_ref_ok = (auth_type == "none" or
                       (auth_type in {"bearer_env", "header_env"} and auth.get("env_var")) or
                       (auth_type in {"bearer_file", "header_file"} and auth.get("path")))
        if (not isinstance(route, dict) or not route.get("endpoint", "").startswith("https://")
                or route.get("http_method") != "POST"
                or not route.get("send_method") or not auth_ref_ok
                or "send_params" not in route
                or not _contains_raw_tx(route.get("send_params"))
                or (auth_type in {"header_env", "header_file"} and not auth.get("header"))):
            raise GateError("route endpoint, HTTP/send method, and auth reference are required")
    if len({route["endpoint"] for route in config["routes"].values()}) != len(ROUTES):
        raise GateError("benchmark routes must use three distinct endpoint references")
    if not isinstance(config["canonical_rpc"], dict) or not config["canonical_rpc"].get("endpoint", "").startswith("https://"):
        raise GateError("canonical RPC endpoint is required")
    canonical_auth = config["canonical_rpc"].get("auth", {"type": "none"})
    if not isinstance(canonical_auth, dict):
        raise GateError("canonical RPC auth configuration must be an object")
    canonical_auth_type = canonical_auth.get("type")
    if (canonical_auth_type not in {"none", "bearer_env", "header_env", "bearer_file", "header_file"}
            or (canonical_auth_type in {"bearer_env", "header_env"} and not canonical_auth.get("env_var"))
            or (canonical_auth_type in {"bearer_file", "header_file"} and not canonical_auth.get("path"))
            or (canonical_auth_type in {"header_env", "header_file"} and not canonical_auth.get("header"))):
        raise GateError("canonical RPC auth reference is invalid")
    try:
        canonical_host = JsonRpcTransport._endpoint_key(config["canonical_rpc"]["endpoint"])
        route_hosts = {JsonRpcTransport._endpoint_key(route["endpoint"]) for route in config["routes"].values()}
    except Exception:
        raise GateError("endpoint host:port is invalid") from None
    if canonical_host in route_hosts:
        raise GateError("canonical host:port conflicts with a send route")
    try:
        if not isinstance(config["pair_counts"], list) or len(config["pair_counts"]) != 3 or any(type(n) is not int for n in config["pair_counts"]):
            raise ValueError
        config["pair_counts"] = tuple(config["pair_counts"])
        config["chain_id"] = CHAIN_ID
        config["budget_usd"] = Decimal(str(config.get("budget_usd", "1")))
        config["max_fee_gwei"] = Decimal(str(config["max_fee_gwei"]))
        config["max_priority_fee_gwei"] = Decimal(str(config["max_priority_fee_gwei"]))
        config["eth_usd"] = Decimal(str(config["eth_usd"]))
        config["eth_usd_upper_bound"] = Decimal(str(config["eth_usd_upper_bound"]))
        config["reserve_factor"] = Decimal(str(config["reserve_factor"]))
        config["gas_limit"] = int(config["gas_limit"])
    except Exception:
        raise GateError("live fee and budget values are invalid") from None
    decimals = (config["budget_usd"], config["max_fee_gwei"], config["max_priority_fee_gwei"],
                config["eth_usd"], config["eth_usd_upper_bound"], config["reserve_factor"])
    if any(not value.is_finite() for value in decimals):
        raise GateError("live fee and budget values must be finite")
    if config["gas_limit"] <= 0:
        raise GateError("gas limit must be positive")
    if config["max_priority_fee_gwei"] <= 0 or config["max_priority_fee_gwei"] > config["max_fee_gwei"]:
        raise GateError("priority fee is invalid or exceeds the maximum fee")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", config["eth_usd_sha256"]):
        raise GateError("ETH/USD quote evidence SHA-256 is missing or invalid")
    validate_config(Config(CHAIN_ID, config["eoa"], config["gas_limit"],
                           config["max_fee_gwei"], config["eth_usd_upper_bound"],
                           config["usd_source"], config["pair_counts"], config["budget_usd"]))
    if config["eth_usd_upper_bound"] < config["eth_usd"]:
        raise GateError("user ETH/USD upper bound cannot be below the evidenced quote")
    try:
        quote_time = datetime.fromisoformat(config["eth_usd_asof_utc"].replace("Z", "+00:00"))
        quote_age = (datetime.now(timezone.utc) - quote_time).total_seconds()
    except Exception:
        raise GateError("ETH/USD quote timestamp is invalid") from None
    if quote_time.tzinfo is None or quote_age < 0 or quote_age > float(config["eth_usd_max_age_seconds"]):
        raise GateError("ETH/USD quote is stale or future-dated")
    gas_margin = int(config.get("gas_margin", 0))
    gas_hard_limit = int(config.get("gas_hard_limit", config["gas_limit"] + gas_margin + 1))
    if gas_margin < 0 or gas_hard_limit < config["gas_limit"] + gas_margin + 1:
        raise GateError("configured gas margin exceeds hard limit")
    reserve_usd = (config["reserve_factor"] * Decimal(
        sum(config["pair_counts"]) * 2 * gas_hard_limit) *
        config["max_fee_gwei"] / Decimal(10**9) * config["eth_usd_upper_bound"])
    if config["reserve_factor"] < 1 or reserve_usd > config["budget_usd"]:
        raise GateError("fee reservation including safety margin exceeds USD budget")
    try:
        timeout_seconds = float(config["timeout_seconds"])
        quote_max_age = float(config["eth_usd_max_age_seconds"])
        if (type(config["starting_nonce"]) is not int or type(config["confirmations"]) is not int or
                config["starting_nonce"] < 0 or config["confirmations"] < 1 or
                not math.isfinite(timeout_seconds) or timeout_seconds <= 0 or
                not math.isfinite(quote_max_age) or quote_max_age <= 0):
            raise ValueError
    except Exception:
        raise GateError("nonce, confirmations, and timeout are invalid")
    config["_ready_validated"] = True
    return config


def _run_live_benchmark(config, transport, signer, sleep, journal, clock):
    """Execute gated pairs through an injected transport. Never retries an ambiguous round."""
    if config.get("_ready_validated") is not True:
        raise GateError("live configuration has not passed READY validation")
    transport = transport or JsonRpcTransport()
    canonical = config["canonical_rpc"]
    # Complete all endpoint identity, code, and nonce checks before loading the key
    # or invoking signer.sign_transaction.
    endpoints = [("canonical", canonical)] + list(config["routes"].items())
    for name, endpoint in endpoints:
        route_send_only = name != "canonical" and endpoint.get("read_methods") is False
        route_chain = transport.call(endpoint, "eth_chainId", [])
        if route_send_only and route_chain is _EXPECTED_SEND_ONLY_400:
            continue
        if route_send_only:
            raise GateError(f"{name} send-only warm probe was not HTTP400_EXPECTED; stop UNKNOWN")
        if _hex_int(route_chain) != CHAIN_ID:
            raise GateError(f"{name} RPC chainId mismatch; stop UNKNOWN")
    code = transport.call(canonical, "eth_getCode", [config["eoa"], "latest"])
    if not isinstance(code, str) or code.lower() != "0x":
        raise GateError("canonical EOA has nonempty or invalid code; stop UNKNOWN")
    pending = _hex_int(transport.call(canonical, "eth_getTransactionCount", [config["eoa"], "pending"]))
    latest = _hex_int(transport.call(canonical, "eth_getTransactionCount", [config["eoa"], "latest"]))
    if pending != latest or pending != config["starting_nonce"]:
        raise GateError("canonical pending/latest nonce mismatch; stop UNKNOWN")
    # Endpoint identity calls warm each persistent route connection before the race.
    sleep(1.0)
    block = transport.call(canonical, "eth_getBlockByNumber", ["latest", False])
    estimate_tx = {"from": config["eoa"], "to": config["eoa"], "value": "0x0", "data": "0x"}
    try:
        estimated_gas = _strict_hex_int(transport.call(canonical, "eth_estimateGas", [estimate_tx, "latest"]), "estimateGas")
    except Exception:
        raise GateError("canonical estimateGas is missing or malformed; outcome UNKNOWN") from None
    gas_margin = int(config.get("gas_margin", 0))
    gas_limit = estimated_gas + gas_margin
    hard_limit = int(config.get("gas_hard_limit", config["gas_limit"] + 1))
    if gas_margin < 0 or gas_limit <= 0 or gas_limit + 1 > hard_limit:
        raise GateError("estimated gas plus margin exceeds configured hard limit")
    config["gas_limit"] = gas_limit
    pair_reserve = (Decimal(gas_limit + 1) * 2 * Decimal(config["max_fee_gwei"]) /
                    Decimal(10**9) * config["eth_usd_upper_bound"])
    total_reserve = pair_reserve * sum(config["pair_counts"])
    if total_reserve > config["budget_usd"]:
        raise GateError("estimated gas worst-case reservation exceeds USD budget")
    if journal.prior_spent + total_reserve > config["budget_usd"]:
        raise GateError("cumulative journal spend plus reservation exceeds USD budget")
    scheduled = {name: sum(name in row["matchup"] for row in make_schedule(seed=0, pair_counts=config["pair_counts"]))
                 for name in ROUTES}
    if any(journal.route_samples[name] + scheduled[name] > 20 for name in ROUTES):
        raise GateError("cumulative per-route sample cap of 20 exceeded")
    journal.append(nonce=config["starting_nonce"], route="*", status="RUN_START",
                   spend_usd=total_reserve,
                   result=f"pairs={sum(config['pair_counts'])};budget_usd={config['budget_usd']}")
    base_fee = block.get("baseFeePerGas")
    cap_wei = int(config["max_fee_gwei"] * Decimal(10**9))
    tip_wei = int(Decimal(str(config["max_priority_fee_gwei"])) * Decimal(10**9))
    if base_fee is None or _hex_int(base_fee) + tip_wei > cap_wei:
        raise GateError("canonical base fee is unknown or exceeds configured fee cap")
    nonce = int(config["starting_nonce"])
    if signer is None:
        try:
            from eth_account import Account
            key_text = validate_key_text(Path(config["key_file"]).read_text(encoding="utf-8"))
            signer = Account.from_key(key_text)
        except Exception:
            raise GateError("key file could not be loaded by signer") from None
    if signer.address.lower() != config["eoa"].lower():
        raise GateError("signer address does not match configured EOA")
    schedule = make_schedule(pair_counts=config["pair_counts"])
    observations = []
    spent_usd = Decimal("0")
    previous_send_start = None
    for index, row in enumerate(schedule):
        if previous_send_start is not None:
            remaining = float(config.get("min_round_interval_seconds", 0)) - (clock() - previous_send_start)
            if remaining > 0:
                sleep(remaining)
        quote_time = datetime.fromisoformat(config["eth_usd_asof_utc"].replace("Z", "+00:00"))
        if ((datetime.now(timezone.utc) - quote_time).total_seconds() >
                float(config["eth_usd_max_age_seconds"])):
            raise GateError("ETH/USD quote became stale; halt before next pair")
        fee_block = transport.call(canonical, "eth_getBlockByNumber", ["latest", False])
        if (fee_block.get("baseFeePerGas") is None or
                _hex_int(fee_block["baseFeePerGas"]) + tip_wei > cap_wei):
            raise GateError("canonical base fee became unknown or exceeds fee cap")
        observed_nonce = _hex_int(transport.call(canonical, "eth_getTransactionCount", [config["eoa"], "pending"]))
        observed_latest = _hex_int(transport.call(canonical, "eth_getTransactionCount", [config["eoa"], "latest"]))
        if observed_nonce != nonce or observed_latest != nonce:
            raise GateError("nonce changed outside the benchmark; halt for manual reconciliation")
        contenders = {}
        for slot, route_name in enumerate(row["send_order"]):
            tx = {"chainId": CHAIN_ID, "nonce": nonce, "to": config["eoa"], "value": 0,
                  "data": "0x", "gas": int(config["gas_limit"]) + slot,
                  "maxFeePerGas": cap_wei, "maxPriorityFeePerGas": tip_wei, "type": 2}
            journal.append(nonce=nonce, route=route_name, status="INTENT", result="zero-self-transfer",
                           spend_usd=pair_reserve,
                           gas_limit=tx["gas"], fee_cap_wei=cap_wei)
            signed = signer.sign_transaction(tx)
            raw = getattr(signed, "raw_transaction", getattr(signed, "rawTransaction", None))
            if not isinstance(raw, (bytes, bytearray)) or not raw:
                raise GateError("signed raw transaction is invalid; stop UNKNOWN")
            tx_hash = "0x" + __import__("eth_utils").keccak(raw).hex()
            contenders[route_name] = {"hash": tx_hash, "raw": _rpc_data(raw), "gas": tx["gas"]}
            journal.append(nonce=nonce, route=route_name, status="SIGNED", result=tx_hash,
                           spend_usd=pair_reserve,
                           gas_limit=tx["gas"])
        if contenders[row["send_order"][0]]["hash"] == contenders[row["send_order"][1]]["hash"]:
            raise GateError("signed contender hashes are identical")
        # Both hashes and the nonce reach durable storage before either route can send.
        for route_name in row["send_order"]:
            journal.append(nonce=nonce, route=route_name, status="PENDING",
                           spend_usd=pair_reserve, result=contenders[route_name]["hash"])
        send_deadline = time.monotonic() + float(config["timeout_seconds"])
        send_started = []
        send_start_times = []
        send_started_lock = threading.Lock()
        def send(route_name):
            route = config["routes"][route_name]
            params = _fill_params(route["send_params"], contenders[route_name]["raw"])
            expected = contenders[route_name]["hash"]
            prepare_send = getattr(transport, "prepare_send", None)
            limiter_wait = (prepare_send(route, deadline=send_deadline)
                            if callable(prepare_send) and isinstance(transport, JsonRpcTransport)
                            else (prepare_send(route) if callable(prepare_send) else 0.0))
            if limiter_wait > 0.005:
                journal.append(nonce=nonce, route=route_name, status="INVALID", result=expected,
                               errorclass="limiter_wait_invalid", exc_class="RateLimitError",
                               http_status=None, limiter_wait_ms=limiter_wait * 1000)
                raise GateError("limiter wait exceeded 5ms; round INVALID and nonce requires reconciliation")
            send_barrier.wait(timeout=5)
            wall_start = datetime.now(timezone.utc).isoformat()
            mono_start = clock()
            mono_start_ns = int(mono_start * 1_000_000_000)
            journal.append(nonce=nonce, route=route_name, status="SEND_START", result=expected,
                           send_start_utc=wall_start, send_start_mono_ns=mono_start_ns,
                           limiter_wait_ms=limiter_wait * 1000,
                           connection_reused=bool(getattr(transport, "metadata_on_current_thread", lambda: {})().get("connection_reused", False)))
            with send_started_lock:
                send_started.append(route_name)
                send_start_times.append(mono_start)
            try:
                result = (transport.call(route, route["send_method"], params, deadline=send_deadline)
                          if isinstance(transport, JsonRpcTransport)
                          else transport.call(route, route["send_method"], params))
            except Exception as exc:
                classification = _classify_send_exception(exc)
                exc_class, http_status = _send_diagnostic(exc)
                diagnostics = _send_diagnostic_fields(exc)
                if classification == "LOSS_ACK":
                    send_end_ns = int(clock() * 1_000_000_000)
                    journal.append(nonce=nonce, route=route_name, status="LOSS_ACK",
                                   spend_usd=pair_reserve, result=expected,
                                   errorclass="nonce_deduplication", ack_class="LOSS_ACK",
                                   exc_class=exc_class, http_status=http_status,
                                   ack_latency_ms=(send_end_ns - mono_start_ns) / 1_000_000,
                                   send_end_utc=datetime.now(timezone.utc).isoformat(),
                                   send_end_mono_ns=send_end_ns)
                    return classification
                journal.append(nonce=nonce, route=route_name, status="UNKNOWN",
                               spend_usd=pair_reserve, result=expected, errorclass="route_send",
                               exc_class=exc_class, **diagnostics)
                raise GateError("route send outcome UNKNOWN") from None
            metadata = getattr(transport, "metadata_on_current_thread", lambda: {})()
            reused_check = getattr(transport, "reused_on_current_thread", None)
            if callable(reused_check) and (not reused_check() or metadata.get("reconnected") or
                                           not metadata.get("socket_alive") or
                                           metadata.get("warm_seconds", 0) < 1.0):
                send_end_ns = int(clock() * 1_000_000_000)
                journal.append(nonce=nonce, route=route_name, status="INVALID", result=expected,
                               errorclass="unexpected_reconnect", send_end_utc=datetime.now(timezone.utc).isoformat(),
                               send_end_mono_ns=send_end_ns, exc_class="ConnectionReuseError",
                               http_status=None)
                raise GateError("persistent route socket changed or was not warm; round INVALID")
            if not isinstance(result, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", result) or result.lower() != expected.lower():
                journal.append(nonce=nonce, route=route_name, status="UNKNOWN",
                               spend_usd=pair_reserve, result=expected, errorclass="send_ack",
                               exc_class="SendAckError", http_status=None)
                raise GateError("send ACK empty, invalid, or mismatched; outcome UNKNOWN")
            send_end_ns = int(clock() * 1_000_000_000)
            journal.append(nonce=nonce, route=route_name, status="ACK",
                           spend_usd=pair_reserve, result=expected, ack_class="ACK",
                           ack_latency_ms=(send_end_ns - mono_start_ns) / 1_000_000,
                           send_end_utc=datetime.now(timezone.utc).isoformat(),
                           send_end_mono_ns=send_end_ns)
            return result
        # Start both contenders concurrently; ACKs are advisory only.
        send_barrier = threading.Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(send, route_name) for route_name in row["send_order"]]
        send_failures = []
        for future in as_completed(futures):
            try:
                future.result()
            except Exception as exc:
                send_failures.append(exc)
        fatal_send_failure = bool(send_failures)
        if send_start_times:
            previous_send_start = max(send_start_times)
        if send_failures:
            # A route may already have broadcast before its peer detects a socket
            # replacement. Keep the nonce reserved and inspect only canonical receipts.
            if not send_started:
                raise GateError("send rejected before either route crossed the barrier; outcome UNKNOWN; nonce remains reserved", journal.ref)
            journal.append(nonce=nonce, route="*", status="UNKNOWN", spend_usd=pair_reserve,
                           result="pair send incomplete", errorclass="send_failure")
        reconnect_failure = any(type(exc) is GateError and exc.args and
                                exc.args[0] == "persistent route socket changed or was not warm; round INVALID"
                                for exc in send_failures)
        invalid_round = reconnect_failure
        # Canonical recovery receives its own bounded window after the send window.
        deadline = time.monotonic() + float(config["timeout_seconds"])
        canonical_receipts = {}
        winner = None
        seen_block_hashes = {}
        while time.monotonic() < deadline:
            for route_name, item in contenders.items():
                receipt = _transport_call(transport, canonical, "eth_getTransactionReceipt", [item["hash"]], deadline)
                if not receipt:
                    if route_name in seen_block_hashes:
                        journal.append(nonce=nonce, route=route_name, status="UNKNOWN", spend_usd=pair_reserve,
                                       result=item["hash"], errorclass="receipt_disappeared")
                        raise GateError("receipt disappeared; reorg suspected, halt for manual reconciliation")
                    continue
                try:
                    _validate_receipt(receipt, item["hash"], config["eoa"])
                    block_num = _strict_hex_int(receipt["blockNumber"], "receipt block number")
                    block_hash = receipt["blockHash"].lower()
                except GateError as exc:
                    journal.append(nonce=nonce, route=route_name, status="UNKNOWN", spend_usd=pair_reserve,
                                   result=item["hash"], errorclass="receipt_schema")
                    raise GateError(f"receipt outcome is UNKNOWN; {exc}", journal.ref) from None
                if receipt["transactionHash"].lower() != item["hash"].lower():
                    journal.append(nonce=nonce, route=route_name, status="UNKNOWN", spend_usd=pair_reserve,
                                   result=item["hash"], errorclass="receipt_hash")
                    raise GateError("receipt transaction hash mismatch; stop for manual reconciliation")
                if _strict_hex_int(receipt["status"], "receipt status") != 1:
                    journal.append(nonce=nonce, route=route_name, status="UNKNOWN", spend_usd=pair_reserve,
                                   result=item["hash"], errorclass="receipt_status")
                    raise GateError("candidate receipt failed; halt the benchmark")
                block_now = _transport_call(transport, canonical, "eth_getBlockByNumber", [hex(block_num), False], deadline)
                try:
                    if not isinstance(block_now, dict):
                        raise GateError("canonical block is missing")
                    block_now_hash = _require_hash(block_now.get("hash"), "canonical block hash")
                    block_now_number = _strict_hex_int(block_now.get("number"), "canonical block number")
                except GateError as exc:
                    journal.append(nonce=nonce, route=route_name, status="UNKNOWN", spend_usd=pair_reserve,
                                   result=item["hash"], errorclass="block_schema")
                    raise GateError(f"receipt outcome is UNKNOWN; {exc}", journal.ref) from None
                if block_now_hash.lower() != block_hash or block_now_number != block_num:
                    journal.append(nonce=nonce, route=route_name, status="UNKNOWN", spend_usd=pair_reserve,
                                   result=item["hash"], errorclass="noncanonical_receipt")
                    raise GateError("receipt block is noncanonical; halt for manual reconciliation")
                if route_name in seen_block_hashes and seen_block_hashes[route_name].lower() != receipt["blockHash"].lower():
                    raise GateError("receipt block hash changed; reorg suspected, halt for manual reconciliation")
                seen_block_hashes[route_name] = receipt["blockHash"]
                head = _hex_int(_transport_call(transport, canonical, "eth_blockNumber", [], deadline))
                if head >= block_num + int(config["confirmations"]) - 1:
                    canonical_receipts[route_name] = receipt
            if len(canonical_receipts) == 2:
                raise GateError("both contender hashes have canonical receipts; halt for manual reconciliation")
            if len(canonical_receipts) == 1:
                consumed_nonce = _hex_int(_transport_call(
                    transport, canonical, "eth_getTransactionCount", [config["eoa"], "latest"], deadline))
                if consumed_nonce > nonce:
                    winner = next(iter(canonical_receipts))
                    break
            sleep(0.5)
        if len(canonical_receipts) != 1 or not winner:
            journal.append(nonce=nonce, route="*", status="UNKNOWN", spend_usd=pair_reserve,
                           result="canonical outcome unresolved", errorclass="receipt_outcome",
                           send_errors=len(send_failures))
            raise GateError("receipt outcome is UNKNOWN; no retry, replacement, or next nonce")
        receipt = canonical_receipts[winner]
        journal.append(nonce=nonce, route=winner, status="CANONICAL_WINNER",
                       spend_usd=pair_reserve, result=contenders[winner]["hash"])
        gas_used = _strict_hex_int(receipt["gasUsed"], "receipt gas used")
        gas_l1 = _strict_hex_int(receipt.get("gasUsedForL1"), "receipt gasUsedForL1")
        if gas_used - gas_l1 != 21000 or gas_used > int(contenders[winner]["gas"]):
            raise GateError("receipt gas accounting does not match intrinsic self-transfer; stop UNKNOWN")
        effective_price = _strict_hex_int(receipt["effectiveGasPrice"], "receipt effective gas price")
        journal.append(nonce=nonce, route=winner, status="RECEIPT", result=contenders[winner]["hash"],
                       block_number=_strict_hex_int(receipt["blockNumber"], "receipt block number"),
                       block_hash=receipt["blockHash"], transaction_index=_strict_hex_int(receipt["transactionIndex"], "receipt transaction index"),
                       gas_used=gas_used, gas_used_for_l1=gas_l1, effective_gas_price=effective_price)
        actual_spend = Decimal(gas_used * effective_price) / Decimal(10**18) * config["eth_usd_upper_bound"]
        spent_usd += actual_spend
        journal.append(nonce=nonce, route=winner, status="SETTLED", spend_usd=actual_spend,
                       result=contenders[winner]["hash"], sample_valid=not fatal_send_failure,
                       round_status=("INVALID" if reconnect_failure else
                                     "HALTED_SEND_ERROR" if fatal_send_failure else "VALID"))
        if spent_usd > config["budget_usd"]:
            raise GateError("observed spend exceeded budget; halt immediately")
        if fatal_send_failure:
            if reconnect_failure:
                return observations
            raise GateError("send outcome UNKNOWN; canonical fee settled; halting before next round",
                            journal.ref, settled=True)
        if not invalid_round:
            observations.append({"round": index + 1, "nonce": nonce, "winner": winner,
                                 "hashes": {k: v["hash"] for k, v in contenders.items()}})
        else:
            journal.append(nonce=nonce, route="*", status="ROUND_INVALID_SETTLED",
                           spend_usd="0", result=contenders[winner]["hash"],
                           errorclass="send_path_invalid_sample_excluded")
            return observations
        nonce += 1
    return observations


def run_live_benchmark(config, transport=None, signer=None, sleep=time.sleep,
                       journal_path=None, task_run_id=None, clock=time.monotonic):
    if not journal_path or not task_run_id:
        raise GateError("an exclusive journal path and task run id are required")
    journal = SafetyJournal(journal_path, task_run_id)
    try:
        return _run_live_benchmark(config, transport or JsonRpcTransport(), signer, sleep, journal, clock)
    except GateError as exc:
        if not exc.settled:
            try:
                journal.append(nonce=config.get("starting_nonce"), route="*",
                               status="UNKNOWN", result="run halted",
                               errorclass="gate_error")
            except GateError:
                pass
        raise GateError(str(exc), journal.ref) from None
    except Exception:
        try:
            journal.append(nonce=config.get("starting_nonce"), route="*",
                           status="UNKNOWN", result="run halted",
                           errorclass="internal_error")
        except GateError:
            pass
        raise GateError("unexpected internal error; outcome UNKNOWN", journal.ref) from None
    finally:
        journal.close()


def validate_live_request(request: LiveRequest) -> None:
    """Validate presence only; this build has no live signing or transport backend."""
    if not request.acknowledged:
        raise GateError("live path requires explicit --ack-live-risk")
    if not request.key_file or request.starting_nonce is None or request.starting_nonce < 0:
        raise GateError("live key-file reference and starting nonce are required")
    endpoints = (request.eira_endpoint, request.blockrazor_endpoint, request.rh_endpoint)
    if any(not endpoint or not endpoint.startswith("https://") for endpoint in endpoints):
        raise GateError("all three approved HTTPS route endpoints are required")


def make_schedule(seed: int | None = None, pair_counts=(10, 10, 10)):
    """Balanced order per matchup. Pair counts are bounded; seed only aids dry reproducibility."""
    if len(pair_counts) != 3 or any(type(n) is not int or n < 1 or n > 10 for n in pair_counts):
        raise GateError("each matchup must have 1..10 pairs; each route then participates in <=20")
    rng = random.Random(seed) if seed is not None else random.SystemRandom()
    rows = []
    for matchup, count in zip(PAIRINGS, pair_counts):
        orientations = [matchup[i % 2:] + matchup[:i % 2] for i in range(count)]
        rng.shuffle(orientations)
        rows.extend({"matchup": matchup, "send_order": order} for order in orientations)
    rng.shuffle(rows)
    return rows


def validate_config(config: Config) -> None:
    if config.chain_id != CHAIN_ID:
        raise GateError("chainId must be 4663")
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}", config.eoa):
        raise GateError("dedicated test EOA is required")
    if config.gas_limit is None or config.gas_limit <= 0:
        raise GateError("gas limit is UNKNOWN")
    if config.max_fee_gwei is None or config.max_fee_gwei <= 0:
        raise GateError("maximum gas fee is UNKNOWN or invalid")
    if config.eth_usd is None or config.eth_usd <= 0 or not config.usd_source:
        raise GateError("ETH/USD quote and source are UNKNOWN")
    if config.budget_usd <= 0 or config.budget_usd > Decimal("1"):
        raise GateError("USD budget must be positive and no greater than 1")
    if len(config.pair_counts) != 3 or any(n < 1 or n > 10 for n in config.pair_counts):
        raise GateError("pair counts exceed per-route limit")
    # Reserve worst-case charge for every signed contender, covering reorg/ambiguous inclusion.
    max_eth = Decimal(sum(config.pair_counts) * 2 * config.gas_limit) * config.max_fee_gwei / Decimal(10**9)
    if max_eth * config.eth_usd > config.budget_usd:
        raise GateError("worst-case gas reservation exceeds USD budget")


def canonical_winner(receipts: dict[str, str]) -> str | None:
    """Only a single canonical receipt determines a winner; ACKs and duplicates do not."""
    winners = [route for route, state in receipts.items() if state == "canonical"]
    return winners[0] if len(winners) == 1 else None


def run_mock(schedule, outcomes):
    """Replay in-memory outcome fixtures; ambiguous rounds halt before the next nonce."""
    results = []
    for index, row in enumerate(schedule):
        pair = row["matchup"]
        receipt_states = outcomes[index] if index < len(outcomes) else {}
        if any(route not in pair for route in receipt_states):
            raise GateError("mock receipt route is outside the scheduled matchup")
        winner = canonical_winner(receipt_states)
        if winner:
            results.append({"round": index + 1, "result": "WIN", "winner": winner})
            continue
        ambiguous = any(state in {"unknown", "timeout", "reorg"} for state in receipt_states.values())
        results.append({"round": index + 1, "result": "UNKNOWN" if ambiguous else "DRAW"})
        return {"results": results, "halted": True, "next_round_started": False}
    return {"results": results, "halted": False, "next_round_started": False}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="print an offline benchmark plan")
    parser.add_argument("--live", action="store_true", help="enter guarded live benchmark path")
    parser.add_argument("--preflight-only", action="store_true", help="read-only endpoint metadata checks; exits before key access")
    parser.add_argument("--ack-live-risk", action="store_true", help="required acknowledgement for guarded live path")
    parser.add_argument("--config-file", help="live-only JSON configuration path")
    parser.add_argument("--journal-file", help="exclusive append-only safety journal path (required for live)")
    parser.add_argument("--task-run-id", help="operator supplied identifier for this run")
    parser.add_argument("--key-file", help="user supplied key-file path; never read in offline mode")
    parser.add_argument("--seed", type=int, help="optional reproducible schedule seed")
    parser.add_argument("--pairs-eira-br", type=int, default=10, metavar="N")
    parser.add_argument("--pairs-eira-rh", type=int, default=10, metavar="N")
    parser.add_argument("--pairs-br-rh", type=int, default=10, metavar="N")
    parser.add_argument("--eoa", help="dedicated test EOA for offline readiness checks")
    parser.add_argument("--gas-limit", type=int, help="confirmed gas limit")
    parser.add_argument("--max-fee-gwei", type=Decimal, help="confirmed maximum fee per gas")
    parser.add_argument("--eth-usd", type=Decimal, help="ETH/USD quote")
    parser.add_argument("--usd-source", help="public source and quote timestamp/reference")
    parser.add_argument("--budget-usd", type=Decimal, default=Decimal("1"))
    parser.add_argument("--mock-results", help="inline JSON list of per-round route receipt states; offline only")
    return parser


def redact(value: str) -> str:
    return REDACT.sub(lambda m: m.group(1) + m.group(2) + "[REDACTED]", value)


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.live:
        if not args.ack_live_risk:
            parser.error("live path requires explicit --ack-live-risk")
        if not args.config_file:
            parser.error("--live requires --config-file")
        if not args.preflight_only and (not args.journal_file or not args.task_run_id):
            parser.error("--live requires --journal-file and --task-run-id")
        try:
            raw_config = load_live_config(args.config_file)
            if args.key_file:
                raw_config["key_file"] = args.key_file
            live_config = validate_live_config(raw_config, args.ack_live_risk)
            if args.preflight_only:
                result = run_preflight(live_config, JsonRpcTransport())
                print(json.dumps(result, sort_keys=True))
                return 0
            observations = run_live_benchmark(live_config, journal_path=args.journal_file,
                                              task_run_id=args.task_run_id)
        except GateError as exc:
            suffix = f" journal_ref={exc.journal_ref}" if exc.journal_ref else ""
            parser.error(str(exc) + suffix)
        journal_ref = "sha256:" + hashlib.sha256(os.fsencode(os.path.abspath(args.journal_file))).hexdigest()
        print(json.dumps({"mode": "live", "rounds": observations,
                          "journal_ref": journal_ref}, default=list))
        return 0
    if args.ack_live_risk or args.config_file or args.key_file or args.journal_file or args.task_run_id:
        parser.error("live-only arguments require --live")
    if not args.dry_run:
        parser.error("explicit --dry-run is required")
    pair_counts = (args.pairs_eira_br, args.pairs_eira_rh, args.pairs_br_rh)
    try:
        schedule = make_schedule(seed=args.seed, pair_counts=pair_counts)
        mock = None
        if args.mock_results is not None:
            try:
                parsed = json.loads(args.mock_results)
            except json.JSONDecodeError as exc:
                raise GateError("mock results contain invalid JSON") from exc
            if not isinstance(parsed, list) or any(not isinstance(item, dict) for item in parsed):
                raise GateError("mock results must be a JSON list of receipt maps")
            mock = run_mock(schedule, parsed)
        config = None
        provided = (args.eoa, args.gas_limit, args.max_fee_gwei, args.eth_usd, args.usd_source)
        if any(value is not None for value in provided):
            config = Config(CHAIN_ID, args.eoa or "", args.gas_limit, args.max_fee_gwei,
                            args.eth_usd, args.usd_source, pair_counts, args.budget_usd)
            validate_config(config)
    except GateError as exc:
        parser.error(str(exc))
    result = {"mode": "offline-plan", "socket_io": False, "key_open": False,
              "broadcast": False, "chain_id": CHAIN_ID, "seed": args.seed,
              "pair_counts": dict(zip(("eira_blockrazor", "eira_rh", "blockrazor_rh"), pair_counts)),
              "schedule": [{"round": i + 1, "matchup": row["matchup"],
                            "send_order": row["send_order"]} for i, row in enumerate(schedule)]}
    if config is not None:
        reserve_eth = Decimal(sum(pair_counts) * 2 * config.gas_limit) * config.max_fee_gwei / Decimal(10**9)
        result["readiness"] = {"validated": True, "budget_usd": str(config.budget_usd),
                               "worst_case_reserve_eth": str(reserve_eth),
                               "worst_case_reserve_usd": str(reserve_eth * config.eth_usd)}
    else:
        result["readiness"] = {"validated": False, "reason": "现场配置缺项；计划不可 READY"}
    if mock is not None:
        result["mock_replay"] = mock
    print(json.dumps(result, default=list))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
