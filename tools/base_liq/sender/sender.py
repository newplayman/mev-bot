#!/usr/bin/env python3
"""C112-B3 Morpho liquidation sender with an explicit Anvil/live gate."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from eth_abi import encode
from eth_account import Account
from eth_utils import keccak, to_checksum_address

USER_AGENT = "c112-base-liq-sender/1.0"
MORPHO_ABI_TYPES = [
    "(address,address,address,address,uint256)", "address", "uint256",
    "((uint8,address,bool,uint256)[])", "uint256",
]
MORPHO_SIGNATURE = "liquidate((address,address,address,address,uint256),address,uint256,((uint8,address,bool,uint256)[]),uint256)"
ROUTE_KIND = {"UNIV3_ABI": 0, "AERO_V2": 1, "RESERVED": 2}


class SenderError(RuntimeError):
    pass


class CircuitBreaker(SenderError):
    pass


def rpc(url: str, method: str, params: list[Any], timeout: float = 8) -> Any:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, body, {"Content-Type": "application/json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        payload = json.loads(response.read())
    if "error" in payload:
        raise SenderError(f"RPC {method} returned an error")
    return payload["result"]


def calldata_for(opportunity: dict[str, Any], min_profit: int = 0) -> bytes:
    mp = opportunity["market_params"]
    market = (mp["loan_token"], mp["collateral_token"], mp["oracle"], mp["irm"], int(mp["lltv"]))
    route_obj = opportunity["route"]
    hops_obj = route_obj["hops"] if isinstance(route_obj, dict) else route_obj
    hops = []
    for hop in hops_obj:
        kind = hop["kind"]
        kind_id = ROUTE_KIND[kind] if isinstance(kind, str) else int(kind)
        min_out = int(hop.get("min_out", 0))
        if min_out <= 0:
            raise SenderError("each route hop requires a positive min_out")
        hops.append((kind_id, hop["pool"], bool(hop["zero_for_one"]), min_out))
    if min_profit <= 0:
        raise SenderError("min_profit must be positive")
    encoded = encode(MORPHO_ABI_TYPES, [market, opportunity["borrower"],
                    int(opportunity["seized_assets"]), (hops,), int(min_profit)])
    return keccak(text=MORPHO_SIGNATURE)[:4] + encoded


def calculate_min_profit(gas_limit: int, max_fee_per_gas: int, eth_usd: float,
                         eth_per_loan_token: float, loan_token_decimals: int,
                         revert_probability: float = 0.5,
                         expected_l1_fee_wei: int = 0) -> int:
    """Return loan-token base units for max(3x risk-adjusted gas, $5)."""
    from decimal import Decimal, ROUND_CEILING
    if gas_limit <= 0 or max_fee_per_gas <= 0 or expected_l1_fee_wei < 0:
        raise ValueError("gas inputs must be positive and L1 fee nonnegative")
    eth_usd_decimal = Decimal(str(eth_usd))
    eth_per_token = Decimal(str(eth_per_loan_token))
    probability = Decimal(str(revert_probability))
    if eth_usd_decimal <= 0 or eth_per_token <= 0 or not Decimal(0) <= probability <= Decimal(1):
        raise ValueError("price inputs must be positive and revert_probability in [0, 1]")
    if not 0 <= loan_token_decimals <= 36:
        raise ValueError("loan_token_decimals must be in [0, 36]")
    gas_eth = Decimal(gas_limit * max_fee_per_gas + expected_l1_fee_wei) / Decimal(10**18)
    unit = Decimal(10**loan_token_decimals)
    risk_tokens = Decimal(3) * gas_eth * (Decimal(1) + probability) / eth_per_token
    five_dollars_tokens = Decimal(5) / eth_usd_decimal / eth_per_token
    return int((max(risk_tokens, five_dollars_tokens) * unit).to_integral_value(rounding=ROUND_CEILING))


def market_id(opportunity: dict[str, Any]) -> str:
    mp = opportunity["market_params"]
    raw = encode(["(address,address,address,address,uint256)"], [[mp["loan_token"], mp["collateral_token"],
        mp["oracle"], mp["irm"], int(mp["lltv"])]] )
    return "0x" + keccak(raw).hex()


def today_utc() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def is_loopback_127(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme in ("http", "https") and parsed.hostname == "127.0.0.1" and not parsed.username


class Sender:
    def __init__(self, config: dict[str, Any], *, live_approval: bool = False,
                 environ: dict[str, str] | None = None):
        self.config = config
        self.environ = os.environ if environ is None else environ
        self.live_approval = live_approval
        self.endpoints = list(config["rpc_endpoints"])
        self.chain_id = int(config["chain_id"])
        self.work_dir = Path(config["work_dir"]).expanduser()
        self.key_path = Path(config["key_path"]).expanduser()
        self.stop_file = self.work_dir / "SEND_STOP"
        self.breaker_file = self.work_dir / "circuit_breaker.json"
        self.fees_file = self.work_dir / "fees.jsonl"
        self.events_file = self.work_dir / "events.jsonl"
        self.results_file = self.work_dir / "results.jsonl"
        self.dedup_file = self.work_dir / "dedup.jsonl"
        self.account = None
        self.revert_streak = 0
        self.cache_lock = threading.RLock()
        self.submit_lock = threading.Lock()
        self.cache: dict[str, Any] = {}
        self.signal_base_fee_seq = 0
        self.reserved_budget_usd = 0.0
        self.reserved_balance_wei = 0
        self.dedup_cache: dict[str, int] = {}
        self.prefetch_stop = threading.Event()
        self.prefetch_thread: threading.Thread | None = None
        if not self.endpoints or len(self.endpoints) > 3:
            raise SenderError("rpc_endpoints must contain between one and three URLs")

    def event(self, kind: str, **fields: Any) -> None:
        row = {"utc_ns": time.time_ns(), "kind": kind, **fields}
        self._append(self.events_file, row)

    @staticmethod
    def _append(path: Path, row: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, separators=(",", ":"), sort_keys=True) + "\n")

    def enforce_live_gate(self) -> None:
        local = self.chain_id == 31337 and all(is_loopback_127(url) for url in self.endpoints)
        if local:
            return
        token_path = Path(self.config.get("live_gate_token_path", "~/base/secrets/live_gate_token")).expanduser()
        supplied = self.environ.get("C112_LIVE_GATE_TOKEN", "")
        expected = token_path.read_text(encoding="utf-8").strip() if token_path.is_file() else ""
        if not supplied or supplied != expected or not self.live_approval:
            raise SenderError("live gate rejected non-Anvil chain or non-loopback RPC configuration")

    def load_key(self) -> None:
        if not self.key_path.is_file() or (self.key_path.stat().st_mode & 0o777) != 0o600:
            raise SenderError("key file must exist with mode 0600")
        try:
            self.account = Account.from_key(self.key_path.read_text(encoding="ascii").strip())
        except Exception as exc:
            raise SenderError("key file is not a valid account key") from exc

    def check_stops(self) -> None:
        if self.stop_file.exists():
            raise SenderError("SEND_STOP exists")
        if self.breaker_file.exists():
            raise CircuitBreaker("circuit breaker is latched; manual review required")

    def recover_revert_streak(self) -> None:
        if not self.results_file.exists():
            return
        streak = 0
        with self.results_file.open(encoding="utf-8") as stream:
            for line in reversed(stream.readlines()):
                if int(json.loads(line)["status"]) != 0:
                    break
                streak += 1
        self.revert_streak = streak
        if streak >= 3:
            self.breaker_file.write_text(json.dumps({
                "reason": "three consecutive reverted transactions recovered from results",
                "consecutive_reverts": streak, "utc_ns": time.time_ns(),
            }, indent=2) + "\n")

    def endpoint_rpc(self, endpoint: str, method: str, params: list[Any]) -> Any:
        try:
            return rpc(endpoint, method, params)
        except urllib.error.HTTPError as exc:
            self.event("http_error", method=method, status_code=exc.code, endpoint_index=self.endpoints.index(endpoint))
            raise SenderError(f"HTTP {exc.code} from RPC") from exc

    def check_chain(self) -> None:
        for endpoint in self.endpoints:
            actual = int(self.endpoint_rpc(endpoint, "eth_chainId", []), 16)
            if actual != self.chain_id:
                raise SenderError(f"configured chain id {self.chain_id} does not match RPC chain id {actual}")

    def refresh_cache(self) -> dict[str, Any]:
        """Refresh chain state off the opportunity path; callers may run this in a worker."""
        if self.account is None:
            raise SenderError("account must be loaded before cache refresh")
        endpoint = self.endpoints[0]
        nonce = int(self.endpoint_rpc(endpoint, "eth_getTransactionCount",
                                      [self.account.address, "pending"]), 16)
        balance = int(self.endpoint_rpc(endpoint, "eth_getBalance", [self.account.address, "latest"]), 16)
        block = self.endpoint_rpc(endpoint, "eth_getBlockByNumber", ["latest", False])
        base_fee = int(block["baseFeePerGas"], 16)
        today, _ = self.read_fees()
        with self.cache_lock:
            self.cache["nonce"] = max(nonce, int(self.cache.get("nonce", nonce)))
            self.cache["balance"] = balance
            if self.signal_base_fee_seq == 0:
                self.cache["base_fee"] = base_fee
            self.cache["today_cost_usd"] = today
            self.cache["refreshed_mono_ns"] = time.monotonic_ns()
            return dict(self.cache)

    def start_prefetch(self, interval_s: float = 0.5) -> None:
        self.prefetch_stop.clear()

        def worker() -> None:
            while not self.prefetch_stop.wait(interval_s):
                try:
                    self.refresh_cache()
                except Exception as exc:
                    self.event("prefetch_error", error_type=type(exc).__name__)

        self.prefetch_thread = threading.Thread(target=worker, name="c112-prefetch", daemon=True)
        self.prefetch_thread.start()

    def stop_prefetch(self) -> None:
        self.prefetch_stop.set()
        if self.prefetch_thread is not None:
            self.prefetch_thread.join(timeout=2)

    def update_signal_base_fee(self, base_fee: int | None) -> None:
        if base_fee is None:
            return
        with self.cache_lock:
            self.signal_base_fee_seq += 1
            self.cache["base_fee"] = int(base_fee)

    def read_fees(self) -> tuple[float, float]:
        today_total = total = 0.0
        if not self.fees_file.exists():
            return today_total, total
        with self.fees_file.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                cost = int(row["total_fee_wei"]) / 1e18 * float(self.config["eth_usd"])
                total += cost
                if row.get("utc_day") == today_utc():
                    today_total += cost
        return today_total, total

    def duplicate(self, key: str, block: int) -> bool:
        dedup_blocks = int(self.config.get("dedup_blocks", 3))
        previous = self.dedup_cache.get(key)
        return previous is not None and 0 <= block - previous < dedup_blocks

    def load_dedup_cache(self) -> None:
        if not self.dedup_file.exists():
            return
        with self.dedup_file.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                self.dedup_cache[row["key"]] = int(row["block"])

    def priority_fee(self, opportunity: dict[str, Any], gas_limit: int) -> int:
        estimated_profit = max(0.0, float(opportunity["est_profit_usd"]))
        eth_usd = float(self.config["eth_usd"])
        fraction = float(self.config.get("priority_fraction", 0.2))
        cap = int(self.config.get("priority_cap_wei", 1_000_000_000))
        if eth_usd <= 0 or gas_limit <= 0 or fraction < 0 or cap < 0:
            raise SenderError("invalid priority fee configuration")
        calculated = int(estimated_profit * fraction / eth_usd * 1e18 / gas_limit)
        return min(calculated, cap)

    def send_to_endpoints(self, signed_raw: str) -> str:
        def one(index_and_url: tuple[int, str]) -> tuple[int, str | None, Exception | None]:
            index, endpoint = index_and_url
            try:
                result = self.endpoint_rpc(endpoint, "eth_sendRawTransaction", [signed_raw])
                return index, str(result), None
            except Exception as exc:
                return index, None, exc
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(3, len(self.endpoints))) as pool:
            answers = list(pool.map(one, enumerate(self.endpoints)))
        accepted = [tx_hash for _, tx_hash, err in answers if tx_hash is not None]
        failures = [(i, err) for i, _, err in answers if err is not None]
        if not accepted:
            self.event("send_failed", failures=len(failures))
            raise SenderError("all configured RPC endpoints rejected or failed to send")
        if failures:
            self.event("endpoint_send_partial_failure", failed_endpoint_indexes=[i for i, _ in failures])
        return accepted[0]

    def submit_fast(self, opportunity: dict[str, Any]) -> dict[str, Any] | None:
        started_ns = time.monotonic_ns()
        with self.submit_lock:
            return self._submit_fast(opportunity, started_ns)

    def _submit_fast(self, opportunity: dict[str, Any], started_ns: int) -> dict[str, Any] | None:
        """Use only warmed memory state before sending; no preparatory RPC is allowed here."""
        signal = opportunity["signal"]
        self.update_signal_base_fee(signal.get("base_fee"))
        self.check_stops()
        if self.account is None:
            raise SenderError("account must be loaded before opportunities arrive")
        signal_block = int(signal["block"])
        borrower = opportunity["borrower"].lower()
        mid = market_id(opportunity)
        dedup_key = f"{mid}:{borrower}"
        gas_limit = int(self.config.get("gas_limit", 1_000_000))
        with self.cache_lock:
            if "nonce" not in self.cache or "base_fee" not in self.cache or "balance" not in self.cache:
                raise SenderError("prefetch cache is not warm")
            if self.duplicate(dedup_key, signal_block):
                self.event("opportunity_skipped", reason="dedup", market_id=mid, borrower=borrower,
                           signal_block=signal_block)
                return None
            nonce = int(self.cache["nonce"])
            base_fee = int(self.cache["base_fee"])
            balance = int(self.cache["balance"]) - self.reserved_balance_wei
            today = float(self.cache.get("today_cost_usd", 0.0))

        priority = self.priority_fee(opportunity, gas_limit)
        max_fee = 2 * base_fee + priority
        estimated_fee_wei = gas_limit * max_fee
        estimated_usd = estimated_fee_wei / 1e18 * float(self.config["eth_usd"])
        if today + self.reserved_budget_usd + estimated_usd > float(self.config["daily_gas_limit_usd"]):
            raise SenderError("daily gas cap would be exceeded")
        min_balance = int(self.config.get("min_balance_wei", 0))
        if balance < min_balance + estimated_fee_wei:
            raise SenderError("wallet balance is below configured floor plus estimated gas")

        min_profit = calculate_min_profit(
            gas_limit, max_fee, float(self.config["eth_usd"]),
            self.config["eth_per_loan_token"],
            int(self.config["loan_token_decimals"]),
            float(self.config.get("revert_probability", 0.5)),
            int(self.config.get("expected_l1_fee_wei", 0)))
        data = calldata_for(opportunity, min_profit)
        tx = {"type": 2, "chainId": self.chain_id, "nonce": nonce,
              "to": to_checksum_address(self.config["contract_address"]),
              "value": 0, "data": "0x" + data.hex(), "gas": gas_limit,
              "maxPriorityFeePerGas": priority, "maxFeePerGas": max_fee}
        signed = self.account.sign_transaction(tx)
        expected_hash = "0x" + signed.hash.hex()
        with self.cache_lock:
            # Reserve nonce and budget before broadcast to serialize concurrent opportunities.
            self.cache["nonce"] = max(int(self.cache["nonce"]), nonce + 1)
            self.reserved_budget_usd += estimated_usd
            self.reserved_balance_wei += estimated_fee_wei
            self.dedup_cache[dedup_key] = signal_block
        self.check_stops()
        tx_hash = self.send_to_endpoints("0x" + signed.raw_transaction.hex())
        if tx_hash.lower() != expected_hash.lower():
            self.event("stopped", reason="RPC returned a different transaction hash")
            raise SenderError("RPC returned a different transaction hash")
        opp_to_send_ms = (time.monotonic_ns() - started_ns) / 1e6
        # Disk logging follows broadcast; it is excluded from the opportunity-to-send interval.
        self._append(self.dedup_file, {"key": dedup_key, "block": signal_block, "tx_hash": tx_hash})
        self.event("transaction_sent", tx_hash=tx_hash, market_id=mid, borrower=borrower,
                   signal_block=signal_block, signal_fb_index=signal.get("fb_index"),
                   signal_recv_ns=signal.get("recv_ns"), opp_to_send_ms=opp_to_send_ms)
        return {"tx_hash": tx_hash, "expected_hash": expected_hash, "market_id": mid,
                "borrower": borrower, "signal_block": signal_block,
                "signal_fb_index": signal.get("fb_index"), "base_fee": base_fee,
                "estimated_fee_wei": estimated_fee_wei, "estimated_usd": estimated_usd,
                "opp_to_send_ms": opp_to_send_ms}

    def settle_receipt(self, submission: dict[str, Any]) -> dict[str, Any]:
        endpoint = self.endpoints[0]
        tx_hash = submission["tx_hash"]
        deadline = time.monotonic() + float(self.config.get("receipt_timeout_s", 30))
        receipt = None
        while time.monotonic() < deadline:
            receipt = self.endpoint_rpc(endpoint, "eth_getTransactionReceipt", [tx_hash])
            if receipt:
                break
            time.sleep(0.15)
        if receipt is None:
            self.event("stopped", reason="receipt timeout", tx_hash=tx_hash)
            raise SenderError("receipt timeout; refusing retry")
        gas_used = int(receipt["gasUsed"], 16)
        effective = int(receipt.get("effectiveGasPrice", hex(submission["base_fee"])), 16)
        l1_fee = int(receipt.get("l1Fee", "0x0"), 16)
        total_fee = gas_used * effective + l1_fee
        fee_row = {"utc_day": today_utc(), "tx_hash": tx_hash, "gas_used": gas_used,
                   "total_fee_wei": str(total_fee), "cost_usd": total_fee / 1e18 * float(self.config["eth_usd"])}
        self._append(self.fees_file, fee_row)
        status = int(receipt.get("status", "0x1"), 16)
        row = {"tx_hash": tx_hash, "status": status, "block": int(receipt["blockNumber"], 16),
               "tx_index": int(receipt["transactionIndex"], 16), "gas_used": gas_used,
               "l1_fee_wei": l1_fee, "total_fee_wei": total_fee, "market_id": submission["market_id"],
               "borrower": submission["borrower"], "signal_block": submission["signal_block"],
               "signal_fb_index": submission["signal_fb_index"],
               "opp_to_send_ms": submission["opp_to_send_ms"]}
        self._append(self.results_file, row)
        with self.cache_lock:
            self.reserved_budget_usd = max(0.0, self.reserved_budget_usd - submission["estimated_usd"])
            self.reserved_balance_wei = max(0, self.reserved_balance_wei - submission["estimated_fee_wei"])
            self.cache["today_cost_usd"] = float(self.cache.get("today_cost_usd", 0.0)) + fee_row["cost_usd"]
            self.cache["balance"] = max(0, int(self.cache.get("balance", 0)) - total_fee)
        if status == 0:
            self.revert_streak += 1
            self.event("transaction_reverted", tx_hash=tx_hash, consecutive_reverts=self.revert_streak)
            if self.revert_streak >= 3:
                breaker = {"reason": "three consecutive reverted transactions", "tx_hash": tx_hash,
                           "consecutive_reverts": self.revert_streak, "utc_ns": time.time_ns()}
                self.breaker_file.write_text(json.dumps(breaker, indent=2) + "\n")
                self.event("circuit_breaker", reason=breaker["reason"], tx_hash=tx_hash)
                raise CircuitBreaker(breaker["reason"])
        else:
            self.revert_streak = 0
            self.event("transaction_mined", tx_hash=tx_hash, block=row["block"], gas_used=gas_used)
        return row

    def process_one(self, opportunity: dict[str, Any]) -> dict[str, Any] | None:
        submission = self.submit_fast(opportunity)
        return None if submission is None else self.settle_receipt(submission)

    def run(self, opportunities: list[dict[str, Any]]) -> dict[str, Any]:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.enforce_live_gate()
        self.recover_revert_streak()
        self.check_stops()
        self.load_key()
        self.check_chain()
        self.load_dedup_cache()
        self.refresh_cache()
        self.start_prefetch(float(self.config.get("prefetch_interval_s", 0.5)))
        submissions = []
        try:
            for opportunity in opportunities:
                submission = self.submit_fast(opportunity)
                if submission is not None:
                    submissions.append(submission)
        finally:
            self.stop_prefetch()
        rows = [self.settle_receipt(submission) for submission in submissions]
        summary = {"processed": len(rows), "successes": sum(row["status"] == 1 for row in rows),
                   "reverts": sum(row["status"] == 0 for row in rows)}
        (self.work_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        return summary


def read_opportunities(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--opportunities", type=Path, required=True)
    parser.add_argument("--i-have-live-gate-approval", action="store_true")
    args = parser.parse_args()
    try:
        config = json.loads(args.config.read_text(encoding="utf-8"))
        summary = Sender(config, live_approval=args.i_have_live_gate_approval).run(read_opportunities(args.opportunities))
        print(json.dumps(summary))
        return 0
    except CircuitBreaker as exc:
        print(json.dumps({"sender": "CIRCUIT_OPEN", "reason": str(exc)}))
        return 2
    except Exception as exc:
        print(json.dumps({"sender": "STOPPED", "reason": f"{type(exc).__name__}: {exc}"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
