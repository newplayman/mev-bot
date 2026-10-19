"""Dedicated read-only RPC client for B_shadow.
Strictly restricted to http://192.168.3.111:8547 (chain ID 4663).
Single concurrency, interval >= 0.5s, budget <= 20,000 requests.
Appends all request/response details to rpc_log.jsonl in current directory.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.request
from typing import Any, Dict, List, Optional

URL = "http://192.168.3.111:8547"
EXPECTED_CHAIN_ID = 4663
MIN_INTERVAL = 0.55  # >= 0.5s, use 0.55s for conservative safety
MAX_BUDGET = 20000

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(HERE, "rpc_log.jsonl")

_lock = threading.Lock()
_last_call_time = 0.0
_request_counter = 0


class RpcBudgetExceeded(Exception):
    pass


class RpcError(Exception):
    def __init__(self, err: Any):
        super().__init__(json.dumps(err) if isinstance(err, (dict, list)) else str(err))
        self.err = err


def get_call_count() -> int:
    with _lock:
        return _request_counter


def raw_rpc(method: str, params: list, label: str = "", timeout: float = 30.0) -> dict:
    global _last_call_time, _request_counter
    with _lock:
        if _request_counter >= MAX_BUDGET:
            raise RpcBudgetExceeded(f"RPC budget of {MAX_BUDGET} requests exceeded")

        now = time.time()
        elapsed = now - _last_call_time
        if elapsed < MIN_INTERVAL:
            time.sleep(MIN_INTERVAL - elapsed)

        _last_call_time = time.time()
        _request_counter += 1
        req_id = _request_counter

        body = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode()
        req = urllib.request.Request(URL, body, {"content-type": "application/json"})

        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                resp = json.loads(r.read())
        except Exception as e:
            resp = {"transport_error": repr(e)}
        dur = round(time.time() - t0, 4)

        # Log entry
        log_entry = {
            "n": req_id,
            "t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "label": label,
            "method": method,
            "params": params if len(json.dumps(params)) < 3000 else f"<{len(json.dumps(params))} bytes>",
            "resp": resp if len(json.dumps(resp)) < 4000 else {"truncated_len": len(json.dumps(resp)), "head": json.dumps(resp)[:300]},
            "duration_s": dur,
        }
        try:
            with open(LOG_FILE, "a") as f:
                f.write(json.dumps(log_entry) + "\n")
        except Exception as e:
            sys.stderr.write(f"Failed to write rpc_log: {e}\n")

        return resp


def call(method: str, params: list, label: str = "", timeout: float = 30.0) -> Any:
    resp = raw_rpc(method, params, label=label, timeout=timeout)
    if "result" in resp:
        return resp["result"]
    if "error" in resp:
        raise RpcError(resp["error"])
    raise RpcError(resp)


def check_node_identity() -> dict:
    chain_id_hex = call("eth_chainId", [], "verify_chain_id")
    chain_id = int(chain_id_hex, 16)
    if chain_id != EXPECTED_CHAIN_ID:
        raise RuntimeError(f"Unexpected chain ID: {chain_id} != {EXPECTED_CHAIN_ID}")
    blk_num_hex = call("eth_blockNumber", [], "verify_head")
    return {"chain_id": chain_id, "block_number": int(blk_num_hex, 16)}


if __name__ == "__main__":
    ident = check_node_identity()
    print(f"RPC check passed: chain_id={ident['chain_id']}, head={ident['block_number']}")
