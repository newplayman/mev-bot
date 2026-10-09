"""Optional read-only eth_call adapter; no other RPC method can be sent."""
from __future__ import annotations

import json
import os
import time
from urllib.parse import urlparse
from typing import Any
from urllib.request import Request, urlopen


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

    def call(self, transaction: dict[str, Any], block: str = "latest",
             state_override: dict[str, Any] | None = None) -> dict[str, Any]:
        allowed = {"from", "to", "gas", "value", "data"}
        if not isinstance(transaction, dict) or set(transaction) - allowed or "to" not in transaction:
            raise SimulationError("call object has invalid or unsupported fields")
        if block not in {"latest", "pending", "safe", "finalized"}:
            raise SimulationError("unsupported eth_call block selector")
        if state_override is not None and not isinstance(state_override, dict):
            raise SimulationError("invalid eth_call state override")
        delay = self._interval - (time.monotonic() - self._last_request)
        if delay > 0:
            time.sleep(delay)
        self._request_id += 1
        params = [transaction, block]
        if state_override is not None:
            params.append(state_override)
        request_body = json.dumps({"jsonrpc": "2.0", "id": self._request_id,
                                   "method": "eth_call", "params": params}).encode()
        request = Request(self._endpoint, data=request_body,
                          headers={"Content-Type": "application/json"}, method="POST")
        self.calls_made += 1
        try:
            with urlopen(request, timeout=self._timeout_s) as response:
                body = json.loads(response.read())
        except Exception as exc:
            # Do not expose URL text, which may contain user-provided credentials.
            self._last_request = time.monotonic()
            raise SimulationError(f"eth_call transport failed ({type(exc).__name__})") from None
        self._last_request = time.monotonic()
        if body.get("error"):
            error = body["error"]
            return {"status": "REVERT", "error_code": error.get("code"),
                    "error_message": str(error.get("message", "RPC error"))[:200]}
        if "result" not in body:
            raise SimulationError("eth_call response missing result")
        value = str(body["result"])
        if value in {"0x", "0x0", "0x00"}:
            return {"status": "EMPTY_RETURN_UNVERIFIED", "result": value}
        return {"status": "RETURN_UNVERIFIED", "result": value}
