"""Append-only, endpoint-pinned JSON-RPC collector for T377 evidence."""

from __future__ import annotations

import datetime as dt
import hashlib
import http.client
import json
import os
import socket
import time
from dataclasses import dataclass
from typing import Any, Callable

TASK = "T377"
HOST = "127.0.0.1"
PORT = 8547
MAX_LOGICAL = 128
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_ABNORMAL_SECONDS = 15 * 60
ALLOWED_METHODS = frozenset({
    "eth_chainId", "eth_syncing", "eth_blockNumber", "eth_getBlockByNumber",
    "eth_getBlockByHash", "eth_getBlockReceipts", "eth_getTransactionReceipt",
    "eth_getTransactionByHash", "eth_getCode", "eth_getStorageAt", "eth_getBalance",
    "eth_getTransactionCount", "eth_call", "eth_simulateV1", "debug_traceCall",
    "debug_traceTransaction",
})


class BudgetExceeded(RuntimeError):
    """Raised before an RPC request would exceed a fixed task budget."""


class ResponseTooLarge(RuntimeError):
    """Raised when a response cannot be retained within the fixed response cap."""


class TransportFailure(RuntimeError):
    """Raised for endpoint, HTTP, or body-read failures."""


@dataclass(frozen=True)
class RPCResult:
    status: str
    request: dict[str, Any]
    response: dict[str, Any] | None
    response_bytes: bytes | None
    request_sha256: str
    response_sha256: str | None
    raw_request_path: str
    raw_response_path: str | None
    reason: str | None


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compact_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def exclusive_bytes(path: str, data: bytes) -> None:
    with open(path, "xb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def new_run_directory(path: str) -> str:
    os.mkdir(path, 0o700)
    return path


class DirectHTTPTransport:
    """Direct HTTP only; no proxy support, redirects, DNS, or alternate endpoint."""

    def __init__(self, enabled: bool = False, timeout_seconds: float = 12.0):
        self.enabled = enabled
        self.timeout_seconds = timeout_seconds

    def post(self, host: str, port: int, body: bytes, max_response_bytes: int) -> tuple[int, dict[str, str], bytes]:
        if not self.enabled:
            raise TransportFailure("socket access disabled")
        if host != HOST or port != PORT:
            raise TransportFailure("endpoint outside fixed loopback allowlist")
        sock = socket.create_connection((HOST, PORT), timeout=self.timeout_seconds)
        peer = sock.getpeername()
        if peer[0] != HOST or peer[1] != PORT:
            sock.close()
            raise TransportFailure("connected peer outside fixed loopback allowlist")
        connection = http.client.HTTPConnection(HOST, PORT, timeout=self.timeout_seconds)
        connection.sock = sock
        try:
            connection.request("POST", "/", body=body, headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            headers = {key.lower(): value for key, value in response.getheaders()}
            declared = headers.get("content-length")
            if declared is not None and int(declared) > max_response_bytes:
                raise ResponseTooLarge("content-length exceeds response cap")
            chunks: list[bytes] = []
            count = 0
            while count <= max_response_bytes:
                piece = response.read(min(65536, max_response_bytes + 1 - count))
                if not piece:
                    break
                chunks.append(piece)
                count += len(piece)
            data = b"".join(chunks)
            if len(data) > max_response_bytes:
                raise ResponseTooLarge("streamed response exceeds response cap")
            return response.status, headers, data
        finally:
            connection.close()


class SafeRPCCollector:
    def __init__(
        self,
        run_directory: str,
        pacer: Any,
        transport: Any | None = None,
        online_enabled: bool = False,
        logical_limit: int = MAX_LOGICAL,
        total_bytes_limit: int = MAX_TOTAL_BYTES,
        response_limit: int = MAX_RESPONSE_BYTES,
        write_bytes: Callable[[str, bytes], None] = exclusive_bytes,
        monotonic_ns: Callable[[], int] = time.monotonic_ns,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.run_directory = new_run_directory(run_directory)
        self.request_directory = os.path.join(run_directory, "raw_requests")
        self.response_directory = os.path.join(run_directory, "raw_responses")
        os.mkdir(self.request_directory, 0o700)
        os.mkdir(self.response_directory, 0o700)
        self.ledger_path = os.path.join(run_directory, "rpc_ledger.jsonl")
        write_bytes(self.ledger_path, b"")
        self.pacer = pacer
        if not callable(getattr(pacer, "claim", None)):
            raise RuntimeError("shared pacer claim(task) unavailable")
        self.transport = transport if transport is not None else DirectHTTPTransport(online_enabled)
        self.online_enabled = online_enabled
        self.logical_limit = logical_limit
        self.total_bytes_limit = total_bytes_limit
        self.response_limit = response_limit
        self.write_bytes = write_bytes
        self.monotonic_ns = monotonic_ns
        self.sleep = sleep
        self.logical_count = 0
        self.total_bytes = 0
        self.sequence = 0

    def _append_ledger(self, record: dict[str, Any]) -> None:
        line = compact_json(record) + b"\n"
        with open(self.ledger_path, "ab") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())

    def rpc(self, method: str, params: list[Any], request_id: int | str) -> RPCResult:
        if method not in ALLOWED_METHODS:
            raise PermissionError("method outside read-only allowlist")
        if not self.online_enabled:
            raise PermissionError("online socket access requires explicit enable flag")
        if self.logical_count + 1 > self.logical_limit:
            raise BudgetExceeded("logical-call cap would be exceeded")
        request = {"jsonrpc": "2.0", "method": method, "params": params, "id": request_id}
        request_bytes = compact_json(request)
        if self.total_bytes + len(request_bytes) + self.response_limit > self.total_bytes_limit:
            raise BudgetExceeded("cumulative-byte cap would be exceeded before request")
        self.logical_count += 1
        self.total_bytes += len(request_bytes)
        self.sequence += 1
        safe_id = str(request_id).replace("/", "_").replace("..", "_")
        request_path = os.path.join(self.request_directory, f"req_{self.sequence:03d}_{safe_id}.json")
        response_path = os.path.join(self.response_directory, f"resp_{self.sequence:03d}_{safe_id}.json")
        start_utc = utc_now()
        start_mono = self.monotonic_ns()
        request_hash = sha256(request_bytes)
        self.write_bytes(request_path, request_bytes)
        self._append_ledger({
            "sequence": self.sequence, "id": request_id, "method": method, "params": params,
            "request_file": os.path.relpath(request_path, self.run_directory),
            "request_sha256": request_hash, "request_bytes": len(request_bytes),
            "start_utc": start_utc, "start_mono_ns": start_mono, "status": "REQUEST_STORED",
            "node": f"http://{HOST}:{PORT}",
        })
        self.pacer.claim(TASK)
        try:
            http_status, headers, response_bytes = self.transport.post(HOST, PORT, request_bytes, self.response_limit)
        except ResponseTooLarge as exc:
            self._append_ledger({
                "sequence": self.sequence, "id": request_id, "method": method,
                "response_capture": "rejected_by_size_cap", "response_bytes": 0,
                "reason": type(exc).__name__, "end_utc": utc_now(), "end_mono_ns": self.monotonic_ns(),
            })
            raise
        except Exception as exc:
            self._append_ledger({
                "sequence": self.sequence, "id": request_id, "method": method,
                "response_capture": "no_body", "response_bytes": 0,
                "reason": type(exc).__name__, "end_utc": utc_now(), "end_mono_ns": self.monotonic_ns(),
            })
            return RPCResult("UNKNOWN", request, None, None, request_hash, None, request_path, None, type(exc).__name__)
        if len(response_bytes) > self.response_limit:
            raise ResponseTooLarge("transport returned body beyond response cap")
        if self.total_bytes + len(response_bytes) > self.total_bytes_limit:
            raise BudgetExceeded("cumulative-byte cap exceeded by response")
        self.total_bytes += len(response_bytes)
        self.write_bytes(response_path, response_bytes)
        response_hash = sha256(response_bytes)
        parsed: dict[str, Any] | None = None
        reason: str | None = None
        if 300 <= http_status < 400:
            reason = "redirect rejected"
        elif http_status < 200 or http_status >= 300:
            reason = "non-success HTTP status"
        elif not response_bytes:
            reason = "empty response"
        else:
            try:
                candidate = json.loads(response_bytes)
                if isinstance(candidate, dict):
                    parsed = candidate
                else:
                    reason = "response JSON is not an object"
            except (UnicodeDecodeError, json.JSONDecodeError):
                reason = "invalid response JSON"
        if parsed is not None:
            if parsed.get("id") != request_id:
                reason = "JSON-RPC id mismatch"
            elif "error" in parsed or "result" not in parsed:
                reason = "JSON-RPC error or missing result"
        status = "OK" if reason is None else "UNKNOWN"
        self._append_ledger({
            "sequence": self.sequence, "id": request_id, "method": method,
            "http_status": http_status, "response_headers": headers,
            "response_file": os.path.relpath(response_path, self.run_directory),
            "response_sha256": response_hash, "response_bytes": len(response_bytes),
            "end_utc": utc_now(), "end_mono_ns": self.monotonic_ns(),
            "status": status, "reason": reason,
        })
        return RPCResult(status, request, parsed, response_bytes, request_hash, response_hash, request_path, response_path, reason)

    def health_probe(self) -> dict[str, Any]:
        chain = self.rpc("eth_chainId", [], f"{TASK}-health-chain-{self.sequence + 1}")
        syncing = self.rpc("eth_syncing", [], f"{TASK}-health-sync-{self.sequence + 1}")
        head = self.rpc("eth_getBlockByNumber", ["latest", False], f"{TASK}-health-head-{self.sequence + 1}")
        if chain.status != "OK" or syncing.status != "OK" or head.status != "OK":
            return {"healthy": False, "reason": "health_rpc_unknown"}
        chain_result = chain.response.get("result") if chain.response else None
        syncing_result = syncing.response.get("result") if syncing.response else None
        head_result = head.response.get("result") if head.response else None
        if chain_result != "0x1237" or syncing_result is not False or not isinstance(head_result, dict):
            return {"healthy": False, "reason": "chain_sync_or_head_shape"}
        try:
            timestamp = int(head_result["timestamp"], 16)
            number = int(head_result["number"], 16)
            age = dt.datetime.now(dt.timezone.utc).timestamp() - timestamp
        except (KeyError, TypeError, ValueError):
            return {"healthy": False, "reason": "head_fields_unknown"}
        healthy = 0 <= age <= 30 and isinstance(head_result.get("hash"), str) and len(head_result["hash"]) == 66
        return {
            "healthy": healthy, "reason": None if healthy else "head_age_or_hash",
            "chain_id": chain_result, "syncing": syncing_result, "head_number": number,
            "head_hash": head_result.get("hash"), "head_timestamp": timestamp,
            "head_age_seconds": age,
        }

    def wait_healthy(self, abnormal_limit_seconds: int = MAX_ABNORMAL_SECONDS) -> list[dict[str, Any]]:
        history: list[dict[str, Any]] = []
        abnormal_start: float | None = None
        consecutive = 0
        while True:
            item = self.health_probe()
            history.append(item)
            if item.get("healthy"):
                consecutive += 1
                if abnormal_start is None or consecutive >= 2:
                    return history
            else:
                if abnormal_start is None:
                    abnormal_start = time.monotonic()
                consecutive = 0
                if time.monotonic() - abnormal_start > abnormal_limit_seconds:
                    raise TransportFailure("health remained abnormal beyond 15 minutes")
            self.sleep(60.0)


def result_value(result: RPCResult) -> Any:
    if result.status != "OK" or not result.response:
        return None
    return result.response.get("result")
