#!/usr/bin/env python3
"""C112-P latency probe. Defaults target Base; never run without user-authorized funding."""
from __future__ import annotations

import argparse
import asyncio
import json
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any

from eth_account import Account
from common import (CHAIN_ID, DEFAULT_ETH_USD, GAS_LIMIT, L1_FEE_ESTIMATE_WEI, append_jsonl,
                    costs_usd, decode_flashblock, estimate_tx_fee_wei, rpc_request,
                    stop_requested, utc_day)
from preflight import FB_URL, HEADS_URL, HTTP_URL, rpc, run_preflight

PRIORITY_DEFAULT = 1_000_000


def send_rpc(url: str, method: str, params: list[Any]) -> Any:
    req = rpc_request(url, method, params)
    with urllib.request.urlopen(req, timeout=8) as response:
        result = json.loads(response.read())
    if "error" in result:
        raise RuntimeError(f"{method}: {result['error']}")
    return result["result"]


def raw_hashes(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, str):
        canonical = normalize_hash(value)
        if canonical is not None:
            found.add(canonical)
    elif isinstance(value, list):
        for v in value:
            found |= raw_hashes(v)
    elif isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str):
                canonical = normalize_hash(k)
                if canonical is not None:
                    found.add(canonical)
            found |= raw_hashes(v)
    return found


def normalize_hash(value: str) -> str | None:
    raw = value[2:] if value.startswith(("0x", "0X")) else value
    if len(raw) != 64 or any(char not in "0123456789abcdefABCDEF" for char in raw):
        return None
    return "0x" + raw.lower()


def serialized_transaction_hashes(payload: dict[str, Any]) -> set[str]:
    """Hash raw transaction bytes from Flashblocks diff.transactions fields."""
    from eth_utils import keccak

    diff = payload.get("diff")
    if not isinstance(diff, dict):
        return set()
    transactions = diff.get("transactions")
    if not isinstance(transactions, list):
        return set()
    found: set[str] = set()
    for transaction in transactions:
        raw_values: list[str] = []
        if isinstance(transaction, str):
            raw_values.append(transaction)
        elif isinstance(transaction, dict):
            for key in ("raw", "rawTransaction", "raw_transaction", "serialized", "signedTransaction"):
                value = transaction.get(key)
                if isinstance(value, str):
                    raw_values.append(value)
        for value in raw_values:
            raw = value[2:] if value.startswith(("0x", "0X")) else value
            if len(raw) <= 64 or len(raw) % 2 or any(c not in "0123456789abcdefABCDEF" for c in raw):
                continue
            found.add("0x" + keccak(bytes.fromhex(raw)).hex())
    return found


def base_fee_from(payload: dict[str, Any]) -> int | None:
    candidates = [payload.get("baseFeePerGas"), payload.get("base_fee_per_gas")]
    for group in (payload.get("metadata"), payload.get("base")):
        if isinstance(group, dict):
            candidates.extend((group.get("baseFeePerGas"), group.get("base_fee_per_gas")))
    for value in candidates:
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            try:
                return int(value, 16) if value.startswith("0x") else int(value)
            except ValueError:
                pass
    return None


class StaleSignal(Exception):
    pass


def next_fb_target(sent_count: int) -> int:
    return sent_count % 11


class Probe:
    def __init__(self, key_path: Path, work_dir: Path, rpc_url: str, heads_url: str, fb_url: str,
                 channel: str, count: int, eth_usd: float, priority_wei: int = PRIORITY_DEFAULT,
                 stop_file: Path | None = None, gas_limit: int = GAS_LIMIT):
        if channel not in ("fb", "nh"):
            raise ValueError("channel must be fb or nh")
        if gas_limit <= 0:
            raise ValueError("gas_limit must be positive")
        self.key_path, self.work_dir = key_path, work_dir
        self.rpc_url, self.heads_url, self.fb_url = rpc_url, heads_url, fb_url
        self.channel, self.count, self.eth_usd = channel, count, eth_usd
        self.priority_wei = priority_wei
        self.gas_limit = gas_limit
        self.stop_file = stop_file or work_dir / "PROBE_STOP"
        self.fees = work_dir / "fees.jsonl"
        self.results = work_dir / "results.jsonl"
        self.events = work_dir / "events.jsonl"
        self.signals: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.fb_seen: dict[str, int] = {}
        self.sent_count = 0
        self.r_values: dict[str, list[int]] = defaultdict(list)
        self.out_index: dict[str, list[int]] = defaultdict(list)
        self.return_ms: dict[str, list[float]] = defaultdict(list)
        self.signal_to_send_ms: list[float] = []
        self.current_rows: list[dict[str, Any]] = []
        self.last_send_mono = 0.0
        self.account = None
        self.cache: dict[str, int] = {}

    def http_rpc(self, method: str, params: list[Any]) -> Any:
        try:
            return rpc(self.rpc_url, method, params)
        except urllib.error.HTTPError as exc:
            self.ev("http_error", method=method, status_code=exc.code, reason=str(exc.reason))
            raise

    def refresh_cache(self) -> dict[str, int]:
        if self.account is None:
            self.account = Account.from_key(self.key_path.read_text(encoding="ascii").strip())
        chain_id = int(self.http_rpc("eth_chainId", []), 16)
        if chain_id != CHAIN_ID:
            raise RuntimeError(f"wrong chain id {chain_id}")
        address = self.account.address
        nonce = int(self.http_rpc("eth_getTransactionCount", [address, "pending"]), 16)
        balance = int(self.http_rpc("eth_getBalance", [address, "latest"]), 16)
        block = self.http_rpc("eth_getBlockByNumber", ["latest", False])
        base_fee = int(block["baseFeePerGas"], 16)
        today_cost, total_cost = costs_usd(self.fees, self.eth_usd)
        self.cache.update(chain_id=chain_id, nonce=nonce, balance=balance, base_fee=base_fee,
                          today_cost_usd=today_cost, total_cost_usd=total_cost)
        self.ev("cache_refresh", **self.cache)
        return dict(self.cache)

    def budget_ok(self, base_fee: int) -> bool:
        estimate = estimate_tx_fee_wei(self.gas_limit, 2 * base_fee + self.priority_wei,
                                       L1_FEE_ESTIMATE_WEI)
        estimate_usd = estimate / 1e18 * self.eth_usd
        return (self.cache.get("today_cost_usd", 0.0) + estimate_usd <= 1.0 and
                self.cache.get("total_cost_usd", 0.0) + estimate_usd <= 5.0 and
                self.cache.get("balance", 0) >= estimate)

    def set_signal_base_fee(self, fee: int | None) -> bool:
        if fee is not None:
            self.cache["base_fee"] = fee
        return self.budget_ok(self.cache.get("base_fee", 0))

    def ev(self, kind: str, **data: Any) -> None:
        append_jsonl(self.events, {"utc_ns": time.time_ns(), "kind": kind, **data})

    async def heads_listener(self) -> None:
        from websockets.asyncio.client import connect
        async with connect(self.heads_url, open_timeout=10, ping_interval=20, max_size=None) as ws:
            await ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_subscribe", "params": ["newHeads"]}))
            async for message in ws:
                recv_ns = time.time_ns()
                obj = json.loads(message)
                res = obj.get("params", {}).get("result", {})
                if obj.get("method") == "eth_subscription" and "number" in res:
                    fee = base_fee_from(res)
                    affordable = self.set_signal_base_fee(fee)
                    await self.signals.put({"channel": "nh", "block": int(res["number"], 16),
                                            "fb_index": None, "recv_ns": recv_ns, "base_fee": fee,
                                            "budget_ok": affordable})
                if self.sent_count >= self.count:
                    break

    async def fb_listener(self) -> None:
        from websockets.asyncio.client import connect
        async with connect(self.fb_url, open_timeout=10, ping_interval=20, max_size=None) as ws:
            async for message in ws:
                recv_ns = time.time_ns()
                decoded = decode_flashblock(message)
                hashes = raw_hashes(decoded["payload"]) | serialized_transaction_hashes(decoded["payload"])
                for tx_hash in hashes:
                    self.fb_seen.setdefault(tx_hash, decoded["index"])
                fee = base_fee_from(decoded["payload"])
                affordable = self.set_signal_base_fee(fee)
                await self.signals.put({"channel": "fb", "block": decoded["block"],
                                        "fb_index": decoded["index"], "recv_ns": recv_ns, "base_fee": fee,
                                        "budget_ok": affordable})
                if self.sent_count >= self.count:
                    break

    def transact(self, signal: dict[str, Any]) -> dict[str, Any]:
        if stop_requested(self.stop_file):
            raise RuntimeError("PROBE_STOP exists")
        if self.account is None or not self.cache:
            raise RuntimeError("transaction cache must be refreshed before waiting for signals")
        acct = self.account
        address = acct.address
        nonce = self.cache["nonce"]
        base_fee = signal.get("base_fee") or self.cache["base_fee"]
        max_fee = 2 * base_fee + self.priority_wei
        sign_start_ns = time.time_ns()
        age_ms = (sign_start_ns - signal["recv_ns"]) / 1e6
        if age_ms >= 20:
            raise StaleSignal(f"signal age {age_ms:.3f} ms exceeds 20 ms")
        tx = {"type": 2, "chainId": CHAIN_ID, "nonce": nonce, "to": address,
              "value": 0, "data": "0x", "gas": self.gas_limit,
              "maxPriorityFeePerGas": self.priority_wei, "maxFeePerGas": max_fee}
        signed = acct.sign_transaction(tx)
        signed_ns = time.time_ns()
        tx_hash = "0x" + signed.hash.hex()
        request_ns = time.time_ns()
        request_mono = time.monotonic()
        try:
            returned_hash = send_rpc(self.rpc_url, "eth_sendRawTransaction", ["0x" + signed.raw_transaction.hex()])
        except urllib.error.HTTPError as exc:
            self.ev("http_error", method="eth_sendRawTransaction", status_code=exc.code,
                    reason=str(exc.reason))
            self.ev("stopped", reason="HTTP error", status_code=exc.code)
            raise
        except Exception as exc:
            self.ev("stopped", reason=f"{type(exc).__name__}: {exc}")
            raise
        returned_ns = time.time_ns()
        if returned_hash.lower() != tx_hash.lower():
            raise RuntimeError("RPC returned a different transaction hash")
        deadline = time.monotonic() + 30
        receipt = None
        while time.monotonic() < deadline:
            if stop_requested(self.stop_file):
                raise RuntimeError("PROBE_STOP exists while awaiting receipt")
            receipt = self.http_rpc("eth_getTransactionReceipt", [tx_hash])
            if receipt:
                break
            time.sleep(0.5)
        if receipt is None:
            raise RuntimeError("transaction receipt timeout (30s)")
        if int(receipt.get("status", "0x1"), 16) != 1:
            raise RuntimeError("transaction reverted; stopping without retry")
        # Receipt notification can race the flashblocks listener; wait briefly for its receipt-key index.
        index_deadline = time.monotonic() + 2
        while tx_hash.lower() not in self.fb_seen and time.monotonic() < index_deadline:
            time.sleep(0.01)
        block_number = int(receipt["blockNumber"], 16)
        gas_used = int(receipt["gasUsed"], 16)
        effective = int(receipt.get("effectiveGasPrice", hex(base_fee)), 16)
        l1_fee = int(receipt.get("l1Fee", "0x0"), 16)
        total_fee = gas_used * effective + l1_fee
        row = {"signal_channel": signal["channel"], "signal_block": signal["block"],
               "signal_fb_index": signal["fb_index"], "signal_recv_ns": signal["recv_ns"],
               "signal_age_ms": (sign_start_ns - signal["recv_ns"]) / 1e6,
               "signature_start_ns": sign_start_ns, "signature_ns": signed_ns,
               "send_request_ns": request_ns, "send_return_ns": returned_ns,
               "signal_to_send_ms": (request_ns - signal["recv_ns"]) / 1e6,
               "send_return_ms": (returned_ns - request_ns) / 1e6,
               "block": block_number, "R": block_number - signal["block"],
               "tx_index": int(receipt["transactionIndex"], 16), "tx_hash": tx_hash,
               "included_fb_index": self.fb_seen.get(tx_hash.lower()), "gas_used": gas_used,
               "l1_fee_wei": l1_fee, "total_fee_wei": total_fee}
        append_jsonl(self.results, row)
        append_jsonl(self.fees, {"utc_day": utc_day(), "tx_hash": tx_hash, "total_fee_wei": total_fee})
        self.current_rows.append(row)
        row["_send_request_mono"] = request_mono
        return row

    async def run(self) -> dict[str, Any]:
        if not self.key_path.is_file() or self.key_path.stat().st_mode & 0o777 != 0o600:
            raise RuntimeError("key file missing or permissions are broader than 600")
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.account = Account.from_key(self.key_path.read_text(encoding="ascii").strip())
        try:
            preflight = await asyncio.to_thread(run_preflight, self.account.address, self.rpc_url,
                self.heads_url, self.fb_url, self.stop_file, self.fees, self.eth_usd,
                L1_FEE_ESTIMATE_WEI, self.channel, self.gas_limit)
        except urllib.error.HTTPError as exc:
            self.ev("http_error", method="preflight", status_code=exc.code, reason=str(exc.reason))
            self.ev("stopped", reason="preflight HTTP error", status_code=exc.code)
            raise
        self.ev("preflight_pass", checks=preflight)
        await asyncio.to_thread(self.refresh_cache)
        listener = self.heads_listener() if self.channel == "nh" else self.fb_listener()
        listeners = [asyncio.create_task(listener)]
        if not self.budget_ok(self.cache["base_fee"]):
            raise RuntimeError("gas cap or cached balance check failed")
        try:
            while self.sent_count < self.count:
                if self.last_send_mono:
                    remaining = 10 - (time.monotonic() - self.last_send_mono)
                    if remaining > 0:
                        await asyncio.sleep(remaining)
                    drained = 0
                    while not self.signals.empty():
                        self.signals.get_nowait()
                        drained += 1
                    self.ev("stale_queue_cleared", count=drained)
                wait_started_ns = time.time_ns()
                if not self.budget_ok(self.cache["base_fee"]):
                    raise RuntimeError("gas cap or cached balance check failed")
                while True:
                    signal = await self.signals.get()
                    if signal["recv_ns"] < wait_started_ns:
                        self.ev("signal_dropped", reason="received_before_wait", recv_ns=signal["recv_ns"])
                        continue
                    if self.channel == "fb":
                        target_index = next_fb_target(self.sent_count)
                        if signal["fb_index"] != target_index:
                            continue
                    if signal.get("base_fee") is not None:
                        self.cache["base_fee"] = signal["base_fee"]
                    if not signal.get("budget_ok", self.budget_ok(self.cache["base_fee"])):
                        raise RuntimeError("gas cap or cached balance check failed")
                    try:
                        row = await asyncio.to_thread(self.transact, signal)
                    except StaleSignal as exc:
                        self.ev("signal_dropped", reason="stale", detail=str(exc), recv_ns=signal["recv_ns"])
                        continue
                    break
                self.last_send_mono = row.pop("_send_request_mono")
                self.sent_count += 1
                self.r_values[self.channel].append(row["R"])
                self.out_index[self.channel].append(row["included_fb_index"])
                self.return_ms[self.channel].append(row["send_return_ms"])
                self.signal_to_send_ms.append(row["signal_to_send_ms"])
                self.ev("transaction_receipt", tx_hash=row["tx_hash"], block=row["block"])
                await asyncio.to_thread(self.refresh_cache)
        except Exception as exc:
            self.ev("stopped", reason=f"{type(exc).__name__}: {exc}")
            raise
        finally:
            for task in listeners:
                task.cancel()
            await asyncio.gather(*listeners, return_exceptions=True)
        def distribution(values: list[Any]) -> dict[str, int]:
            counts: dict[str, int] = {}
            for value in values:
                key = "UNKNOWN" if value is None else str(value)
                counts[key] = counts.get(key, 0) + 1
            return counts
        summary = {"channel": self.channel, "count": self.sent_count,
                   "gas_limit": self.gas_limit,
                   "R_distribution": {k: distribution(v) for k, v in self.r_values.items()},
                   "included_fb_index_distribution": {k: distribution(v) for k, v in self.out_index.items()},
                   "R_by_signal_fb_index": {str(index): distribution([
                       row["R"] for row in self.current_rows if row["signal_fb_index"] == index])
                       for index in range(11)} if self.channel == "fb" else {},
                   "signal_to_send_ms_samples": self.signal_to_send_ms,
                   "send_return_ms_samples": dict(self.return_ms)}
        (self.work_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        return summary

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", choices=["fb", "nh"], required=True)
    ap.add_argument("--n", type=int, required=True)
    ap.add_argument("--key-path", type=Path, default=Path("~/base/secrets/probe_key").expanduser())
    ap.add_argument("--work-dir", type=Path, default=Path("~/base/c112p").expanduser())
    ap.add_argument("--rpc-url", default=HTTP_URL)
    ap.add_argument("--heads-url", default=HEADS_URL)
    ap.add_argument("--fb-url", default=FB_URL)
    ap.add_argument("--eth-usd", type=float, default=DEFAULT_ETH_USD)
    ap.add_argument("--priority-wei", type=int, default=PRIORITY_DEFAULT)
    ap.add_argument("--gas-limit", type=int, default=GAS_LIMIT)
    args = ap.parse_args()
    try:
        print(json.dumps(asyncio.run(Probe(args.key_path, args.work_dir, args.rpc_url, args.heads_url,
                                           args.fb_url, args.channel, args.n, args.eth_usd,
                                           args.priority_wei, gas_limit=args.gas_limit).run()), indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"probe": "STOPPED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
