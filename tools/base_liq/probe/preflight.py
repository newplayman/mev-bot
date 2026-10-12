#!/usr/bin/env python3
"""Read-only preflight for a C112-P run."""
from __future__ import annotations

import argparse
import asyncio
import json
import time
import urllib.request
from pathlib import Path
from typing import Any

from common import (CHAIN_ID, DEFAULT_ETH_USD, GAS_LIMIT, L1_FEE_ESTIMATE_WEI,
                    budget_allows, estimate_tx_fee_wei, rpc_request)

HEADS_URL = "wss://base-rpc.publicnode.com"
FB_URL = "wss://mainnet.flashblocks.base.org/ws"
HTTP_URL = "https://mainnet.base.org"


def rpc(url: str, method: str, params: list[Any]) -> Any:
    req = rpc_request(url, method, params)
    with urllib.request.urlopen(req, timeout=5) as response:
        payload = json.loads(response.read())
    if "error" in payload:
        raise RuntimeError(f"{method}: {payload['error']}")
    return payload["result"]


async def ws_probe(url: str, subscription: str | None) -> bool:
    from websockets.asyncio.client import connect
    async with connect(url, open_timeout=5, close_timeout=2, max_size=None) as ws:
        if subscription:
            await ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_subscribe", "params": [subscription]}))
        deadline = asyncio.get_running_loop().time() + 10
        while asyncio.get_running_loop().time() < deadline:
            try:
                message = await asyncio.wait_for(ws.recv(), timeout=max(0.1, deadline - asyncio.get_running_loop().time()))
                if subscription is None:
                    return True
                try:
                    obj = json.loads(message)
                    if obj.get("method") == "eth_subscription":
                        return True
                except (TypeError, ValueError):
                    continue
            except asyncio.TimeoutError:
                return False
    return False


def run_preflight(address: str, rpc_url: str, heads_url: str, fb_url: str, stop_file: Path,
                  fees_file: Path, eth_usd: float = DEFAULT_ETH_USD,
                  l1_fee_wei: int = L1_FEE_ESTIMATE_WEI, channel: str = "fb",
                  gas_limit: int = GAS_LIMIT) -> dict[str, Any]:
    if channel not in ("fb", "nh"):
        raise ValueError("channel must be fb or nh")
    if gas_limit <= 0:
        raise ValueError("gas_limit must be positive")
    checks: dict[str, Any] = {}
    chain_id = int(rpc(rpc_url, "eth_chainId", []), 16)
    checks["chain_id"] = chain_id
    if chain_id != CHAIN_ID:
        raise RuntimeError(f"wrong chain id: {chain_id}")
    balance = int(rpc(rpc_url, "eth_getBalance", [address, "latest"]), 16)
    nonce = int(rpc(rpc_url, "eth_getTransactionCount", [address, "latest"]), 16)
    base_fee = int(rpc(rpc_url, "eth_getBlockByNumber", ["latest", False])["baseFeePerGas"], 16)
    priority = 1_000_000  # 0.001 gwei
    max_fee = 2 * base_fee + priority
    per_tx_estimate = estimate_tx_fee_wei(gas_limit, max_fee, l1_fee_wei)
    estimate = 40 * per_tx_estimate
    checks.update(address=address, balance_wei=balance, nonce=nonce, base_fee_wei=base_fee,
                  max_fee_per_gas=max_fee, forty_tx_estimate_wei=estimate,
                  gas_limit=gas_limit, per_tx_gas_fee_estimate_wei=gas_limit * max_fee,
                  eth_usd=eth_usd, l1_fee_per_tx_estimate_wei=l1_fee_wei)
    if balance <= 0 or balance < estimate:
        raise RuntimeError("probe balance is zero or insufficient for 40 estimated transactions")
    if stop_file.exists():
        raise RuntimeError(f"stop switch exists: {stop_file}")
    fees_file.parent.mkdir(parents=True, exist_ok=True)
    fees_file.touch(exist_ok=True)
    if not fees_file.is_file() or not fees_file.exists():
        raise RuntimeError("fee ledger is not writable")
    with fees_file.open("a", encoding="utf-8"):
        pass
    if not budget_allows(fees_file, 0, eth_usd):
        raise RuntimeError("existing fee ledger exceeds configured caps")
    checks["fee_ledger_writable"] = True
    # Each URL gets exactly one connection. A failure fails preflight closed.
    ws_ok = asyncio.run(ws_probe(heads_url, "newHeads") if channel == "nh" else ws_probe(fb_url, None))
    checks["new_heads_ws" if channel == "nh" else "flashblocks_ws"] = ws_ok
    if not ws_ok:
        raise RuntimeError(f"{channel} WebSocket did not deliver data within 10 seconds")
    return checks


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("address")
    ap.add_argument("--channel", choices=["fb", "nh"], required=True)
    ap.add_argument("--rpc-url", default=HTTP_URL)
    ap.add_argument("--heads-url", default=HEADS_URL)
    ap.add_argument("--fb-url", default=FB_URL)
    ap.add_argument("--work-dir", type=Path, default=Path("~/base/c112p").expanduser())
    ap.add_argument("--stop-file", type=Path)
    ap.add_argument("--eth-usd", type=float, default=DEFAULT_ETH_USD)
    ap.add_argument("--l1-fee-wei", type=int, default=L1_FEE_ESTIMATE_WEI,
                    help="conservative per-transaction L1 estimate")
    ap.add_argument("--gas-limit", type=int, default=GAS_LIMIT)
    args = ap.parse_args()
    stop = args.stop_file or args.work_dir / "PROBE_STOP"
    try:
        print(json.dumps(run_preflight(args.address, args.rpc_url, args.heads_url, args.fb_url, stop,
                                       args.work_dir / "fees.jsonl", args.eth_usd, args.l1_fee_wei,
                                       args.channel, args.gas_limit), indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"preflight": "FAIL", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
