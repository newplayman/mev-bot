"""Small read-only JSON-RPC pool for Base research.

Credentials are parsed from the user's env file without executing shell code.
Never include endpoint URLs or exception messages in output: Alchemy URLs hold keys.
"""
from __future__ import annotations

import json
import fcntl
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

READ_METHODS = frozenset({
    "web3_clientVersion", "web3_sha3", "net_version", "eth_chainId",
    "eth_blockNumber", "eth_getBlockByHash", "eth_getBlockByNumber",
    "eth_getTransactionByHash", "eth_getTransactionReceipt", "eth_getLogs",
    "eth_getCode", "eth_getStorageAt", "eth_getBalance", "eth_getTransactionCount",
    "eth_call", "eth_estimateGas", "eth_gasPrice", "eth_maxPriorityFeePerGas",
    "eth_feeHistory", "eth_syncing", "eth_getProof", "debug_traceTransaction",
    "trace_transaction", "trace_block", "trace_filter",
})
ENV_ALLOWLIST = frozenset({"RPC_BASE_ALCHEMY_HTTP", "RPC_OP_ALCHEMY_HTTP"})
CU_ESTIMATES = {"eth_blockNumber": 10, "eth_chainId": 0, "eth_getBlockByNumber": 20,
                "eth_getCode": 20, "eth_call": 26, "eth_getLogs": 60,
                "eth_getTransactionReceipt": 20, "debug_traceTransaction": 1000,
                "trace_transaction": 1000, "trace_block": 1000, "trace_filter": 1000}
UNKNOWN_METHOD_CU_UPPER_GUARD = 1000
FREE_MONTHLY_CU = 30_000_000


def read_env_file(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines only; no shell expansion/evaluation."""
    result: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return result
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("export "):
            s = s[7:].lstrip()
        if "=" not in s:
            continue
        key, value = s.split("=", 1)
        key = key.strip()
        if key not in ENV_ALLOWLIST:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if value:
            result[key] = value
    return result


@dataclass
class Endpoint:
    alias: str
    chain: str
    url: str = field(repr=False)
    rps: float = 0.5
    monthly_cu_limit: int | None = FREE_MONTHLY_CU
    daily_cu_limit: int | None = None
    budget_group: str | None = None
    expected_chain_id: int | None = None
    verified_chain_id: int | None = None
    disabled_reason: str | None = None
    calls: Counter = field(default_factory=Counter)
    estimated_cu: int = 0
    last_call: float = 0.0
    cooldown_until: float = 0.0
    failures: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def quota_state(self) -> str:
        return "known" if self.monthly_cu_limit is not None else "unknown"


class RpcPool:
    def __init__(self, endpoints: list[Endpoint], *, ledger_path: Path | None = None,
                 transport: Callable[[str, dict[str, Any], float], dict[str, Any]] | None = None,
                 start_rps: float = 0.5, sleep: Callable[[float], None] = time.sleep):
        self.endpoints = endpoints
        for ep in endpoints:
            ep.rps = min(ep.rps, start_rps)
        self.ledger_path = ledger_path
        self.state_path = ledger_path.with_suffix(".state.json") if ledger_path else None
        self._lock_handle = None
        if self.state_path:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self._lock_handle = self.state_path.with_suffix(self.state_path.suffix + ".lock").open("a+")
            try:
                fcntl.flock(self._lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                self._lock_handle.close()
                self._lock_handle = None
                raise RuntimeError("ledger already in use by another process") from exc
        self._state = self._load_state()
        self.transport = transport or self._http
        self.sleep = sleep
        self._next: Counter = Counter()
        self._cursor_lock = threading.Lock()

    def close(self) -> None:
        """Release the exclusive per-ledger process lock."""
        if self._lock_handle:
            fcntl.flock(self._lock_handle.fileno(), fcntl.LOCK_UN)
            self._lock_handle.close()
            self._lock_handle = None

    def _load_state(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        fresh = {"utc_day": now.strftime("%Y-%m-%d"), "utc_month": now.strftime("%Y-%m"),
                 "groups": {}, "endpoints": {}}
        if self.state_path and self.state_path.exists():
            try:
                saved = json.loads(self.state_path.read_text(encoding="utf-8"))
                if saved.get("utc_day") == fresh["utc_day"] and saved.get("utc_month") == fresh["utc_month"]:
                    saved.setdefault("groups", {})
                    saved.setdefault("endpoints", {})
                    return saved
            except (OSError, ValueError, TypeError):
                pass
        return fresh

    def _group_usage(self, ep: Endpoint) -> dict[str, Any]:
        key = ep.budget_group or ep.alias
        return self._state["groups"].setdefault(key, {"day_cu": 0, "month_cu": 0})

    def _endpoint_usage(self, ep: Endpoint) -> dict[str, Any]:
        usage = self._state["endpoints"].setdefault(ep.alias, {
            "day_calls": 0, "month_calls": 0,
            "day_cu": 0, "month_cu": 0,
            "day_by_method": {}, "month_by_method": {}})
        for key, default in (("day_calls", 0), ("month_calls", 0), ("day_cu", 0),
                             ("month_cu", 0), ("day_by_method", {}), ("month_by_method", {})):
            usage.setdefault(key, default)
        return usage

    def _record_call(self, ep: Endpoint, method: str) -> None:
        estimate = CU_ESTIMATES.get(method, UNKNOWN_METHOD_CU_UPPER_GUARD)
        ep.calls[method] += 1
        ep.estimated_cu += estimate
        group = self._group_usage(ep)
        group["day_cu"] += estimate
        group["month_cu"] += estimate
        usage = self._endpoint_usage(ep)
        usage["day_calls"] += 1
        usage["month_calls"] += 1
        usage["day_cu"] += estimate
        usage["month_cu"] += estimate
        usage["day_by_method"][method] = usage["day_by_method"].get(method, 0) + 1
        usage["month_by_method"][method] = usage["month_by_method"].get(method, 0) + 1

    def _persist_state(self) -> None:
        if self.state_path:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_name(self.state_path.name + ".tmp")
            tmp.write_text(json.dumps(self._state, indent=2) + "\n", encoding="utf-8")
            tmp.replace(self.state_path)

    @classmethod
    def from_env(cls, *, env_path: Path | None = None, ledger_path: Path | None = None,
                 public_endpoints: bool = True, start_rps: float = 0.5) -> "RpcPool":
        env_path = env_path or Path.home() / ".config/mev-research/base_rpc.env"
        values = read_env_file(env_path)
        # The supplied user direction limits this task to these two named keys.
        definitions = [("alchemy_base", "base", values.get("RPC_BASE_ALCHEMY_HTTP")),
                       ("alchemy_op", "optimism", values.get("RPC_OP_ALCHEMY_HTTP"))]
        eps = [Endpoint(alias, chain, url, rps=start_rps, budget_group="alchemy_account")
               for alias, chain, url in definitions if url]
        for ep in eps:
            ep.expected_chain_id = 8453 if ep.chain == "base" else 10
        if public_endpoints:
            eps += [Endpoint("base_public", "base", "https://mainnet.base.org", rps=start_rps,
                             monthly_cu_limit=None, expected_chain_id=8453),
                    Endpoint("op_public", "optimism", "https://mainnet.optimism.io", rps=start_rps,
                             monthly_cu_limit=None, expected_chain_id=10)]
        return cls(eps, ledger_path=ledger_path, start_rps=start_rps)

    @staticmethod
    def _http(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read())

    def _pick(self, chain: str) -> Endpoint:
        options = [e for e in self.endpoints if e.chain == chain and not e.disabled_reason]
        if not options:
            raise RpcCallError(f"No eligible endpoint for chain {chain}")
        with self._cursor_lock:
            idx = self._next[chain] % len(options)
            self._next[chain] += 1
        now = time.monotonic()
        for offset in range(len(options)):
            candidate = options[(idx + offset) % len(options)]
            if candidate.cooldown_until <= now:
                return candidate
        candidate = min(options, key=lambda e: e.cooldown_until)
        self.sleep(max(0, candidate.cooldown_until - now))
        return candidate

    def call(self, chain: str, method: str, params: list[Any] | None = None,
             *, timeout: float = 20.0, retries: int = 2) -> Any:
        if method not in READ_METHODS:
            raise ValueError(f"RPC method is not on read allowlist: {method}")
        last_error = "unavailable"
        for attempt in range(retries + 1):
            try:
                ep = self._pick(chain)
            except RpcCallError as exc:
                last_error = str(exc)
                break
            with ep.lock:
                if ep.expected_chain_id is not None and ep.verified_chain_id is None:
                    # Verify configured chain before any evidence-producing call.
                    delay = max(0, 1.0 / max(ep.rps, 0.001) - (time.monotonic() - ep.last_call))
                    if delay:
                        self.sleep(delay)
                    ep.last_call = time.monotonic()
                    self._record_call(ep, "eth_chainId")
                    self._persist_state()
                    self._write_ledger()
                    try:
                        check = self.transport(ep.url, {"jsonrpc": "2.0", "id": 1,
                            "method": "eth_chainId", "params": []}, timeout)
                        actual = int(check["result"], 16) if "result" in check else None
                        if actual != ep.expected_chain_id:
                            ep.disabled_reason = "chain_id_mismatch"
                            last_error = (f"chain_id_mismatch_expected_{ep.expected_chain_id}_"
                                          f"actual_{actual if actual is not None else 'invalid'}")
                            self._write_ledger()
                            continue
                        ep.verified_chain_id = actual
                        if method == "eth_chainId":
                            return hex(actual)
                    except Exception as exc:
                        ep.failures += 1
                        ep.cooldown_until = time.monotonic() + min(60, 2 ** ep.failures)
                        last_error = f"chain_check_{type(exc).__name__}"
                        self._write_ledger()
                        continue
                usage = self._group_usage(ep)
                monthly_cap = ep.monthly_cu_limit
                daily_cap = ep.daily_cu_limit
                monthly_hit = monthly_cap is not None and usage["month_cu"] >= .8 * monthly_cap
                daily_hit = daily_cap is not None and usage["day_cu"] >= .8 * daily_cap
                if monthly_hit or daily_hit:
                    ep.rps = min(ep.rps, 0.1)
                delay = max(0, 1.0 / max(ep.rps, 0.001) - (time.monotonic() - ep.last_call))
                if delay:
                    self.sleep(delay)
                ep.last_call = time.monotonic()
                self._record_call(ep, method)
                self._persist_state()
                self._write_ledger()
            try:
                response = self.transport(ep.url, {"jsonrpc": "2.0", "id": 1,
                                                   "method": method, "params": params or []}, timeout)
                if "error" in response:
                    err = response["error"] if isinstance(response["error"], dict) else {}
                    code = err.get("code")
                    last_error = f"rpc_error_code_{code}"
                    raise RpcCallError(last_error)
                ep.failures = 0
                self._write_ledger()
                return response.get("result")
            except RpcCallError:
                ep.failures += 1
                ep.cooldown_until = time.monotonic() + min(60, 2 ** ep.failures)
            except Exception as exc:  # Never surface exception text: it may contain URL/key.
                ep.failures += 1
                ep.cooldown_until = time.monotonic() + min(60, 2 ** ep.failures)
                last_error = (f"HTTPError_{exc.code}" if isinstance(exc, urllib.error.HTTPError)
                              else f"transport_{type(exc).__name__}")
        raise RpcCallError(f"RPC failed ({last_error}); endpoint URLs redacted")

    def _write_ledger(self) -> None:
        if not self.ledger_path:
            return
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc)
        day = now.strftime("%Y-%m-%d")
        rows = []
        for ep in self.endpoints:
            usage = self._group_usage(ep)
            endpoint_usage = self._endpoint_usage(ep)
            monthly_pct = (100 * usage["month_cu"] / ep.monthly_cu_limit if ep.monthly_cu_limit else None)
            daily_pct = (100 * usage["day_cu"] / ep.daily_cu_limit if ep.daily_cu_limit else None)
            rows.append({"date": day, "provider": ep.alias, "chain": ep.chain,
                         "calls": endpoint_usage["day_calls"],
                         "month_calls": endpoint_usage["month_calls"],
                         "calls_by_method": endpoint_usage["day_by_method"],
                         "month_calls_by_method": endpoint_usage["month_by_method"],
                         "estimated_cu": endpoint_usage["day_cu"],
                         "month_estimated_cu": endpoint_usage["month_cu"],
                         "cu_estimate_basis": "published method costs; 1000 CU guard for trace/unpriced methods",
                         "budget_group": ep.budget_group or ep.alias,
                         "group_daily_estimated_cu": usage["day_cu"],
                         "group_monthly_estimated_cu": usage["month_cu"],
                         "external_account_usage_baseline": "unknown" if ep.budget_group else "unknown",
                         "ledger_monthly_quota_pct_lower_bound": monthly_pct,
                         "ledger_daily_quota_pct_lower_bound": daily_pct,
                         "quota_state": ep.quota_state,
                         "chain_id_expected": ep.expected_chain_id,
                         "chain_id_verified": ep.verified_chain_id,
                         "disabled_reason": ep.disabled_reason,
                         "warning": bool((monthly_pct is not None and monthly_pct >= 80) or
                                         (daily_pct is not None and daily_pct >= 80)),
                         "rate_throttled": bool(ep.rps <= 0.1)})
        self.ledger_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n")


class RpcCallError(RuntimeError):
    pass
