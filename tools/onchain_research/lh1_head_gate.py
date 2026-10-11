#!/usr/bin/env python3
"""Fail-closed local freshness gate for bounded RH RPC batches."""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class GateResult:
    state: str
    reason: str
    chain_id: int | None
    syncing: bool | None
    latest_number: int | None
    latest_timestamp: int | None
    age_seconds: float | None
    checked_utc_ns: int
    checkpoint: str | None = None
    read_status: str = "OK"


def _quantity(value):
    if not isinstance(value, str) or not value.startswith("0x") or len(value) <= 2:
        raise ValueError("invalid hex quantity")
    return int(value[2:], 16)


def evaluate(chain_id, syncing, latest_block, now_s, *, checked_utc_ns=None, checkpoint=None,
             freshness_seconds=10.0):
    stamp = checked_utc_ns if checked_utc_ns is not None else time.time_ns()
    if chain_id != 4663:
        return GateResult("PAUSE", "CHAIN_ID_INVALID", chain_id, syncing, None, None, None, stamp, checkpoint)
    if syncing is not False:
        return GateResult("PAUSE", "SYNCING_OR_UNKNOWN", chain_id, syncing, None, None, None, stamp, checkpoint)
    if not isinstance(latest_block, dict):
        return GateResult("PAUSE", "LATEST_BLOCK_UNKNOWN", chain_id, syncing, None, None, None, stamp, checkpoint)
    try:
        number = int(latest_block["number"], 16) if isinstance(latest_block.get("number"), str) else int(latest_block["number"])
        timestamp = int(latest_block["timestamp"], 16) if isinstance(latest_block.get("timestamp"), str) else int(latest_block["timestamp"])
        now = float(now_s)
    except (KeyError, TypeError, ValueError, OverflowError):
        return GateResult("PAUSE", "LATEST_BLOCK_UNKNOWN", chain_id, syncing, None, None, None, stamp, checkpoint)
    if number < 0 or timestamp < 0 or now < timestamp:
        return GateResult("PAUSE", "FUTURE_OR_INVALID_TIMESTAMP", chain_id, syncing, number, timestamp, None, stamp, checkpoint)
    age = now - timestamp
    if age > freshness_seconds:
        return GateResult("PAUSE", "LATEST_BLOCK_STALE", chain_id, syncing, number, timestamp, age, stamp, checkpoint)
    return GateResult("PASS", "LOCAL_HEAD_FRESH", chain_id, syncing, number, timestamp, age, stamp, checkpoint)


def _rpc(url, method, params, timeout_s):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                      separators=(",", ":")).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout_s) as response:
        obj = json.loads(response.read())
    if not isinstance(obj, dict) or obj.get("jsonrpc") != "2.0" or obj.get("id") != 1 or "error" in obj:
        raise ValueError("invalid RPC response")
    return obj.get("result")


def read_local(url="http://127.0.0.1:8547", timeout_s=5.0, rpc=_rpc):
    chain = _quantity(rpc(url, "eth_chainId", [], timeout_s))
    syncing = rpc(url, "eth_syncing", [], timeout_s)
    latest = rpc(url, "eth_getBlockByNumber", ["latest", False], timeout_s)
    return chain, syncing, latest


def probe(url="http://127.0.0.1:8547", *, checkpoint=None, timeout_s=5.0,
          reader=read_local, clock=time.time):
    stamp = time.time_ns()
    now = clock()
    try:
        chain, syncing, latest = reader(url, timeout_s)
    except urllib.error.HTTPError as exc:
        return GateResult("PAUSE", "RPC_HTTP_ERROR", None, None, None, None, None,
                          stamp, checkpoint, f"HTTP_{exc.code}")
    except TimeoutError:
        return GateResult("PAUSE", "RPC_TIMEOUT", None, None, None, None, None,
                          stamp, checkpoint, "TIMEOUT")
    except Exception:
        return GateResult("PAUSE", "RPC_RESPONSE_UNKNOWN", None, None, None, None, None,
                          stamp, checkpoint, "ERROR")
    return evaluate(chain, syncing, latest, now, checked_utc_ns=stamp, checkpoint=checkpoint)


def guarded_call(gate_result, work):
    """Invoke one bounded heavy batch only when the most recent gate passed."""
    if gate_result.state != "PASS":
        return {"state": "PAUSED", "reason": gate_result.reason, "work_called": False}
    return {"state": "RAN", "reason": gate_result.reason, "work_called": True, "result": work()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-url", default="http://127.0.0.1:8547")
    parser.add_argument("--checkpoint")
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args(argv)
    result = probe(args.local_url, checkpoint=args.checkpoint, timeout_s=args.timeout)
    print(json.dumps(asdict(result), sort_keys=True))
    return 0 if result.state == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
