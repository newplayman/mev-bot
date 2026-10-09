"""Strict read-only JSON-RPC client with a cross-process, no-burst rate gate."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any, Callable
from urllib.parse import urlparse
from urllib.error import HTTPError
from urllib.request import Request, urlopen


READ_METHODS = {"eth_call", "eth_getCode", "eth_getBlockByNumber", "eth_gasPrice",
                "eth_getTransactionCount", "eth_chainId", "eth_getTransactionReceipt"}


class RpcError(RuntimeError):
    pass


class SharedRateGate:
    """Serializes RPC calls across local processes; at most one call per interval."""
    def __init__(self, path: Path, max_rps: float, clock: Callable[[], float] = time.monotonic,
                 sleeper: Callable[[float], None] = time.sleep):
        if max_rps <= 0:
            raise ValueError("RPC rate must be positive")
        self.path = path
        self.interval = 1.0 / max_rps
        self.clock = clock
        self.sleeper = sleeper
        path.parent.mkdir(parents=True, exist_ok=True)

    def wait_turn(self) -> None:
        with self.path.open("a+", encoding="ascii") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            stream.seek(0)
            raw = stream.read().strip()
            now = self.clock()
            try:
                previous = float(raw) if raw else None
            except ValueError:
                previous = None
            if previous is not None and previous <= now:
                delay = self.interval - (now - previous)
                if delay > 0:
                    self.sleeper(delay)
                    now = self.clock()
            stream.seek(0)
            stream.truncate()
            stream.write(f"{now:.9f}\n")
            stream.flush()
            os.fsync(stream.fileno())
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


class ReadOnlyRpc:
    def __init__(self, endpoint_env: str, max_rps: float = 1.5,
                 gate_path: Path | None = None, timeout_s: float = 10.0,
                 opener: Callable[..., Any] = urlopen,
                 gate: SharedRateGate | None = None):
        endpoint = os.environ.get(endpoint_env)
        if not endpoint:
            raise RpcError("RPC endpoint environment variable is unset")
        if urlparse(endpoint).scheme not in {"http", "https"} or not urlparse(endpoint).hostname:
            raise RpcError("RPC endpoint must be an HTTP(S) URL")
        self._endpoint = endpoint
        self.host = urlparse(endpoint).hostname
        self.timeout_s = timeout_s
        self.opener = opener
        if gate is None and gate_path is None:
            raise ValueError("external-drive shared RPC rate-gate path is required")
        self.gate = gate or SharedRateGate(gate_path, max_rps)
        self.request_count = 0
        self.request_id = 0
        self.methods: list[str] = []
        self.responses: list[dict[str, Any]] = []
        self.trace_path: Path | None = None
        self.last_request_started_ns: int | None = None
        self.last_response_received_ns: int | None = None

    def request(self, method: str, params: list[Any]) -> Any:
        if method not in READ_METHODS:
            raise RpcError("RPC method is outside the read-only allowlist")
        self.gate.wait_turn()
        self.last_request_started_ns = time.time_ns()
        self.request_id += 1
        payload = json.dumps({"jsonrpc": "2.0", "id": self.request_id,
                              "method": method, "params": params}).encode()
        req = Request(self._endpoint, data=payload,
                      headers={"Content-Type": "application/json", "User-Agent": "RH-Liq-Shadow/1.0"}, method="POST")
        self.request_count += 1
        self.methods.append(method)
        try:
            with self.opener(req, timeout=self.timeout_s) as response:
                raw_body = response.read()
                body = json.loads(raw_body)
            self.last_response_received_ns = time.time_ns()
        except HTTPError as exc:
            self.last_response_received_ns = time.time_ns()
            record = {"method": method, "http_status": int(exc.code),
                      "transport_error": "HTTPError",
                      "request_started_ns": self.last_request_started_ns,
                      "response_received_ns": self.last_response_received_ns}
            self.responses.append(record)
            if self.trace_path:
                with self.trace_path.open("a", encoding="utf-8") as trace:
                    trace.write(json.dumps(record, sort_keys=True) + "\n"); trace.flush(); os.fsync(trace.fileno())
            raise RpcError(f"{method} HTTP status={int(exc.code)}") from None
        except Exception as exc:
            self.last_response_received_ns = time.time_ns()
            record = {"method": method, "transport_error": type(exc).__name__,
                      "request_started_ns": self.last_request_started_ns,
                      "response_received_ns": self.last_response_received_ns}
            self.responses.append(record)
            if self.trace_path:
                with self.trace_path.open("a", encoding="utf-8") as trace:
                    trace.write(json.dumps(record, sort_keys=True) + "\n"); trace.flush(); os.fsync(trace.fileno())
            raise RpcError(f"{method} transport failed ({type(exc).__name__})") from None
        record = {"method": method, "response": body,
                  "response_sha256": hashlib.sha256(raw_body).hexdigest(),
                  "request_started_ns": self.last_request_started_ns,
                  "response_received_ns": self.last_response_received_ns}
        self.responses.append(record)
        if self.trace_path:
            with self.trace_path.open("a", encoding="utf-8") as trace:
                trace.write(json.dumps(record, sort_keys=True) + "\n"); trace.flush(); os.fsync(trace.fileno())
        if not isinstance(body, dict) or body.get("id") != self.request_id:
            raise RpcError(f"{method} response id/schema mismatch")
        if body.get("error"):
            error = body["error"]
            raise RpcError(f"{method} RPC error code={error.get('code')}")
        if "result" not in body:
            raise RpcError(f"{method} response missing result")
        return body["result"]

    def snapshot(self) -> dict[str, Any]:
        header = self.request("eth_getBlockByNumber", ["latest", False])
        try:
            number = int(header["number"], 16)
            timestamp = int(header["timestamp"], 16)
            block_hash = str(header["hash"])
        except (TypeError, KeyError, ValueError) as exc:
            raise RpcError("latest block header is incomplete") from exc
        if len(block_hash) != 66 or not block_hash.startswith("0x"):
            raise RpcError("latest block hash is invalid")
        return {"block_number": number, "block_hash": block_hash.lower(),
                "block_timestamp": timestamp,
                "request_started_ns": self.last_request_started_ns,
                "response_received_ns": self.last_response_received_ns,
                "block_ref": {"blockHash": block_hash, "requireCanonical": True}}

    def call(self, to: str, data: str, block_ref: Any) -> str:
        value = self.request("eth_call", [{"to": to, "data": data}, block_ref])
        if not isinstance(value, str) or not value.startswith("0x"):
            raise RpcError("eth_call result is not hex data")
        return value

    def gas_price(self) -> int:
        raw = self.request("eth_gasPrice", [])
        try:
            value = int(raw, 16)
        except (TypeError, ValueError) as exc:
            raise RpcError("eth_gasPrice result is invalid") from exc
        if value <= 0:
            raise RpcError("eth_gasPrice returned a nonpositive value")
        return value
