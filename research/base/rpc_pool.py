"""Small read-only JSON-RPC pool for Base research.

Credentials are parsed from the user's env file without executing shell code.
Never include endpoint URLs or exception messages in output: Alchemy URLs hold keys.
"""
from __future__ import annotations

import json
import fcntl
import hashlib
import itertools
import os
import re
import urllib.parse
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
USER_AGENT = "Mozilla/5.0 base-research/0.1"
ENV_ALLOWLIST = frozenset({"RPC_BASE_ALCHEMY_HTTP", "RPC_OP_ALCHEMY_HTTP", "BLOCKSCOUT_PRO_API_KEY"})
BLOCKSCOUT_PRO_DAILY_CREDITS = 100_000
BLOCKSCOUT_PRO_CURSOR_KEYS = frozenset({"block_number", "index", "items_count"})
BLOCKSCOUT_PRO_TX_CURSOR_KEYS = BLOCKSCOUT_PRO_CURSOR_KEYS | frozenset({"transaction_index"})
CU_ESTIMATES = {
    "web3_clientVersion": 20, "web3_sha3": 20, "net_version": 0,
    "eth_chainId": 0, "eth_blockNumber": 10, "eth_getBlockByHash": 20,
    "eth_getBlockByNumber": 20, "eth_getTransactionByHash": 20,
    "eth_getTransactionReceipt": 20, "eth_getLogs": 60, "eth_getCode": 20,
    "eth_getStorageAt": 20, "eth_getBalance": 20, "eth_getTransactionCount": 20,
    "eth_call": 26, "eth_estimateGas": 20, "eth_gasPrice": 20,
    "eth_maxPriorityFeePerGas": 10, "eth_feeHistory": 10, "eth_syncing": 0,
    "eth_getProof": 20, "debug_traceTransaction": 40,
    "trace_transaction": 40, "trace_block": 20, "trace_filter": 40,
}
FREE_MONTHLY_CU = 30_000_000
HISTORICAL_STATE_METHODS = frozenset({
    "eth_call", "eth_getCode", "eth_getStorageAt", "eth_getBalance",
    "eth_getTransactionCount", "eth_getProof",
})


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
    transport_kind: str = "rpc_http"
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
    normal_rps: float | None = None
    capabilities: set[str] | None = None
    max_log_span: int | None = None
    archive: bool = False
    archive_max_depth_blocks: int = 0
    archive_probe_block: int | None = None
    ewma_latency_ms: float = 0.0
    successes: int = 0
    last_health_check: float = 0.0
    last_head_observed: float = 0.0
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    @property
    def quota_state(self) -> str:
        return "known" if self.monthly_cu_limit is not None else "unknown"


class RpcPool:
    def __init__(self, endpoints: list[Endpoint], *, ledger_path: Path | None = None,
                 transport: Callable[[str, dict[str, Any], float], dict[str, Any]] | None = None,
                 start_rps: float = 0.5, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], datetime] | None = None):
        if ledger_path is not None and ledger_path.suffix.lower() == ".jsonl":
            raise ValueError("ledger_path must name the JSON snapshot; RpcPool derives the .jsonl event path")
        self.endpoints = endpoints
        for ep in endpoints:
            ep.rps = min(ep.rps, start_rps)
            ep.normal_rps = ep.rps
        self.ledger_path = ledger_path
        self.state_path = ledger_path.with_suffix(".state.json") if ledger_path else None
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._state_lock = threading.RLock()
        self._lock_handle = None
        if self.state_path:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state = self._load_state()
        self.transport = transport or self._http
        self.sleep = sleep
        self._blockscout_pro_api_key: str | None = None
        self._next: Counter = Counter()
        self._cursor_lock = threading.Lock()
        self._wrr_current: Counter = Counter()

    def close(self) -> None:
        """Compatibility no-op; each ledger append holds only a short file lock."""
        if self._lock_handle:
            fcntl.flock(self._lock_handle.fileno(), fcntl.LOCK_UN)
            self._lock_handle.close()
            self._lock_handle = None

    def _load_state(self) -> dict[str, Any]:
        now = self._now_utc()
        fresh = {"utc_day": now.strftime("%Y-%m-%d"), "utc_month": now.strftime("%Y-%m"),
                 "groups": {}, "endpoints": {}}
        if self.state_path and self.state_path.exists():
            try:
                saved = json.loads(self.state_path.read_text(encoding="utf-8"))
                if saved.get("utc_month") == fresh["utc_month"]:
                    saved.setdefault("groups", {})
                    saved.setdefault("endpoints", {})
                    self._state = saved
                    self._rollover_buckets()
                    return self._state
            except (OSError, ValueError, TypeError):
                pass
        return fresh

    def _now_utc(self) -> datetime:
        value = self.clock()
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def _rollover_buckets_locked(self) -> None:
        now = self._now_utc()
        day, month = now.strftime("%Y-%m-%d"), now.strftime("%Y-%m")
        if self._state.get("utc_month") != month:
            for group in self._state.setdefault("groups", {}).values():
                group["day_cu"] = group["month_cu"] = 0
                group["day_unpriced_methods"] = group["month_unpriced_methods"] = []
            for usage in self._state.setdefault("endpoints", {}).values():
                usage.update({"day_calls": 0, "month_calls": 0, "day_cu": 0, "month_cu": 0,
                              "day_by_method": {}, "month_by_method": {}})
        elif self._state.get("utc_day") != day:
            for group in self._state.setdefault("groups", {}).values():
                group["day_cu"] = 0
                group["day_unpriced_methods"] = []
            for usage in self._state.setdefault("endpoints", {}).values():
                usage.update({"day_calls": 0, "day_cu": 0, "day_by_method": {}})
        if self._state.get("utc_day") != day or self._state.get("utc_month") != month:
            for ep in self.endpoints:
                if ep.normal_rps is not None:
                    ep.rps = ep.normal_rps
        self._state["utc_day"], self._state["utc_month"] = day, month

    def _rollover_buckets(self) -> None:
        with self._state_lock:
            self._rollover_buckets_locked()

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
        with self._state_lock:
            lockpath=self.state_path.with_suffix(self.state_path.suffix+".lock") if self.state_path else None
            lockfile=lockpath.open("a+") if lockpath else None
            if lockfile: fcntl.flock(lockfile.fileno(),fcntl.LOCK_EX)
            if self.state_path and self.state_path.exists():
                try: self._state=json.loads(self.state_path.read_text())
                except (OSError,ValueError): pass
            self._rollover_buckets_locked()
            estimate = CU_ESTIMATES.get(method)
            ep.calls[method] += 1
            group = self._group_usage(ep)
            usage = self._endpoint_usage(ep)
            if estimate is None:
                group.setdefault("day_unpriced_methods", [])
                group.setdefault("month_unpriced_methods", [])
                for key in ("day_unpriced_methods", "month_unpriced_methods"):
                    if method not in group[key]:
                        group[key].append(method)
                usage.setdefault("unpriced_methods", [])
                if method not in usage["unpriced_methods"]:
                    usage["unpriced_methods"].append(method)
            else:
                ep.estimated_cu += estimate
                group["day_cu"] += estimate
                group["month_cu"] += estimate
                usage["day_cu"] += estimate
                usage["month_cu"] += estimate
            usage["day_calls"] += 1
            usage["month_calls"] += 1
            usage["day_by_method"][method] = usage["day_by_method"].get(method, 0) + 1
            usage["month_by_method"][method] = usage["month_by_method"].get(method, 0) + 1
            if self.state_path:
                tmp=self.state_path.with_name(self.state_path.name+".tmp")
                tmp.write_text(json.dumps(self._state),encoding="utf-8"); tmp.replace(self.state_path)
            if lockfile:
                fcntl.flock(lockfile.fileno(),fcntl.LOCK_UN); lockfile.close()

    def _refresh_state(self) -> None:
        if not self.state_path: return
        lockpath=self.state_path.with_suffix(self.state_path.suffix+".lock")
        with lockpath.open("a+") as lockfile:
            fcntl.flock(lockfile.fileno(),fcntl.LOCK_EX)
            try: self._state=json.loads(self.state_path.read_text())
            except (OSError,ValueError): pass
            self._rollover_buckets_locked()
            fcntl.flock(lockfile.fileno(),fcntl.LOCK_UN)

    def _persist_state(self) -> None:
        # Every counter mutation is written atomically inside _record_call's short lock.
        return

    @classmethod
    def from_env(cls, *, env_path: Path | None = None, ledger_path: Path | None = None,
                 public_endpoints: bool = True, start_rps: float = 0.5) -> "RpcPool":
        env_path = env_path or Path.home() / ".config/mev-research/base_rpc.env"
        values = read_env_file(env_path)
        if ledger_path is None:
            ledger_path = Path("/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json")
        # The supplied user direction limits this task to these two named keys.
        definitions = [("alchemy_base", "base", values.get("RPC_BASE_ALCHEMY_HTTP")),
                       ("alchemy_op", "optimism", values.get("RPC_OP_ALCHEMY_HTTP"))]
        eps = [Endpoint(alias, chain, url, rps=start_rps, budget_group="alchemy_account",
                        capabilities=set(READ_METHODS), max_log_span=10, archive=True,
                        archive_max_depth_blocks=100_000)
               for alias, chain, url in definitions if url]
        for ep in eps:
            ep.expected_chain_id = 8453 if ep.chain == "base" else 10
        if public_endpoints:
            manifest_path=Path(__file__).with_name("public_rpc_endpoints.json")
            cap_path=Path(__file__).with_name("public_rpc_capability_manifest.json")
            try: manifest=json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError,ValueError): manifest={"chains":{}}
            try: caps=json.loads(cap_path.read_text(encoding="utf-8"))
            except (OSError,ValueError): caps={"chains":{}}
            chain_ids={"base":8453,"optimism":10}
            for chain,definition in manifest.get("chains",{}).items():
                for item in definition.get("endpoints",[]):
                    if item.get("enabled") and item.get("transport") in {"http","ws"}:
                        measured=caps.get("chains",{}).get(chain,{}).get(item.get("alias"),{})
                        eps.append(Endpoint(item["alias"],chain,item["url"],transport_kind="rpc_http" if item["transport"]=="http" else "ws",
                            rps=start_rps,monthly_cu_limit=None,expected_chain_id=chain_ids.get(chain),
                            capabilities=set(measured.get("capabilities",["eth_chainId","eth_blockNumber","eth_getCode"])),
                            max_log_span=measured.get("max_supported_tested_log_span"),
                            archive=bool(measured.get("archive",False)),
                            archive_max_depth_blocks=int(measured.get("archive_max_depth_blocks",0)),
                            archive_probe_block=(int(measured["archive_probe_block_tag"], 16)
                                if isinstance(measured.get("archive_probe_block_tag"), str) and measured["archive_probe_block_tag"].startswith("0x")
                                else measured.get("archive_verified_block"))))
        pool=cls(eps, ledger_path=ledger_path, start_rps=start_rps)
        key=values.get("BLOCKSCOUT_PRO_API_KEY")
        if key and re.fullmatch(r"[A-Za-z0-9_-]{8,256}",key):
            pool._blockscout_pro_api_key=key
        return pool

    @staticmethod
    def _http(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read())

    def _reserve_rate(self, ep: Endpoint) -> None:
        """Cross-process rate reservation; only the short reservation is locked."""
        if not self.ledger_path:
            delay=max(0,1/max(ep.rps,.001)-(time.monotonic()-ep.last_call))
            if delay: self.sleep(delay)
            ep.last_call=time.monotonic(); return
        path=self.ledger_path.with_name("provider_rate_state.json")
        lock=path.with_suffix(".lock")
        path.parent.mkdir(parents=True,exist_ok=True)
        with lock.open("a+") as lockfile:
            fcntl.flock(lockfile.fileno(),fcntl.LOCK_EX)
            try: state=json.loads(path.read_text())
            except (OSError,ValueError): state={}
            if ep.alias == "blockscout_pro":
                credit=state.get("credits:blockscout_pro")
                today=self._now_utc().strftime("%Y-%m-%d")
                if isinstance(credit,dict) and credit.get("utc_day")==today:
                    if credit.get("state")!="measured" or int(credit.get("remaining",0)) <= int(credit.get("limit",BLOCKSCOUT_PRO_DAILY_CREDITS)*0.2):
                        ep.rps=min(ep.rps,0.1)
                    elif ep.normal_rps is not None:
                        ep.rps=ep.normal_rps
            now=time.time(); interval=1/max(ep.rps,.001)
            allowed=max(now,float(state.get(ep.alias,0)),float(state.get("cooldown:"+ep.alias,0)))
            state[ep.alias]=allowed+interval
            path.write_text(json.dumps(state))
            fcntl.flock(lockfile.fileno(),fcntl.LOCK_UN)
        if allowed>now: self.sleep(allowed-now)
        ep.last_call=time.monotonic()

    def _set_shared_cooldown(self, ep: Endpoint, seconds: float) -> None:
        if not self.ledger_path: return
        path=self.ledger_path.with_name("provider_rate_state.json"); lock=path.with_suffix(".lock")
        with lock.open("a+") as lockfile:
            fcntl.flock(lockfile.fileno(),fcntl.LOCK_EX)
            try: state=json.loads(path.read_text())
            except (OSError,ValueError): state={}
            state["cooldown:"+ep.alias]=time.time()+seconds
            path.write_text(json.dumps(state))
            fcntl.flock(lockfile.fileno(),fcntl.LOCK_UN)

    def _pick(self, chain: str, options: list[Endpoint]) -> Endpoint:
        if not options:
            raise RpcCallError(f"No eligible endpoint for chain {chain}")
        # Smooth weighted round robin: success rate, observed lag and latency shape weights.
        heads=[getattr(e,"last_head",0) for e in options]
        top=max(heads,default=0)
        weights={e.alias:max(.05,(e.successes+1)/(e.failures+1)/(1+(e.ewma_latency_ms or 0)/1000)/(1+(top-getattr(e,"last_head",0)))) for e in options}
        with self._cursor_lock:
            total=sum(weights.values())
            for e in options: self._wrr_current[e.alias]+=weights[e.alias]
            candidate=max(options,key=lambda e:self._wrr_current[e.alias])
            self._wrr_current[candidate.alias]-=total
        now = time.monotonic()
        if candidate.cooldown_until <= now: return candidate
        healthy=[e for e in options if e.cooldown_until<=now]
        if healthy: return min(healthy,key=lambda e:e.cooldown_until)
        candidate = min(options, key=lambda e: e.cooldown_until)
        self.sleep(max(0, candidate.cooldown_until - now))
        return candidate

    def call(self, chain: str, method: str, params: list[Any] | None = None,
             *, timeout: float = 20.0, retries: int | None = None,
             endpoint_alias: str | None = None, return_meta: bool = False,
             _skip_health: bool = False) -> Any:
        if method not in READ_METHODS:
            raise ValueError(f"RPC method is not on read allowlist: {method}")
        last_error = "unavailable"
        params = params or []
        requested_span = None
        if method == "eth_getLogs" and params and isinstance(params[0], dict):
            filt = params[0]
            try:
                lo, hi = int(filt["fromBlock"], 16), int(filt["toBlock"], 16)
                requested_span = hi - lo + 1
            except (KeyError, TypeError, ValueError):
                pass
        historical = False
        historical_depth = 0
        blocknum = None
        if method in HISTORICAL_STATE_METHODS and params and isinstance(params[-1], str) and params[-1].startswith("0x"):
            try:
                blocknum = int(params[-1], 16)
                heads = [getattr(e, "last_head", 0) for e in self.endpoints if e.chain == chain and getattr(e,"last_head",0)>0]
                historical = not heads or blocknum < max(heads)
                historical_depth=max(heads)-blocknum if heads else 2**63-1
            except ValueError:
                historical=True; historical_depth=2**63-1
        all_chain = [e for e in self.endpoints if e.chain == chain and e.transport_kind=="rpc_http" and
                     (endpoint_alias is None or e.alias == endpoint_alias)]
        public_all=[e for e in all_chain if not e.alias.startswith("alchemy_")]
        alchemy_all=[e for e in all_chain if e.alias.startswith("alchemy_")]
        capability_gated = method == "eth_getLogs" or method.startswith("debug_") or method.startswith("trace_") or (method in HISTORICAL_STATE_METHODS and historical)
        def method_allowed(ep: Endpoint) -> bool:
            # Method/capability manifests are intentionally incomplete for ordinary reads.
            # Try those against the public pool; keep logs, archive calls, and traces strict.
            if not capability_gated:
                return True
            return ep.capabilities is not None and method in ep.capabilities
        method_public=[e for e in public_all if
                    method_allowed(e) and
                    (requested_span is None or (e.max_log_span is not None and requested_span<=e.max_log_span) or
                     (requested_span == 1 and e.max_log_span is None)) and
                    (not historical or (e.archive and (blocknum==e.archive_probe_block or historical_depth<=e.archive_max_depth_blocks)))]
        eligible = [e for e in all_chain if
                    method_allowed(e) and
                    (requested_span is None or (e.max_log_span is not None and requested_span <= e.max_log_span) or
                     (requested_span == 1 and e.max_log_span is None)) and
                    (not historical or (e.archive and (blocknum==e.archive_probe_block or historical_depth<=e.archive_max_depth_blocks)))]
        fallback_reason = "all_public_failed"
        if not public_all:
            fallback_reason = "no_public_endpoint_configured"
        elif not method_public:
            if all(e.disabled_reason for e in public_all):
                fallback_reason = "public_endpoint_disabled"
            elif method.startswith("debug_") or method.startswith("trace_") or (method == "eth_getLogs" and not any(e.capabilities and method in e.capabilities for e in public_all)):
                fallback_reason = "public_method_unverified"
            elif method == "eth_getLogs":
                fallback_reason = "public_log_span_unverified"
            elif method in HISTORICAL_STATE_METHODS and historical:
                fallback_reason = "public_historical_depth_unverified"
            else:
                fallback_reason = "public_route_unavailable"
        tried_public: set[str] = set()
        allow_alchemy=False
        attempt_limit = retries + 1 if retries is not None else max(3, len(public_all) + 1)
        for attempt in range(attempt_limit):
            current_public=[e for e in method_public if e.alias not in tried_public and not e.disabled_reason]
            if current_public and not allow_alchemy: candidates=current_public
            else:
                allow_alchemy=True
                candidates=[e for e in eligible if e.alias.startswith("alchemy_") and not e.disabled_reason]
            if not candidates and allow_alchemy: candidates=[e for e in method_public if not e.disabled_reason]
            try:
                ep = self._pick(chain,candidates)
            except RpcCallError as exc:
                last_error = str(exc)
                break
            with ep.lock:
                if ep.expected_chain_id is not None and ep.verified_chain_id is None:
                    # Verify configured chain before any evidence-producing call.
                    self._reserve_rate(ep)
                    check_id,check_attempt=self._ledger_event(ep,"eth_chainId","begin")
                    self._record_call(ep, "eth_chainId")
                    self._persist_state()
                    self._write_ledger()
                    try:
                        check = self.transport(ep.url, {"jsonrpc": "2.0", "id": 1,
                            "method": "eth_chainId", "params": []}, timeout)
                        self._ledger_event(ep,"eth_chainId","success",request_id=check_id,attempt_id=check_attempt)
                        actual = int(check["result"], 16) if "result" in check else None
                        if actual != ep.expected_chain_id:
                            ep.disabled_reason = "chain_id_mismatch"
                            if not ep.alias.startswith("alchemy_"): tried_public.add(ep.alias)
                            last_error = (f"chain_id_mismatch_expected_{ep.expected_chain_id}_"
                                          f"actual_{actual if actual is not None else 'invalid'}")
                            self._write_ledger()
                            continue
                        ep.verified_chain_id = actual
                        if method == "eth_chainId":
                            value=hex(actual)
                            if return_meta:
                                return {"result":value,"provider":ep.alias,"request_id":check_id,"attempt_id":check_attempt}
                            return value
                    except Exception as exc:
                        self._ledger_event(ep,"eth_chainId","error",type(exc).__name__,check_id,check_attempt)
                        ep.failures += 1
                        ep.cooldown_until = time.monotonic() + min(60, 2 ** ep.failures)
                        last_error = f"chain_check_{type(exc).__name__}"
                        if not ep.alias.startswith("alchemy_"): tried_public.add(ep.alias)
                        self._write_ledger()
                        continue
                if ep.expected_chain_id is not None and not _skip_health and method not in {"eth_chainId","eth_blockNumber"} and time.monotonic()-ep.last_health_check>300:
                    health=self.health_check(ep)
                    ep.last_health_check=time.monotonic()
                    if not health.get("ok"):
                        last_error="health_check_failed_or_head_lag"; tried_public.add(ep.alias)
                        continue
                self._refresh_state()
                usage = self._group_usage(ep)
                monthly_cap = ep.monthly_cu_limit
                daily_cap = ep.daily_cu_limit
                monthly_hit = monthly_cap is not None and usage["month_cu"] >= .8 * monthly_cap
                daily_hit = daily_cap is not None and usage["day_cu"] >= .8 * daily_cap
                if monthly_hit or daily_hit or method not in CU_ESTIMATES:
                    ep.rps = min(ep.rps, 0.1)
                self._reserve_rate(ep)
                started = time.monotonic()
                request_id, attempt_id = self._ledger_event(ep, method, "begin", fallback_reason if ep.alias.startswith("alchemy_") else None)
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
                    self._ledger_event(ep, method, "error", last_error, request_id, attempt_id)
                    raise RpcCallError(last_error)
                ep.failures = 0
                ep.successes += 1
                elapsed = (time.monotonic() - started) * 1000
                ep.ewma_latency_ms = elapsed if not ep.ewma_latency_ms else .25 * elapsed + .75 * ep.ewma_latency_ms
                if method == "eth_blockNumber":
                    try:
                        ep.last_head = int(response.get("result", "0x0"), 16)
                        ep.last_head_observed=time.monotonic()
                    except (TypeError, ValueError): pass
                self._ledger_event(ep, method, "success", request_id=request_id, attempt_id=attempt_id, latency_ms=elapsed)
                self._write_ledger()
                result=response.get("result")
                if method=="eth_getLogs" and not getattr(self,"_consistency_guard",False):
                    import random
                    if len(public_all)>=2 and random.random() <= .05:
                        check=self.compare_logs(chain,params,sample_rate=1.0,source_alias=ep.alias)
                        if check and check.get("status")=="dispute":
                            last_error="sampled_logs_dispute_result_unverified"
                            raise LogDisputeError("sampled eth_getLogs mismatch; result marked unverified",
                                {"status":"dispute","result":result,"provider":ep.alias,
                                 "request_id":request_id,"attempt_id":attempt_id,"comparison":check})
                if return_meta:
                    return {"result":result,"provider":ep.alias,"request_id":request_id,"attempt_id":attempt_id}
                return result
            except RpcCallError as exc:
                if isinstance(exc,LogDisputeError): raise
                ep.failures += 1
                ep.cooldown_until = time.monotonic() + min(60, 2 ** ep.failures)
                if not ep.alias.startswith("alchemy_"):
                    tried_public.add(ep.alias)
            except Exception as exc:  # Never surface exception text: it may contain URL/key.
                ep.failures += 1
                ep.cooldown_until = time.monotonic() + min(60, 2 ** ep.failures)
                last_error = (f"HTTPError_{exc.code}" if isinstance(exc, urllib.error.HTTPError)
                              else f"transport_{type(exc).__name__}")
                if isinstance(exc,urllib.error.HTTPError) and exc.code in (403,429):
                    self._set_shared_cooldown(ep,min(120,2**ep.failures))
                self._ledger_event(ep, method, "error", last_error, request_id, attempt_id)
                if not ep.alias.startswith("alchemy_"):
                    tried_public.add(ep.alias)
        raise RpcCallError(f"RPC failed ({last_error}); endpoint URLs redacted")

    def get_address_logs(self, chain: str, address: str, *, page: dict[str, Any] | None = None,
                         timeout: float = 20.0, return_meta: bool = False) -> dict[str, Any]:
        """Read one Blockscout v2 address-logs page; pagination remains caller-owned."""
        if not re.fullmatch(r"0x[0-9a-fA-F]{40}", address):
            raise ValueError("invalid address")
        if self._blockscout_pro_api_key:
            return self.get_blockscout_pro_address_logs(chain,address,page=page,timeout=timeout,return_meta=return_meta)
        host = {"base": "https://base.blockscout.com", "optimism": "https://optimism.blockscout.com"}.get(chain)
        if not host:
            raise ValueError("unsupported chain")
        qs = urllib.parse.urlencode(page or {}, doseq=True)
        url = f"{host}/api/v2/addresses/{address}/logs" + (f"?{qs}" if qs else "")
        return self._rest(url, "blockscout_" + chain, chain, "address_logs", timeout,return_meta=return_meta)

    def get_blockscout_pro_address_logs(self, chain: str, address: str, *,
                                        page: dict[str, Any] | None = None,
                                        timeout: float = 20.0,
                                        return_meta: bool = False) -> dict[str, Any]:
        """Read one allowlisted Blockscout PRO address-logs page with the shared credit/rate ledger."""
        if not self._blockscout_pro_api_key:
            raise RpcCallError("Blockscout PRO API key is not configured")
        chain_ids={"base":8453,"optimism":10}
        if chain not in chain_ids or not re.fullmatch(r"0x[0-9a-fA-F]{40}",address):
            raise ValueError("unsupported Blockscout PRO chain or address")
        cursor=page or {}
        if not isinstance(cursor,dict) or set(cursor)-BLOCKSCOUT_PRO_CURSOR_KEYS:
            raise ValueError("unsupported Blockscout PRO cursor parameters")
        if any(not ((type(v) is int and v>=0) or (isinstance(v,str) and re.fullmatch(r"\d+",v)))
               for v in cursor.values()):
            raise ValueError("unsupported Blockscout PRO cursor value")
        qs=urllib.parse.urlencode(cursor)
        url=f"https://api.blockscout.com/{chain_ids[chain]}/api/v2/addresses/{address}/logs"+(f"?{qs}" if qs else "")
        return self._rest(url,"blockscout_pro",chain,"blockscout_pro_address_logs",timeout,
                          return_meta=return_meta,auth_token=self._blockscout_pro_api_key,
                          track_blockscout_credits=True)

    def get_blockscout_pro_transaction(self, chain: str, tx_hash: str, *,
                                       resource: str = "transaction",
                                       page: dict[str, Any] | None = None,
                                       timeout: float = 20.0,
                                       return_meta: bool = True) -> dict[str, Any]:
        """Read a fixed Blockscout PRO transaction resource for a known hash."""
        chain_ids = {"base": 8453, "optimism": 10}
        paths = {
            "transaction": "",
            "logs": "/logs",
            "token-transfers": "/token-transfers",
            "internal-transactions": "/internal-transactions",
        }
        if not self._blockscout_pro_api_key:
            raise RpcCallError("Blockscout PRO API key is not configured")
        if chain not in chain_ids or not re.fullmatch(r"0x[a-fA-F0-9]{64}", tx_hash):
            raise ValueError("unsupported Blockscout PRO chain or transaction hash")
        if resource not in paths:
            raise ValueError("unsupported Blockscout PRO transaction resource")
        cursor = page or {}
        if resource not in {"logs", "token-transfers", "internal-transactions"} and cursor:
            raise ValueError("pagination is not supported for this Blockscout PRO resource")
        if (not isinstance(cursor, dict) or set(cursor) - BLOCKSCOUT_PRO_TX_CURSOR_KEYS or
            any(not ((type(v) is int and v >= 0) or (isinstance(v, str) and re.fullmatch(r"\d+", v)))
                for v in cursor.values())):
            raise ValueError("unsupported Blockscout PRO transaction cursor")
        url = (f"https://api.blockscout.com/{chain_ids[chain]}/api/v2/transactions/"
               f"{tx_hash}{paths[resource]}")
        if cursor:
            url += "?" + urllib.parse.urlencode(cursor)
        method = "blockscout_pro_tx_" + resource.replace("-", "_")
        return self._rest(url, "blockscout_pro", chain, method, timeout,
                          return_meta=return_meta, auth_token=self._blockscout_pro_api_key,
                          track_blockscout_credits=True, rate_limit=0.1)

    http_get = get_address_logs

    def get_json(self, chain: str, path: str, params: dict[str, Any] | None = None,
                 *, timeout: float = 20.0, return_meta: bool = False) -> Any:
        """GET restricted Blockscout JSON endpoints; callers cannot supply a host or URL."""
        roots = {"base": "https://base.blockscout.com", "optimism": "https://optimism.blockscout.com"}
        if chain not in roots or not re.fullmatch(r"/api(?:/v2)?(?:/[A-Za-z0-9_./{}-]+)?", path):
            raise ValueError("GET path is outside Blockscout allowlist")
        if ".." in path or path.startswith("//") or "?" in path or "#" in path:
            raise ValueError("GET path is outside Blockscout allowlist")
        if not (path == "/api" or path.startswith("/api/v2/addresses/") or
                path.startswith("/api/v2/transactions/")):
            raise ValueError("GET path is outside Blockscout allowlist")
        if path=="/api" and (not params or params.get("module")!="logs" or params.get("action")!="getLogs"):
            raise ValueError("legacy Blockscout API is restricted to logs.getLogs")
        pro_match=re.fullmatch(r"/api/v2/addresses/(0x[0-9a-fA-F]{40})/logs",path)
        if pro_match and self._blockscout_pro_api_key:
            return self.get_blockscout_pro_address_logs(chain,pro_match.group(1),page=params,timeout=timeout,return_meta=return_meta)
        qs = urllib.parse.urlencode(params or {}, doseq=True)
        url = roots[chain] + path + ("?" + qs if qs else "")
        return self._rest(url, "blockscout_" + chain, chain, "blockscout_get", timeout,return_meta=return_meta)

    def get_uniswapx_orders(self, *, timeout: float = 20.0,
                            return_meta: bool = False) -> Any:
        """Fetch the single public Base UniswapX open-order query via the shared ledger."""
        params = {
            "orderStatus": "open",
            "chainId": "8453",
            "orderType": "Dutch_V3",
            "limit": "50",
        }
        url = "https://api.uniswap.org/v2/orders?" + urllib.parse.urlencode(params)
        return self._rest(url, "uniswapx_base_orders", "base", "uniswapx_orders",
                          timeout, return_meta=return_meta)

    def get_uniswapx_order_terminal(self, order_hash: str, *,
                                    timeout: float = 20.0,
                                    return_meta: bool = True) -> Any:
        """Read one known UniswapX order's filled state from the fixed public Base API."""
        if not isinstance(order_hash, str) or not re.fullmatch(r"0x[a-fA-F0-9]{64}", order_hash):
            raise ValueError("invalid UniswapX order hash")
        params = {
            "orderHash": order_hash,
            "orderStatus": "filled",
            "chainId": "8453",
            "limit": "1",
        }
        url = "https://api.uniswap.org/v2/orders?" + urllib.parse.urlencode(params)
        return self._rest(url, "uniswapx_base_terminal", "base", "uniswapx_order_terminal",
                          timeout, return_meta=return_meta, rate_limit=0.1)

    def query_morpho_graphql(self, query: str, variables: dict[str, Any] | None = None, *,
                             timeout: float = 20.0, return_meta: bool = True) -> Any:
        """Execute one read-only GraphQL query against Morpho's fixed public endpoint."""
        if not isinstance(query, str) or not query.strip() or len(query.encode("utf-8")) > 64_000:
            raise ValueError("invalid GraphQL query")
        if re.search(r"\b(mutation|subscription)\b", query, re.I) or not re.match(r"\s*(query\b|\{)", query):
            raise ValueError("only GraphQL query operations are allowed")
        if variables is not None and not isinstance(variables, dict):
            raise ValueError("GraphQL variables must be an object")
        endpoint = next((e for e in self.endpoints if e.alias == "morpho_graphql"), None)
        if endpoint is None:
            endpoint = Endpoint("morpho_graphql", "multichain", "https://api.morpho.org/graphql",
                                transport_kind="rest", monthly_cu_limit=None, rps=0.2,
                                normal_rps=0.2)
            self.endpoints.append(endpoint)
        payload = {"query": query, "variables": variables or {}}
        with endpoint.lock:
            self._reserve_rate(endpoint)
            request_id, attempt_id = self._ledger_event(endpoint, "morpho_graphql_query", "begin")
            self._record_call(endpoint, "morpho_graphql_query")
            started = time.monotonic()
            raw = None
            status = None
            try:
                status, headers, raw = self._morpho_graphql_post(payload, timeout)
                if len(raw) > 20 * 1024 * 1024:
                    raise ValueError("response exceeds configured size limit")
                body = json.loads(raw)
                if not isinstance(body, dict):
                    raise ValueError("response is not a JSON object")
                if body.get("errors"):
                    digest = hashlib.sha256(raw).hexdigest()
                    self._ledger_event(endpoint, "morpho_graphql_query", "error", "graphql_errors",
                                       request_id, attempt_id, (time.monotonic()-started)*1000,
                                       details={"raw_sha256": digest, "http_status": status})
                    self._write_ledger()
                    error = RpcCallError("Morpho GraphQL query returned errors")
                    error.details = {"body": body, "provider": "morpho_graphql", "request_id": request_id,
                                     "attempt_id": attempt_id, "raw_sha256": digest,
                                     "http_status": status, "raw_text": raw.decode("utf-8", "replace")}
                    raise error
                if body.get("data") is None:
                    digest = hashlib.sha256(raw).hexdigest()
                    self._ledger_event(endpoint, "morpho_graphql_query", "error", "graphql_data_null",
                                       request_id, attempt_id, (time.monotonic()-started)*1000,
                                       details={"raw_sha256": digest, "http_status": status})
                    self._write_ledger()
                    error = RpcCallError("Morpho GraphQL returned null data")
                    error.details = {"body": body, "provider": "morpho_graphql", "request_id": request_id,
                                     "attempt_id": attempt_id, "raw_sha256": digest,
                                     "http_status": status, "raw_text": raw.decode("utf-8", "replace"),
                                     "error_type": "graphql_data_null"}
                    raise error
                digest = hashlib.sha256(raw).hexdigest()
                self._ledger_event(endpoint, "morpho_graphql_query", "success", request_id=request_id,
                                   attempt_id=attempt_id, latency_ms=(time.monotonic()-started)*1000,
                                   details={"raw_sha256": digest, "http_status": status})
                self._write_ledger()
                result = {"body": body, "provider": "morpho_graphql", "request_id": request_id,
                          "attempt_id": attempt_id, "raw_sha256": digest, "http_status": status,
                          "raw_text": raw.decode("utf-8", "replace")}
                return result if return_meta else body
            except RpcCallError:
                raise
            except Exception as exc:
                if isinstance(exc, urllib.error.HTTPError):
                    safe_reason = f"HTTPError_{exc.code}"
                    if exc.code in (403, 429):
                        endpoint.failures += 1
                        self._set_shared_cooldown(endpoint, min(120, 2 ** endpoint.failures))
                elif isinstance(exc, urllib.error.URLError):
                    safe_reason = f"URLError_{type(exc.reason).__name__}"
                else:
                    safe_reason = type(exc).__name__
                digest = hashlib.sha256(raw).hexdigest() if isinstance(raw, bytes) else None
                self._ledger_event(endpoint, "morpho_graphql_query", "error", safe_reason,
                                   request_id, attempt_id, (time.monotonic()-started)*1000,
                                   details={"raw_sha256": digest, "http_status": status})
                self._write_ledger()
                error = RpcCallError(f"Morpho GraphQL failed ({safe_reason})")
                error.details = {"provider": "morpho_graphql", "request_id": request_id,
                                 "attempt_id": attempt_id, "raw_sha256": digest,
                                 "http_status": status, "error_type": safe_reason}
                if isinstance(raw, bytes):
                    error.details["raw_text"] = raw.decode("utf-8", "replace")
                raise error from None

    get_morpho_graphql = query_morpho_graphql

    @staticmethod
    def _morpho_graphql_post(payload: dict[str, Any], timeout: float) -> tuple[int, Any, bytes]:
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        request = urllib.request.Request(
            "https://api.morpho.org/graphql", data=data, method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json",
                     "User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(getattr(response, "status", 200)), response.headers, response.read(20 * 1024 * 1024 + 1)

    def get_blockscout_logs(self, chain: str, address: str, params: dict[str, Any],
                            *, api: str = "v2", timeout: float = 20.0,
                            return_meta: bool = False) -> Any:
        if not re.fullmatch(r"0x[0-9a-fA-F]{40}", address):
            raise ValueError("invalid address")
        if api == "v2":
            return self.get_json(chain, f"/api/v2/addresses/{address}/logs", params, timeout=timeout,return_meta=return_meta)
        if api == "etherscan":
            allowed={"module","action","address","fromBlock","toBlock","topic0","page","offset","sort"}
            if set(params)-allowed or params.get("module") != "logs" or params.get("action") != "getLogs":
                raise ValueError("unsupported Blockscout logs parameters")
            return self.get_json(chain,"/api",params,timeout=timeout,return_meta=return_meta)
        raise ValueError("unsupported Blockscout API")

    def _rest(self, url: str, alias: str, chain: str, method: str, timeout: float,
              *, return_meta: bool = False, auth_token: str | None = None,
              track_blockscout_credits: bool = False,
              rate_limit: float = 0.5) -> dict[str, Any]:
        ep = next((e for e in self.endpoints if e.alias == alias), None)
        if ep is None:
            ep = Endpoint(alias, chain, url, transport_kind="rest",monthly_cu_limit=None,
                          rps=0.1 if track_blockscout_credits else rate_limit,
                          normal_rps=0.1 if track_blockscout_credits else rate_limit,
                          budget_group="blockscout_pro_account" if track_blockscout_credits else None)
            self.endpoints.append(ep)
        with ep.lock:
            ep.chain=chain
            self._reserve_rate(ep)
            reqid, attemptid = self._ledger_event(ep, method, "begin")
            self._record_call(ep, method)
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
            if auth_token:
                headers["Authorization"]="Bearer "+auth_token
            request = urllib.request.Request(url, headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=timeout) as resp:
                    body = json.loads(resp.read())
                    credits_remaining=self._safe_credit_header(resp.headers,"x-credits-remaining") if track_blockscout_credits else None
                    credits_used=self._safe_credit_header(resp.headers,"x-credits-used") if track_blockscout_credits else None
                if track_blockscout_credits:
                    self._store_blockscout_credit_state(credits_remaining)
                    if isinstance(body,dict) and isinstance(body.get("next_page_params"),dict):
                        body["next_page_params"]={k:v for k,v in body["next_page_params"].items()
                            if k in BLOCKSCOUT_PRO_CURSOR_KEYS and not re.search(r"key|token|secret",k,re.I)
                            and ((type(v) is int and v>=0) or (isinstance(v,str) and re.fullmatch(r"\d+",v)))}
                details={}
                if track_blockscout_credits:
                    details={"credits_remaining":credits_remaining,"credits_used":credits_used,
                             "credit_limit":BLOCKSCOUT_PRO_DAILY_CREDITS,
                             "credit_state":"measured" if credits_remaining is not None else "unknown"}
                self._ledger_event(ep, method, "success", request_id=reqid, attempt_id=attemptid,details=details)
                self._write_ledger()
                return ({"body":body,"provider":alias,"request_id":reqid,"attempt_id":attemptid,**details}
                        if return_meta else body)
            except Exception as exc:
                if isinstance(exc,urllib.error.HTTPError): status=f"HTTPError_{exc.code}"
                elif isinstance(exc,urllib.error.URLError): status=f"URLError_{type(exc.reason).__name__}"
                else: status=type(exc).__name__
                if isinstance(exc,urllib.error.HTTPError) and exc.code in (403,429):
                    ep.failures+=1; self._set_shared_cooldown(ep,min(120,2**ep.failures))
                self._ledger_event(ep, method, "error", status, reqid, attemptid)
                self._write_ledger()
                raise RpcCallError(f"REST failed ({status})") from None

    @staticmethod
    def _safe_credit_header(headers: Any, name: str) -> int | None:
        try:
            value=headers.get(name)
            return int(value) if value is not None and re.fullmatch(r"\d+",str(value).strip()) else None
        except (AttributeError,TypeError,ValueError):
            return None

    def _store_blockscout_credit_state(self, remaining: int | None) -> None:
        if not self.ledger_path: return
        path=self.ledger_path.with_name("provider_rate_state.json"); lock=path.with_suffix(".lock")
        today=self._now_utc().strftime("%Y-%m-%d")
        with lock.open("a+") as lockfile:
            fcntl.flock(lockfile.fileno(),fcntl.LOCK_EX)
            try: state=json.loads(path.read_text())
            except (OSError,ValueError): state={}
            state["credits:blockscout_pro"]={"remaining":remaining,"limit":BLOCKSCOUT_PRO_DAILY_CREDITS,
                "utc_day":today,"state":"measured" if remaining is not None else "unknown"}
            path.write_text(json.dumps(state))
            fcntl.flock(lockfile.fileno(),fcntl.LOCK_UN)

    @staticmethod
    def log_fingerprint(logs: list[dict[str, Any]]) -> str:
        normalized = sorted((str(x.get("blockHash", "")).lower(), str(x.get("transactionHash", "")).lower(),
                             str(x.get("logIndex", "")).lower(), str(x.get("data", "")).lower(),
                             tuple(str(t).lower() for t in x.get("topics", []))) for x in logs)
        return hashlib.sha256(json.dumps(normalized, separators=(",", ":")).encode()).hexdigest()

    def compare_logs(self, chain: str, params: list[Any], *, sample_rate: float = .05,
                     source_alias: str | None = None) -> dict[str, Any] | None:
        """Explicit sampled two-provider count/hash check; mismatch is recorded, never merged."""
        import random
        if getattr(self,"_consistency_guard",False) or random.random() > sample_rate: return None
        endpoints = [e for e in self.endpoints if e.chain == chain and not e.alias.startswith("alchemy_")
                     and (source_alias is None or e.alias != source_alias)]
        if source_alias:
            endpoints=[next(e for e in self.endpoints if e.alias==source_alias)]+endpoints
        if len(endpoints) < 2: return {"status": "insufficient_sources"}
        outputs = []
        self._consistency_guard=True
        try:
            for ep in endpoints[:2]:
                outputs.append(self.call(chain,"eth_getLogs",params,timeout=20,retries=0,endpoint_alias=ep.alias))
        except RpcCallError as exc:
            return {"status":"incomplete","reason":str(exc)}
        finally:
            self._consistency_guard=False
        result = {"status":"match" if len(outputs[0]) == len(outputs[1]) and self.log_fingerprint(outputs[0]) == self.log_fingerprint(outputs[1]) else "dispute",
                  "counts":[len(outputs[0]),len(outputs[1])], "hashes":[self.log_fingerprint(x) for x in outputs]}
        if result["status"] == "dispute":
            ep = endpoints[0]
            self._ledger_event(ep,"eth_getLogs","dispute",json.dumps(result))
        return result

    def websocket_first_frame(self, endpoint: Endpoint, *, timeout: float = 3.0, max_bytes: int = 4096) -> bytes:
        """Read only the first raw WS frame. Optional websockets package is imported lazily."""
        import asyncio
        import websockets
        async def read_one():
            async with websockets.connect(endpoint.url, open_timeout=timeout, close_timeout=timeout,
                                           max_size=max_bytes, user_agent_header=USER_AGENT) as ws:
                return await asyncio.wait_for(ws.recv(), timeout=timeout)
        self._reserve_rate(endpoint)
        request_id, attempt_id = self._ledger_event(endpoint, "websocket_first_frame", "begin")
        try:
            value = asyncio.run(read_one())
            self._ledger_event(endpoint,"websocket_first_frame","success",request_id=request_id,attempt_id=attempt_id)
            self._write_ledger()
            return value if isinstance(value, bytes) else value.encode()
        except Exception as exc:
            self._ledger_event(endpoint,"websocket_first_frame","error",type(exc).__name__,request_id,attempt_id)
            self._write_ledger()
            raise RpcCallError(f"WebSocket failed ({type(exc).__name__})") from None

    def websocket_call(self, chain: str, endpoint_alias: str, method: str,
                       params: list[Any] | None = None, *, timeout: float = 5.0) -> dict[str, Any]:
        """One read-only JSON-RPC operation over an allowlisted configured WS endpoint."""
        if method not in READ_METHODS: raise ValueError("RPC method is not on read allowlist")
        ep=next((e for e in self.endpoints if e.alias==endpoint_alias and e.chain==chain and e.transport_kind=="ws" and not e.disabled_reason),None)
        if ep is None: raise RpcCallError("no configured WebSocket endpoint")
        import asyncio, websockets
        self._reserve_rate(ep)
        rid,aid=self._ledger_event(ep,method,"begin")
        self._record_call(ep,method)
        async def invoke():
            async with websockets.connect(ep.url,open_timeout=timeout,close_timeout=timeout,
                    max_size=1024*1024,user_agent_header=USER_AGENT) as ws:
                await ws.send(json.dumps({"jsonrpc":"2.0","id":1,"method":method,"params":params or []}))
                return json.loads(await asyncio.wait_for(ws.recv(),timeout=timeout))
        try:
            response=asyncio.run(invoke())
            if "error" in response:
                err=response["error"] if isinstance(response["error"],dict) else {}
                reason=f"rpc_error_code_{err.get('code')}"
                self._ledger_event(ep,method,"error",reason,rid,aid)
                raise RpcCallError(f"WebSocket RPC failed ({reason})")
            if method=="eth_chainId":
                actual=int(response.get("result","0x0"),16)
                if ep.expected_chain_id and actual!=ep.expected_chain_id:
                    ep.disabled_reason="chain_id_mismatch"; raise RpcCallError("chain_id_mismatch")
                ep.verified_chain_id=actual
            self._ledger_event(ep,method,"success",request_id=rid,attempt_id=aid)
            self._write_ledger()
            return {"result":response.get("result"),"provider":ep.alias,"request_id":rid,"attempt_id":aid}
        except Exception as exc:
            if isinstance(exc,RpcCallError): raise
            reason=type(exc).__name__
            self._ledger_event(ep,method,"error",reason,rid,aid); self._write_ledger()
            raise RpcCallError(f"WebSocket RPC failed ({reason})") from None

    def health_check(self, endpoint: Endpoint) -> dict[str, Any]:
        """Periodic read-only chain/head health probe."""
        started=time.monotonic()
        try:
            cid=self.call(endpoint.chain,"eth_chainId",timeout=5,retries=0,endpoint_alias=endpoint.alias,_skip_health=True)
            head=self.call(endpoint.chain,"eth_blockNumber",timeout=5,retries=0,endpoint_alias=endpoint.alias,_skip_health=True)
            chain_id=int(cid,16); height=int(head,16)
            if endpoint.expected_chain_id and chain_id != endpoint.expected_chain_id:
                endpoint.disabled_reason="chain_id_mismatch"; raise RpcCallError("chain_id_mismatch")
            endpoint.verified_chain_id=chain_id; endpoint.last_head=height; endpoint.disabled_reason=None
            endpoint.last_health_check=time.monotonic()
            peers=[getattr(e,"last_head",height) for e in self.endpoints if e.chain==endpoint.chain and
                   e.verified_chain_id==chain_id and time.monotonic()-getattr(e,"last_head_observed",0)<=5]
            lag=max(peers)-height if peers else 0
            if lag>2:
                endpoint.disabled_reason="head_lag_gt_2"; return {"ok":False,"head":height,"head_lag":lag}
            return {"ok":True,"head":height,"head_lag":lag,"latency_ms":(time.monotonic()-started)*1000}
        except Exception as exc:
            endpoint.failures+=1; endpoint.cooldown_until=time.monotonic()+min(60,2**endpoint.failures)
            return {"ok":False,"error":type(exc).__name__}
        finally:
            pass

    def call_with_meta(self, chain: str, method: str, params: list[Any] | None = None, **kwargs: Any) -> dict[str, Any]:
        kwargs["return_meta"]=True
        return self.call(chain,method,params,**kwargs)

    def _write_ledger(self) -> None:
        if not self.ledger_path:
            return
        with self._state_lock:
            self._rollover_buckets_locked()
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            now = self._now_utc()
            day = now.strftime("%Y-%m-%d")
            rows = []
            # Canonical request counts come only from begin events. Outcome rows are correlated
            # by request_id + attempt_id and never add a second count.
            event_path = self.ledger_path.with_suffix(".jsonl")
            events=[]
            if event_path.exists():
                with event_path.open("r",encoding="utf-8") as source:
                    fcntl.flock(source.fileno(),fcntl.LOCK_SH)
                    for line in source:
                        try: events.append(json.loads(line))
                        except ValueError: continue
                    fcntl.flock(source.fileno(),fcntl.LOCK_UN)
            for ep in self.endpoints:
                usage = self._group_usage(ep)
                endpoint_usage = self._endpoint_usage(ep)
                monthly_complete = not usage.get("month_unpriced_methods")
                daily_complete = not usage.get("day_unpriced_methods")
                monthly_pct = (100 * usage["month_cu"] / ep.monthly_cu_limit
                               if ep.monthly_cu_limit and monthly_complete else None)
                daily_pct = (100 * usage["day_cu"] / ep.daily_cu_limit
                             if ep.daily_cu_limit and daily_complete else None)
                begins=[x for x in events if x.get("provider")==ep.alias and x.get("outcome")=="begin"]
                day_events=[x for x in begins if str(x.get("utc",""))[:10]==day]
                month_events=[x for x in begins if str(x.get("utc",""))[:7]==now.strftime("%Y-%m")]
                day_methods=dict(Counter(x.get("method","unknown") for x in day_events))
                month_methods=dict(Counter(x.get("method","unknown") for x in month_events))
                day_cu=sum(CU_ESTIMATES.get(x.get("method"),0) for x in day_events)
                month_cu=sum(CU_ESTIMATES.get(x.get("method"),0) for x in month_events)
                rows.append({"date": day, "provider": ep.alias, "chain": ep.chain,
                         "calls": len(day_events), "month_calls": len(month_events),
                         "calls_by_method": day_methods, "month_calls_by_method": month_methods,
                         "estimated_cu": day_cu, "month_estimated_cu": month_cu,
                         "cu_estimate_basis": "published method CU prices; estimate, not provider-metered",
                         "cu_estimate_state": "complete_for_counted_methods"
                         if monthly_complete and daily_complete else "unknown_for_unpriced_methods",
                         "unpriced_methods": sorted(set(usage.get("month_unpriced_methods", [])) |
                                                     set(usage.get("day_unpriced_methods", []))),
                         "budget_group": ep.budget_group or ep.alias,
                         "group_daily_estimated_cu": usage["day_cu"],
                         "group_monthly_estimated_cu": usage["month_cu"],
                         "external_account_usage_baseline": "unknown" if ep.budget_group else "unknown",
                         "ledger_monthly_quota_pct_estimate": monthly_pct,
                         "ledger_daily_quota_pct_estimate": daily_pct,
                         "quota_state": ep.quota_state,
                         "chain_id_expected": ep.expected_chain_id,
                         "chain_id_verified": ep.verified_chain_id,
                         "disabled_reason": ep.disabled_reason,
                         "warning": bool(not monthly_complete or not daily_complete or
                                         (monthly_pct is not None and monthly_pct >= 80) or
                                         (daily_pct is not None and daily_pct >= 80)),
                         "rate_throttled": bool(ep.rps <= 0.1)})
            snapshot_lock=self.ledger_path.with_suffix(".snapshot.lock")
            with snapshot_lock.open("a+") as lockfile:
                fcntl.flock(lockfile.fileno(),fcntl.LOCK_EX)
                tmp=self.ledger_path.with_name(self.ledger_path.name+".tmp")
                tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n",encoding="utf-8")
                tmp.replace(self.ledger_path)
                fcntl.flock(lockfile.fileno(),fcntl.LOCK_UN)

    def _ledger_event(self, ep: Endpoint, method: str, outcome: str, reason: str | None = None,
                      request_id: str | None = None, attempt_id: str | None = None,
                      latency_ms: float | None = None, details: dict[str,Any] | None = None) -> tuple[str, str]:
        """Append request/attempt events under a short interprocess lock."""
        if not self.ledger_path:
            rid=request_id or str(time.time_ns())
            return rid, attempt_id or rid
        import uuid
        rid = request_id or uuid.uuid4().hex
        aid = attempt_id or uuid.uuid4().hex
        row = {"request_id": rid, "attempt_id": aid, "provider": ep.alias,
               "chain": ep.chain, "method": method, "utc": self._now_utc().isoformat(), "outcome": outcome}
        if reason is not None:
            row["reason"] = reason[:160]
        if latency_ms is not None:
            row["latency_ms"] = round(latency_ms, 3)
        if details:
            allowed={"credits_remaining","credits_used","credit_limit","credit_state","raw_sha256","http_status"}
            for key,value in details.items():
                if key in allowed and (value is None or isinstance(value,(int,float,str))): row[key]=value
        path = self.ledger_path.with_suffix(".jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            stream.flush()
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        return rid, aid


class RpcCallError(RuntimeError):
    pass

class LogDisputeError(RpcCallError):
    def __init__(self,message: str,details: dict[str,Any] | None=None):
        super().__init__(message)
        self.details=details or {}
