#!/usr/bin/env python3
"""
tools/live/live_rpc.py -- R20-LIVE-RUN: read-path helpers shared by live_runner / deploy_executor / executor_admin.

Everything here rides on `live_submitter.Reader` (read-method allow-list) over an `HttpTransport` whose host is
allow-listed (the RH public RPC) -- or, only when the operator enabled it (R20-LIVE-SPEED, tools/live/fast_read.py),
over the fast read endpoint (a Chainstack URL read from a secrets file / env var, never from the command line). `BudgetedTransport` wraps ANY transport with a hard
call cap: eth_call / eth_estimateGas count against the RU budget exactly like every other read, and once the cap
is reached the transport answers with a transport error WITHOUT touching the network (it never exceeds the cap).

No keys, no signing and no broadcast method names in this module.
"""
from __future__ import annotations

import hashlib
import re
import sys
import threading
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Crypto.Hash import keccak  # noqa: E402

from tools.live.live_submitter import Reader, RpcError, TransportResult, _hex_int  # noqa: E402

CHAIN_ID = 4663
BUDGET_EXHAUSTED_ERROR = "RpcBudgetExhausted"
_ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")


def selector(signature: str) -> str:
    k = keccak.new(digest_bits=256)
    k.update(signature.encode("utf-8"))
    return "0x" + k.hexdigest()[:8]


# literals cross-checked against the computed values at import (a drift here would be a silent mis-call)
OWNER_SELECTOR = "0x8da5cb5b"
PAUSED_SELECTOR = "0x5c975abb"
if selector("owner()") != OWNER_SELECTOR or selector("paused()") != PAUSED_SELECTOR:  # pragma: no cover
    raise RuntimeError("owner()/paused() selector drifted")


class BudgetedTransport:
    """Counts every post(); refuses (without calling the inner transport) once `max_calls` is reached."""

    def __init__(self, inner: Any, max_calls: int, channel: str = "public") -> None:
        if type(max_calls) is not int or max_calls < 0:
            raise ValueError("max_calls must be a non-negative int")
        self.inner = inner
        self.channel = channel  # which endpoint `inner` is: "public" (RH public RPC) or "fast" (the optional low-latency read endpoint)
        self.max_calls = max_calls
        self.calls = 0
        self.refused = 0
        self.by_method: Counter = Counter()
        self._lock = threading.Lock()

    @property
    def remaining(self) -> int:
        with getattr(self, "_lock", threading.Lock()):
            return max(0, self.max_calls - self.calls)

    @property
    def timeout(self) -> Any:
        return getattr(self.inner, "timeout", None)

    @timeout.setter
    def timeout(self, val: Any) -> None:
        if hasattr(self.inner, "timeout"):
            self.inner.timeout = val

    def post(self, payload: Dict[str, Any], timeout: Optional[float] = None) -> TransportResult:
        with getattr(self, "_lock", threading.Lock()):
            if self.calls >= self.max_calls:
                self.refused += 1
                return TransportResult(None, None, BUDGET_EXHAUSTED_ERROR)
            self.calls += 1
            self.by_method[str(payload.get("method"))] += 1
        if timeout is not None:
            try:
                return self.inner.post(payload, timeout=timeout)
            except TypeError:
                pass
        return self.inner.post(payload)

    def close(self) -> None:
        close = getattr(self.inner, "close", None)
        if callable(close):
            close()


class ChainReader:
    """Typed read helpers over a Reader (every method goes through the Reader's allow-list)."""

    def __init__(self, reader: Reader) -> None:
        self.reader = reader

    def chain_id(self) -> int:
        return _hex_int(self.reader.call("eth_chainId"))

    def block_number(self) -> int:
        return _hex_int(self.reader.call("eth_blockNumber"))

    def latest_block_timestamp(self) -> int:
        """Unix timestamp of the latest block (header only: eth_getBlockByNumber('latest', false))."""
        blk = self.reader.call("eth_getBlockByNumber", ["latest", False])
        ts = blk.get("timestamp") if isinstance(blk, dict) else None
        if not isinstance(ts, str):
            raise RpcError("malformed block (no timestamp)", kind="malformed")
        return _hex_int(ts)

    def gas_price(self) -> int:
        return _hex_int(self.reader.call("eth_gasPrice"))

    def balance(self, address: str) -> int:
        return _hex_int(self.reader.call("eth_getBalance", [address, "latest"]))

    def nonce(self, address: str, tag: str = "pending") -> int:
        return _hex_int(self.reader.call("eth_getTransactionCount", [address, tag]))

    def code(self, address: str) -> bytes:
        res = self.reader.call("eth_getCode", [address, "latest"])
        if not isinstance(res, str) or not re.match(r"^0x([0-9a-fA-F]{2})*$", res):
            raise RpcError("malformed eth_getCode result", kind="malformed")
        return bytes.fromhex(res[2:])

    def code_sha256(self, address: str) -> Optional[str]:
        c = self.code(address)
        return hashlib.sha256(c).hexdigest() if c else None

    def call(self, tx: Dict[str, Any], block: Any = "latest", override: Optional[Dict[str, Any]] = None) -> str:
        params: list = [tx, block] + ([override] if override else [])
        res = self.reader.call("eth_call", params)
        if not isinstance(res, str) or not re.match(r"^0x([0-9a-fA-F]{2})*$", res):
            raise RpcError("malformed eth_call result", kind="malformed")
        return res

    def estimate_gas(self, tx: Dict[str, Any], block: Any = "latest", override: Optional[Dict[str, Any]] = None) -> int:
        params: list = [tx, block] + ([override] if override else [])
        return _hex_int(self.reader.call("eth_estimateGas", params))

    def view_address(self, to: str, sel: str) -> str:
        res = self.call({"to": to, "data": sel})
        if len(res) != 2 + 64 or res[2:26] != "0" * 24:
            raise RpcError("malformed address return", kind="malformed")
        return "0x" + res[26:]

    def view_bool(self, to: str, sel: str) -> bool:
        res = self.call({"to": to, "data": sel})
        if len(res) != 2 + 64:
            raise RpcError("malformed bool return", kind="malformed")
        v = int(res[2:], 16)
        if v not in (0, 1):
            raise RpcError("malformed bool return", kind="malformed")
        return bool(v)
