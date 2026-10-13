#!/usr/bin/env python3
"""C112-B3 Morpho liquidation sender with an explicit Anvil/live gate."""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import math
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import threading
import socket
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from eth_abi import encode
from eth_account import Account
from eth_utils import keccak, to_checksum_address
from s1_gates import (S1GateError, SerializedEndpointGate, calculate_s1_priority_fee,
                      check_balance as check_s1_balance, check_daily_attempts,
                      check_daily_gas, check_live_stop, check_net_loss,
                      check_crash_tier_frequency, calculate_crash_tier_min_profit,
                      NORMAL_DAILY_GAS_CAP_USD, CRASH_TIER_DAILY_GAS_CAP_USD,
                      TOTAL_DAILY_GAS_CAP_USD,
                      check_human_review, check_runtime_window,
                      is_early_health_revert,
                      truncate_crash_tier_opportunity,
                      realized_profit_from_receipt, validate_live_config,
                      validate_opportunity as validate_s1_opportunity)
from crash_gate import LIQUIDATE_TOPIC, MORPHO_BLUE_ADDRESS, MorphoCrashGate, t2_notify_cgen

USER_AGENT = "c112-base-liq-sender/1.0"
ETH_USD_FEED_SELECTOR = "0xfeaf968c"  # latestRoundData()
ETH_USD_MAX_AGE_S = 3600
ETH_USD_MAX_DEVIATION = 0.05
BORROW_SYMBOLS = {"usdc", "weth", "eurc", "cbbtc"}
MORPHO_ABI_TYPES = [
    "(address,address,address,address,uint256)", "address", "uint256",
    "((uint8,address,bool,uint256)[])", "uint256",
]
MORPHO_SIGNATURE = "liquidate((address,address,address,address,uint256),address,uint256,((uint8,address,bool,uint256)[]),uint256)"
ROUTE_KIND = {"UNIV3_ABI": 0, "AERO_V2": 1, "RESERVED": 2}
BASE_WETH = "0x4200000000000000000000000000000000000006"
S1_BID_CAP_SAFE_KEYS = {"priority_cap_wei", "deployment_priority_fee_wei"}
SMOKE_GAS_LIMIT = 200_000
SMOKE_TIP_WEI = 1_000_000  # 0.001 gwei
SMOKE_MAX_FEE_WEI = 50_000_000  # 0.05 gwei
SMOKE_SINGLE_USD_CAP = 0.03
SMOKE_TOTAL_USD_CAP = 0.10
SMOKE_REVERT_SELECTOR = "0xddeb79ba"
SMOKE_CONTRACT_ADDRESS = "0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF"
SMOKE_APPROVED_REGISTRY_SHA256 = "588bb46c7e2753fb73f7804b497aa29460f18c0ec52deef4899fde15726c17c6"


def smoke_fee_budget(base_fee_wei: int, l1_fee_wei: int, eth_usd: float,
                     prior_spend_usd: float = 0.0) -> dict[str, Any]:
    """Calculate the immutable smoke fee cap; unknown L1 fee is a hard failure."""
    from decimal import Decimal
    if l1_fee_wei is None or int(l1_fee_wei) < 0:
        raise SenderError("Base L1 data fee is unknown")
    if int(base_fee_wei) < 0 or not math.isfinite(float(eth_usd)) or float(eth_usd) <= 0:
        raise SenderError("smoke base fee or ETH/USD input is invalid")
    max_fee = 2 * int(base_fee_wei) + SMOKE_TIP_WEI
    if max_fee > SMOKE_MAX_FEE_WEI:
        raise SenderError("smoke maxFeePerGas exceeds 0.05 gwei")
    cost = (Decimal(SMOKE_GAS_LIMIT * max_fee + int(l1_fee_wei)) /
            Decimal(10**18) * Decimal(str(eth_usd)))
    prior = Decimal(str(prior_spend_usd))
    if not prior.is_finite() or prior < 0:
        raise SenderError("smoke prior spend is invalid")
    if cost > Decimal(str(SMOKE_SINGLE_USD_CAP)):
        raise SenderError("smoke single-transaction fee exceeds $0.03")
    if prior + cost > Decimal(str(SMOKE_TOTAL_USD_CAP)):
        raise SenderError("smoke cumulative fee exceeds $0.10")
    return {"gas_limit": SMOKE_GAS_LIMIT, "tip_wei": SMOKE_TIP_WEI,
            "max_fee_wei": max_fee, "l1_fee_wei": int(l1_fee_wei),
            "estimated_fee_usd": float(cost), "total_estimated_usd": float(prior + cost)}


def prepare_smoke_transaction(opportunity: dict[str, Any], contract_address: str,
                              chain_id: int, nonce: int, base_fee_wei: int,
                              eth_usd: float, l1_fee_wei: int | None,
                              prior_spend_usd: float = 0.0) -> dict[str, Any]:
    """Build the bounded smoke transaction for inspection; this function never signs or sends."""
    budget = smoke_fee_budget(base_fee_wei, l1_fee_wei, eth_usd, prior_spend_usd)
    data = calldata_for(opportunity, min_profit=1)
    tx = {"type": 2, "chainId": int(chain_id), "nonce": int(nonce),
          "to": to_checksum_address(contract_address), "value": 0,
          "data": "0x" + data.hex(), "gas": SMOKE_GAS_LIMIT,
          "maxPriorityFeePerGas": SMOKE_TIP_WEI,
          "maxFeePerGas": budget["max_fee_wei"]}
    return {"transaction": tx, "data_sha256": hashlib.sha256(data).hexdigest(),
            "data_prefix": "0x" + data[:10].hex(), "budget": budget}


class SmokeReadOnlyRPC:
    """Serial, rate-limited read-only RPC client with a hard request budget."""
    def __init__(self, endpoints: list[str], max_requests: int = 50,
                 min_delay_s: float = 1.0, transport=None):
        self.endpoints = endpoints
        self.max_requests = min(50, int(max_requests))
        self.min_delay_s = max(1.0, float(min_delay_s))
        self.transport = transport
        self.count = 0
        self.last_at = 0.0
        self.endpoint_index = 0

    def call(self, method: str, params: list[Any]) -> Any:
        if method.startswith("eth_send") or "sign" in method.lower():
            raise SenderError("read-only smoke RPC refuses signing and send methods")
        if self.count >= self.max_requests:
            raise SenderError("read-only smoke RPC request budget exhausted")
        delay = self.min_delay_s - (time.monotonic() - self.last_at)
        if delay > 0:
            time.sleep(delay)
        self.last_at = time.monotonic()
        endpoint = self.endpoints[self.endpoint_index]
        self.count += 1
        try:
            return (self.transport or rpc)(endpoint, method, params)
        except Exception:
            # Only fail over between the two explicitly approved free public RPCs.
            if self.endpoint_index + 1 >= len(self.endpoints):
                raise
            self.endpoint_index += 1
            return self.call(method, params)


def _hex_int(value: Any, label: str) -> int:
    if isinstance(value, bool):
        raise SenderError(f"{label} is malformed")
    try:
        return int(value, 16) if isinstance(value, str) else int(value)
    except (TypeError, ValueError) as exc:
        raise SenderError(f"{label} is malformed") from exc


def _ledger_snapshot(work_dir: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    statuses: dict[str, str] = {}
    summary: dict[str, Any] = {}
    for name in ("fees.jsonl", "results.jsonl", "attempts.jsonl"):
        path = work_dir / name
        if not path.is_file():
            statuses[name] = "UNKNOWN"
            continue
        try:
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
            if not rows:
                statuses[name] = "UNKNOWN"
                continue
            statuses[name] = "PASS"
            if name == "fees.jsonl":
                if any("cost_usd" not in row or "utc_day" not in row for row in rows):
                    statuses[name] = "UNKNOWN"
                else:
                    summary["daily_gas_usd"] = sum(float(row["cost_usd"])
                        for row in rows if row["utc_day"] == today_utc())
            elif name == "results.jsonl":
                if any("net_pnl_usd" not in row for row in rows):
                    statuses[name] = "UNKNOWN"
                else:
                    summary["cumulative_net_usd"] = sum(float(row["net_pnl_usd"]) for row in rows)
            else:
                if any("kind" not in row for row in rows):
                    statuses[name] = "UNKNOWN"
                else:
                    summary["attempt_rows"] = len(rows)
                    if all("smoke_round_id" in row for row in rows):
                        summary["smoke_attempt_rows"] = sum(1 for row in rows
                            if row.get("kind") in {"attempt", "outcome"})
        except (OSError, ValueError, TypeError, KeyError):
            statuses[name] = "FAIL"
    overall = "PASS" if all(v == "PASS" for v in statuses.values()) else (
        "FAIL" if any(v == "FAIL" for v in statuses.values()) else "UNKNOWN")
    return {"status": overall, "files": statuses, "summary": summary}, summary


def smoke_stop_before_sign(config_path: Path, opportunities_path: Path,
                           rpc_endpoints: list[str] | None = None,
                           rpc_client: SmokeReadOnlyRPC | None = None,
                           approved_registry_path: Path | None = None,
                           hot_wallet: str | None = None) -> dict[str, Any]:
    """Pinned read-only smoke preflight; never constructs Sender or touches a key."""
    gates: dict[str, dict[str, Any]] = {}
    try:
        config_bytes = Path(config_path).read_bytes()
        config = json.loads(config_bytes)
        opportunities = read_opportunities(Path(opportunities_path))
    except Exception as exc:
        return {"status": "FAIL", "mode": "smoke-stop-before-sign",
                "gates": {"inputs": {"status": "FAIL", "reason": f"{type(exc).__name__}: {exc}"}},
                "rpc_requests": 0, "signed": False, "broadcast": False}
    if hot_wallet:
        config = dict(config)
        config["hot_wallet_address"] = to_checksum_address(hot_wallet)
    gates["config_sha256"] = {"status": "PASS", "value": hashlib.sha256(config_bytes).hexdigest()}
    gates["live_switch"] = {"status": "PASS" if config.get("live") is True else "FAIL",
                             "value": config.get("live", "UNKNOWN")}
    gates["chain_id_config"] = {"status": "PASS" if config.get("chain_id") == 8453 else "FAIL",
                                "value": config.get("chain_id", "UNKNOWN")}
    gates["opportunity_count"] = {"status": "PASS" if len(opportunities) == 1 else "FAIL",
                                  "value": len(opportunities)}
    if len(opportunities) == 1:
        mid = market_id(opportunities[0])
        approved = {str(x).lower() for x in config.get("approved_market_ids", [])}
        if approved_registry_path:
            try:
                registry_bytes = Path(approved_registry_path).read_bytes()
                registry = json.loads(registry_bytes)
                registry_hash = hashlib.sha256(registry_bytes).hexdigest()
                if (registry_hash == SMOKE_APPROVED_REGISTRY_SHA256 and
                        registry.get("chain_id") == 8453 and registry.get("review_status") == "approved"):
                    approved.update(str(row["market_id"]).lower() for row in registry.get("markets", [])
                                    if row.get("s1_eligible") is True and row.get("review_status") == "approved")
                else:
                    gates["approved_registry"] = {"status": "FAIL", "sha256": registry_hash,
                        "reason": "fixed approved-market registry SHA or metadata mismatch"}
            except Exception:
                gates["approved_registry"] = {"status": "FAIL", "reason": "registry could not be verified"}
        gates.setdefault("approved_registry", {"status": "PASS" if approved else "UNKNOWN",
            "market_count": len(approved), "sha256": hashlib.sha256(Path(approved_registry_path).read_bytes()).hexdigest()
            if approved_registry_path and Path(approved_registry_path).is_file() else "UNKNOWN"})
        gates["opportunity"] = {"status": "PASS" if mid.lower() in approved else "FAIL",
                                "market_id": mid, "borrower": opportunities[0].get("borrower", "UNKNOWN"),
                                "approved_market_id": mid.lower() in approved}
    else:
        gates["opportunity"] = {"status": "UNKNOWN"}
    stop_path = Path(config.get("live_stop_file", "~/base/secrets/LIVE_STOP_BASE")).expanduser()
    gates["LIVE_STOP"] = {"status": "FAIL" if stop_path.exists() else "PASS",
                           "value": "present" if stop_path.exists() else "absent"}
    key_path = Path(config.get("key_path", "~/base/secrets/live_key")).expanduser()
    try:
        key_stat = key_path.stat()
        key_ok = key_path.is_file() and (key_stat.st_mode & 0o777) == 0o600
        gates["key_file_stat"] = {"status": "PASS" if key_ok else "FAIL",
                                  "exists": key_path.is_file(), "mode": oct(key_stat.st_mode & 0o777)}
    except FileNotFoundError:
        gates["key_file_stat"] = {"status": "FAIL", "exists": False}
    except OSError as exc:
        gates["key_file_stat"] = {"status": "UNKNOWN", "reason": type(exc).__name__}
    work_dir = Path(config.get("work_dir", "~/base/c112-s1")).expanduser()
    gates["production_ledgers"], ledger_summary = _ledger_snapshot(work_dir)
    daily_cap = min(20.0, float(config.get("daily_gas_limit_usd", 20.0)))
    daily_gas = ledger_summary.get("daily_gas_usd")
    cumulative_net = ledger_summary.get("cumulative_net_usd")
    gates["daily_gas"] = {"status": "UNKNOWN" if daily_gas is None else
        "PASS" if 0 <= daily_gas < daily_cap else "FAIL", "spent_usd": daily_gas or "UNKNOWN",
        "cap_usd": daily_cap}
    gates["cumulative_loss"] = {"status": "UNKNOWN" if cumulative_net is None else
        "PASS" if cumulative_net > -10.0 else "FAIL", "net_usd": cumulative_net or "UNKNOWN",
        "stop_usd": -10.0}
    smoke_attempt_count = ledger_summary.get("smoke_attempt_rows")
    gates["smoke_round_limit"] = {"status": "UNKNOWN" if smoke_attempt_count is None else
        "PASS" if smoke_attempt_count < 3 else "FAIL", "used": smoke_attempt_count or "UNKNOWN", "max": 3}
    gates["approval"] = {"status": "FAIL", "reason": "no current-turn send approval was supplied; this run is read-only"}
    contract_ok = str(config.get("contract_address", "")).lower() == SMOKE_CONTRACT_ADDRESS.lower()
    gates["contract_address"] = {"status": "PASS" if contract_ok else "FAIL",
        "value": config.get("contract_address", "UNKNOWN"), "expected": SMOKE_CONTRACT_ADDRESS}
    gates["owner"] = {"status": "UNKNOWN", "reason": "expected hot wallet address is not configured in an approved field"}
    gates["chain_state"] = {"status": "UNKNOWN", "reason": "pinned RPC evidence unavailable"}
    gates["transaction"] = {"status": "UNKNOWN", "reason": "calldata, pinned selector, L1 fee and quote state not verified"}
    rpc_client = rpc_client or SmokeReadOnlyRPC(rpc_endpoints or [
        "https://base-rpc.publicnode.com", "https://base.drpc.org"])
    tx_summary = None
    try:
        opportunity = opportunities[0] if len(opportunities) == 1 else None
        tx_data = calldata_for(opportunity, min_profit=1) if opportunity is not None else None
        try:
            block = rpc_client.call("eth_getBlockByNumber", ["latest", False])
            block_number = _hex_int(block["number"], "block number")
            block_tag = hex(block_number)
            actual_chain = _hex_int(rpc_client.call("eth_chainId", []), "chain id")
            code = rpc_client.call("eth_getCode", [config["contract_address"], block_tag])
            code_hash = "0x" + keccak(bytes.fromhex(code.removeprefix("0x"))).hex()
            owner_raw = rpc_client.call("eth_call", [{"to": config["contract_address"], "data": "0x8da5cb5b"}, block_tag])
            owner = to_checksum_address("0x" + owner_raw[-40:]) if isinstance(owner_raw, str) and len(owner_raw) >= 66 else None
            expected_owner = config.get("hot_wallet_address") or config.get("owner_address")
            gates["owner"] = {"status": "PASS" if owner and expected_owner and owner.lower() == str(expected_owner).lower() else "UNKNOWN",
                               "actual": owner or "UNKNOWN", "expected": expected_owner or "UNKNOWN"}
            expected_code_hash = config.get("expected_runtime_codehash") or config.get("expected_codehash")
            code_hash_ok = bool(expected_code_hash) and code_hash.lower() == str(expected_code_hash).lower()
            gate = {"block_number": block_number, "chain_id": actual_chain,
                    "codehash_keccak256": code_hash,
                    "status": "FAIL" if actual_chain != 8453 or code == "0x" else
                              "PASS" if code_hash_ok else "UNKNOWN",
                    "codehash_expected": expected_code_hash or "UNKNOWN"}
            gates["chain_state"] = gate
            eth_call_selector = "UNKNOWN"
            if tx_data and gates["opportunity"].get("status") == "PASS" and expected_owner:
                tx = {"from": expected_owner, "to": config["contract_address"], "data": "0x" + tx_data.hex(),
                      "value": "0x0", "gas": hex(SMOKE_GAS_LIMIT)}
                try:
                    rpc_client.call("eth_call", [tx, block_tag])
                    eth_call_selector = "SUCCESS"
                except Exception as exc:
                    selector = getattr(exc, "data", None)
                    if isinstance(selector, dict): selector = selector.get("data")
                    if not selector:
                        selector = getattr(exc, "rpc_data", None)
                    if isinstance(selector, str) and selector.startswith("0x") and len(selector) >= 10:
                        eth_call_selector = selector[:10].lower()
                gates["health_eth_call"] = {"status": "PASS" if eth_call_selector == SMOKE_REVERT_SELECTOR else
                    "FAIL" if eth_call_selector == "SUCCESS" or (eth_call_selector.startswith("0x") and eth_call_selector != "UNKNOWN") else "UNKNOWN",
                    "selector": eth_call_selector, "block_number": block_number}
                tx_summary = {"to": config["contract_address"], "data_prefix": "0x" + tx_data[:10].hex(),
                              "data_sha256": hashlib.sha256(tx_data).hexdigest()}
            else:
                gates["health_eth_call"] = {"status": "UNKNOWN", "selector": "UNKNOWN",
                    "reason": "one approved market opportunity and expected owner are required"}
            gates["nonce"] = {"status": "UNKNOWN", "latest": "UNKNOWN", "pending": "UNKNOWN"}
            if expected_owner:
                latest_nonce = _hex_int(rpc_client.call("eth_getTransactionCount", [expected_owner, block_tag]), "latest nonce")
                pending_nonce = _hex_int(rpc_client.call("eth_getTransactionCount", [expected_owner, "pending"]), "pending nonce")
                gates["nonce"] = {"status": "PASS" if latest_nonce == pending_nonce else "FAIL",
                                   "latest": latest_nonce, "pending": pending_nonce}
                balance_wei = _hex_int(rpc_client.call("eth_getBalance", [expected_owner, block_tag]), "balance")
                gates["balance"] = {"status": "UNKNOWN", "wei": str(balance_wei), "eth": balance_wei / 1e18,
                    "reason": "ETH/USD price not yet verified"}
                feed = config.get("eth_usd_feed_address")
                if feed:
                    raw = rpc_client.call("eth_call", [{"to": feed, "data": ETH_USD_FEED_SELECTOR}, block_tag])
                    payload = bytes.fromhex(raw.removeprefix("0x"))
                    answer = int.from_bytes(payload[32:64], "big", signed=True)
                    updated_at = int.from_bytes(payload[96:128], "big")
                    price = answer / (10 ** int(config.get("eth_usd_feed_decimals", 8)))
                    price_ok = answer > 0 and 0 < updated_at <= time.time() and time.time() - updated_at <= ETH_USD_MAX_AGE_S
                    gates["eth_usd"] = {"status": "PASS" if price_ok else "FAIL",
                                         "value": price, "updated_at": updated_at, "block_number": block_number}
                    balance_usd = balance_wei / 1e18 * price
                    gates["balance"] = {"status": "PASS" if price_ok and balance_usd >= 40 else "FAIL" if price_ok else "UNKNOWN",
                        "wei": str(balance_wei), "eth": balance_wei / 1e18,
                        "usd": balance_usd if price_ok else "UNKNOWN"}
            else:
                gates["nonce"] = {"status": "UNKNOWN", "latest": "UNKNOWN", "pending": "UNKNOWN"}
                gates["balance"] = {"status": "UNKNOWN", "reason": "expected hot wallet address unavailable"}
            if tx_data and gates["health_eth_call"]["status"] == "PASS":
                l1 = rpc_client.call("eth_estimateL1Fee", [{"to": config["contract_address"],
                    "data": "0x" + tx_data.hex(), "gas": hex(SMOKE_GAS_LIMIT),
                    "maxFeePerGas": hex(SMOKE_MAX_FEE_WEI), "maxPriorityFeePerGas": hex(SMOKE_TIP_WEI)}])
                l1_fee = _hex_int(l1, "L1 data fee")
                base_fee = _hex_int(block["baseFeePerGas"], "base fee")
                price = gates.get("eth_usd", {}).get("value")
                fee = smoke_fee_budget(base_fee, l1_fee, price)
                tx_summary.update({"nonce": gates.get("nonce", {}).get("pending", "UNKNOWN"),
                    "gas": fee["gas_limit"], "tip_wei": fee["tip_wei"], "max_fee_wei": fee["max_fee_wei"],
                    "chain_id": actual_chain, "estimated_fee_usd": fee["estimated_fee_usd"]})
                gates["transaction"] = {"status": "PASS", "budget": fee}
        except Exception as exc:
            gates.setdefault("rpc_error", {"status": "UNKNOWN", "reason": f"{type(exc).__name__}: {exc}"})
    except Exception as exc:
        gates.setdefault("preflight_error", {"status": "UNKNOWN", "reason": f"{type(exc).__name__}: {exc}"})
    gates["signing"] = {"status": "NOT_REACHED"}
    gates["broadcast"] = {"status": "NOT_REACHED"}
    statuses = [v.get("status") for v in gates.values() if isinstance(v, dict) and "status" in v]
    complete_pass = all(status == "PASS" for status in statuses)
    status = "PREFLIGHT_READ_ONLY_PASS_NOT_ARMED" if complete_pass and gates["approval"]["status"] == "PASS" else "BLOCKED"
    return {"status": status, "mode": "smoke-stop-before-sign", "gates": gates,
            "pinned_transaction": tx_summary, "rpc_requests": rpc_client.count,
            "signed": False, "broadcast": False}


class SenderError(RuntimeError):
    pass


class CircuitBreaker(SenderError):
    pass


class RPCError(SenderError):
    def __init__(self, message: str, *, data: Any = None, http_status: int | None = None,
                 response_class: str = "json"):
        super().__init__(message)
        self.rpc_data = data
        self.http_status = http_status
        self.response_class = response_class


def rpc(url: str, method: str, params: list[Any], timeout: float = 8) -> Any:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, body, {"Content-Type": "application/json", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        raw = exc.read(4096)
        try:
            parsed = json.loads(raw)
            response_class = "json"
            rpc_data = parsed.get("error", {}).get("data") if isinstance(parsed, dict) else None
        except (ValueError, TypeError):
            response_class, rpc_data = "non_json", None
        raise RPCError(f"HTTP {exc.code} from RPC ({response_class} response; body redacted)",
                       data=rpc_data, http_status=exc.code, response_class=response_class) from exc
    if "error" in payload:
        error = payload["error"] if isinstance(payload["error"], dict) else {}
        raise RPCError(f"RPC {method} returned an error (data {'present' if error.get('data') else 'absent'})",
                       data=error.get("data"))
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


def _normalized_address(value: Any) -> str:
    text = str(value).lower()
    if len(text) != 42 or not text.startswith("0x"):
        raise ValueError("loan_token must be a 20-byte address")
    try:
        bytes.fromhex(text[2:])
    except ValueError as exc:
        raise ValueError("loan_token must be a 20-byte address") from exc
    return text


def calculate_min_profit(gas_limit: int, max_fee_per_gas: int, eth_usd: float,
                         opportunity: dict[str, Any], loan_token_decimals_by_address: dict[str, Any],
                         loan_token_usd_by_address: dict[str, Any], borrow_token_addresses: list[str],
                         revert_probability: float = 0.5,
                         expected_l1_fee_wei: int = 0,
                         verified_eth_usd: float | None = None) -> int:
    """Return loan-token base units for max(3x risk-adjusted gas, $5)."""
    from decimal import Decimal, ROUND_CEILING
    if not isinstance(opportunity, dict):
        raise ValueError("opportunity is required for min_profit calculation")
    market_params = opportunity.get("market_params") or {}
    token = _normalized_address(market_params.get("loan_token", ""))
    symbol = str(market_params.get("loan_token_symbol", opportunity.get("loan_token_symbol", ""))).lower()
    if symbol not in BORROW_SYMBOLS:
        raise ValueError("loan token is outside USDC/WETH/EURC/cbBTC whitelist")
    if symbol == "weth" and token != BASE_WETH:
        raise ValueError("WETH loan token address is not canonical Base WETH")
    try:
        allowed = {_normalized_address(address) for address in borrow_token_addresses}
    except (TypeError, ValueError) as exc:
        raise ValueError("configured borrow-token address whitelist is invalid") from exc
    if token not in allowed:
        raise ValueError("loan token address is outside the configured whitelist")
    try:
        decimals_map = {_normalized_address(k): v for k, v in loan_token_decimals_by_address.items()}
        prices_map = {_normalized_address(k): v for k, v in loan_token_usd_by_address.items()}
    except (AttributeError, TypeError) as exc:
        raise ValueError("loan token address configuration maps are required") from exc
    if token not in decimals_map:
        raise ValueError("loan token decimals configuration is required")
    is_weth = symbol == "weth"
    if is_weth:
        try: loan_token_usd = Decimal(str(verified_eth_usd))
        except (TypeError, ValueError, ArithmeticError) as exc:
            raise ValueError("validated Chainlink ETH/USD price is required for WETH") from exc
    else:
        if token not in prices_map:
            raise ValueError("loan token USD price configuration is required")
        try: loan_token_usd = Decimal(str(prices_map[token]))
        except (TypeError, ValueError, ArithmeticError) as exc:
            raise ValueError("loan token USD price configuration is invalid") from exc
    try:
        loan_token_decimals = int(decimals_map[token])
    except (TypeError, ValueError, ArithmeticError) as exc:
        raise ValueError("loan token decimals and USD price configuration are invalid") from exc
    if isinstance(decimals_map[token], bool) or str(decimals_map[token]).strip() != str(loan_token_decimals):
        raise ValueError("configured loan_token_decimals must be an integer")
    if not loan_token_usd.is_finite() or loan_token_usd <= 0:
        raise ValueError("configured loan token USD price must be positive")
    for key in ("loan_token_decimals",):
        supplied = opportunity.get(key, market_params.get(key))
        if supplied is not None:
            try:
                if int(supplied) != loan_token_decimals:
                    raise ValueError("opportunity loan_token_decimals does not match configuration")
            except (TypeError, ValueError) as exc:
                if "does not match" in str(exc):
                    raise
                raise ValueError("opportunity loan_token_decimals is invalid") from exc
    supplied_price = opportunity.get("loan_token_usd", market_params.get("loan_token_usd"))
    if supplied_price is not None and not is_weth:
        try:
            parsed_price = Decimal(str(supplied_price))
        except ArithmeticError as exc:
            raise ValueError("opportunity loan_token_usd is invalid") from exc
        if not parsed_price.is_finite() or parsed_price != loan_token_usd:
            raise ValueError("opportunity loan_token_usd does not match configuration")
    if gas_limit <= 0 or max_fee_per_gas <= 0 or expected_l1_fee_wei < 0:
        raise ValueError("gas inputs must be positive and L1 fee nonnegative")
    eth_usd_decimal = Decimal(str(eth_usd))
    probability = Decimal(str(revert_probability))
    if not eth_usd_decimal.is_finite() or eth_usd_decimal <= 0 or not Decimal(0) <= probability <= Decimal(1):
        raise ValueError("price inputs must be positive and revert_probability in [0, 1]")
    if not 1 <= loan_token_decimals <= 36:
        raise ValueError("loan_token_decimals must be in [1, 36]")
    gas_eth = Decimal(gas_limit * max_fee_per_gas + expected_l1_fee_wei) / Decimal(10**18)
    unit = Decimal(10**loan_token_decimals)
    gas_cost_usd = gas_eth * eth_usd_decimal
    risk_tokens = Decimal(3) * gas_cost_usd * (Decimal(1) + probability) / loan_token_usd
    five_dollars_tokens = Decimal(5) / loan_token_usd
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
                 environ: dict[str, str] | None = None, reviewed_after_three: bool = False,
                 crash_tier_ack: str | None = None, config_path: Path | None = None):
        self.config = config
        self.config_path = Path(config_path) if config_path else None
        self.crash_tier_ack = (str(crash_tier_ack).strip() or None) if crash_tier_ack else None
        if self.crash_tier_ack and config.get("s1_mode") is not True:
            raise SenderError("crash-tier acknowledgment is valid only in S1 mode")
        legacy_price_keys = {"eth_per_loan_token", "loan_token_decimals"} & set(config)
        if legacy_price_keys:
            raise SenderError("obsolete single-token price config keys are forbidden: " + ", ".join(sorted(legacy_price_keys)))
        self.environ = os.environ if environ is None else environ
        self.live_approval = live_approval
        self.reviewed_after_three = reviewed_after_three
        self.s1_mode = bool(config.get("s1_mode", False))
        if self.s1_mode and any(any(word in str(key).lower() for word in ("bid", "priority", "tip"))
                                and str(key).lower() not in S1_BID_CAP_SAFE_KEYS for key in config):
            raise SenderError("S1 bid-cap override configuration is forbidden")
        forbidden_tier_keys = {"crash_tier_repay_usd", "crash_tier_min_profit_usd",
            "crash_tier_min_profit_gas_multiple", "crash_tier_depth_multiple",
            "crash_tier_attempt_limit",
            "crash_tier_attempt_window_s", "crash_tier_revert_limit",
            "crash_tier_cooldown_s"}
        gas_cap_config_maxima = {
            "daily_gas_limit_usd": NORMAL_DAILY_GAS_CAP_USD,
            "normal_daily_gas_limit_usd": NORMAL_DAILY_GAS_CAP_USD,
            "crash_tier_daily_gas_limit_usd": CRASH_TIER_DAILY_GAS_CAP_USD,
            "daily_gas_total_limit_usd": TOTAL_DAILY_GAS_CAP_USD,
        }
        def raises_crash_tier_limit(key:Any)->bool:
            normalized=str(key).lower().replace("-","_")
            if normalized in gas_cap_config_maxima:
                try:
                    value=float(config[key])
                    return not math.isfinite(value) or value < 0 or value > gas_cap_config_maxima[normalized]
                except (TypeError,ValueError):
                    return True
            if normalized in forbidden_tier_keys or "crash_tier_" in normalized:
                return True
            if "crash" in normalized and any(word in normalized for word in
                    ("cap","limit","repay","profit","depth","attempt","cooldown","revert","frequency")):
                return True
            if "daily" in normalized and "gas" in normalized and any(word in normalized for word in ("cap","limit")):
                return True
            return False
        if self.s1_mode and any(raises_crash_tier_limit(key) for key in config):
            raise SenderError("S1 crash-tier parameter override configuration is forbidden")
        self.s1_live = self.s1_mode and config.get("live", False) is True
        self.s1_connection_gate = SerializedEndpointGate()
        self.endpoints = list(config["rpc_endpoints"])
        self.chain_id = int(config["chain_id"])
        self.work_dir = Path(config["work_dir"]).expanduser()
        self.crash_gate = MorphoCrashGate(
            Path(config.get("morpho_crash_state_file", self.work_dir / "morpho_crash_state.json")),
            Path(config.get("morpho_crash_events_file", self.work_dir / "morpho_crash_events.jsonl")),
            notifier=t2_notify_cgen)
        self.key_path = Path(config["key_path"]).expanduser()
        self.stop_file = self.work_dir / "SEND_STOP"
        self.breaker_file = self.work_dir / "circuit_breaker.json"
        self.fees_file = self.work_dir / "fees.jsonl"
        self.events_file = self.work_dir / "events.jsonl"
        self.results_file = self.work_dir / "results.jsonl"
        self.dedup_file = self.work_dir / "dedup.jsonl"
        self.attempts_file = self.work_dir / "attempts.jsonl"
        self.crash_tier_ledger_file = self.work_dir / "crash_tier_ledger.jsonl"
        self.s1_state_file = self.work_dir / "s1_state.json"
        self.opening_balances_file = self.work_dir / "opening_balances.json"
        self.s0_reference_cache: dict[str,dict[str,Any]] = {}
        self.account = None
        self.revert_streak = 0
        self.cache_lock = threading.RLock()
        self.submit_lock = threading.Lock()
        self.cache: dict[str, Any] = {}
        self.signal_base_fee_seq = 0
        self.reserved_budget_usd = 0.0
        self.reserved_crash_budget_usd = 0.0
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
        if local and not self.s1_live:
            return
        if self.s1_mode:
            try:
                validate_live_config(self.config,self.live_approval,socket.gethostname())
            except S1GateError as exc:
                raise SenderError(str(exc)) from exc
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
        if self.s1_live:
            try: check_live_stop(self.config.get("live_stop_file","~/base/secrets/LIVE_STOP_BASE"))
            except S1GateError as exc: raise SenderError(str(exc)) from exc
        if self.breaker_file.exists():
            raise CircuitBreaker("circuit breaker is latched; manual review required")

    def s1_cumulative_net(self)->float:
        if not self.results_file.exists():return 0.0
        total=0.0
        with self.results_file.open(encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():continue
                row=json.loads(line)
                if "net_pnl_usd" not in row:
                    raise CircuitBreaker("S1 historical net PnL is unknown; manual reconciliation required")
                total+=float(row["net_pnl_usd"])
        return total

    def s1_daily_attempts(self)->int:
        if not self.attempts_file.exists():return 0
        with self.attempts_file.open(encoding="utf-8") as stream:
            rows=[json.loads(line) for line in stream if line.strip()]
        early={r.get("tx_hash") for r in rows if r.get("kind")=="outcome" and r.get("early_health_check_revert")}
        return sum(1 for r in rows if r.get("utc_day")==today_utc() and r.get("kind","attempt")=="attempt" and r.get("tx_hash") not in early)

    def crash_tier_rows(self)->list[dict[str,Any]]:
        if not self.crash_tier_ledger_file.exists():return []
        rows=[]
        with self.crash_tier_ledger_file.open(encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():continue
                row=json.loads(line)
                if row.get("tier")!="crash":raise CircuitBreaker("crash-tier ledger contains an invalid tier")
                rows.append(row)
        return rows

    def crash_tier_daily_gas(self,day:str|None=None)->float:
        day=day or today_utc()
        ledger_total=sum(float(row.get("gas_cost_usd",0)) for row in self.crash_tier_rows()
                         if row.get("kind")=="settlement" and row.get("utc_day")==day)
        fee_total=0.0
        if self.fees_file.exists():
            for line in self.fees_file.read_text(encoding="utf-8").splitlines():
                if not line.strip():continue
                row=json.loads(line)
                if row.get("utc_day")==day and row.get("tier")=="crash":
                    fee_total+=float(row.get("cost_usd",0))
        if abs(ledger_total-fee_total)>1e-6:
            raise CircuitBreaker("crash-tier gas ledger does not match fee ledger")
        return ledger_total

    def crash_tier_recent_attempts(self,now:float|None=None)->list[float]:
        now=time.time() if now is None else float(now)
        return [float(row["timestamp"]) for row in self.crash_tier_rows()
                if row.get("kind")=="attempt" and float(row.get("timestamp",0))>0
                and 0<=now-float(row["timestamp"])<600]

    def reconcile_crash_window(self,window_id:str,script_path:Path|None=None)->dict[str,Any]:
        """Reconcile the just-exited crash window and report its result."""
        reconcile_script=script_path or Path(__file__).resolve().with_name("reconcile_daily.py")
        config_path=self.config_path
        if config_path is None:
            config_path=self.work_dir/"crash-tier-reconcile-config.json"
            config_path.parent.mkdir(parents=True,exist_ok=True)
            config_path.write_text(json.dumps(self.config,sort_keys=True)+"\n",encoding="utf-8")
        completed=subprocess.run([os.environ.get("C112_PYTHON",sys.executable),str(reconcile_script),
            "--config",str(config_path),"--work-dir",str(self.work_dir),"--window",window_id],
            capture_output=True,text=True,check=False)
        message=(f"[DONE] 崩盘窗口 {window_id} 对账完成" if completed.returncode==0 else
                 f"[BLOCKED] 崩盘窗口 {window_id} 对账失败 (rc={completed.returncode})")
        self.event("crash_tier_reconcile",window_id=window_id,returncode=completed.returncode,
                   output=completed.stdout.strip()[:500])
        t2_notify_cgen(message)
        if completed.returncode!=0:
            return {"status":"FAIL","returncode":completed.returncode,"stderr":completed.stderr[-500:]}
        try:return json.loads(completed.stdout.strip())
        except json.JSONDecodeError:return {"status":"FAIL","reason":"reconcile output is invalid JSON"}

    def s1_total_attempts(self)->int:
        if not self.attempts_file.exists():return 0
        rows=[json.loads(line) for line in self.attempts_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        early={r.get("tx_hash") for r in rows if r.get("kind")=="outcome" and r.get("early_health_check_revert")}
        return sum(1 for r in rows if r.get("kind","attempt")=="attempt" and r.get("tx_hash") not in early)

    def s1_early_revert_count(self, utc_day: str | None = None)->int:
        if not self.attempts_file.exists():return 0
        with self.attempts_file.open(encoding="utf-8") as stream:
            count = 0
            for line in stream:
                if not line.strip():continue
                row=json.loads(line)
                if row.get("kind")=="outcome" and row.get("early_health_check_revert") and (
                        utc_day is None or row.get("utc_day")==utc_day):
                    count += 1
            return count

    def s1_validate_attempt(self,opportunity:dict[str,Any],gas_limit:int,base_fee:int)->int:
        try:
            eth_usd=self.current_eth_usd()
            # These global stops outrank crash-tier state and opportunity filters.
            check_s1_balance(int(self.cache["balance"]),eth_usd)
            cumulative_net=self.s1_cumulative_net()
            try:
                check_net_loss(cumulative_net)
            except S1GateError as exc:
                self.breaker_file.parent.mkdir(parents=True,exist_ok=True)
                breaker={"reason":str(exc),"cumulative_net_usd":cumulative_net,"utc_ns":time.time_ns()}
                self.breaker_file.write_text(json.dumps(breaker,sort_keys=True)+"\n",encoding="utf-8")
                self.event("circuit_breaker",reason=str(exc),cumulative_net_usd=cumulative_net)
                raise CircuitBreaker(str(exc)) from exc
            if self.cache.get("morpho_crash_monitor_ok") is not True:
                raise S1GateError("Morpho crash monitor is unavailable; S1 fail closed")
            tier="crash" if self.crash_tier_ack else "normal"
            self.crash_gate.require_s1_allowed(gas_limit,tier=tier)
            validate_s1_opportunity(opportunity,self.config.get("borrow_token_addresses",[]),tier=tier)
            if tier=="crash":
                check_crash_tier_frequency(self.crash_tier_recent_attempts(),time.time())
            attempts=self.s1_daily_attempts()
            check_daily_attempts(attempts)
            check_human_review(self.s1_total_attempts(),self.reviewed_after_three)
            if self.s1_state_file.exists():
                state=json.loads(self.s1_state_file.read_text(encoding="utf-8"))
                check_runtime_window(float(state["started_utc"]))
            else:
                self.s1_state_file.parent.mkdir(parents=True,exist_ok=True)
                self.s1_state_file.write_text(json.dumps({"started_utc":time.time(),"started_at":datetime.now(timezone.utc).isoformat()})+"\n")
            priority,_=calculate_s1_priority_fee(
                float(opportunity["est_profit_usd"]),gas_limit,base_fee,eth_usd,
                int(self.config.get("expected_l1_fee_wei",0)),int(self.config.get("priority_cap_wei",2**256-1)))
            return priority
        except (S1GateError,KeyError,ValueError) as exc:
            raise SenderError(str(exc)) from exc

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
            if self.config.get("anvil_rehearsal") is True:
                if self.s1_live:
                    return self.s1_connection_gate.call(lambda: rpc(endpoint,method,params,timeout=600))
                return rpc(endpoint, method, params, timeout=600)
            if self.s1_live:
                return self.s1_connection_gate.call(lambda: rpc(endpoint,method,params))
            return rpc(endpoint, method, params)
        except S1GateError as exc:
            self.event("connection_gate_stop",method=method,reason=str(exc))
            raise SenderError(str(exc)) from exc
        except urllib.error.HTTPError as exc:
            self.event("http_error", method=method, status_code=exc.code, endpoint_index=self.endpoints.index(endpoint))
            raise SenderError(f"HTTP {exc.code} from RPC") from exc

    def check_chain(self) -> None:
        for endpoint in self.endpoints:
            actual = int(self.endpoint_rpc(endpoint, "eth_chainId", []), 16)
            if actual != self.chain_id:
                raise SenderError(f"configured chain id {self.chain_id} does not match RPC chain id {actual}")

    def current_eth_usd(self) -> float:
        value = self.cache.get("eth_usd") if self.s1_live else self.config.get("eth_usd")
        try:
            result = float(value)
        except (TypeError, ValueError) as exc:
            raise SenderError("ETH/USD price is unavailable") from exc
        if not math.isfinite(result) or result <= 0:
            raise SenderError("ETH/USD price is unavailable")
        return result

    def read_verified_eth_usd(self, endpoint: str) -> float:
        feed = self.config.get("eth_usd_feed_address")
        if not feed:
            raise SenderError("eth_usd_feed_address is required for S1")
        try:
            feed = to_checksum_address(feed)
            decimals = int(self.config.get("eth_usd_feed_decimals", 8))
        except Exception as exc:
            raise SenderError("ETH/USD feed configuration is invalid") from exc
        if not 0 <= decimals <= 36:
            raise SenderError("ETH/USD feed decimals must be in [0, 36]")
        raw = self.endpoint_rpc(endpoint, "eth_call", [{"to": feed, "data": ETH_USD_FEED_SELECTOR}, "latest"])
        if not isinstance(raw, str) or not raw.startswith("0x"):
            raise SenderError("Chainlink latestRoundData returned malformed data")
        try:
            payload = bytes.fromhex(raw[2:])
            if len(payload) < 160:
                raise ValueError("short tuple")
            answer = int.from_bytes(payload[32:64], "big", signed=True)
            updated_at = int.from_bytes(payload[96:128], "big")
            live_price = answer / (10 ** decimals)
            configured = float(self.config["eth_usd"])
            for address, price in self.config.get("loan_token_usd_by_address", {}).items():
                if _normalized_address(address) == BASE_WETH:
                    configured = float(price)
                    break
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            raise SenderError("Chainlink ETH/USD response or configured reference is invalid") from exc
        now = int(time.time())
        if answer <= 0 or updated_at <= 0 or updated_at > now or now - updated_at > ETH_USD_MAX_AGE_S:
            raise SenderError("Chainlink ETH/USD observation is stale or invalid")
        if not math.isfinite(live_price) or not math.isfinite(configured) or configured <= 0:
            raise SenderError("Chainlink ETH/USD price is invalid")
        deviation = abs(live_price - configured) / configured
        if deviation > ETH_USD_MAX_DEVIATION:
            raise SenderError(f"Chainlink ETH/USD deviates from config by {deviation:.4%} (>5%)")
        return live_price

    def latch_eth_usd_stop(self, reason: str) -> None:
        with self.cache_lock:
            self.cache["eth_usd_guard_ok"] = False
        payload = {"reason": "Chainlink ETH/USD guard failed", "detail": reason[:200],
                   "utc_ns": time.time_ns()}
        self.breaker_file.parent.mkdir(parents=True, exist_ok=True)
        self.breaker_file.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
        self.event("eth_usd_guard_stop", reason=reason[:200])

    def refresh_cache(self) -> dict[str, Any]:
        """Refresh chain state off the opportunity path; callers may run this in a worker."""
        if self.account is None:
            raise SenderError("account must be loaded before cache refresh")
        endpoint = self.endpoints[0]
        eth_usd = float(self.config.get("eth_usd", 0))
        if self.s1_live:
            try:
                eth_usd = self.read_verified_eth_usd(endpoint)
            except Exception as exc:
                self.latch_eth_usd_stop(f"{type(exc).__name__}: {exc}")
                raise CircuitBreaker("Chainlink ETH/USD validation failed; sender stopped") from exc
        nonce = int(self.endpoint_rpc(endpoint, "eth_getTransactionCount",
                                      [self.account.address, "pending"]), 16)
        balance = int(self.endpoint_rpc(endpoint, "eth_getBalance", [self.account.address, "latest"]), 16)
        block = self.endpoint_rpc(endpoint, "eth_getBlockByNumber", ["latest", False])
        base_fee = int(block["baseFeePerGas"], 16)
        if self.s1_live:
            try:
                raw_head = block.get("number")
                if raw_head is None:raw_head = self.endpoint_rpc(endpoint, "eth_blockNumber", [])
                head = int(raw_head, 16)
                previous = self.crash_gate.last_scanned_block
                from_block = max(0, head - 30) if previous <= 0 else previous + 1
                if from_block <= head:
                    logs = self.endpoint_rpc(endpoint, "eth_getLogs", [{"address": MORPHO_BLUE_ADDRESS,
                        "topics": [LIQUIDATE_TOPIC], "fromBlock": hex(from_block), "toBlock": hex(head)}])
                    before_tier=self.crash_gate.tier_status()
                    self.crash_gate.ingest(logs if isinstance(logs, list) else [])
                    after_tier=self.crash_gate.tier_status()
                    if before_tier["crash_tier"] in {"armed","active"} and after_tier["crash_tier"] in {"off","cooling"}:
                        self.reconcile_crash_window(str(before_tier.get("window_id") or "unknown"))
                else:
                    before_tier=self.crash_gate.tier_status()
                    self.crash_gate.ingest([])
                    after_tier=self.crash_gate.tier_status()
                    if before_tier["crash_tier"] in {"armed","active"} and after_tier["crash_tier"] in {"off","cooling"}:
                        self.reconcile_crash_window(str(before_tier.get("window_id") or "unknown"))
                self.crash_gate.set_last_scanned_block(head)
                with self.cache_lock:self.cache["morpho_crash_monitor_ok"] = True
            except Exception as exc:
                with self.cache_lock:self.cache["morpho_crash_monitor_ok"] = False
                self.event("morpho_crash_monitor_error", error_type=type(exc).__name__)
        today, _ = self.read_fees(eth_usd)
        if self.s1_live:
            ledger=Path(self.config.get("s0_ledger_path","~/base/c112/s0/continuous_signed.jsonl")).expanduser()
            refs={}
            if ledger.is_file():
                with ledger.open(encoding="utf-8") as stream:
                    for line in stream:
                        if line.strip():
                            row=json.loads(line);refs[str(row.get("event_id",""))]=row
            self.s0_reference_cache=refs
        with self.cache_lock:
            self.cache["nonce"] = max(nonce, int(self.cache.get("nonce", nonce)))
            self.cache["balance"] = balance
            if self.signal_base_fee_seq == 0:
                self.cache["base_fee"] = base_fee
            self.cache["today_cost_usd"] = today
            self.cache["eth_usd"] = eth_usd
            self.cache["eth_usd_guard_ok"] = True
            self.cache["refreshed_mono_ns"] = time.monotonic_ns()
        if self.s1_live:
            day=today_utc(); path=self.work_dir/f"opening_balances-{day}.json"
            if not path.exists():
                tokens={}
                for token in self.config.get("loan_token_addresses",[]):
                    for who in (self.account.address,self.config["contract_address"]):
                        call={"to":token,"data":"0x70a08231"+"0"*24+who.lower().removeprefix("0x")}
                        tokens.setdefault(who,{})[token]=str(int(self.endpoint_rpc(endpoint,"eth_call",[call,"latest"]),16))
                snapshot={"utc_day":day,"wallet":self.account.address,"wallet_eth_wei":str(balance),
                    "contract":self.config["contract_address"],"token_balances_raw":tokens,"captured_utc":datetime.now(timezone.utc).isoformat()}
                path.write_text(json.dumps(snapshot,sort_keys=True)+"\n")
                self.opening_balances_file=path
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

    def read_fees(self, eth_usd: float | None = None) -> tuple[float, float]:
        today_total = total = 0.0
        price = float(eth_usd if eth_usd is not None else self.config["eth_usd"])
        if not self.fees_file.exists():
            return today_total, total
        with self.fees_file.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                cost = float(row["cost_usd"]) if row.get("cost_usd") is not None else (
                    int(row["total_fee_wei"]) / 1e18 * price)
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
        if self.s1_live:
            # A timed-out/failed send has ambiguous inclusion: never fan out or retry it.
            return str(self.endpoint_rpc(self.endpoints[0],"eth_sendRawTransaction",[signed_raw]))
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
        if self.s1_live and self.crash_tier_ack:
            try:
                opportunity=truncate_crash_tier_opportunity(opportunity)
            except S1GateError as exc:
                self.event("opportunity_skipped",reason="crash_tier_depth_or_amount",detail=str(exc))
                return None
            if opportunity["crash_tier_repay_factor"]<1:
                self.event("crash_tier_repay_truncated",original_repay_usd=opportunity["crash_tier_original_repay_usd"],
                    repay_usd=opportunity["repay_usd"],route_depth_usd=opportunity["route_depth_usd"],
                    repay_factor=opportunity["crash_tier_repay_factor"],seized_assets=opportunity["seized_assets"])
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
        s0_event_id=f"{signal_block}:{mid}:{borrower}"
        s0_reference=self.s0_reference_cache.get(s0_event_id) if self.s1_live else None
        if self.s1_live and not s0_reference:
            raise SenderError("matching S0 shadow-signature reference is required before S1 send")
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

        if self.s1_live:
            priority=self.s1_validate_attempt(opportunity,gas_limit,base_fee)
        else:
            priority = self.priority_fee(opportunity, gas_limit)
        max_fee = 2 * base_fee + priority
        estimated_fee_wei = gas_limit * max_fee + (int(self.config.get("expected_l1_fee_wei",0)) if self.s1_live else 0)
        eth_usd = self.current_eth_usd()
        estimated_usd = estimated_fee_wei / 1e18 * eth_usd
        if self.s1_live:
            crash_tier=bool(self.crash_tier_ack)
            crash_spent=self.crash_tier_daily_gas()
            normal_spent=max(0.0,today-crash_spent)
            try:
                check_daily_gas(today,self.reserved_budget_usd,estimated_usd,
                                TOTAL_DAILY_GAS_CAP_USD,"S1 combined")
                if crash_tier:
                    check_daily_gas(crash_spent,self.reserved_crash_budget_usd,estimated_usd,
                                    CRASH_TIER_DAILY_GAS_CAP_USD,"Crash-tier")
                else:
                    normal_reserved=max(0.0,self.reserved_budget_usd-self.reserved_crash_budget_usd)
                    check_daily_gas(normal_spent,normal_reserved,estimated_usd,
                                    NORMAL_DAILY_GAS_CAP_USD,"S1 normal-tier")
            except S1GateError as exc:raise SenderError(str(exc)) from exc
        else:
            daily_cap=float(self.config["daily_gas_limit_usd"])
            if today+self.reserved_budget_usd+estimated_usd>daily_cap:
                raise SenderError("daily gas cap would be exceeded")
        min_balance = int(self.config.get("min_balance_wei", 0))
        if balance < min_balance + estimated_fee_wei:
            raise SenderError("wallet balance is below configured floor plus estimated gas")

        loan_token_address = str(opportunity["market_params"]["loan_token"]).lower()
        configured_decimals = next((v for k, v in self.config.get("loan_token_decimals_by_address", {}).items()
                                    if str(k).lower() == loan_token_address), None)
        loan_decimals = opportunity.get("loan_token_decimals",
            opportunity.get("market_params", {}).get("loan_token_decimals", configured_decimals))
        if self.s1_live and loan_decimals is None:
            raise SenderError("loan token decimals are unavailable")
        if self.s1_live and self.crash_tier_ack:
            symbol=str(opportunity["market_params"].get("loan_token_symbol","")).lower()
            if configured_decimals is None or int(loan_decimals)!=int(configured_decimals):
                raise SenderError("crash-tier loan token decimals do not match the configured token")
            if symbol=="weth":
                if loan_token_address!=BASE_WETH:
                    raise SenderError("WETH loan token address is not canonical Base WETH")
                loan_price=float(self.cache.get("eth_usd",0))
            else:
                loan_price=next((float(price) for address,price in self.config.get("loan_token_usd_by_address",{}).items()
                                 if str(address).lower()==loan_token_address),0.0)
                if float(opportunity.get("loan_token_usd",0))!=loan_price:
                    raise SenderError("opportunity loan_token_usd does not match configuration")
            min_profit=calculate_crash_tier_min_profit(gas_limit,max_fee,eth_usd,loan_price,
                int(loan_decimals),int(self.config.get("expected_l1_fee_wei",0)))
        else:
            min_profit = calculate_min_profit(
                gas_limit, max_fee, eth_usd, opportunity,
                self.config.get("loan_token_decimals_by_address", {}),
                self.config.get("loan_token_usd_by_address", {}),
                self.config.get("borrow_token_addresses", []),
                float(self.config.get("revert_probability", 0.5)),
                int(self.config.get("expected_l1_fee_wei", 0)),
                self.cache.get("eth_usd") if self.s1_live and self.cache.get("eth_usd_guard_ok") is True else None)
        if self.s1_live and self.crash_tier_ack:
            required_profit_usd=min_profit/(10**int(loan_decimals))*loan_price
            expected_profit_usd=float(opportunity["est_profit_usd"])
            if expected_profit_usd+1e-9<required_profit_usd:
                self.event("opportunity_skipped",reason="crash_tier_min_profit_unreachable",
                    expected_profit_usd=expected_profit_usd,required_profit_usd=required_profit_usd,
                    repay_usd=opportunity["repay_usd"],route_depth_usd=opportunity["route_depth_usd"])
                return None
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
            if self.s1_live and self.crash_tier_ack:
                self.reserved_crash_budget_usd += estimated_usd
            self.reserved_balance_wei += estimated_fee_wei
            self.dedup_cache[dedup_key] = signal_block
        self.check_stops()
        if self.s1_live:
            self._append(self.attempts_file,{"kind":"attempt","utc_day":today_utc(),"tx_hash":expected_hash,"market_id":mid,
                         "borrower":borrower,"signal_block":signal_block})
            if self.crash_tier_ack:
                self._append(self.crash_tier_ledger_file,{"kind":"attempt","tier":"crash",
                    "window_id":self.crash_tier_ack,"timestamp":time.time(),"utc_day":today_utc(),
                    "tx_hash":expected_hash,"market_id":mid,"borrower":borrower})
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
                "s1_loan_token_usd":(self.current_eth_usd() if str(opportunity["market_params"].get("loan_token_symbol", "")).lower()=="weth" else float(opportunity["loan_token_usd"])) if self.s1_live else None,
                "loan_token":loan_token_address if self.s1_live else None,
                "s0_reference":s0_reference,
                "s1_loan_token_decimals":int(loan_decimals) if self.s1_live else None,
                "crash_tier_window_id":self.crash_tier_ack if self.s1_live else None,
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
        required = ("status", "gasUsed", "blockNumber", "transactionIndex")
        missing = [field for field in required if field not in receipt]
        if missing:
            reason = "receipt missing required fields: " + ", ".join(missing)
            self.breaker_file.parent.mkdir(parents=True, exist_ok=True)
            self.breaker_file.write_text(json.dumps({"reason": reason, "tx_hash": tx_hash,
                "missing_fields": missing, "utc_ns": time.time_ns()}, sort_keys=True) + "\n", encoding="utf-8")
            self.event("receipt_missing_field", tx_hash=tx_hash, missing_fields=missing)
            raise CircuitBreaker(reason)
        try:
            status = int(receipt["status"], 16) if isinstance(receipt["status"], str) else int(receipt["status"])
            gas_used = int(receipt["gasUsed"], 16) if isinstance(receipt["gasUsed"], str) else int(receipt["gasUsed"])
            block_number = int(receipt["blockNumber"], 16) if isinstance(receipt["blockNumber"], str) else int(receipt["blockNumber"])
            tx_index = int(receipt["transactionIndex"], 16) if isinstance(receipt["transactionIndex"], str) else int(receipt["transactionIndex"])
        except (TypeError, ValueError) as exc:
            self.event("receipt_invalid_field", tx_hash=tx_hash)
            self.breaker_file.parent.mkdir(parents=True, exist_ok=True)
            self.breaker_file.write_text(json.dumps({"reason":"receipt has malformed required fields",
                "tx_hash":tx_hash,"utc_ns":time.time_ns()}, sort_keys=True) + "\n", encoding="utf-8")
            raise CircuitBreaker("receipt has malformed required fields") from exc
        if status not in (0, 1) or min(gas_used, block_number, tx_index) < 0:
            self.event("receipt_invalid_field", tx_hash=tx_hash)
            self.breaker_file.parent.mkdir(parents=True, exist_ok=True)
            self.breaker_file.write_text(json.dumps({"reason":"receipt has invalid required fields",
                "tx_hash":tx_hash,"utc_ns":time.time_ns()}, sort_keys=True) + "\n", encoding="utf-8")
            raise CircuitBreaker("receipt has invalid required fields")
        effective = int(receipt.get("effectiveGasPrice", hex(submission["base_fee"])), 16)
        l1_fee = int(receipt.get("l1Fee", "0x0"), 16)
        total_fee = gas_used * effective + l1_fee
        settlement_eth_usd = self.current_eth_usd()
        fee_row = {"utc_day": today_utc(), "tx_hash": tx_hash, "gas_used": gas_used,
                   "total_fee_wei": str(total_fee), "cost_usd": total_fee / 1e18 * settlement_eth_usd}
        if submission.get("crash_tier_window_id"):
            fee_row.update({"tier":"crash","crash_tier_window_id":submission["crash_tier_window_id"]})
        self._append(self.fees_file, fee_row)
        early_health_revert = is_early_health_revert({**receipt, "status": status})
        if self.s1_live:
            self._append(self.attempts_file,{"kind":"outcome","utc_day":today_utc(),"tx_hash":tx_hash,
                "early_health_check_revert":early_health_revert,"gas_used":gas_used,"status":status})
            if early_health_revert:
                self.event("early_health_check_revert", tx_hash=tx_hash, gas_used=gas_used,
                           daily_count=self.s1_early_revert_count(today_utc()),
                           total_count=self.s1_early_revert_count())
        realized_profit_usd=0.0 if status==0 else None
        if self.s1_live and status==1:
            realized_profit_usd=realized_profit_from_receipt(receipt,self.config["contract_address"],
                submission["s1_loan_token_decimals"],submission["s1_loan_token_usd"])
        net_pnl_usd=(realized_profit_usd-fee_row["cost_usd"]) if realized_profit_usd is not None else None
        row = {"tx_hash": tx_hash, "status": status, "block": block_number,
               "tx_index": tx_index, "gas_used": gas_used,
               "l1_fee_wei": l1_fee, "total_fee_wei": total_fee, "market_id": submission["market_id"],
               "borrower": submission["borrower"], "signal_block": submission["signal_block"],
               "signal_fb_index": submission["signal_fb_index"],
               "loan_token":submission.get("loan_token"),
               "s0_reference":submission.get("s0_reference"),
               "crash_tier_window_id":submission.get("crash_tier_window_id"),
               "early_health_check_revert":early_health_revert,
               "opp_to_send_ms": submission["opp_to_send_ms"],"utc_day":today_utc(),
               "receipt":receipt}
        if self.s1_live:
            row.update({"realized_profit_usd":realized_profit_usd,"net_pnl_usd":net_pnl_usd,
                        "pnl_known":net_pnl_usd is not None,"gas_cost_usd":fee_row["cost_usd"]})
        self._append(self.results_file, row)
        if self.s1_live and net_pnl_usd is None:
            self.breaker_file.write_text(json.dumps({"reason":"successful S1 receipt missing Liquidated profit event",
                "tx_hash":tx_hash,"utc_ns":time.time_ns()},indent=2)+"\n")
            raise CircuitBreaker("S1 realized profit is unknown; sender stopped")
        crash_window=submission.get("crash_tier_window_id")
        if self.s1_live and crash_window:
            self._append(self.crash_tier_ledger_file,{"kind":"settlement","tier":"crash",
                "window_id":crash_window,"utc_day":row["utc_day"],"tx_hash":tx_hash,"status":status,
                "realized_profit_usd":realized_profit_usd,"gas_cost_usd":fee_row["cost_usd"],
                "net_pnl_usd":net_pnl_usd,"gas_used":gas_used,"total_fee_wei":str(total_fee),"block":block_number})
            cooling=self.crash_gate.record_crash_tier_result(status=status,net_pnl_usd=net_pnl_usd,
                tx_hash=tx_hash,gas_cost_usd=fee_row["cost_usd"])
            if cooling:self.reconcile_crash_window(str(crash_window))
        with self.cache_lock:
            self.reserved_budget_usd = max(0.0, self.reserved_budget_usd - submission["estimated_usd"])
            if crash_window:
                self.reserved_crash_budget_usd=max(0.0,self.reserved_crash_budget_usd-submission["estimated_usd"])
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
        if self.crash_tier_ack:
            self.crash_gate.arm_crash_tier(self.crash_tier_ack,user_ack=True)
        self.load_key()
        self.check_chain()
        self.load_dedup_cache()
        self.refresh_cache()
        self.start_prefetch(float(self.config.get("prefetch_interval_s", 0.5)))
        rows = []
        try:
            for opportunity in opportunities:
                self.check_stops()
                if self.s1_live:
                    rows.append(self.process_one(opportunity))
                    # Human checkpoint is intentionally after receipt/PnL is recorded.
                    if self.s1_total_attempts() >= 3 and not self.reviewed_after_three:
                        raise SenderError("manual evaluation required after first 3 attempts")
                    if self.s1_total_attempts() >= 10:
                        raise SenderError("10-attempt evaluation checkpoint reached; manual review required")
                else:
                    submission = self.submit_fast(opportunity)
                    if submission is not None:
                        rows.append(self.settle_receipt(submission))
        finally:
            self.stop_prefetch()
        rows=[row for row in rows if row is not None]
        summary = {"processed": len(rows), "successes": sum(row["status"] == 1 for row in rows),
                   "reverts": sum(row["status"] == 0 for row in rows)}
        if self.s1_live:
            summary["early_health_reverts_today"] = self.s1_early_revert_count(today_utc())
            summary["crash_tier"] = self.crash_gate.tier_status()
        (self.work_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        return summary


def read_opportunities(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--opportunities", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--i-have-live-gate-approval", action="store_true")
    mode.add_argument("--smoke", action="store_true")
    parser.add_argument("--stop-before-sign", action="store_true")
    parser.add_argument("--rpc-endpoint", action="append", choices=[
        "https://base-rpc.publicnode.com", "https://base.drpc.org"],
        help="free read-only Base RPC endpoint; may be repeated in priority order")
    parser.add_argument("--approved-registry", type=Path,
        help="read-only fixed snapshot containing the approved 30-market list")
    parser.add_argument("--hot-wallet", help="public expected owner address; never a key or secret")
    parser.add_argument("--i-reviewed-after-three", action="store_true")
    tier_action=parser.add_mutually_exclusive_group()
    tier_action.add_argument("--crash-tier-ack", help="user acknowledgment window ID for a P7-locked crash tier")
    tier_action.add_argument("--revoke-crash-tier", help="user revocation window ID; relatch P7 and reconcile")
    args = parser.parse_args()
    if args.stop_before_sign and not args.smoke:
        parser.error("--stop-before-sign requires --smoke")
    if args.smoke and not args.stop_before_sign:
        parser.error("--smoke requires --stop-before-sign; this command will never enter the signing path")
    try:
        if args.smoke:
            if args.opportunities is None:
                parser.error("--opportunities is required with --smoke")
            result = smoke_stop_before_sign(args.config, args.opportunities,
                rpc_endpoints=args.rpc_endpoint, approved_registry_path=args.approved_registry,
                hot_wallet=args.hot_wallet)
            print(json.dumps(result, sort_keys=True))
            return 0 if result.get("status") == "PASS" else 2
        config = json.loads(args.config.read_text(encoding="utf-8"))
        if args.revoke_crash_tier:
            if config.get("s1_mode") is not True:
                raise SenderError("crash-tier revocation is valid only in S1 mode")
            gate=MorphoCrashGate(Path(config.get("morpho_crash_state_file",
                Path(config.get("work_dir","~/base/c112-s1")).expanduser()/"morpho_crash_state.json")),
                Path(config.get("morpho_crash_events_file",
                Path(config.get("work_dir","~/base/c112-s1")).expanduser()/"morpho_crash_events.jsonl")),
                notifier=t2_notify_cgen)
            gate.revoke_crash_tier(args.revoke_crash_tier,acknowledged=True)
            runner=Sender(config,crash_tier_ack=None,config_path=args.config)
            result=runner.reconcile_crash_window(args.revoke_crash_tier)
            print(json.dumps({"status":"crash_tier_revoked","window_id":args.revoke_crash_tier,
                              "p7_pause_latched":True,"reconciliation":result},sort_keys=True))
            return 0 if result.get("reconciled") is True else 2
        if args.opportunities is None:
            parser.error("--opportunities is required unless --revoke-crash-tier is used")
        summary = Sender(config, live_approval=args.i_have_live_gate_approval,
                         reviewed_after_three=args.i_reviewed_after_three,
                         crash_tier_ack=args.crash_tier_ack,config_path=args.config).run(read_opportunities(args.opportunities))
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
