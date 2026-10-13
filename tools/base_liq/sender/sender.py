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
import fcntl
import socket
import tempfile
import uuid
import importlib.util
import urllib.parse
import rlp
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
from collateral_policy import (ISSUER_PROXY_ALLOWLIST, pausable_allowed,
                               upgradeable_proxy_allowed)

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
SMOKE_CONFIRMATION_DEPTH = 15
SMOKE_RPC_BUDGET_PROFILE_ID = "S1-SMOKE-EXEC-R5-20261013T1954Z"
SMOKE_RPC_BUDGET_AUTHORIZED_AT = "2026-10-13T19:54:00Z"
SMOKE_RPC_BUDGET_LIMIT = 300
SMOKE_SIGNING_PATH_UPPER_BOUND = 70
SMOKE_SETTLEMENT_RESERVE = 12
SMOKE_RECEIPT_POLL_INTERVAL_S = 2.0
SMOKE_MAX_RECEIPT_POLLS = 15
SMOKE_MAX_CONFIRMATION_POLLS = 16
SMOKE_PREFLIGHT_MAX_PIN_LAG_BLOCKS = 30
SMOKE_SINGLE_USD_CAP = 0.03
SMOKE_TOTAL_USD_CAP = 0.10
SMOKE_REVERT_SELECTOR = "0xddeb79ba"
SMOKE_CONTRACT_ADDRESS = "0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF"
SMOKE_APPROVED_REGISTRY_SHA256 = "588bb46c7e2753fb73f7804b497aa29460f18c0ec52deef4899fde15726c17c6"
SMOKE_RUNTIME_SHA256 = "f27ad9ff1a5a546b954258434dd23aca48752744ed22665f852b12cc89cc0532"
SMOKE_SOURCE_SHA256 = "53123de8e511dd43a8e2feab66eb75e84876699738a415651c8f47f2ea02aaa4"
SMOKE_CREATION_SHA256 = "5a09e654ffa25f5210e229937831b44d0734d843e2832b487b488301546d4629"
SMOKE_DEPLOY_TX = "0xbc26fa6d6d8337ca5ef5162220e5d02167ebcf681a25e4f2bca95d808bff7374"
BASE_GAS_PRICE_ORACLE = "0x420000000000000000000000000000000000000f"
BASE_GPO_L1_FEE_UPPER_BOUND_SELECTOR = "0xf1c7a58b"
_HOST_GUARD_PATH = Path(__file__).resolve().parents[1] / "research" / "host_rpc_guard.py"
_HOST_GUARD_SPEC = importlib.util.spec_from_file_location("c112_host_rpc_guard", _HOST_GUARD_PATH)
if _HOST_GUARD_SPEC is None or _HOST_GUARD_SPEC.loader is None:
    raise RuntimeError("HostRpcGuard module is unavailable")
HOST_RPC_GUARD = importlib.util.module_from_spec(_HOST_GUARD_SPEC)
_HOST_GUARD_SPEC.loader.exec_module(HOST_RPC_GUARD)


def smoke_collateral_policy_allowed(policy: dict[str, Any], collateral_address: object) -> bool:
    """Apply S1's address-scoped shared collateral policy, including issuer identity."""
    if any(policy.get(k) is not v for k, v in (("verified_contract", True),
            ("fee_on_transfer", False), ("rebasing", False), ("transfer_hooks", False))):
        return False
    if policy.get("oracle_type") not in {"chainlink", "morpho_official_adapter", "morpho_chainlink_v2"}:
        return False
    if not upgradeable_proxy_allowed(policy, collateral_address) or not pausable_allowed(policy, collateral_address):
        return False
    allow = ISSUER_PROXY_ALLOWLIST.get(str(collateral_address).lower())
    if allow and policy.get("issuer") != allow.get("issuer"):
        return False
    if (policy.get("upgradeable_proxy") is True or policy.get("pausable_or_blacklist") is True) and not allow:
        return False
    return True


def classify_smoke_preflight(gates: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Classify technical gates independently of approval/sign/broadcast execution stages."""
    statuses = [v.get("status") for key, v in gates.items()
        if key not in {"approval", "signing", "broadcast"} and isinstance(v, dict) and "status" in v]
    complete = bool(statuses) and all(s == "PASS" for s in statuses)
    return {"technical_preflight": "PASS" if complete else "BLOCKED",
            "status": "PREFLIGHT_READ_ONLY_PASS_NOT_ARMED" if complete else "BLOCKED",
            "complete": complete}


def pinned_smoke_transaction_matches(tx: dict[str, Any], pinned: Any) -> bool:
    if not isinstance(pinned, dict):
        return False
    if "transaction" in pinned:
        pinned = pinned["transaction"]
    for key in ("chainId", "nonce", "to", "value", "data", "gas",
                "maxPriorityFeePerGas", "maxFeePerGas"):
        left, right = tx.get(key), pinned.get(key)
        if key in {"to", "data"}:
            if str(left).lower() != str(right).lower():
                return False
        else:
            try:
                if _hex_int(left, key) != _hex_int(right, key):
                    return False
            except SenderError:
                return False
    return True


def bridge_smoke_summary_to_transaction(summary: dict[str, Any]) -> dict[str, Any]:
    """Map named preflight summary fields to the exact unsigned transaction schema."""
    try:
        tx = {"type":2,"chainId":_hex_int(summary["chain_id"],"chain_id"),
            "nonce":_hex_int(summary["nonce"],"nonce"),"to":summary["to"],
            "value":_hex_int(summary["value"],"value"),"data":summary["data"],
            "gas":_hex_int(summary["gas"],"gas"),
            "maxPriorityFeePerGas":_hex_int(summary["tip_wei"],"tip_wei"),
            "maxFeePerGas":_hex_int(summary["max_fee_wei"],"max_fee_wei")}
    except (KeyError, TypeError, ValueError) as exc:
        raise SenderError("smoke summary cannot be bridged to unsigned transaction") from exc
    if not pinned_smoke_transaction_matches(tx, tx):
        raise SenderError("bridged unsigned transaction is malformed")
    return tx


def smoke_round_ledger_allows(attempt_rows: list[dict[str, Any]], round_id: str) -> bool:
    if not round_id or round_id == "S1-SMOKE-CURRENT":
        return False
    prior_rounds = {str(row.get("smoke_round_id")) for row in attempt_rows
                    if row.get("kind") == "attempt" and row.get("smoke_round_id")}
    return not prior_rounds or prior_rounds == {round_id}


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


def smoke_unsigned_type2_envelope_size(tx: dict[str, Any]) -> int:
    """Encode the actual unsigned EIP-1559 envelope; Base GPO adds signature padding."""
    fields = [int(tx["chainId"]), int(tx["nonce"]), int(tx["maxPriorityFeePerGas"]),
        int(tx["maxFeePerGas"]), int(tx["gas"]), bytes.fromhex(tx["to"].removeprefix("0x")),
        int(tx.get("value", 0)), bytes.fromhex(tx["data"].removeprefix("0x")), []]
    return len(b"\x02" + rlp.encode(fields))


def canonical_rpc_alias(endpoint: str) -> str:
    host = urllib.parse.urlparse(endpoint).hostname
    aliases = {"base-rpc.publicnode.com": "publicnode", "base.drpc.org": "drpc"}
    if host not in aliases:
        raise SenderError("RPC endpoint is not in the approved public endpoint map")
    return aliases[host]


def rpc_block_param(params: list[Any]) -> Any:
    for value in params:
        if isinstance(value, dict):
            return {key:value[key] for key in ("fromBlock", "toBlock") if key in value} or "UNKNOWN"
        if isinstance(value, str) and (value == "latest" or value.startswith("0x")):
            return value
    return "UNKNOWN"


def smoke_depth_reached(head: int, receipt_block: int) -> bool:
    return int(head) >= int(receipt_block) + SMOKE_CONFIRMATION_DEPTH


def dispatch_shared_rpc(alias: str, state_path: Path | None = None,
                        min_interval_s: float = 1.0) -> None:
    path = Path(state_path or (Path(tempfile.gettempdir()) / "c112_host_rate_limiter.json"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            state = json.loads(path.read_text()) if path.exists() else {}
            if not isinstance(state, dict):raise SenderError("shared host rate state is invalid")
            for key in ("endpoint_pauses", "last_endpoint_dispatch"):
                if key in state and not isinstance(state[key], dict):
                    raise SenderError("shared host rate state is invalid")
            paused = float(state.get("endpoint_pauses", {}).get(alias, 0.0))-time.time()
            if paused > 0:raise SenderError(f"shared host gate endpoint paused for {paused:.1f}s")
            last_host = float(state.get("last_host_dispatch", 0.0))
            last_endpoint = float(state.get("last_endpoint_dispatch", {}).get(alias, 0.0))
            delay = max(float(min_interval_s)-(time.time()-last_host),
                        float(min_interval_s)-(time.time()-last_endpoint))
            if delay > 0:time.sleep(delay)
            now = time.time()
            state.setdefault("last_endpoint_dispatch", {})[alias] = now
            state["last_host_dispatch"] = now
            tmp = path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as out:
                json.dump(state, out, sort_keys=True);out.flush();os.fsync(out.fileno())
            os.replace(tmp, path)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def pause_shared_rpc_endpoint(alias: str, state_path: Path | None = None,
                              pause_seconds: int = 600) -> None:
    path = Path(state_path or (Path(tempfile.gettempdir()) / "c112_host_rate_limiter.json"))
    with path.with_suffix(".lock").open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            state = json.loads(path.read_text()) if path.exists() else {}
            pauses = state.setdefault("endpoint_pauses", {})
            pauses[alias] = max(float(pauses.get(alias, 0.0)), time.time()+pause_seconds)
            tmp = path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as out:
                json.dump(state, out, sort_keys=True);out.flush();os.fsync(out.fileno())
            os.replace(tmp, path)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def initialize_smoke_rpc_budget(path: Path, profile_id: str,
                                authorized_at: str) -> None:
    """Create the explicitly authorized new round ledger once; never reset it."""
    if profile_id != SMOKE_RPC_BUDGET_PROFILE_ID or authorized_at != SMOKE_RPC_BUDGET_AUTHORIZED_AT:
        raise RuntimeError("budget initialization is bound to the authorized R5 profile and 19:54Z round")
    path = Path(path)
    if "S1-SMOKE-EXEC-R3-20261013T1352Z" in str(path):
        raise RuntimeError("refusing to initialize or write any R3 ledger path")
    path.parent.mkdir(parents=True, exist_ok=True)
    state = {"schema":1,"profile_id":profile_id,"authorized_at":authorized_at,
        "limit":SMOKE_RPC_BUDGET_LIMIT,"used":0,"last_at_monotonic":0.0,
        "reserved_signing":None,"previous_profile":"S1-SMOKE-EXEC-R3-20261013T1352Z; readonly"}
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump(state, out, sort_keys=True); out.write("\n"); out.flush(); os.fsync(out.fileno())


class SmokeReadOnlyRPC:
    """Serial, rate-limited read-only RPC client with a hard request budget."""
    def __init__(self, endpoints: list[str], max_requests: int = 50,
                 min_delay_s: float = 1.0, transport=None, budget_state_path: Path | None = None,
                 budget_limit: int = SMOKE_RPC_BUDGET_LIMIT, budget_profile_id: str | None = None,
                 raw_dir: Path | None = None, ledger_path: Path | None = None,
                 host_rate_state_path: Path | None = None,
                 host_guard_dir: Path | None = None):
        self.endpoints = endpoints
        self.budget_limit = int(budget_limit)
        self.budget_profile_id = budget_profile_id
        self.max_requests = min(self.budget_limit, max(0, int(max_requests)))
        self.min_delay_s = max(1.0, float(min_delay_s))
        self.transport = transport
        self.count = 0
        self.endpoint_index = 0
        self.budget_state_path = Path(budget_state_path) if budget_state_path else None
        self.budget_state_path = self.budget_state_path.expanduser() if self.budget_state_path else None
        self.raw_dir = Path(raw_dir) if raw_dir else None
        self.ledger_path = Path(ledger_path) if ledger_path else None
        self.host_rate_state_path = Path(host_rate_state_path or
            (Path(tempfile.gettempdir()) / "c112_host_rate_limiter.json"))
        self.host_rate_lock_path = self.host_rate_state_path.with_suffix(".lock")
        self.host_guard_dir = Path(host_guard_dir) if host_guard_dir else None
        if self.budget_profile_id == SMOKE_RPC_BUDGET_PROFILE_ID:
            validate_smoke_rpc_storage({
                "smoke_rpc_budget_profile_id": self.budget_profile_id,
                "smoke_rpc_budget_limit": self.budget_limit,
                "smoke_rpc_budget_state": self.budget_state_path,
                "smoke_rpc_raw_dir": self.raw_dir,
                "smoke_rpc_ledger_path": self.ledger_path,
            })

    def _reserve_budget(self) -> int:
        if self.budget_state_path is None:
            raise SenderError("persistent shared smoke RPC budget state path is required")
        try:
            return reserve_smoke_rpc_budget(self.budget_state_path, self.min_delay_s,
                expected_limit=self.budget_limit, profile_id=self.budget_profile_id)
        except RuntimeError as exc:
            raise SenderError(str(exc)) from exc

    def call(self, method: str, params: list[Any]) -> Any:
        endpoint = self.endpoints[self.endpoint_index]
        if self.host_guard_dir:self.host_guard_dir.mkdir(parents=True,exist_ok=True)
        with HOST_RPC_GUARD.acquire(endpoint, min_interval=1.0, guard_dir=self.host_guard_dir):
            return self._call_guarded(method, params)

    def _call_guarded(self, method: str, params: list[Any]) -> Any:
        if method.startswith("eth_send") or "sign" in method.lower():
            raise SenderError("read-only smoke RPC refuses signing and send methods")
        if self.count >= self.max_requests:
            raise SenderError("read-only smoke RPC request budget exhausted")
        endpoint = self.endpoints[self.endpoint_index]
        attempt = self._reserve_budget()
        self.count += 1
        alias = canonical_rpc_alias(endpoint)
        started = datetime.now(timezone.utc).isoformat()
        self._record_pre(attempt, alias, method, params, started)
        started_mono = time.monotonic()
        status_code = "ERROR"
        raw = b""
        try:
            self._shared_host_dispatch(alias)
        except Exception as exc:
            # A PRE is durable before the shared host queue is consulted. Close it
            # even when dispatch is denied, so the audit ledger is always balanced.
            raw = json.dumps({"dispatch": "NOT_REACHED", "reason": type(exc).__name__},
                             sort_keys=True).encode()
            self._record_attempt(attempt, endpoint, alias, method, params, started,
                                 "DISPATCH_NOT_REACHED", raw, started_mono)
            if isinstance(exc, SenderError):
                raise
            raise SenderError(f"shared RPC dispatch denied: {type(exc).__name__}") from exc
        try:
            if self.transport:
                result = self.transport(endpoint, method, params)
                raw = json.dumps({"result": result}, sort_keys=True, default=str).encode()
            else:
                payload = json.dumps({"jsonrpc":"2.0","id":attempt,"method":method,
                    "params":params}, separators=(",", ":")).encode()
                req = urllib.request.Request(endpoint, data=payload,
                    headers={"Content-Type":"application/json","User-Agent":USER_AGENT})
                with urllib.request.urlopen(req, timeout=15) as response:
                    status_code = int(response.status)
                    raw = response.read()
                decoded = json.loads(raw)
                if "error" in decoded:
                    rpc_error=decoded.get("error")
                    data=rpc_error.get("data") if isinstance(rpc_error,dict) else None
                    raise RPCError("RPC JSON error (raw response recorded)",data=data,
                        response_class="json")
                result = decoded.get("result")
            status_code = 200 if status_code == "ERROR" else status_code
            self._record_attempt(attempt, endpoint, alias, method, params, started,
                                 status_code, raw, started_mono)
            return result
        except urllib.error.HTTPError as exc:
            status_code = int(exc.code)
            try: raw = exc.read()
            except Exception: raw = b""
            self._record_attempt(attempt, endpoint, alias, method, params, started,
                                 status_code, raw, started_mono)
            if exc.code == 429:
                self._pause_endpoint(alias, 600)
                HOST_RPC_GUARD.report_rate_limit(endpoint, "HTTP 429", self.host_guard_dir, 600)
                raise SenderError("RPC HTTP 429; endpoint paused for 600 seconds") from exc
            raise SenderError(f"RPC HTTP {exc.code}") from exc
        except Exception as exc:
            if not raw: raw = str(exc).encode()
            self._record_attempt(attempt, endpoint, alias, method, params, started,
                                 status_code, raw, started_mono)
            if isinstance(exc, SenderError): raise
            raise SenderError(f"RPC attempt failed: {type(exc).__name__}") from exc

    def _shared_host_dispatch(self, alias: str) -> None:
        """Use the same c112 host limiter schema/lock as observer RPC clients."""
        dispatch_shared_rpc(alias, self.host_rate_state_path, self.min_delay_s)

    def _pause_endpoint(self, alias: str, seconds: int) -> None:
        pause_shared_rpc_endpoint(alias, self.host_rate_state_path, seconds)

    def _record_attempt(self, attempt: int, endpoint: str, alias: str, method: str,
                        params: list[Any], started: str, status: Any, raw: bytes,
                        started_mono: float) -> None:
        digest = hashlib.sha256(raw).hexdigest()
        raw_path = None
        if self.raw_dir:
            self.raw_dir.mkdir(parents=True, exist_ok=True)
            raw_file = self.raw_dir / f"{attempt:03d}-{digest}.raw"
            with raw_file.open("wb") as out:
                out.write(raw); out.flush(); os.fsync(out.fileno())
            raw_path = str(raw_file)
        if self.ledger_path:
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            row = {"kind":"UPDATE","attempt":attempt,"utc":started,"endpoint":alias,
                "method":method,"block":rpc_block_param(params),"http_status":status,
                "raw_sha256":digest,"raw_path":raw_path,
                "elapsed_s":round(time.monotonic()-started_mono,6)}
            with self.ledger_path.open("a", encoding="utf-8") as out:
                fcntl.flock(out.fileno(), fcntl.LOCK_EX)
                out.write(json.dumps(row, sort_keys=True)+"\n"); out.flush(); os.fsync(out.fileno())

    def _record_pre(self, attempt: int, alias: str, method: str,
                    params: list[Any], started: str) -> None:
        if not self.ledger_path:return
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        row = {"kind":"PRE","attempt":attempt,"utc":started,"endpoint":alias,
            "method":method,"block":rpc_block_param(params)}
        with self.ledger_path.open("a", encoding="utf-8") as out:
            fcntl.flock(out.fileno(), fcntl.LOCK_EX)
            out.write(json.dumps(row, sort_keys=True)+"\n"); out.flush(); os.fsync(out.fileno())


def reserve_smoke_rpc_budget(path: Path, min_delay_s: float = 1.0,
                             expected_limit: int = SMOKE_RPC_BUDGET_LIMIT,
                             profile_id: str | None = None,
                             signing_reservation_id: str | None = None) -> int:
    """Atomically pre-reserve one request from a profile-bound persistent ledger."""
    if expected_limit != SMOKE_RPC_BUDGET_LIMIT or profile_id != SMOKE_RPC_BUDGET_PROFILE_ID:
        raise RuntimeError("only the authorized S1-SMOKE-EXEC-R5-20261013T1954Z 300-request profile is writable")
    path = Path(path).expanduser()
    if not path.is_file():
        raise RuntimeError("persistent shared smoke RPC budget state is missing; refusing to reset")
    with path.open("r+", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            state = json.load(f); used = int(state.get("used", -1)); limit = int(state.get("limit", -1))
            if (used < 0 or limit != SMOKE_RPC_BUDGET_LIMIT or used > limit or
                    state.get("profile_id") != profile_id or
                    state.get("authorized_at") != SMOKE_RPC_BUDGET_AUTHORIZED_AT):
                raise RuntimeError("persistent shared smoke RPC budget state is invalid or profile mismatch")
            reservation = state.get("reserved_signing")
            if reservation:
                if (not signing_reservation_id or reservation.get("id") != signing_reservation_id or
                        int(reservation.get("remaining", 0)) <= 0):
                    raise RuntimeError("smoke signing reserve is active; request is not covered by its bounded path")
                reservation["remaining"] = int(reservation["remaining"]) - 1
                state["used"] = used + 1
                state["last_at_monotonic"] = time.monotonic()
                f.seek(0); json.dump(state, f, sort_keys=True); f.truncate(); f.flush(); os.fsync(f.fileno())
                return used + 1
            if used >= limit:
                raise RuntimeError("persistent shared smoke RPC budget exhausted")
            last_at = float(state.get("last_at_monotonic", 0.0))
            delay = max(0.0, float(min_delay_s) - (time.monotonic() - last_at))
            if delay:
                time.sleep(delay)
            state["used"] = used + 1
            state["last_at_monotonic"] = time.monotonic()
            f.seek(0); json.dump(state, f, sort_keys=True); f.truncate(); f.flush(); os.fsync(f.fileno())
            return used + 1
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def reserve_smoke_signing_path(path: Path, profile_id: str, expected_limit: int) -> str:
    """Atomically reserve the proved send/settlement upper bound plus closeout headroom."""
    if profile_id != SMOKE_RPC_BUDGET_PROFILE_ID or expected_limit != SMOKE_RPC_BUDGET_LIMIT:
        raise RuntimeError("smoke signing requires the fixed R5 300-request profile")
    path = Path(path).expanduser()
    with path.open("r+", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            state = json.load(f)
            used, limit = int(state.get("used", -1)), int(state.get("limit", -1))
            if (state.get("profile_id") != profile_id or state.get("authorized_at") != SMOKE_RPC_BUDGET_AUTHORIZED_AT
                    or limit != expected_limit or used < 0 or used > limit):
                raise RuntimeError("persistent R5 budget ledger is invalid or mismatched")
            if state.get("reserved_signing"):
                raise RuntimeError("an unresolved smoke signing reservation already exists")
            needed = SMOKE_SIGNING_PATH_UPPER_BOUND + SMOKE_SETTLEMENT_RESERVE
            if limit - used < needed:
                raise RuntimeError(f"smoke signing blocked: {limit-used} remaining < {needed} required")
            reservation_id = uuid.uuid4().hex
            state["reserved_signing"] = {"id": reservation_id,
                "remaining": SMOKE_SIGNING_PATH_UPPER_BOUND,
                "upper_bound": SMOKE_SIGNING_PATH_UPPER_BOUND,
                "closeout_reserve": SMOKE_SETTLEMENT_RESERVE,
                "created_at_utc": datetime.now(timezone.utc).isoformat()}
            f.seek(0); json.dump(state, f, sort_keys=True); f.truncate(); f.flush(); os.fsync(f.fileno())
            return reservation_id
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def release_smoke_signing_path(path: Path, reservation_id: str) -> None:
    """Release unused headroom only after the transaction has a fully reconciled closeout."""
    with Path(path).expanduser().open("r+", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            state = json.load(f); reservation = state.get("reserved_signing")
            if not reservation or reservation.get("id") != reservation_id:
                raise RuntimeError("smoke signing reservation is missing or mismatched")
            state["reserved_signing"] = None
            f.seek(0); json.dump(state, f, sort_keys=True); f.truncate(); f.flush(); os.fsync(f.fileno())
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def verify_smoke_signing_path(path: Path, reservation_id: str) -> None:
    """Re-read the atomic hold immediately before signing; headroom cannot be spent elsewhere."""
    with Path(path).expanduser().open("r", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_SH)
        try:
            state = json.load(f); reservation = state.get("reserved_signing")
            if (not reservation or reservation.get("id") != reservation_id or
                    int(reservation.get("remaining", 0)) < SMOKE_SIGNING_PATH_UPPER_BOUND - 1 or
                    int(reservation.get("closeout_reserve", 0)) != SMOKE_SETTLEMENT_RESERVE):
                raise RuntimeError("R5 send/closeout reservation failed the final pre-sign check")
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def validate_smoke_rpc_storage(config: dict[str, Any]) -> tuple[Path, Path, Path]:
    """Require an explicitly separate R5 budget state, request ledger, and raw directory."""
    if (config.get("smoke_rpc_budget_profile_id") != SMOKE_RPC_BUDGET_PROFILE_ID or
            int(config.get("smoke_rpc_budget_limit", -1)) != SMOKE_RPC_BUDGET_LIMIT):
        raise SenderError("smoke RPC config must use the fixed R5 profile and 300-request limit")
    values = (config.get("smoke_rpc_budget_state"), config.get("smoke_rpc_ledger_path"),
              config.get("smoke_rpc_raw_dir"))
    r3_markers = ("s1-smoke-exec-r3-20261013t1352z", "s1-smoke-r3-20261013")
    if any(not value or any(marker in str(value).casefold() for marker in r3_markers) for value in values):
        raise SenderError("R5 budget, request ledger, and raw directory must be explicit and new")
    paths = tuple(Path(value).expanduser() for value in values)
    resolved = []
    for path in paths:
        # Reject existing symlinks in every path component, including a parent
        # of a target that has not yet been created.
        probe = Path(path.anchor) if path.is_absolute() else Path.cwd()
        for part in path.parts[1:] if path.is_absolute() else path.parts:
            probe = probe / part
            if probe.is_symlink():
                raise SenderError("R5 budget, request ledger, and raw directory must not use symlinks")
        target = path.resolve(strict=False)
        if any(marker in str(target).casefold() for marker in r3_markers):
            raise SenderError("R5 storage resolves into the protected R3 ledger path")
        resolved.append(target)
    for index, left in enumerate(resolved):
        for right in resolved[index + 1:]:
            if left == right or left in right.parents or right in left.parents:
                raise SenderError("R5 budget, request ledger, and raw directory must have disjoint resolved targets")
    return paths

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
                    summary["smoke_attempt_rows"] = sum(1 for row in rows
                        if row.get("kind") == "attempt" and row.get("smoke_round_id"))
        except (OSError, ValueError, TypeError, KeyError):
            statuses[name] = "FAIL"
    overall = "PASS" if all(v == "PASS" for v in statuses.values()) else (
        "FAIL" if any(v == "FAIL" for v in statuses.values()) else "UNKNOWN")
    return {"status": overall, "files": statuses, "summary": summary}, summary


def smoke_stop_before_sign(config_path: Path, opportunities_path: Path,
                           rpc_endpoints: list[str] | None = None,
                           rpc_client: SmokeReadOnlyRPC | None = None,
                           approved_registry_path: Path | None = None,
                           hot_wallet: str | None = None,
                           initial_state_proof_path: Path | None = None,
                           pinned_block_number: int | None = None) -> dict[str, Any]:
    """Pinned read-only smoke preflight; never constructs Sender or touches a key."""
    gates: dict[str, dict[str, Any]] = {}
    try:
        config_bytes = Path(config_path).read_bytes()
        config = json.loads(config_bytes)
        opportunities = read_opportunities(Path(opportunities_path))
        validate_smoke_rpc_storage(config)
    except Exception as exc:
        return {"status": "FAIL", "mode": "smoke-stop-before-sign",
                "gates": {"inputs": {"status": "FAIL", "reason": f"{type(exc).__name__}: {exc}"}},
                "rpc_requests": 0, "signed": False, "broadcast": False}
    if hot_wallet:
        config = dict(config)
        config["hot_wallet_address"] = to_checksum_address(hot_wallet)
    gates["config_sha256"] = {"status": "PASS", "value": hashlib.sha256(config_bytes).hexdigest()}
    gates["live_switch"] = {"status": "PASS" if config.get("live") is False else "FAIL",
                             "value": config.get("live", "UNKNOWN"),
                             "mode": "independent smoke mode; production live setting is preserved"}
    gates["chain_id_config"] = {"status": "PASS" if config.get("chain_id") == 8453 else "FAIL",
                                "value": config.get("chain_id", "UNKNOWN")}
    gates["opportunity_count"] = {"status": "PASS" if len(opportunities) == 1 else "FAIL",
                                  "value": len(opportunities)}
    if len(opportunities) == 1:
        mid = market_id(opportunities[0])
        approved: set[str] = set()
        approved_market_row = None
        if approved_registry_path:
            try:
                registry_bytes = Path(approved_registry_path).read_bytes()
                registry = json.loads(registry_bytes)
                registry_hash = hashlib.sha256(registry_bytes).hexdigest()
                if (registry_hash == SMOKE_APPROVED_REGISTRY_SHA256 and
                        registry.get("chain_id") == 8453 and registry.get("review_status") == "approved"):
                    approved.update(str(row["market_id"]).lower() for row in registry.get("markets", [])
                                    if row.get("s1_eligible") is True and row.get("review_status") == "approved")
                    approved_market_row = next((row for row in registry.get("markets", [])
                        if str(row.get("market_id", "")).lower() == mid.lower() and
                        row.get("s1_eligible") is True and row.get("review_status") == "approved"), None)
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
        op = opportunities[0]
        policy = (approved_market_row or {}).get("collateral_policy", {})
        market_params = (approved_market_row or {}).get("market_params", {})
        op_policy = op.get("collateral_policy", {})
        collateral = market_params.get("collateral_token")
        hard_filters_ok = bool(approved_market_row) and smoke_collateral_policy_allowed(policy, collateral)
        hard_filters_ok = hard_filters_ok and str(op.get("borrower", "")).lower() not in {"", "0x" + "0" * 40}
        hard_filters_ok = hard_filters_ok and int(op.get("seized_assets", 0) or 0) > 0
        hard_filters_ok = hard_filters_ok and op.get("s1_eligible") is True
        hard_filters_ok = hard_filters_ok and all(str(op.get("market_params", {}).get(k, "")).lower() == str(market_params.get(k, "")).lower()
            for k in ("loan_token", "collateral_token", "oracle", "irm"))
        hard_filters_ok = hard_filters_ok and int(op.get("market_params", {}).get("lltv", -1)) == int(market_params.get("lltv", -2))
        hard_filters_ok = hard_filters_ok and all(op_policy.get(k) == policy.get(k) for k in
            ("verified_contract", "fee_on_transfer", "rebasing", "transfer_hooks", "upgradeable_proxy", "pausable_or_blacklist", "oracle_type", "tier", "issuer"))
        gates["smoke_market_risk"] = {"status": "PASS" if hard_filters_ok else "FAIL",
            "market_id": mid, "approved_row_found": bool(approved_market_row),
            "issuer_and_token_hard_filters": "PASS" if hard_filters_ok else "FAIL",
            "profit_and_depth_gate": "EXEMPTED_FOR_SMOKE"}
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
    work_dir = Path(config.get("production_ledger_read_path",
        config.get("work_dir", "~/base/c112-s1"))).expanduser()
    gates["production_ledgers"], ledger_summary = _ledger_snapshot(work_dir)
    daily_cap = min(20.0, float(config.get("daily_gas_limit_usd", 20.0)))
    daily_gas = ledger_summary.get("daily_gas_usd")
    cumulative_net = ledger_summary.get("cumulative_net_usd")
    gates["daily_gas"] = {"status": "UNKNOWN" if daily_gas is None else
        "PASS" if 0 <= daily_gas < daily_cap else "FAIL", "spent_usd": daily_gas if daily_gas is not None else "UNKNOWN",
        "cap_usd": daily_cap}
    gates["cumulative_loss"] = {"status": "UNKNOWN" if cumulative_net is None else
        "PASS" if cumulative_net > -10.0 else "FAIL", "net_usd": cumulative_net if cumulative_net is not None else "UNKNOWN",
        "stop_usd": -10.0}
    smoke_attempt_count = ledger_summary.get("smoke_attempt_rows")
    gates["smoke_round_limit"] = {"status": "UNKNOWN" if smoke_attempt_count is None else
        "PASS" if smoke_attempt_count < 3 else "FAIL", "used": smoke_attempt_count if smoke_attempt_count is not None else "UNKNOWN", "max": 3}
    if gates["production_ledgers"]["status"] == "PASS":
        gates["initial_ledger_audit"] = {"status":"PASS","mode":"reuse verified production ledgers; no initialization or reset"}
    else:
        gates["initial_ledger_audit"] = {"status":"UNKNOWN","mode":"first-run proof required; missing production ledger is not zero"}
    gates["approval"] = {"status": "NOT_ARMED", "reason": "no independent current-turn smoke send approval; this run is read-only"}
    contract_ok = str(config.get("contract_address", "")).lower() == SMOKE_CONTRACT_ADDRESS.lower()
    gates["contract_address"] = {"status": "PASS" if contract_ok else "FAIL",
        "value": config.get("contract_address", "UNKNOWN"), "expected": SMOKE_CONTRACT_ADDRESS}
    gates["owner"] = {"status": "UNKNOWN", "reason": "expected hot wallet address is not configured in an approved field"}
    gates["chain_state"] = {"status": "UNKNOWN", "reason": "pinned RPC evidence unavailable"}
    gates["transaction"] = {"status": "UNKNOWN", "reason": "calldata, pinned selector, L1 fee and quote state not verified"}
    rpc_client = rpc_client or SmokeReadOnlyRPC(rpc_endpoints or [
        "https://base-rpc.publicnode.com", "https://base.drpc.org"],
                max_requests=int(config.get("smoke_rpc_budget_limit", SMOKE_RPC_BUDGET_LIMIT)),
                budget_limit=int(config.get("smoke_rpc_budget_limit", SMOKE_RPC_BUDGET_LIMIT)),
        budget_profile_id=config.get("smoke_rpc_budget_profile_id"),
        budget_state_path=config.get("smoke_rpc_budget_state"),
        raw_dir=config.get("smoke_rpc_raw_dir"),
        ledger_path=config.get("smoke_rpc_ledger_path"),
        host_rate_state_path=config.get("smoke_host_rate_state_path"),
        host_guard_dir=config.get("smoke_host_guard_dir"))
    tx_summary = None
    try:
        opportunity = opportunities[0] if len(opportunities) == 1 else None
        tx_data = calldata_for(opportunity, min_profit=1) if opportunity is not None else None
        try:
            latest_block = rpc_client.call("eth_getBlockByNumber", ["latest", False])
            latest_number = _hex_int(latest_block["number"], "latest block number")
            if pinned_block_number is None:
                block = latest_block
            else:
                if int(pinned_block_number) > latest_number or latest_number-int(pinned_block_number) > SMOKE_PREFLIGHT_MAX_PIN_LAG_BLOCKS:
                    raise SenderError("requested preflight block is future or more than 30 blocks behind latest")
                block = rpc_client.call("eth_getBlockByNumber", [hex(int(pinned_block_number)), False])
            block_number = _hex_int(block["number"], "block number")
            block_tag = hex(block_number)
            gates["signal_freshness"] = {"status": "PASS" if opportunities and
                int(opportunities[0].get("signal", {}).get("block", -1)) == block_number else "FAIL",
                "signal_block": opportunities[0].get("signal", {}).get("block") if opportunities else "UNKNOWN",
                "pinned_block": block_number}
            actual_chain = _hex_int(rpc_client.call("eth_chainId", []), "chain id")
            code = rpc_client.call("eth_getCode", [config["contract_address"], block_tag])
            code_bytes = bytes.fromhex(code.removeprefix("0x"))
            code_hash = "0x" + keccak(code_bytes).hex()
            owner_raw = rpc_client.call("eth_call", [{"to": config["contract_address"], "data": "0x8da5cb5b"}, block_tag])
            owner = to_checksum_address("0x" + owner_raw[-40:]) if isinstance(owner_raw, str) and len(owner_raw) >= 66 else None
            expected_owner = config.get("hot_wallet_address") or config.get("owner_address")
            gates["owner"] = {"status": "PASS" if owner and expected_owner and owner.lower() == str(expected_owner).lower() else "UNKNOWN",
                               "actual": owner or "UNKNOWN", "expected": expected_owner or "UNKNOWN"}
            artifact_path = Path(os.environ.get("C112_FOUNDRY_OUT", Path(__file__).resolve().parents[1] / "out")) / "MorphoLiquidator.sol" / "MorphoLiquidator.json"
            source_path = Path(__file__).resolve().parents[1] / "contracts" / "MorphoLiquidator.sol"
            normalized_runtime_sha = "UNKNOWN"
            deployed_masked_runtime_sha = "UNKNOWN"
            artifact_error = ""
            try:
                artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
                source_sha = hashlib.sha256(source_path.read_bytes()).hexdigest()
                creation = bytes.fromhex(artifact["bytecode"]["object"].removeprefix("0x"))
                runtime = bytearray.fromhex(artifact["deployedBytecode"]["object"].removeprefix("0x"))
                refs = artifact["deployedBytecode"].get("immutableReferences", {})
                for entries in refs.values():
                    for ref in entries:
                        start, end = int(ref["start"]), int(ref["start"]) + int(ref["length"])
                        if start < 0 or end > len(runtime):
                            raise ValueError("immutable reference outside artifact runtime")
                        runtime[start:end] = b"\x00" * (end - start)
                normalized_runtime_sha = hashlib.sha256(runtime).hexdigest()
                artifact_ok = (source_sha == SMOKE_SOURCE_SHA256 and
                    hashlib.sha256(creation).hexdigest() == SMOKE_CREATION_SHA256 and
                    normalized_runtime_sha == SMOKE_RUNTIME_SHA256)
                # Apply artifact immutable offsets to deployed code, then strip its CBOR trailer.
                deployed = bytearray(code_bytes)
                for entries in refs.values():
                    for ref in entries:
                        start, end = int(ref["start"]), int(ref["start"]) + int(ref["length"])
                        if end > len(deployed):
                            raise ValueError("immutable reference outside deployed runtime")
                        deployed[start:end] = b"\x00" * (end - start)
                deployed_masked_runtime_sha = hashlib.sha256(bytes(deployed)).hexdigest()
                cbor_len = int.from_bytes(deployed[-2:], "big") if len(deployed) >= 2 else 0
                if cbor_len + 2 <= len(deployed):
                    deployed = deployed[:-(cbor_len + 2)]
                local_runtime = bytearray.fromhex(artifact["deployedBytecode"]["object"].removeprefix("0x"))
                for entries in refs.values():
                    for ref in entries:
                        start, end = int(ref["start"]), int(ref["start"]) + int(ref["length"])
                        local_runtime[start:end] = b"\x00" * (end - start)
                local_cbor_len = int.from_bytes(local_runtime[-2:], "big")
                local_stripped = local_runtime[:-(local_cbor_len + 2)] if local_cbor_len + 2 <= len(local_runtime) else local_runtime
                normalized_match = artifact_ok and bytes(deployed) == bytes(local_stripped)
            except Exception as exc:
                artifact_error = f"{type(exc).__name__}: {exc}"
                artifact_ok = normalized_match = False
            code_hash_ok = artifact_ok and normalized_match and deployed_masked_runtime_sha == SMOKE_RUNTIME_SHA256
            gate = {"block_number": block_number, "chain_id": actual_chain,
                    "codehash_keccak256": code_hash,
                    "status": "FAIL" if actual_chain != 8453 or code == "0x" else
                              "PASS" if code_hash_ok else "FAIL",
                    "codehash_expected_runtime_sha256": SMOKE_RUNTIME_SHA256,
                    "codehash_normalized_runtime_sha256": deployed_masked_runtime_sha,
                    "artifact_runtime_sha256": normalized_runtime_sha,
                    "source_sha256": source_sha if 'source_sha' in locals() else "UNKNOWN",
                    "creation_sha256": hashlib.sha256(creation).hexdigest() if 'creation' in locals() else "UNKNOWN",
                    "artifact": str(artifact_path), "artifact_error": artifact_error,
                    "block_utc": "UNKNOWN"}
            block_detail = rpc_client.call("eth_getBlockByNumber", [block_tag, False])
            block_time = _hex_int(block_detail["timestamp"], "pinned block timestamp")
            gate["block_utc"] = datetime.fromtimestamp(block_time, timezone.utc).isoformat()
            gates["chain_state"] = gate
            eth_call_selector = "UNKNOWN"
            if tx_data and gates["opportunity"].get("status") == "PASS" and gates.get("smoke_market_risk", {}).get("status") == "PASS" and gates["signal_freshness"]["status"] == "PASS" and expected_owner:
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
                    "selector": eth_call_selector, "block_number": block_number,
                    "request": {"method": "eth_call", "params": [tx, block_tag]}}
                tx_summary = {"to": config["contract_address"], "block_number": block_number,
                              "data": "0x" + tx_data.hex(), "value": 0,
                              "chain_id": actual_chain,
                              "data_prefix": "0x" + tx_data[:10].hex(),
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
                deploy_tx = rpc_client.call("eth_getTransactionByHash", [SMOKE_DEPLOY_TX])
                deploy_receipt = rpc_client.call("eth_getTransactionReceipt", [SMOKE_DEPLOY_TX])
                deploy_nonce = _hex_int(deploy_tx["nonce"], "deployment nonce") if deploy_tx else -1
                deploy_status = _hex_int(deploy_receipt["status"], "deployment receipt status") if deploy_receipt else -1
                deploy_from = str(deploy_tx.get("from", "")).lower() if deploy_tx else ""
                gates["deployment_audit"] = {"status": "PASS" if deploy_nonce == 0 and deploy_status == 1 and deploy_from == str(expected_owner).lower() else "FAIL",
                    "transaction": SMOKE_DEPLOY_TX, "nonce": deploy_nonce, "receipt_status": deploy_status,
                    "from": deploy_from, "block_number": _hex_int(deploy_receipt["blockNumber"], "deployment block") if deploy_receipt else "UNKNOWN"}
            else:
                gates["nonce"] = {"status": "UNKNOWN", "latest": "UNKNOWN", "pending": "UNKNOWN"}
                gates["balance"] = {"status": "UNKNOWN", "reason": "expected hot wallet address unavailable"}
            if tx_data and gates["health_eth_call"]["status"] == "PASS":
                base_fee = _hex_int(block["baseFeePerGas"], "base fee")
                unsigned_tx = {"chainId": actual_chain, "nonce": gates["nonce"]["pending"],
                    "maxPriorityFeePerGas": SMOKE_TIP_WEI, "maxFeePerGas": 2 * base_fee + SMOKE_TIP_WEI,
                    "gas": SMOKE_GAS_LIMIT, "to": config["contract_address"], "value": 0,
                    "data": "0x" + tx_data.hex()}
                unsigned_size = smoke_unsigned_type2_envelope_size(unsigned_tx)
                gpo_data = BASE_GPO_L1_FEE_UPPER_BOUND_SELECTOR + format(unsigned_size, "064x")
                gpo_call = {"to": BASE_GAS_PRICE_ORACLE, "data": gpo_data}
                l1 = rpc_client.call("eth_call", [gpo_call, block_tag])
                l1_fee = _hex_int(l1, "L1 data fee")
                price = gates.get("eth_usd", {}).get("value")
                fee = smoke_fee_budget(base_fee, l1_fee, price)
                tx_summary.update({"nonce": gates.get("nonce", {}).get("pending", "UNKNOWN"),
                    "gas": fee["gas_limit"], "tip_wei": fee["tip_wei"], "max_fee_wei": fee["max_fee_wei"],
                    "chain_id": actual_chain, "estimated_fee_usd": fee["estimated_fee_usd"]})
                tx_summary["transaction"] = bridge_smoke_summary_to_transaction(tx_summary)
                gates["transaction"] = {"status": "PASS", "budget": fee}
                tx_summary.update({"base_fee_wei": base_fee, "l1_fee_wei": l1_fee,
                    "l1_fee_method": "eth_call GasPriceOracle.getL1FeeUpperBound(uint256)",
                    "l1_fee_unsigned_eip1559_rlp_size_bytes": unsigned_size,
                    "l1_fee_signature_reserve_bytes": 68,
                    "l1_fee_upper_bound_method": "Base GasPriceOracle adds 68 signature bytes and FastLZ upper bound + size/255 + 16",
                    "l1_fee_raw_eth_call": {"method": "eth_call", "params": [gpo_call, block_tag]}})
        except Exception as exc:
            gates.setdefault("rpc_error", {"status": "UNKNOWN", "reason": f"{type(exc).__name__}: {exc}"})
    except Exception as exc:
        gates.setdefault("preflight_error", {"status": "UNKNOWN", "reason": f"{type(exc).__name__}: {exc}"})
    if initial_state_proof_path:
        try:
            proof_path = Path(initial_state_proof_path)
            proof = json.loads(proof_path.read_text(encoding="utf-8"))
            nonce_gate = gates.get("nonce", {})
            evidence_status = "UNKNOWN"
            evidence_details = []
            evidence_docs = {}
            evidence_rows = (("process_audit_path", "process_audit_sha256"),
                             ("ledger_audit_path", "ledger_audit_sha256"),
                             ("preflight_rpc_evidence_path", "preflight_rpc_evidence_sha256"))
            if all(proof.get(path_key) and proof.get(hash_key) for path_key, hash_key in evidence_rows):
                evidence_status = "PASS"
                for path_key, hash_key in evidence_rows:
                    evidence_path = Path(proof[path_key])
                    if not evidence_path.is_absolute():
                        evidence_path = proof_path.parent / evidence_path
                    if not evidence_path.is_file():
                        evidence_status = "FAIL"; evidence_details.append(f"missing:{path_key}"); continue
                    actual_hash = hashlib.sha256(evidence_path.read_bytes()).hexdigest()
                    if actual_hash != str(proof[hash_key]).lower() or actual_hash == hashlib.sha256(b"").hexdigest():
                        evidence_status = "FAIL"; evidence_details.append(f"hash-mismatch:{path_key}")
                    else:
                        try: evidence_docs[path_key] = json.loads(evidence_path.read_text(encoding="utf-8"))
                        except (OSError,ValueError,TypeError):
                            evidence_status = "FAIL"; evidence_details.append(f"invalid-json:{path_key}")
            elif any(proof.get(p) or proof.get(h) for p, h in evidence_rows):
                evidence_status = "FAIL"
                evidence_details.append("audit evidence paths or content hashes are incomplete")
            expected_ledger_dir = str(Path(config.get("production_ledger_read_path",
                config.get("work_dir","~/base/c112-s1"))).expanduser().resolve())
            process_doc=evidence_docs.get("process_audit_path",{})
            ledger_doc=evidence_docs.get("ledger_audit_path",{})
            chain_doc=evidence_docs.get("preflight_rpc_evidence_path",{})
            ledger_files=ledger_doc.get("files",{}) if isinstance(ledger_doc,dict) else {}
            semantic_evidence_ok = (
                process_doc.get("sender_process_count") == 0 and
                ledger_doc.get("work_dir") == expected_ledger_dir and
                ledger_doc.get("s1_attempt_files_present") is False and
                all(ledger_files.get(name) == "missing" for name in ("fees.jsonl","results.jsonl","attempts.jsonl")) and
                chain_doc.get("chain_id") == 8453 and
                str(chain_doc.get("contract_address","")).lower() == SMOKE_CONTRACT_ADDRESS.lower() and
                str(chain_doc.get("owner","")).lower() == str(config.get("hot_wallet_address",config.get("owner_address",""))).lower() and
                str(chain_doc.get("deployment_tx","")).lower() == SMOKE_DEPLOY_TX and
                chain_doc.get("deployment_nonce") == 0 and chain_doc.get("deployment_receipt_status") == 1 and
                chain_doc.get("latest_nonce") == 1 and chain_doc.get("pending_nonce") == 1 and
                proof.get("sender_process_count") == process_doc.get("sender_process_count") and
                proof.get("s1_attempt_files_present") is ledger_doc.get("s1_attempt_files_present"))
            if evidence_status == "PASS" and not semantic_evidence_ok:
                evidence_status = "FAIL"; evidence_details.append("evidence content does not prove the configured first-run ledger basis")
            valid_initial = (
                proof.get("chain_id") == 8453 and
                str(proof.get("contract_address", "")).lower() == SMOKE_CONTRACT_ADDRESS.lower() and
                str(proof.get("owner", "")).lower() == str(config.get("hot_wallet_address", config.get("owner_address", ""))).lower() and
                str(proof.get("deployment_tx", "")).lower() == SMOKE_DEPLOY_TX and
                proof.get("deployment_receipt_status") == 1 and proof.get("deployment_nonce") == 0 and
                gates.get("deployment_audit", {}).get("status") == "PASS" and
                proof.get("sender_process_count") == 0 and proof.get("s1_attempt_files_present") is False and
                nonce_gate.get("latest") == proof.get("latest_nonce") == 1 and
                nonce_gate.get("pending") == proof.get("pending_nonce") == 1 and
                evidence_status == "PASS" and semantic_evidence_ok)
            gates["initial_ledger_audit"] = {"status": "PASS" if valid_initial else
                ("FAIL" if evidence_status == "FAIL" or proof.get("chain_id") not in (None, 8453) else "UNKNOWN"),
                "mode": "chain-proven initial state; production ledger paths remain read-only",
                "proof_sha256": hashlib.sha256(proof_path.read_bytes()).hexdigest(),
                "evidence_status": evidence_status, "evidence_details": evidence_details,
                "deployment_tx": proof.get("deployment_tx"), "latest_nonce": nonce_gate.get("latest"),
                "pending_nonce": nonce_gate.get("pending"), "sender_process_count": proof.get("sender_process_count"),
                "s1_attempt_files_present": proof.get("s1_attempt_files_present")}
            if valid_initial and gates.get("production_ledgers", {}).get("status") == "UNKNOWN":
                gates["production_ledgers"] = {"status": "PASS", "files": gates["production_ledgers"].get("files", {}),
                    "summary": {"daily_gas_usd": 0.0, "cumulative_net_usd": 0.0,
                                "attempt_rows": 0, "smoke_attempt_rows": 0},
                    "basis": "no post-deployment transaction possible at owner nonce 1; process and file audit attached"}
                gates["daily_gas"] = {"status": "PASS", "spent_usd": 0.0, "cap_usd": min(20.0, float(config.get("daily_gas_limit_usd", 20.0)))}
                gates["cumulative_loss"] = {"status": "PASS", "net_usd": 0.0, "stop_usd": -10.0}
                gates["smoke_round_limit"] = {"status": "PASS", "used": 0, "max": 3}
        except Exception as exc:
            gates["initial_ledger_audit"] = {"status": "FAIL", "reason": f"{type(exc).__name__}: {exc}"}
    gates["signing"] = {"status": "NOT_REACHED"}
    gates["broadcast"] = {"status": "NOT_REACHED"}
    classification = classify_smoke_preflight(gates)
    complete_pass = classification["complete"]
    status = classification["status"]
    return {"status": status, "mode": "smoke-stop-before-sign", "gates": gates,
            "pinned_transaction": tx_summary, "rpc_requests": rpc_client.count,
            "technical_preflight": classification["technical_preflight"],
            "arming": "NOT_ARMED", "signed": False, "broadcast": False}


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
                 crash_tier_ack: str | None = None, config_path: Path | None = None,
                 smoke_mode: bool = False, smoke_send_approved: bool = False):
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
        self.smoke_mode = bool(smoke_mode)
        self.smoke_send_approved = bool(smoke_send_approved)
        self.smoke_budget_reservation_id: str | None = None
        if self.smoke_mode and config.get("live") is not False:
            raise SenderError("smoke mode requires the unchanged production live=false setting")
        if self.smoke_mode and not self.smoke_send_approved:
            raise SenderError("a separate current-turn smoke send approval is required before key loading")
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
        if self.smoke_mode:
            if not self.smoke_send_approved or self.config.get("live") is not False or self.chain_id != 8453:
                raise SenderError("smoke send authorization, live=false, or Base chain gate rejected")
            return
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
        if self.s1_live or self.smoke_mode:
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

    def _smoke_attempt_rows(self) -> list[dict[str, Any]]:
        if not self.attempts_file.is_file():
            return []
        return [json.loads(line) for line in self.attempts_file.read_text(encoding="utf-8").splitlines() if line.strip()]

    def smoke_prior_spend_usd(self, exclude_tx_hash: str | None = None) -> float:
        if not self.fees_file.is_file():
            return 0.0
        rows = [json.loads(line) for line in self.fees_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        latest = {}
        for row in rows:
            if row.get("smoke_mode") is True and row.get("tx_hash"):
                latest.setdefault(str(row["tx_hash"]).lower(), row)
        excluded = str(exclude_tx_hash).lower() if exclude_tx_hash else None
        return sum(float(row["cost_usd"]) for tx,row in latest.items() if tx != excluded)

    @staticmethod
    def _append_once_by_tx_hash(path:Path,row:dict[str,Any])->None:
        path.parent.mkdir(parents=True,exist_ok=True)
        with path.open("a+",encoding="utf-8") as stream:
            fcntl.flock(stream.fileno(),fcntl.LOCK_EX)
            stream.seek(0)
            for line in stream:
                try: existing=json.loads(line)
                except ValueError: continue
                if (existing.get("kind")==row.get("kind") and
                        str(existing.get("tx_hash","")).lower()==str(row.get("tx_hash","")).lower()):
                    return
            stream.seek(0,os.SEEK_END);stream.write(json.dumps(row,separators=(",",":"),sort_keys=True)+"\n")
            stream.flush();os.fsync(stream.fileno())

    def smoke_validate_opportunity(self, opportunity: dict[str, Any]) -> None:
        mid = market_id(opportunity).lower()
        row = self.config.get("smoke_approved_market_rows", {}).get(mid)
        if not isinstance(row, dict) or row.get("s1_eligible") is not True or row.get("review_status") != "approved":
            raise SenderError("smoke market is not in the fixed approved 30-market registry")
        policy, supplied = row.get("collateral_policy", {}), opportunity.get("collateral_policy", {})
        if any(policy.get(k) is not v for k, v in (("verified_contract", True), ("fee_on_transfer", False),
                ("rebasing", False), ("transfer_hooks", False))):
            raise SenderError("smoke collateral fee-on-transfer/rebasing/hooks/verification gate rejected")
        if policy.get("oracle_type") not in {"chainlink", "morpho_official_adapter", "morpho_chainlink_v2"}:
            raise SenderError("smoke collateral oracle is not approved")
        if policy.get("upgradeable_proxy") and not policy.get("issuer"):
            raise SenderError("smoke upgradeable issuer is not approved")
        if policy.get("pausable_or_blacklist"):
            raise SenderError("smoke pausable/blacklist collateral is rejected")
        keys = ("verified_contract", "fee_on_transfer", "rebasing", "transfer_hooks", "upgradeable_proxy",
                "pausable_or_blacklist", "oracle_type", "tier", "issuer")
        if any(supplied.get(k) != policy.get(k) for k in keys):
            raise SenderError("smoke collateral policy differs from fixed approved registry")
        params, supplied_params = row.get("market_params", {}), opportunity.get("market_params", {})
        for key in ("loan_token", "collateral_token", "oracle", "irm"):
            if str(supplied_params.get(key, "")).lower() != str(params.get(key, "")).lower():
                raise SenderError("smoke market parameters differ from fixed approved registry")
        if int(supplied_params.get("lltv", -1)) != int(params.get("lltv", -2)):
            raise SenderError("smoke market LLTV differs from fixed approved registry")
        if opportunity.get("s1_eligible") is not True or not opportunity.get("route"):
            raise SenderError("smoke opportunity eligibility or route is missing")
        if str(opportunity.get("borrower", "")).lower() in {"", "0x" + "0" * 40} or int(opportunity.get("seized_assets", 0) or 0) <= 0:
            raise SenderError("smoke borrower or liquidation amount is invalid")
        allowed = {str(x).lower() for x in self.config.get("borrow_token_addresses", [])}
        if str(params.get("loan_token", "")).lower() not in allowed:
            raise SenderError("smoke loan token is outside approved USDC/WETH/EURC/cbBTC addresses")
        # Only profit/minProfit/depth-yield thresholds are exempted.

    def latch_smoke_stop(self, reason: str, **fields: Any) -> None:
        self.breaker_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {"reason": reason, "smoke_mode": True, "utc_ns": time.time_ns(), **fields}
        self.breaker_file.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
        self.event("smoke_stop", reason=reason, **fields)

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
        reserved_attempt=None
        if (self.s1_live or self.smoke_mode) and self.config.get("anvil_rehearsal") is not True:
            budget_path=self.config.get("smoke_rpc_budget_state")
            if not budget_path:raise SenderError("persistent shared HTTP budget required for S1 RPC")
            try:
                validate_smoke_rpc_storage(self.config)
                reserved_attempt=reserve_smoke_rpc_budget(Path(budget_path),1.0,
                    int(self.config.get("smoke_rpc_budget_limit",SMOKE_RPC_BUDGET_LIMIT)),
                    self.config.get("smoke_rpc_budget_profile_id"),self.smoke_budget_reservation_id)
                self._smoke_http_pre(reserved_attempt,endpoint,method,params)
            except Exception as exc:
                if self.smoke_mode and self.smoke_budget_reservation_id:
                    try:self.latch_smoke_stop("UNKNOWN+STOP: smoke request budget exhausted after signing; reservation retained",
                        method=method,error=f"{type(exc).__name__}: {exc}")
                    except Exception:pass
                raise SenderError(f"RPC budget reservation failed: {type(exc).__name__}") from exc
        def dispatch() -> Any:
            alias = None
            if (self.s1_live or self.smoke_mode) and self.config.get("anvil_rehearsal") is not True:
                alias = canonical_rpc_alias(endpoint)
                dispatch_shared_rpc(alias, Path(self.config.get("smoke_host_rate_state_path",
                    Path(tempfile.gettempdir()) / "c112_host_rate_limiter.json")), 1.0)
            try:
                if (self.s1_live or self.smoke_mode) and self.config.get("anvil_rehearsal") is not True:
                    return self._budgeted_rpc(endpoint,method,params,reserved_attempt)
                return rpc(endpoint, method, params,
                    timeout=600 if self.config.get("anvil_rehearsal") is True else 8)
            except RPCError as exc:
                if exc.http_status == 429 and alias:
                    pause_shared_rpc_endpoint(alias, Path(self.config.get("smoke_host_rate_state_path",
                        Path(tempfile.gettempdir()) / "c112_host_rate_limiter.json")), 600)
                    HOST_RPC_GUARD.report_rate_limit(endpoint, "HTTP 429",
                        Path(self.config["smoke_host_guard_dir"]) if self.config.get("smoke_host_guard_dir") else None, 600)
                raise
        def guarded_dispatch() -> Any:
            if (self.s1_live or self.smoke_mode) and self.config.get("anvil_rehearsal") is not True:
                guard_dir=Path(self.config["smoke_host_guard_dir"]) if self.config.get("smoke_host_guard_dir") else None
                if guard_dir:guard_dir.mkdir(parents=True,exist_ok=True)
                with HOST_RPC_GUARD.acquire(endpoint,min_interval=1.0,guard_dir=guard_dir):
                    return dispatch()
            return dispatch()
        try:
            if self.config.get("anvil_rehearsal") is True:
                if self.s1_live:
                    return self.s1_connection_gate.call(guarded_dispatch)
                return guarded_dispatch()
            if self.s1_live:
                return self.s1_connection_gate.call(guarded_dispatch)
            if self.smoke_mode:
                return guarded_dispatch()
            return rpc(endpoint, method, params)
        except S1GateError as exc:
            self.event("connection_gate_stop",method=method,reason=str(exc))
            if reserved_attempt is not None:self._smoke_http_finish_not_reached(reserved_attempt,endpoint,method,params,exc)
            raise SenderError(str(exc)) from exc
        except urllib.error.HTTPError as exc:
            self.event("http_error", method=method, status_code=exc.code, endpoint_index=self.endpoints.index(endpoint))
            if reserved_attempt is not None:self._smoke_http_finish_not_reached(reserved_attempt,endpoint,method,params,exc)
            raise SenderError(f"HTTP {exc.code} from RPC") from exc
        except Exception as exc:
            if self.smoke_mode and self.smoke_budget_reservation_id:
                try:
                    self.latch_smoke_stop("UNKNOWN+STOP: RPC failed after signing; budget reservation retained",
                        error=f"{type(exc).__name__}: {exc}")
                except Exception:
                    pass
            if reserved_attempt is not None:self._smoke_http_finish_not_reached(reserved_attempt,endpoint,method,params,exc)
            raise

    def _smoke_http_ledger(self) -> Path:
        budget_path=Path(self.config["smoke_rpc_budget_state"])
        return Path(self.config.get("smoke_rpc_ledger_path",budget_path.with_name("http-requests.jsonl")))

    def _smoke_http_pre(self,attempt:int,endpoint:str,method:str,params:list[Any])->None:
        ledger=self._smoke_http_ledger();ledger.parent.mkdir(parents=True,exist_ok=True)
        row={"kind":"PRE","attempt":attempt,"utc":datetime.now(timezone.utc).isoformat(),
            "endpoint":canonical_rpc_alias(endpoint),"method":method,"block":rpc_block_param(params)}
        with ledger.open("a",encoding="utf-8") as out:
            fcntl.flock(out.fileno(),fcntl.LOCK_EX);out.write(json.dumps(row,sort_keys=True)+"\n");out.flush();os.fsync(out.fileno())

    def _smoke_http_finish_not_reached(self,attempt:int,endpoint:str,method:str,params:list[Any],exc:Exception)->None:
        ledger=self._smoke_http_ledger()
        try:rows=[json.loads(line) for line in ledger.read_text().splitlines() if line.strip()]
        except (OSError,ValueError):rows=[]
        if any(r.get("kind")=="UPDATE" and r.get("attempt")==attempt for r in rows):return
        raw=json.dumps({"dispatch":"NOT_REACHED","reason":type(exc).__name__},sort_keys=True).encode()
        digest=hashlib.sha256(raw).hexdigest();raw_dir=Path(self.config.get("smoke_rpc_raw_dir",ledger.parent/"raw"));raw_dir.mkdir(parents=True,exist_ok=True)
        raw_path=raw_dir/f"{attempt:03d}-{digest}.raw"
        with raw_path.open("wb") as out:out.write(raw);out.flush();os.fsync(out.fileno())
        row={"kind":"UPDATE","attempt":attempt,"utc":datetime.now(timezone.utc).isoformat(),
            "endpoint":canonical_rpc_alias(endpoint),"method":method,"block":rpc_block_param(params),
            "http_status":"DISPATCH_NOT_REACHED","raw_sha256":digest,"raw_path":str(raw_path)}
        with ledger.open("a",encoding="utf-8") as out:
            fcntl.flock(out.fileno(),fcntl.LOCK_EX);out.write(json.dumps(row,sort_keys=True)+"\n");out.flush();os.fsync(out.fileno())

    def _budgeted_rpc(self, endpoint: str, method: str, params: list[Any],
                      reserved_attempt: int | None = None) -> Any:
        if self.config.get("smoke_rpc_budget_profile_id") == SMOKE_RPC_BUDGET_PROFILE_ID:
            validate_smoke_rpc_storage(self.config)
        budget_path=self.config.get("smoke_rpc_budget_state")
        if not budget_path:
            raise SenderError("persistent shared HTTP budget required for S1 RPC")
        attempt=reserved_attempt or reserve_smoke_rpc_budget(Path(budget_path),1.0,
            int(self.config.get("smoke_rpc_budget_limit",SMOKE_RPC_BUDGET_LIMIT)),
            self.config.get("smoke_rpc_budget_profile_id"),self.smoke_budget_reservation_id)
        alias=canonical_rpc_alias(endpoint)
        stamp=datetime.now(timezone.utc).isoformat()
        ledger=Path(self.config.get("smoke_rpc_ledger_path",Path(budget_path).with_name("http-requests.jsonl")))
        raw_dir=Path(self.config.get("smoke_rpc_raw_dir",Path(budget_path).with_name("raw")))
        ledger.parent.mkdir(parents=True,exist_ok=True)
        def append(row:dict[str,Any])->None:
            with ledger.open("a",encoding="utf-8") as out:
                fcntl.flock(out.fileno(),fcntl.LOCK_EX)
                out.write(json.dumps(row,sort_keys=True)+"\n");out.flush();os.fsync(out.fileno())
        payload=json.dumps({"jsonrpc":"2.0","id":attempt,"method":method,"params":params},
            separators=(",",":")).encode()
        request=urllib.request.Request(endpoint,payload,{"Content-Type":"application/json","User-Agent":USER_AGENT})
        status="ERROR";body=b"";start=time.monotonic()
        try:
            with urllib.request.urlopen(request,timeout=8) as response:
                status=int(response.status);body=response.read()
            parsed=json.loads(body)
            result=parsed.get("result")
            error=parsed.get("error")
        except urllib.error.HTTPError as exc:
            status=int(exc.code)
            try:body=exc.read()
            except Exception:body=b""
            error=exc
            result=None
        except Exception as exc:
            body=type(exc).__name__.encode();error=exc;result=None
        digest=hashlib.sha256(body).hexdigest();raw_dir.mkdir(parents=True,exist_ok=True)
        raw_path=raw_dir/f"{attempt:03d}-{digest}.raw"
        with raw_path.open("wb") as out:
            out.write(body);out.flush();os.fsync(out.fileno())
        append({"kind":"UPDATE","attempt":attempt,"utc":stamp,"endpoint":alias,
            "method":method,"block":rpc_block_param(params),"http_status":status,
            "raw_sha256":digest,"raw_path":str(raw_path),"elapsed_s":round(time.monotonic()-start,6)})
        if isinstance(error,urllib.error.HTTPError):
            if status==429:
                pause_shared_rpc_endpoint(alias,Path(self.config.get("smoke_host_rate_state_path",
                    Path(tempfile.gettempdir())/"c112_host_rate_limiter.json")),600)
                guard_dir=Path(self.config["smoke_host_guard_dir"]) if self.config.get("smoke_host_guard_dir") else None
                HOST_RPC_GUARD.report_rate_limit(endpoint,"HTTP 429",guard_dir,600)
            raise RPCError(f"HTTP {status} from RPC (body recorded)",http_status=status)
        if error is not None:
            if isinstance(error,Exception):raise SenderError(f"RPC request failed: {type(error).__name__}") from error
            raise RPCError("JSON-RPC returned an error",data=error.get("data") if isinstance(error,dict) else None)
        return result

    def check_chain(self) -> None:
        for endpoint in self.endpoints:
            actual = int(self.endpoint_rpc(endpoint, "eth_chainId", []), 16)
            if actual != self.chain_id:
                raise SenderError(f"configured chain id {self.chain_id} does not match RPC chain id {actual}")

    def current_eth_usd(self) -> float:
        value = self.cache.get("eth_usd") if self.s1_live or self.smoke_mode else self.config.get("eth_usd")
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
        if self.s1_live or self.smoke_mode:
            try:
                eth_usd = self.read_verified_eth_usd(endpoint)
            except Exception as exc:
                self.latch_eth_usd_stop(f"{type(exc).__name__}: {exc}")
                raise CircuitBreaker("Chainlink ETH/USD validation failed; sender stopped") from exc
        nonce = int(self.endpoint_rpc(endpoint, "eth_getTransactionCount",
                                      [self.account.address, "pending"]), 16)
        if self.smoke_mode:
            latest_nonce = int(self.endpoint_rpc(endpoint, "eth_getTransactionCount",
                                      [self.account.address, "latest"]), 16)
            if latest_nonce != nonce:
                self.latch_smoke_stop("pending/latest nonce conflict", latest=latest_nonce, pending=nonce)
                raise CircuitBreaker("pending/latest nonce conflict; smoke halted")
        balance = int(self.endpoint_rpc(endpoint, "eth_getBalance", [self.account.address, "latest"]), 16)
        block = self.endpoint_rpc(endpoint, "eth_getBlockByNumber", ["latest", False])
        base_fee = int(block["baseFeePerGas"], 16)
        block_number = int(block["number"],16) if block.get("number") else None
        if self.s1_live or self.smoke_mode:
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
            if block_number is not None:self.cache["block_number"]=block_number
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
        if self.s1_live or self.smoke_mode:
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
        if self.smoke_mode:
            pinned_block=int(self.config.get("smoke_pinned_block",-1))
            if pinned_block<0 or int(signal.get("block",-2))!=pinned_block:
                self.latch_smoke_stop("opportunity block differs from pinned preflight",
                    opportunity_block=signal.get("block"),pinned_block=pinned_block)
                raise CircuitBreaker("smoke opportunity is stale relative to pinned health check")
        else:
            self.update_signal_base_fee(signal.get("base_fee"))
        self.check_stops()
        if self.account is None:
            raise SenderError("account must be loaded before opportunities arrive")
        signal_block = int(signal["block"])
        borrower = opportunity["borrower"].lower()
        mid = market_id(opportunity)
        dedup_key = f"{mid}:{borrower}"
        gas_limit = SMOKE_GAS_LIMIT if self.smoke_mode else int(self.config.get("gas_limit", 1_000_000))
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

        if self.smoke_mode:
            self.smoke_validate_opportunity(opportunity)
            priority = SMOKE_TIP_WEI
            round_id = str(self.config.get("smoke_round_id", "S1-SMOKE-CURRENT"))
            round_rows = self._smoke_attempt_rows()
            if not smoke_round_ledger_allows(round_rows, round_id):
                raise SenderError("smoke requires externally authorized non-default smoke_round_id")
            prior_rounds = {str(row.get("smoke_round_id")) for row in round_rows
                            if row.get("kind") == "attempt" and row.get("smoke_round_id")}
            if prior_rounds and prior_rounds != {round_id}:
                raise SenderError("smoke workdir is already locked to a different approval round id")
            if sum(1 for row in self._smoke_attempt_rows()
                   if row.get("kind") == "attempt" and row.get("smoke_round_id") == round_id) >= 3:
                raise SenderError("smoke round limit of 3 attempts reached across restarts")
        elif self.s1_live:
            priority=self.s1_validate_attempt(opportunity,gas_limit,base_fee)
        else:
            priority = self.priority_fee(opportunity, gas_limit)
        max_fee = 2 * base_fee + priority
        if self.smoke_mode:
            if self.config.get("smoke_initial_state_proven") is not True:
                raise SenderError("smoke initial loss ledger has not been proven")
            l1_fee = self.cache.get("smoke_l1_fee_wei")
            if l1_fee is None:
                raise SenderError("smoke L1 data fee is unknown")
            eth_usd = self.current_eth_usd()
            fee_budget = smoke_fee_budget(base_fee, int(l1_fee), eth_usd, self.smoke_prior_spend_usd())
            max_fee = fee_budget["max_fee_wei"]
            estimated_fee_wei = gas_limit * max_fee + int(l1_fee)
            estimated_usd = fee_budget["estimated_fee_usd"]
            daily_cap = min(NORMAL_DAILY_GAS_CAP_USD,
                            float(self.config.get("daily_gas_limit_usd", NORMAL_DAILY_GAS_CAP_USD)))
            if today + self.reserved_budget_usd + estimated_usd > daily_cap:
                raise SenderError("smoke daily gas cap would be exceeded")
            if balance / 1e18 * eth_usd < 40:
                raise SenderError("smoke wallet balance is below $40")
            try:
                check_net_loss(self.s1_cumulative_net())
            except S1GateError as exc:
                self.latch_smoke_stop(str(exc), cumulative_net_usd=self.s1_cumulative_net())
                raise CircuitBreaker(str(exc)) from exc
        else:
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
        if self.smoke_mode:
            min_profit = 1
        elif self.s1_live and self.crash_tier_ack:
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
        send_block = int(self.cache.get("block_number",signal_block))
        if self.smoke_mode:
            pinned = self.config.get("smoke_pinned_transaction")
            if not pinned_smoke_transaction_matches(tx, pinned):
                self.latch_smoke_stop("final signed transaction fields differ from pinned preflight")
                raise CircuitBreaker("smoke final transaction differs from pinned preflight; refusing to sign")
            try:
                validate_smoke_rpc_storage(self.config)
                budget_path = Path(self.config["smoke_rpc_budget_state"])
                self.smoke_budget_reservation_id = reserve_smoke_signing_path(
                    budget_path, self.config.get("smoke_rpc_budget_profile_id"),
                    int(self.config.get("smoke_rpc_budget_limit", SMOKE_RPC_BUDGET_LIMIT)))
                # The fresh send-time head is counted inside the reserved 70-call
                # path, and the reservation is re-read immediately before sign.
                send_block = _hex_int(self.endpoint_rpc(self.endpoints[0],"eth_blockNumber",[]),"send-time head")
                verify_smoke_signing_path(budget_path, self.smoke_budget_reservation_id)
            except (KeyError, OSError, RuntimeError, ValueError) as exc:
                self.latch_smoke_stop("smoke signing budget unavailable; refusing to sign",
                    error=f"{type(exc).__name__}: {exc}")
                raise CircuitBreaker("smoke signing requires 82 remaining R5 requests") from exc
        elif self.s1_live:
            send_block = _hex_int(self.endpoint_rpc(self.endpoints[0],"eth_blockNumber",[]),"send-time head")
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
        if self.s1_live or self.smoke_mode:
            attempt_row={"kind":"attempt","utc_day":today_utc(),"tx_hash":expected_hash,"market_id":mid,
                         "borrower":borrower,"signal_block":signal_block,"send_block":send_block}
            if self.smoke_mode:attempt_row["smoke_round_id"]=str(self.config.get("smoke_round_id", "S1-SMOKE-CURRENT"))
            self._append(self.attempts_file,attempt_row)
            if self.crash_tier_ack:
                self._append(self.crash_tier_ledger_file,{"kind":"attempt","tier":"crash",
                    "window_id":self.crash_tier_ack,"timestamp":time.time(),"utc_day":today_utc(),
                    "tx_hash":expected_hash,"market_id":mid,"borrower":borrower})
        try:
            tx_hash = self.send_to_endpoints("0x" + signed.raw_transaction.hex())
        except Exception as exc:
            if self.smoke_mode:
                self.latch_smoke_stop("broadcast result is uncertain; no further calls permitted",
                    expected_hash=expected_hash, error=f"{type(exc).__name__}: {exc}")
            raise
        if tx_hash.lower() != expected_hash.lower():
            self.event("stopped", reason="RPC returned a different transaction hash")
            if self.smoke_mode:
                self.latch_smoke_stop("RPC returned a different transaction hash",
                    expected_hash=expected_hash, returned_hash=tx_hash)
            raise SenderError("RPC returned a different transaction hash")
        opp_to_send_ms = (time.monotonic_ns() - started_ns) / 1e6
        # Disk logging follows broadcast; it is excluded from the opportunity-to-send interval.
        self._append(self.dedup_file, {"key": dedup_key, "block": signal_block, "tx_hash": tx_hash})
        self.event("transaction_sent", tx_hash=tx_hash, market_id=mid, borrower=borrower,
                   signal_block=signal_block, signal_fb_index=signal.get("fb_index"),
                   signal_recv_ns=signal.get("recv_ns"), opp_to_send_ms=opp_to_send_ms)
        return {"tx_hash": tx_hash, "expected_hash": expected_hash, "market_id": mid,
                "borrower": borrower, "signal_block": signal_block,"send_block":send_block,
                "signal_fb_index": signal.get("fb_index"), "base_fee": base_fee,
                "estimated_fee_wei": estimated_fee_wei, "estimated_usd": estimated_usd,
                "s1_loan_token_usd":(self.current_eth_usd() if str(opportunity["market_params"].get("loan_token_symbol", "")).lower()=="weth" else float(opportunity["loan_token_usd"])) if self.s1_live or self.smoke_mode else None,
                "loan_token":loan_token_address if self.s1_live or self.smoke_mode else None,
                "s0_reference":s0_reference,
                "s1_loan_token_decimals":int(loan_decimals) if self.s1_live or self.smoke_mode else None,
                "crash_tier_window_id":self.crash_tier_ack if self.s1_live else None,
                "opp_to_send_ms": opp_to_send_ms}

    def smoke_trace_health_selector(self, tx_hash: str, block_number: int, tx_index: int,
                                    endpoint: str | None = None) -> str:
        endpoint=endpoint or self.endpoints[0]
        block=self.endpoint_rpc(endpoint,"eth_getBlockByNumber",[hex(block_number),True])
        txs=block.get("transactions") if isinstance(block,dict) else None
        if not isinstance(txs,list) or tx_index>=len(txs):
            raise SenderError("pinned receipt block transaction list is unavailable")
        indexed=txs[tx_index]
        indexed_hash=indexed.get("hash") if isinstance(indexed,dict) else indexed
        if str(indexed_hash).lower()!=tx_hash.lower():
            raise SenderError("receipt transactionIndex does not match pinned block transaction")
        tx=self.endpoint_rpc(endpoint,"eth_getTransactionByHash",[tx_hash])
        if not tx or _hex_int(tx.get("blockNumber"),"transaction block")!=block_number or \
                _hex_int(tx.get("transactionIndex"),"transaction index")!=tx_index:
            raise SenderError("transaction block/index does not match receipt")
        trace=self.endpoint_rpc(endpoint,"debug_traceTransaction",[tx_hash,{"tracer":"callTracer"}])
        if not isinstance(trace,dict) or trace.get("error") not in ("execution reverted","revert",None):
            raise SenderError("transaction replay trace is malformed or failed")
        raw=trace.get("output") or trace.get("returnValue")
        if not isinstance(raw,str) or not raw.startswith("0x") or len(raw)<10:
            raise SenderError("transaction replay trace has no reliable revert data")
        if trace.get("error") is None and trace.get("failed") is not True:
            raise SenderError("transaction replay trace did not prove a revert")
        return raw[:10].lower()

    def smoke_receipt_with_fallback(self, tx_hash: str) -> tuple[dict[str, Any] | None, str]:
        last_error = None
        for endpoint in self.endpoints:
            try:
                receipt = self.endpoint_rpc(endpoint, "eth_getTransactionReceipt", [tx_hash])
                if receipt:
                    return receipt, endpoint
            except SenderError as exc:
                if "429" in str(exc):
                    raise
                last_error = exc
                continue
        if last_error:
            raise last_error
        return None, self.endpoints[-1]

    def settle_receipt(self, submission: dict[str, Any]) -> dict[str, Any]:
        endpoint = self.endpoints[0]
        tx_hash = submission["tx_hash"]
        configured_timeout = float(self.config.get("receipt_timeout_s", 30))
        receipt_timeout = (min(configured_timeout,
                               SMOKE_MAX_RECEIPT_POLLS * SMOKE_RECEIPT_POLL_INTERVAL_S)
                           if self.smoke_mode else configured_timeout)
        deadline = time.monotonic() + receipt_timeout
        receipt = None
        receipt_polls = 0
        while time.monotonic() < deadline and (not self.smoke_mode or receipt_polls < SMOKE_MAX_RECEIPT_POLLS):
            receipt_polls += 1
            if self.smoke_mode:
                receipt, endpoint = self.smoke_receipt_with_fallback(tx_hash)
            else:
                receipt = self.endpoint_rpc(endpoint, "eth_getTransactionReceipt", [tx_hash])
            if receipt:
                break
            if self.smoke_mode:
                pending_head=_hex_int(self.endpoint_rpc(endpoint,"eth_blockNumber",[]),"pending head")
                send_block=submission.get("send_block")
                if send_block is None:
                    self.latch_smoke_stop("pending submission has no persisted send-time block; refusing to infer from signal block",
                        tx_hash=tx_hash)
                    raise CircuitBreaker("pending smoke send-time block is UNKNOWN")
                if smoke_depth_reached(pending_head,int(send_block)):
                    self.latch_smoke_stop("pending transaction has no receipt after 15 subsequent blocks",
                        tx_hash=tx_hash,send_block=send_block,last_head=pending_head)
                    raise CircuitBreaker("pending smoke transaction exceeded 15-block receipt window")
            time.sleep(SMOKE_RECEIPT_POLL_INTERVAL_S if self.smoke_mode else
                       (1.0 if self.s1_live else 0.15))
        if receipt is None:
            self.event("stopped", reason="receipt timeout", tx_hash=tx_hash)
            if self.smoke_mode:self.latch_smoke_stop("UNKNOWN+STOP: receipt timeout",tx_hash=tx_hash)
            raise SenderError("receipt timeout; refusing retry")
        required = ("status", "gasUsed", "blockNumber", "transactionIndex")
        if self.smoke_mode:
            required += ("effectiveGasPrice", "l1Fee")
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
        if self.smoke_mode:
            # The first head is at t=0; a 16th sample at t=30s is needed to
            # confirm receipt_block + 15 with two-second polling.
            confirm_deadline=time.monotonic()+max(
                min(float(self.config.get("receipt_timeout_s",30)),
                    SMOKE_MAX_CONFIRMATION_POLLS * SMOKE_RECEIPT_POLL_INTERVAL_S),
                SMOKE_MAX_CONFIRMATION_POLLS * SMOKE_RECEIPT_POLL_INTERVAL_S + 0.001)
            confirmation_polls=0
            while time.monotonic()<confirm_deadline and confirmation_polls<SMOKE_MAX_CONFIRMATION_POLLS:
                confirmation_polls += 1
                head=_hex_int(self.endpoint_rpc(endpoint,"eth_blockNumber",[]),"confirmation head")
                if smoke_depth_reached(head,block_number):break
                time.sleep(SMOKE_RECEIPT_POLL_INTERVAL_S)
            else:
                self.latch_smoke_stop("UNKNOWN+STOP: receipt did not reach configured 15-block inclusion depth",tx_hash=tx_hash,
                    receipt_block=block_number,last_head=head)
                raise CircuitBreaker("smoke receipt did not reach 15 subsequent blocks after receipt block")
        replay_selector="NOT_REQUIRED"
        replay_error=None
        early_health_revert=is_early_health_revert({**receipt,"status":status})
        if self.smoke_mode:
            early_health_revert=False
            if status==0 and gas_used<130_000:
                try:
                    replay_selector=self.smoke_trace_health_selector(tx_hash,block_number,tx_index,endpoint)
                    early_health_revert=(replay_selector==SMOKE_REVERT_SELECTOR)
                except Exception as exc:
                    replay_selector="UNKNOWN"
                    replay_error=f"{type(exc).__name__}: {exc}"
        effective = _hex_int(receipt.get("effectiveGasPrice", hex(submission["base_fee"])), "receipt effectiveGasPrice")
        l1_fee = _hex_int(receipt.get("l1Fee", "0x0"), "receipt l1Fee")
        total_fee = gas_used * effective + l1_fee
        settlement_eth_usd = self.current_eth_usd()
        fee_row = {"utc_day": today_utc(), "tx_hash": tx_hash, "gas_used": gas_used,
                   "total_fee_wei": str(total_fee), "cost_usd": total_fee / 1e18 * settlement_eth_usd}
        if self.smoke_mode:fee_row["smoke_mode"]=True
        if submission.get("crash_tier_window_id"):
            fee_row.update({"tier":"crash","crash_tier_window_id":submission["crash_tier_window_id"]})
        prior_spend=self.smoke_prior_spend_usd(exclude_tx_hash=tx_hash) if self.smoke_mode else 0.0
        self._append_once_by_tx_hash(self.fees_file,fee_row)
        if self.s1_live or self.smoke_mode:
            self._append_once_by_tx_hash(self.attempts_file,{"kind":"outcome","utc_day":today_utc(),"tx_hash":tx_hash,
                "early_health_check_revert":early_health_revert,"gas_used":gas_used,"status":status,
                **({"smoke_round_id":str(self.config.get("smoke_round_id","S1-SMOKE-CURRENT")),
                   "replay_selector":replay_selector,"replay_error":replay_error} if self.smoke_mode else {})})
        if self.smoke_mode and (fee_row["cost_usd"] > SMOKE_SINGLE_USD_CAP or
                prior_spend + fee_row["cost_usd"] > SMOKE_TOTAL_USD_CAP):
            self.latch_smoke_stop("actual receipt fee exceeds smoke per-tx or cumulative cap",
                tx_hash=tx_hash,actual_fee_usd=fee_row["cost_usd"],
                prior_spend_usd=prior_spend)
            raise CircuitBreaker("smoke actual receipt fee exceeds $0.03 per transaction or $0.10 cumulative")
        if self.s1_live or self.smoke_mode:
            if early_health_revert:
                self.event("early_health_check_revert", tx_hash=tx_hash, gas_used=gas_used,
                           daily_count=self.s1_early_revert_count(today_utc()),
                           total_count=self.s1_early_revert_count())
        realized_profit_usd=0.0 if status==0 else None
        if (self.s1_live or self.smoke_mode) and status==1:
            try:
                realized_profit_usd=realized_profit_from_receipt(receipt,self.config["contract_address"],
                    submission["s1_loan_token_decimals"],submission["s1_loan_token_usd"])
            except Exception as exc:
                if self.smoke_mode:
                    self.latch_smoke_stop("successful status receipt could not be reconciled",
                        tx_hash=tx_hash,error=f"{type(exc).__name__}: {exc}")
                raise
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
        if self.smoke_mode:row.update({"smoke_mode":True,"replay_selector":replay_selector,"replay_error":replay_error})
        if self.s1_live or self.smoke_mode:
            row.update({"realized_profit_usd":realized_profit_usd,"net_pnl_usd":net_pnl_usd,
                        "pnl_known":net_pnl_usd is not None,"gas_cost_usd":fee_row["cost_usd"]})
        self._append(self.results_file, row)
        if (self.s1_live or self.smoke_mode) and net_pnl_usd is None:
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
        if self.smoke_mode and not early_health_revert:
            self.latch_smoke_stop("receipt did not replay the expected early health-check revert",
                tx_hash=tx_hash,status=status,gas_used=gas_used,replay_selector=replay_selector,replay_error=replay_error)
            raise CircuitBreaker("smoke receipt did not replay selector 0xddeb79ba; stop latched")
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
        if self.smoke_mode and self.smoke_budget_reservation_id:
            release_smoke_signing_path(Path(self.config["smoke_rpc_budget_state"]),
                                       self.smoke_budget_reservation_id)
            self.smoke_budget_reservation_id = None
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
        if self.smoke_mode:
            preflight_tx = self.config.get("smoke_pinned_transaction", {})
            if not preflight_tx or preflight_tx.get("l1_fee_wei") is None:
                self.latch_smoke_stop("preflight L1 fee evidence is missing")
                raise CircuitBreaker("smoke L1 fee evidence is missing")
            if int(self.cache.get("block_number",-1))!=int(self.config.get("smoke_pinned_block",-2)):
                self.latch_smoke_stop("pinned preflight block is stale before signing",
                    current_block=self.cache.get("block_number"),pinned_block=self.config.get("smoke_pinned_block"))
                raise CircuitBreaker("smoke pinned block changed before signing")
            self.cache["smoke_l1_fee_wei"] = int(preflight_tx["l1_fee_wei"])
        if not self.smoke_mode:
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
    parser.add_argument("--i-have-current-smoke-send-approval", action="store_true",
        help="required separate current-turn authorization before smoke key loading/sign/send")
    parser.add_argument("--smoke-round-id", help="approval-bound round identifier; reused across restarts")
    parser.add_argument("--rpc-endpoint", action="append", choices=[
        "https://base-rpc.publicnode.com", "https://base.drpc.org"],
        help="free read-only Base RPC endpoint; may be repeated in priority order")
    parser.add_argument("--approved-registry", type=Path,
        help="read-only fixed snapshot containing the approved 30-market list")
    parser.add_argument("--hot-wallet", help="public expected owner address; never a key or secret")
    parser.add_argument("--initial-state-proof", type=Path,
        help="stage-local evidence for chain-proven first-run ledger initialization")
    parser.add_argument("--preflight-block", type=lambda value:int(value,0),
        help="pin all state reads to a block independently verified by the stage health audit")
    parser.add_argument("--i-reviewed-after-three", action="store_true")
    tier_action=parser.add_mutually_exclusive_group()
    tier_action.add_argument("--crash-tier-ack", help="user acknowledgment window ID for a P7-locked crash tier")
    tier_action.add_argument("--revoke-crash-tier", help="user revocation window ID; relatch P7 and reconcile")
    args = parser.parse_args()
    if args.stop_before_sign and not args.smoke:
        parser.error("--stop-before-sign requires --smoke")
    if args.stop_before_sign and args.i_have_current_smoke_send_approval:
        parser.error("stop-before-sign and smoke send approval are mutually exclusive")
    if args.smoke and not args.stop_before_sign and not args.i_have_current_smoke_send_approval:
        parser.error("--smoke requires --stop-before-sign or a separate current-turn smoke-send approval")
    if args.i_have_current_smoke_send_approval and not args.smoke:
        parser.error("current smoke-send approval requires --smoke")
    if args.i_have_current_smoke_send_approval and not args.smoke_round_id:
        parser.error("approved smoke send requires --smoke-round-id")
    try:
        if args.smoke:
            if args.opportunities is None:
                parser.error("--opportunities is required with --smoke")
            result = smoke_stop_before_sign(args.config, args.opportunities,
                rpc_endpoints=args.rpc_endpoint, approved_registry_path=args.approved_registry,
                hot_wallet=args.hot_wallet, initial_state_proof_path=args.initial_state_proof,
                pinned_block_number=args.preflight_block)
            print(json.dumps(result, sort_keys=True))
            if result.get("technical_preflight") != "PASS":
                return 2
            if args.stop_before_sign:
                return 0
            if not args.i_have_current_smoke_send_approval:
                return 2
            config = json.loads(args.config.read_text(encoding="utf-8"))
            registry_bytes = args.approved_registry.read_bytes() if args.approved_registry else b""
            registry = json.loads(registry_bytes)
            if hashlib.sha256(registry_bytes).hexdigest() != SMOKE_APPROVED_REGISTRY_SHA256:
                raise SenderError("approved registry SHA changed after preflight")
            rows = {str(row["market_id"]).lower(): row for row in registry.get("markets", [])
                    if row.get("s1_eligible") is True and row.get("review_status") == "approved"}
            config["smoke_approved_market_rows"] = rows
            config["smoke_initial_state_proven"] = result.get("gates", {}).get("initial_ledger_audit", {}).get("status") == "PASS" and result.get("gates", {}).get("production_ledgers", {}).get("status") == "PASS"
            config["smoke_pinned_transaction"] = result.get("pinned_transaction")
            config["smoke_pinned_block"] = result.get("pinned_transaction", {}).get("block_number")
            config["smoke_round_id"] = args.smoke_round_id
            runner = Sender(config, config_path=args.config, smoke_mode=True, smoke_send_approved=True)
            execution = runner.run(read_opportunities(args.opportunities))
            print(json.dumps({"smoke_execution": execution, "signed_or_broadcast": True}, sort_keys=True))
            return 0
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
