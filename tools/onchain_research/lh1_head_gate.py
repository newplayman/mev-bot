#!/usr/bin/env python3
"""Fail-closed, low-cost head gate for bounded L-H1 RPC batches."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from typing import Callable


@dataclass(frozen=True)
class GateResult:
    state: str
    reason: str
    local_chain: int | None
    reference_chain: int | None
    local_head: int | None
    reference_head: int | None
    lag_blocks: int | None
    checked_utc_ns: int
    checkpoint: str | None = None
    local_read_status: str = "OK"
    reference_read_status: str = "OK"


def evaluate(local: dict, reference: dict, *, checked_utc_ns: int | None = None,
             checkpoint: str | None = None, max_lag: int = 50) -> GateResult:
    now = checked_utc_ns if checked_utc_ns is not None else time.time_ns()
    try:
        lc, lh = int(local["chain_id"]), int(local["head"])
    except (KeyError, TypeError, ValueError, OverflowError):
        lc, lh = None, None
    try:
        rc, rh = int(reference["chain_id"]), int(reference["head"])
    except (KeyError, TypeError, ValueError, OverflowError):
        rc, rh = None, None
    if None in (lc, rc, lh, rh):
        return GateResult("PAUSE", "HEAD_OR_CHAIN_UNKNOWN", lc, rc, lh, rh, None, now, checkpoint)
    if min(lc, rc, lh, rh) < 0 or lc != 4663 or rc != 4663 or lc != rc:
        return GateResult("PAUSE", "CHAIN_ID_INVALID_OR_MISMATCH", lc, rc, lh, rh, None, now, checkpoint)
    lag = rh - lh
    if lag > max_lag:
        return GateResult("PAUSE", "LAG_OVER_LIMIT", lc, rc, lh, rh, lag, now, checkpoint)
    if lag < 0:
        return GateResult("PAUSE", "LOCAL_AHEAD_OF_REFERENCE", lc, rc, lh, rh, lag, now, checkpoint)
    return GateResult("PASS", "LAG_WITHIN_LIMIT", lc, rc, lh, rh, lag, now, checkpoint)


def _quantity(value: object) -> int:
    if not isinstance(value, str) or not value.startswith("0x") or len(value) <= 2:
        raise ValueError("invalid quantity")
    return int(value[2:], 16)


def _rpc(url: str, method: str, timeout_s: float) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": []},
                      separators=(",", ":")).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout_s) as response:
        if response.status != 200:
            raise ValueError("non-200 response")
        obj = json.loads(response.read())
    if not isinstance(obj, dict) or obj.get("jsonrpc") != "2.0" or obj.get("id") != 1 or "error" in obj:
        raise ValueError("invalid RPC response")
    return obj


def read_head(url: str, timeout_s: float = 5.0) -> dict:
    chain = _quantity(_rpc(url, "eth_chainId", timeout_s).get("result"))
    head = _quantity(_rpc(url, "eth_blockNumber", timeout_s).get("result"))
    return {"chain_id": chain, "head": head}


def probe(local_url: str, reference_url: str, *, timeout_s: float = 5.0,
          checkpoint: str | None = None, reader: Callable[[str, float], dict] = read_head) -> GateResult:
    stamp = time.time_ns()
    def safe_status(exc: Exception) -> str:
        if isinstance(exc, urllib.error.HTTPError):
            return f"HTTP_{exc.code}"
        if isinstance(exc, TimeoutError):
            return "TIMEOUT"
        if isinstance(exc, urllib.error.URLError):
            reason = exc.reason
            return "CONNECTION_ERROR" if isinstance(reason, OSError) else "REFERENCE_ERROR"
        return "INVALID_RESPONSE"

    local_status = reference_status = "OK"
    try:
        local = reader(local_url, timeout_s)
    except Exception as exc:
        local = {}
        local_status = safe_status(exc)
    try:
        reference = reader(reference_url, timeout_s)
    except Exception as exc:
        reference = {}
        reference_status = safe_status(exc)
    result = evaluate(local, reference, checked_utc_ns=stamp, checkpoint=checkpoint)
    if result.state == "PAUSE" and result.reason == "HEAD_OR_CHAIN_UNKNOWN":
        reason = "LOCAL_HEAD_UNKNOWN" if not local else "REFERENCE_HEAD_UNKNOWN"
        result = GateResult(result.state, reason, result.local_chain, result.reference_chain,
                            result.local_head, result.reference_head, result.lag_blocks,
                            result.checked_utc_ns, result.checkpoint, local_status, reference_status)
    else:
        result = GateResult(result.state, result.reason, result.local_chain, result.reference_chain,
                            result.local_head, result.reference_head, result.lag_blocks,
                            result.checked_utc_ns, result.checkpoint, local_status, reference_status)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-url", default="http://127.0.0.1:8547")
    parser.add_argument("--reference-env", default="LH1_REFERENCE_RPC")
    parser.add_argument("--checkpoint")
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args(argv)
    reference_url = os.environ.get(args.reference_env, "")
    if not reference_url:
        result = evaluate({}, {}, checkpoint=args.checkpoint)
    else:
        result = probe(args.local_url, reference_url, timeout_s=args.timeout, checkpoint=args.checkpoint)
    print(json.dumps(asdict(result), sort_keys=True))
    return 0 if result.state == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
