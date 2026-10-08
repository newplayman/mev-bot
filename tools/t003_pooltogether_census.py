#!/usr/bin/env python3
"""Resumable, read-only JSON-RPC log census primitives for PoolTogether.

This module deliberately requires a verified manifest at runtime. It never
prints endpoint URLs or provider exceptions, and defaults to mock-free planning.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


MAX_CALLS = 5000
MAX_BYTES = 5 * 1024**3
READ_METHODS = {"web3_sha3", "eth_chainId", "eth_blockNumber", "eth_getCode", "eth_getLogs", "eth_getBlockByNumber",
                "eth_getTransactionByHash", "eth_getTransactionReceipt", "eth_call"}


class CensusError(RuntimeError):
    pass


class RpcClient:
    def __init__(self, url: str, *, rps: float = 0.5, call_budget: int = MAX_CALLS,
                 usage_path: Path | None = None, provider_alias: str = "unspecified"):
        if not url.startswith(("https://", "http://")):
            raise CensusError("RPC endpoint must use HTTP(S)")
        self._url = url
        self._interval = 1.0 / rps
        self._last_call = 0.0
        self.calls = 0
        self.call_budget = call_budget
        self.usage_path = usage_path
        self.provider_alias = provider_alias
        self.calls_by_method: dict[str, int] = {}
        self.calls_total = 0
        if usage_path and usage_path.exists():
            try:
                state = json.loads(usage_path.read_text(encoding="utf-8"))
                self.calls_total = int(state["calls_total"])
                self.calls_by_method = dict(state.get("calls_by_method", {}))
            except Exception:
                raise CensusError("Cannot read durable RPC usage state") from None

    def call(self, method: str, params: list[Any]) -> Any:
        if method not in READ_METHODS:
            raise CensusError("RPC method is outside the read-only allowlist")
        if self.calls_total >= self.call_budget:
            raise CensusError("RPC call budget exhausted")
        self.calls += 1
        self.calls_total += 1
        self.calls_by_method[method] = self.calls_by_method.get(method, 0) + 1
        if self.usage_path:
            self.usage_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_usage = self.usage_path.with_suffix(self.usage_path.suffix + ".tmp")
            tmp_usage.write_text(json.dumps({"task": "T-003", "provider_alias": self.provider_alias,
                "calls_total": self.calls_total, "calls_by_method": self.calls_by_method,
                "call_budget": self.call_budget}, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp_usage, self.usage_path)
        delay = self._interval - (time.monotonic() - self._last_call)
        if delay > 0:
            time.sleep(delay)
        req = urllib.request.Request(
            self._url,
            data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
            headers={"Content-Type": "application/json"},
        )
        self._last_call = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                body = response.read()
            payload = json.loads(body)
        except Exception as exc:
            # Never surface an exception that may contain the credential URL.
            raise CensusError(f"RPC request failed ({type(exc).__name__})") from None
        if "error" in payload:
            raise CensusError("RPC returned an error response")
        return payload.get("result")


def load_manifest(path: Path) -> dict[str, Any]:
    try:
        manifest = json.loads(path.read_text())
    except Exception:
        raise CensusError("Cannot read manifest") from None
    if manifest.get("verified") is not True or not manifest.get("sources"):
        raise CensusError("Manifest must be source-backed and verified")
    for chain in ("base", "optimism"):
        cfg = manifest.get("chains", {}).get(chain)
        if cfg:
            if not cfg.get("factories") or not isinstance(cfg.get("start_block"), int):
                raise CensusError(f"Incomplete {chain} manifest")
            if not cfg.get("pair_created_topic") or not cfg.get("liquidation_topics"):
                raise CensusError(f"Missing event topics for {chain}")
    return manifest


def get_env_endpoint(var_name: str) -> str | None:
    value = os.environ.get(var_name, "").strip()
    return value or None


def scan_logs(client: RpcClient, *, address: str, topic: str, start: int,
              end: int, step: int, out_dir: Path, chain: str, event_name: str,
              max_bytes: int = MAX_BYTES) -> dict[str, Any]:
    """Append deterministic ranges to JSONL and atomically advance checkpoint."""
    if start < 0 or end < start or step < 1:
        raise CensusError("Invalid block range")
    out_dir.mkdir(parents=True, exist_ok=True)
    # event_name must be unique per address/topic (for example pair_<address>_swaps).
    # Keeping its checkpoint stable lets us detect accidental parameter reuse.
    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in event_name)
    stream = out_dir / f"{chain}_{safe_name}.jsonl"
    checkpoint = out_dir / f"{chain}_{safe_name}.checkpoint.json"
    saved = json.loads(checkpoint.read_text()) if checkpoint.exists() else None
    cursor = start
    if saved:
        if (saved.get("chain") != chain or saved.get("start_block") != start
                or saved.get("step") != step or saved.get("address", "").lower() != address.lower()
                or saved.get("topic") != topic or end < int(saved.get("requested_end_block", end))):
            raise CensusError("Checkpoint does not match scan parameters")
        cursor = max(cursor, int(saved["next_block"]))
    while cursor <= end:
        hi = min(cursor + step - 1, end)
        logs = client.call("eth_getLogs", [{"fromBlock": hex(cursor), "toBlock": hex(hi),
                                             "address": address, "topics": [topic]}])
        if not isinstance(logs, list):
            raise CensusError("eth_getLogs returned a non-list result")
        # Rebuild keys from disk so a crash after append but before checkpoint is safe.
        seen: set[tuple[str, str, str]] = set()
        if stream.exists():
            with stream.open(encoding="utf-8") as f:
                for line in f:
                    old = json.loads(line).get("log", {})
                    seen.add((old.get("blockHash", "").lower(), old.get("transactionHash", "").lower(),
                              old.get("logIndex", "").lower()))
        new_rows = []
        for row in logs:
            key = (str(row.get("blockHash", "")).lower(), str(row.get("transactionHash", "")).lower(),
                   str(row.get("logIndex", "")).lower())
            if key in seen:
                continue
            new_rows.append(row)
            seen.add(key)
        encoded = "".join(json.dumps({"chain": chain, "event": event_name, "log": row},
                                      separators=(",", ":")) + "\n" for row in new_rows)
        total_bytes = sum(p.stat().st_size for p in out_dir.iterdir() if p.is_file())
        if total_bytes + len(encoded.encode()) > max_bytes:
            raise CensusError("Data byte budget exhausted")
        with stream.open("a", encoding="utf-8") as f:
            f.write(encoded)
        next_block = hi + 1
        tmp = checkpoint.with_suffix(".tmp")
        tmp.write_text(json.dumps({"chain": chain, "event": event_name, "address": address,
                                   "topic": topic, "start_block": start, "end_block": end,
                                   "requested_end_block": end, "step": step,
                                   "next_block": next_block, "last_complete_block": hi,
                                   "calls": client.calls, "calls_total": getattr(client, "calls_total", client.calls),
                                   "log_count": len(seen),
                                   "bytes": total_bytes + len(encoded.encode())}, indent=2) + "\n")
        os.replace(tmp, checkpoint)
        saved = json.loads(checkpoint.read_text())
        cursor = next_block
    return saved or {"next_block": start, "calls": client.calls, "log_count": 0, "bytes": 0}


def coverage_record(*, chain: str, start_block: int, end_block: int,
                    checkpoint: dict[str, Any] | None, deployment_scope: str) -> dict[str, Any]:
    covered_to = (checkpoint or {}).get("last_complete_block")
    return {"chain": chain, "deployment_start_block": start_block,
            "requested_end_block": end_block, "covered_to_block": covered_to,
            "complete": covered_to is not None and covered_to >= end_block,
            "deployment_scope": deployment_scope,
            "unknown_is_zero": False}


def enrich_transaction(client: RpcClient, log: dict[str, Any]) -> dict[str, Any]:
    """Attach block/tx/receipt evidence; USD valuation remains explicitly absent."""
    tx_hash = log.get("transactionHash")
    block_hash = log.get("blockHash")
    if not tx_hash or not block_hash:
        raise CensusError("Log lacks transaction or block hash")
    tx = client.call("eth_getTransactionByHash", [tx_hash])
    receipt = client.call("eth_getTransactionReceipt", [tx_hash])
    block = client.call("eth_getBlockByNumber", [log["blockNumber"], False])
    if not isinstance(tx, dict) or not isinstance(receipt, dict) or not isinstance(block, dict):
        return {"tx_hash": tx_hash, "block_number": int(log["blockNumber"], 16),
                "tx_from": None, "called_contract": None, "timestamp": None,
                "gas_used": None, "effective_gas_price_wei": None,
                "gas_cost_native_wei": None, "gas_cost_usd": None,
                "enrichment_status": "metadata_missing"}
    try:
        gas_used = int(receipt["gasUsed"], 16)
        gas_price = int(receipt.get("effectiveGasPrice", tx["gasPrice"]), 16)
        gas_l2 = gas_used * gas_price
        ts = int(block["timestamp"], 16)
    except (KeyError, TypeError, ValueError):
        raise CensusError("RPC metadata fields are malformed") from None
    fees = receipt_fee_components(receipt, gas_l2)
    return {"tx_hash": tx_hash, "block_number": int(log["blockNumber"], 16),
            "tx_from": tx.get("from"), "called_contract": tx.get("to"),
            "timestamp": ts, "gas_used": gas_used,
            "effective_gas_price_wei": str(gas_price),
            **fees,
            "gas_cost_native_wei_subtotal": str(gas_l2),
            "gas_cost_usd": None, "enrichment_status": "ok"}


def receipt_fee_components(receipt: dict[str, Any], gas_l2: int) -> dict[str, Any]:
    def fee(name: str) -> int | None:
        raw = receipt.get(name)
        if raw is None:
            return None
        if not isinstance(raw, str):
            raise CensusError("RPC receipt fee fields are malformed")
        try:
            return int(raw, 16)
        except ValueError:
            raise CensusError("RPC receipt fee fields are malformed") from None

    l1_fee = fee("l1Fee")
    operator_fee = fee("operatorFee")
    total = gas_l2 + l1_fee + operator_fee if l1_fee is not None and operator_fee is not None else None
    if l1_fee is not None and operator_fee is not None:
        status = "complete_components_known"
    elif l1_fee is not None:
        status = "operator_fee_unknown"
    else:
        status = "l1_fee_unknown"
    return {"gas_l2_execution_wei": str(gas_l2),
            "gas_l1_fee_wei": str(l1_fee) if l1_fee is not None else None,
            "gas_operator_fee_wei": str(operator_fee) if operator_fee is not None else None,
            "gas_total_known_wei": str(total) if total is not None else None,
            "gas_cost_native_wei": str(total) if total is not None else None,
            "gas_fee_status": status,
            "receipt_fee_fields_present": [k for k in ("l1Fee", "operatorFee", "l1GasUsed",
                                                           "l1GasPrice", "operatorFeeScalar") if k in receipt],
            "receipt_fee_fields_raw": {k: receipt.get(k) for k in ("l1Fee", "operatorFee", "l1GasUsed",
                                                                       "l1GasPrice", "operatorFeeScalar")
                                       if k in receipt}}


def _quantile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def summarize_executors(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize only priced net-profit rows; leave unpriced profit unknown."""
    counts: dict[str, int] = {}
    profits: dict[str, float] = {}
    known_net: list[float] = []
    for row in rows:
        actor = row.get("tx_from")
        if actor:
            counts[actor.lower()] = counts.get(actor.lower(), 0) + 1
        net = row.get("net_profit_usd")
        if isinstance(net, (int, float)):
            known_net.append(float(net))
            if actor:
                profits[actor.lower()] = profits.get(actor.lower(), 0.0) + float(net)
    total_n = sum(counts.values())
    total_profit = sum(profits.values())
    ranked = sorted(counts, key=lambda a: counts[a], reverse=True)
    profit_ranked = sorted(profits, key=lambda a: profits[a], reverse=True)
    return {
        "executors_seen": len(counts), "priced_rows": len(known_net),
        "net_profit_median_usd": _quantile(known_net, 0.5),
        "net_profit_p90_usd": _quantile(known_net, 0.9),
        "top_count_share": {str(n): (sum(counts[a] for a in ranked[:n]) / total_n if total_n else None)
                            for n in (1, 3, 5)},
        "top_net_profit_share": {str(n): (sum(profits[a] for a in profit_ranked[:n]) / total_profit
                                            if total_profit > 0 else None) for n in (1, 3, 5)},
        "unpriced_rows": sum(1 for row in rows if not isinstance(row.get("net_profit_usd"), (int, float))),
    }
