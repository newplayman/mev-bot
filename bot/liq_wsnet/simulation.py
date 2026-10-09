"""Rate-limited read-only eth_getCode/eth_call verifier and simulator."""
from __future__ import annotations

import json
import os
import time
from urllib.parse import urlparse
from typing import Any
from urllib.request import Request, urlopen
from Crypto.Hash import keccak


class SimulationError(RuntimeError):
    pass


class EthCallOnly:
    def __init__(self, endpoint_env: str, max_rps: float, timeout_s: float = 10.0):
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
        self._verified: set[tuple[str, str, str]] = set()

    def _request(self, method: str, params: list[Any]) -> Any:
        if method not in {"eth_call", "eth_getCode"}:
            raise SimulationError("RPC method is outside the read-only allowlist")
        delay = self._interval - (time.monotonic() - self._last_request)
        if delay > 0:
            time.sleep(delay)
        self._request_id += 1
        request_body = json.dumps({"jsonrpc": "2.0", "id": self._request_id,
                                   "method": method, "params": params}).encode()
        request = Request(self._endpoint, data=request_body,
                          headers={"Content-Type": "application/json"}, method="POST")
        self.calls_made += 1
        try:
            with urlopen(request, timeout=self._timeout_s) as response:
                body = json.loads(response.read())
        except Exception as exc:
            # Do not expose URL text, which may contain user-provided credentials.
            self._last_request = time.monotonic()
            raise SimulationError(f"{method} transport failed ({type(exc).__name__})") from None
        self._last_request = time.monotonic()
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

    def call(self, transaction: dict[str, Any], block: str = "latest") -> dict[str, Any]:
        allowed = {"from", "to", "gas", "value", "data"}
        if not isinstance(transaction, dict) or set(transaction) - allowed or "to" not in transaction:
            raise SimulationError("call object has invalid or unsupported fields")
        if block not in {"latest", "pending", "safe", "finalized"}:
            raise SimulationError("unsupported eth_call block selector")
        result = self._request("eth_call", [transaction, block])
        if isinstance(result, dict) and result.get("status") in {"REVERT", "RPC_ERROR_UNKNOWN"}:
            return result
        value = str(result)
        if value in {"0x", "0x0", "0x00"}:
            return {"status": "EMPTY_RETURN_UNVERIFIED", "result": value}
        return {"status": "RETURN_UNVERIFIED", "result": value}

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
