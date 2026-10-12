"""Shared safety and encoding helpers for the C112-P probe."""
from __future__ import annotations

import ctypes
import ctypes.util
import json
import os
import time
import urllib.request
import zlib
from pathlib import Path
from typing import Any

CHAIN_ID = 8453
GAS_LIMIT = 21_000
DAY_LIMIT_USD = 1.0
TOTAL_LIMIT_USD = 5.0
DEFAULT_ETH_USD = 5_000.0
L1_FEE_ESTIMATE_WEI = 10_000_000_000_000  # Conservative per-transfer reserve; actual charged fee comes from receipt.
USER_AGENT = "c112p-probe/1.0"


def rpc_request(url: str, method: str, params: list[Any]) -> urllib.request.Request:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    return urllib.request.Request(url, body,
        {"Content-Type": "application/json", "User-Agent": USER_AGENT})


def decode_flashblock(raw: str | bytes) -> dict[str, Any]:
    data = raw.encode() if isinstance(raw, str) else bytes(raw)
    payload: Any = None
    for decode in (lambda b: b.decode(), lambda b: zlib.decompress(b, 47).decode(), _brotli_decode):
        try:
            payload = json.loads(decode(data))
            break
        except Exception:
            pass
    if not isinstance(payload, dict):
        raise ValueError("unsupported flashblock payload")
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    base = payload.get("base") if isinstance(payload.get("base"), dict) else {}
    block = metadata.get("block_number", base.get("block_number"))
    if isinstance(block, str):
        block = int(block, 16) if block.startswith("0x") else int(block)
    index = payload.get("index")
    if not isinstance(block, int) or not isinstance(index, int):
        raise ValueError("flashblock missing integer block_number/index")
    return {"block": block, "index": index, "payload": payload}


def _brotli_decode(data: bytes) -> str:
    try:
        import brotli  # type: ignore
        return brotli.decompress(data).decode()
    except ImportError:
        libname = ctypes.util.find_library("brotlidec") or "libbrotlidec.so.1"
        lib = ctypes.CDLL(libname)
        fn = lib.BrotliDecoderDecompress
        fn.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p]
        fn.restype = ctypes.c_int
        out = ctypes.create_string_buffer(max(65536, len(data) * 64))
        size = ctypes.c_size_t(len(out))
        src = ctypes.create_string_buffer(data)
        if fn(len(data), src, ctypes.byref(size), out) != 1:
            raise ValueError("brotli decode failed")
        return out.raw[:size.value].decode()


def append_jsonl(path: Path, item: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, separators=(",", ":"), sort_keys=True) + "\n")


def utc_day() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def costs_usd(path: Path, eth_usd: float) -> tuple[float, float]:
    today = total = 0.0
    if not path.exists():
        return today, total
    with path.open(encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            usd = float(row["total_fee_wei"]) / 1e18 * eth_usd
            total += usd
            if row.get("utc_day") == utc_day():
                today += usd
    return today, total


def estimate_tx_fee_wei(gas_limit: int, max_fee_per_gas: int,
                        l1_fee_wei: int = L1_FEE_ESTIMATE_WEI) -> int:
    if gas_limit <= 0 or max_fee_per_gas < 0 or l1_fee_wei < 0:
        raise ValueError("gas limit must be positive and fee values non-negative")
    return gas_limit * max_fee_per_gas + l1_fee_wei


def budget_allows(path: Path, estimate_wei: int, eth_usd: float) -> bool:
    today, total = costs_usd(path, eth_usd)
    estimate = estimate_wei / 1e18 * eth_usd
    return today + estimate <= DAY_LIMIT_USD and total + estimate <= TOTAL_LIMIT_USD


def stop_requested(path: Path) -> bool:
    return path.exists()
