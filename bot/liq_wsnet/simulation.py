"""Rate-limited read-only eth_getCode/eth_call verifier and simulator."""
from __future__ import annotations

import json
import os
import time
from urllib.parse import urlparse
from typing import Any, Callable
from pathlib import Path
from urllib.request import Request, urlopen
from Crypto.Hash import keccak
from .rpc import SharedRateGate


class SimulationError(RuntimeError):
    pass


class EthCallOnly:
    def __init__(self, endpoint_env: str, max_rps: float, timeout_s: float = 10.0,
                 gate_path: Path | None = None):
        if max_rps <= 0:
            raise ValueError("eth_call requires an explicit positive RPC budget")
        endpoint = os.environ.get(endpoint_env)
        if not endpoint:
            raise SimulationError("RPC endpoint environment variable is unset")
        self._endpoint = endpoint
        self.host = urlparse(endpoint).hostname
        self._interval = 1.0 / max_rps
        self._timeout_s = timeout_s
        self._last_request = 0.0
        self._request_id = 0
        self.calls_made = 0
        self.last_request_started_ns: int | None = None
        self.last_response_received_ns: int | None = None
        self.methods: list[str] = []
        self.responses: list[dict[str, Any]] = []
        self.trace_path = None
        self._verified: set[tuple[str, str, str]] = set()
        self._verified_overrides: set[tuple[str, str, str, tuple[str, ...]]] = set()
        self._shared_gate = SharedRateGate(gate_path, max_rps) if gate_path else None

    def _request(self, method: str, params: list[Any], before_request: Callable[[], None] | None = None) -> Any:
        if method not in {"eth_call", "eth_getCode", "eth_getBlockByNumber", "eth_getTransactionCount"}:
            raise SimulationError("RPC method is outside the read-only allowlist")
        if self._shared_gate:
            self._shared_gate.wait_turn()
        else:
            delay = self._interval - (time.monotonic() - self._last_request)
            if delay > 0:
                time.sleep(delay)
        if before_request is not None:
            before_request()
        self._request_id += 1
        self.methods.append(method)
        self.last_request_started_ns = time.time_ns()
        request_body = json.dumps({"jsonrpc": "2.0", "id": self._request_id,
                                   "method": method, "params": params}).encode()
        request = Request(self._endpoint, data=request_body,
                          headers={"Content-Type": "application/json", "User-Agent": "RH-Liq-Shadow/1.0"}, method="POST")
        self.calls_made += 1
        try:
            with urlopen(request, timeout=self._timeout_s) as response:
                body = json.loads(response.read())
        except Exception as exc:
            # Do not expose URL text, which may contain user-provided credentials.
            self._last_request = time.monotonic()
            self.last_response_received_ns = time.time_ns()
            record = {"method": method, "transport_error": type(exc).__name__,
                      "request_started_ns": self.last_request_started_ns,
                      "response_received_ns": self.last_response_received_ns}
            self.responses.append(record)
            if self.trace_path:
                with open(self.trace_path, "a", encoding="utf-8") as trace:
                    trace.write(json.dumps(record, sort_keys=True) + "\n"); trace.flush(); os.fsync(trace.fileno())
            raise SimulationError(f"{method} transport failed ({type(exc).__name__})") from None
        self._last_request = time.monotonic()
        self.last_response_received_ns = time.time_ns()
        record = {"method": method, "response": body,
                  "request_started_ns": self.last_request_started_ns,
                  "response_received_ns": self.last_response_received_ns}
        self.responses.append(record)
        if self.trace_path:
            with open(self.trace_path, "a", encoding="utf-8") as trace:
                trace.write(json.dumps(record, sort_keys=True) + "\n"); trace.flush(); os.fsync(trace.fileno())
        if body.get("error"):
            error = body["error"]
            if method == "eth_call":
                message = str(error.get("message", "RPC error"))[:200]
                status = "REVERT" if "revert" in message.lower() else "RPC_ERROR_UNKNOWN"
                return {"status": status, "error_code": error.get("code"),
                        "error_message": message}
            raise SimulationError(f"{method} response error code={error.get('code')}")
        if "result" not in body:
            raise SimulationError(f"{method} response missing result")
        return body["result"]

    def call(self, transaction: dict[str, Any], block: Any = "latest",
             state_override: dict[str, Any] | None = None,
             before_request: Callable[[], None] | None = None) -> dict[str, Any]:
        allowed = {"from", "to", "gas", "value", "data"}
        if not isinstance(transaction, dict) or set(transaction) - allowed or "to" not in transaction:
            raise SimulationError("call object has invalid or unsupported fields")
        if not isinstance(block, (str, dict)) or (isinstance(block, str) and block not in {"latest", "pending", "safe", "finalized"}):
            raise SimulationError("unsupported eth_call block selector")
        params = [transaction, block]
        if state_override is not None:
            if not isinstance(state_override, dict) or len(state_override) > 4:
                raise SimulationError("state override object has invalid schema")
            params.append(state_override)
        result = self._request("eth_call", params, before_request=before_request)
        if isinstance(result, dict) and result.get("status") in {"REVERT", "RPC_ERROR_UNKNOWN"}:
            return result
        value = str(result)
        if value in {"0x", "0x0", "0x00"}:
            return {"status": "EXECUTION_NO_REVERT_OUTCOME_UNKNOWN", "result": value}
        return {"status": "EXECUTION_NO_REVERT_OUTCOME_UNKNOWN", "result": value}

    def get_code(self, address: str, block: Any = "latest") -> str:
        result = self._request("eth_getCode", [address, block])
        if not isinstance(result, str) or not result.startswith("0x"):
            raise SimulationError("eth_getCode returned malformed code")
        return result

    def verify_runtime_override(self, address: str, runtime_code: str,
                                expected_hash: str, owner: str,
                                executor_addresses: list[str], state_override: dict[str, Any],
                                block: Any = "latest", verify_executor_count: bool = True) -> dict[str, Any]:
        try:
            code_bytes = bytes.fromhex(runtime_code.removeprefix("0x"))
        except ValueError as exc:
            raise SimulationError("runtime override code is malformed") from exc
        if not code_bytes:
            raise SimulationError("runtime override code is empty")
        actual_hash = "0x" + keccak.new(digest_bits=256, data=code_bytes).digest().hex()
        if actual_hash.lower() != expected_hash.lower():
            raise SimulationError("runtime override code hash does not match artifact")
        overlay = state_override.get(address.lower()) or state_override.get(address)
        if not isinstance(overlay, dict) or overlay.get("code", "").lower() != ("0x" + code_bytes.hex()):
            raise SimulationError("state override does not contain the pinned runtime")
        cache_key = (address.lower(), actual_hash.lower(), owner.lower(),
                     tuple(item.lower() for item in executor_addresses), bool(verify_executor_count))
        if cache_key in self._verified_overrides:
            return {"address": address.lower(), "runtime_code_hash": actual_hash.lower(),
                    "owner": owner.lower(), "executors": list(cache_key[3]),
                    "verification": ("STATE_OVERRIDE_OWNER_EXECUTORS_VERIFIED_CACHED" if verify_executor_count
                                     else "STATE_OVERRIDE_OWNER_EXECUTORS_NO_COUNT_CACHED")}
        owner_result = self._request("eth_call", [{"from": owner, "to": address,
                                                    "data": "0x8da5cb5b"}, block, state_override])
        if not (isinstance(owner_result, str) and owner_result.startswith("0x") and len(owner_result) == 66):
            raise SimulationError("overridden owner() returned invalid ABI data")
        actual_owner = "0x" + owner_result[-40:].lower()
        if actual_owner != owner.lower():
            raise SimulationError("overridden owner() does not match temporary owner")
        executor_selector = "0x" + keccak.new(digest_bits=256,
            data=b"executors(address)").digest()[:4].hex()
        for executor in executor_addresses:
            result = self._request("eth_call", [{"from": owner, "to": address,
                "data": executor_selector + executor[2:].lower().rjust(64, "0")}, block, state_override])
            if not isinstance(result, str) or len(result) != 66 or int(result, 16) != 1:
                raise SimulationError("overridden executor whitelist does not match temporary signer")
        if verify_executor_count:
            count_selector = "0x" + keccak.new(digest_bits=256,
                data=b"executorCount()").digest()[:4].hex()
            count_result = self._request("eth_call", [{"from": owner, "to": address,
                "data": count_selector}, block, state_override])
            if not isinstance(count_result, str) or len(count_result) != 66 or int(count_result, 16) != len(executor_addresses):
                raise SimulationError("overridden executorCount does not match temporary signer set")
        self._verified_overrides.add(cache_key)
        return {"address": address.lower(), "runtime_code_hash": actual_hash,
                "owner": actual_owner, "executors": [e.lower() for e in executor_addresses],
                "verification": ("STATE_OVERRIDE_OWNER_EXECUTORS_VERIFIED" if verify_executor_count
                                 else "STATE_OVERRIDE_OWNER_EXECUTORS_NO_COUNT_VERIFIED")}

    def transaction_count(self, address: str, block: str = "latest") -> int:
        result = self._request("eth_getTransactionCount", [address, block])
        try:
            nonce = int(result, 16)
        except (TypeError, ValueError) as exc:
            raise SimulationError("eth_getTransactionCount result is invalid") from exc
        if nonce < 0:
            raise SimulationError("eth_getTransactionCount is negative")
        return nonce

    def verify_contract(self, address: str, expected_runtime_hash: str,
                        expected_owner: str, block: str = "latest") -> dict[str, str]:
        key = (address.lower(), expected_runtime_hash.lower(), expected_owner.lower())
        if key in self._verified:
            return {"address": address.lower(), "runtime_code_hash": expected_runtime_hash.lower(),
                    "owner": expected_owner.lower(), "verification": "RPC_VERIFIED_CACHED"}
        code = str(self._request("eth_getCode", [address, block]))
        if not code.startswith("0x") or len(code) <= 2:
            raise SimulationError("executor has no runtime code at selected block")
        actual_hash = "0x" + keccak.new(digest_bits=256, data=bytes.fromhex(code[2:])).digest().hex()
        if actual_hash.lower() != expected_runtime_hash.lower():
            raise SimulationError("executor runtime code hash mismatch")
        owner_result = self._request("eth_call", [{"to": address, "data": "0x8da5cb5b"}, block])
        if not (isinstance(owner_result, str) and owner_result.startswith("0x") and len(owner_result) == 66):
            raise SimulationError("executor owner() returned invalid ABI data")
        actual_owner = "0x" + owner_result[-40:].lower()
        if actual_owner != expected_owner.lower():
            raise SimulationError("executor owner() does not match configured owner")
        self._verified.add(key)
        return {"address": address.lower(), "runtime_code_hash": actual_hash.lower(),
                "owner": actual_owner, "verification": "RPC_VERIFIED"}
