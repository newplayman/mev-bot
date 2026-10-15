#!/usr/bin/env python3
"""Task C112-A: Base Morpho Blue Passive Shadow Observer (Read-Only).

Monitors Base Morpho Blue liquidation opportunities, evaluates second-tier entrant
feasibility, tracks health factor transitions (B0), winner arrival distance (k),
and offline gross/net profit estimates.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
import pathlib
import signal
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal
from typing import Any, Dict, List, Optional, Set, Tuple

# Chain and Contract Constants
CHAIN_ID = 8453
MORPHO_BLUE = "0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb".lower()
MULTICALL3 = "0xcA11bde05977b3631167028862bE2a173976CA11".lower()
UNISWAP_V3_WETH_USDC_POOL = "0xd0b53d9277642d899df5c87a3966a349a798f224".lower()
WETH_ADDRESS = "0x4200000000000000000000000000000000000006".lower()
USDC_ADDRESS = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913".lower()

# Math Constants
WAD = 10**18
ORACLE_PRICE_SCALE = 10**36
SWAP_COST_ASSUMPTION = 0.003  # 0.3% parameter
KEY2_TASK_CU_CAP = 150_000

# Event Topic Signatures
TOPIC_LIQUIDATE = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41".lower()
TOPIC_BORROW = "0x570954540bed6b1304a87dfe815a5eda4a648f7097a16240dcd85c9b5fd42a43".lower()
TOPIC_REPAY = "0x52acb05cebbd3cd39715469f22afbf5a17496295ef3bc9bb5944056c63ccaa09".lower()
TOPIC_SUPPLY_COLLATERAL = "0xa3b9472a1399e17e123f3c2e6586c23e504184d504de59cdaa2b375e880c6184".lower()
TOPIC_WITHDRAW_COLLATERAL = "0xe80ebd7cc9223d7382aab2e0d1d6155c65651f83d53c8b9b06901d167e321142".lower()
TOPIC_ACCRUE_INTEREST = "0x9d9bd501d0657d7dfe415f779a620a62b78bc508ddc0891fbbd8b7ac0f8fce87".lower()

TOPIC_ANSWER_UPDATED = "0x0559884fd3a460db3073b7fc896cc77986f16e378210ded43186175bf646fc5f".lower()
TOPIC_NEW_TRANSMISSION = "0xf6a97944f31ea060dfde0566e4167c1a1082551e64b60ecb14d599a9d023d451".lower()

# Function Selectors
SEL_ID_TO_MARKET_PARAMS = "0x2c3c9157"
SEL_MARKET = "0x5c60e39a"
SEL_POSITION = "0x93c52062"
SEL_PRICE = "0xa035b1fe"
SEL_AGGREGATE3 = "0x82ad56cb"
SEL_UNISWAP_SLOT0 = "0x3850c7bd"
SEL_MC3_BLOCK_TS = "0x0f28c97d"
FULL_REFRESH_BLOCKS = 30
NEAR_HF = 1.5  # Multicall3.getCurrentBlockTimestamp()

CU_COST = {
    "eth_blockNumber": 20,
    "eth_getBlockByNumber": 20,
    "eth_getLogs": 20,
    "eth_call": 20,
    "eth_getTransactionReceipt": 20,
}
DEFAULT_CU_COST = 26


def calculate_lif(lltv_wad: int) -> float:
    """LIF = min(1.15, 1 / (0.3 * LLTV + 0.7))."""
    lltv_dec = Decimal(lltv_wad) / Decimal(WAD)
    denom = Decimal("0.3") * lltv_dec + Decimal("0.7")
    if denom <= 0:
        return 1.15
    raw_lif = Decimal("1.0") / denom
    return float(min(Decimal("1.15"), raw_lif))


def to_assets_up(shares: int, total_assets: int, total_shares: int,
                 virtual_assets: int = 1, virtual_shares: int = 10**6) -> int:
    """Morpho Blue toAssetsUp formula."""
    numerator = shares * (total_assets + virtual_assets)
    denominator = total_shares + virtual_shares
    return (numerator + denominator - 1) // denominator


def health_factor_wad(collateral: int, oracle_price: int, lltv_wad: int, borrow_shares: int,
                      total_borrow_assets: int, total_borrow_shares: int) -> Tuple[int, int, int]:
    """Computes Morpho Blue health factor scaled by WAD (1e18), borrowAssets, and maxBorrow."""
    borrow_assets = to_assets_up(borrow_shares, total_borrow_assets, total_borrow_shares)
    max_borrow = (collateral * oracle_price // ORACLE_PRICE_SCALE) * lltv_wad // WAD
    if borrow_assets == 0:
        return 2**256 - 1, 0, max_borrow
    hf = max_borrow * WAD // borrow_assets
    return hf, borrow_assets, max_borrow


def decode_uniswap_v3_slot0(slot0_hex: str) -> float:
    """Decodes Uniswap V3 slot0 sqrtPriceX96 to ETH/USD price."""
    if not slot0_hex or len(slot0_hex) < 66:
        return 0.0
    raw = slot0_hex.removeprefix("0x")
    sqrt_price_x96 = int(raw[:64], 16)
    price_raw = (sqrt_price_x96 / (2**96)) ** 2
    # token0 is WETH (18 dec), token1 is USDC (6 dec) -> price = price_raw * 10^12
    return float(price_raw * (10**12))


def encode_aggregate3(calls: List[Tuple[str, bool, str]]) -> str:
    """ABI-encodes Multicall3 aggregate3((address target, bool allowFailure, bytes callData)[])."""
    head = [f"{32:064x}", f"{len(calls):064x}"]
    offsets = []
    current_struct_offset = len(calls) * 32
    struct_blobs = []
    for target, allow_fail, data in calls:
        offsets.append(f"{current_struct_offset:064x}")
        t_addr = target.lower().removeprefix("0x").rjust(64, "0")
        af = f"{int(allow_fail):064x}"
        data_bytes = bytes.fromhex(data.removeprefix("0x"))
        data_offset = f"{96:064x}"
        data_len = f"{len(data_bytes):064x}"
        pad = (32 - len(data_bytes) % 32) % 32
        data_hex = data_bytes.hex() + "00" * pad
        blob = t_addr + af + data_offset + data_len + data_hex
        struct_blobs.append(blob)
        current_struct_offset += len(blob) // 2
    return SEL_AGGREGATE3 + "".join(head) + "".join(offsets) + "".join(struct_blobs)


def decode_aggregate3(res_hex: str) -> List[Tuple[bool, str]]:
    """Decodes Multicall3 aggregate3 return value: (bool success, bytes returnData)[]."""
    if not res_hex or res_hex == "0x":
        return []
    b = bytes.fromhex(res_hex.removeprefix("0x"))
    arr_offset = int.from_bytes(b[0:32], "big")
    count = int.from_bytes(b[arr_offset:arr_offset + 32], "big")
    results = []
    offsets = [int.from_bytes(b[arr_offset + 32 + i * 32:arr_offset + 32 + (i + 1) * 32], "big") for i in range(count)]
    for off in offsets:
        item_start = arr_offset + 32 + off
        success = int.from_bytes(b[item_start:item_start + 32], "big") != 0
        data_rel_offset = int.from_bytes(b[item_start + 32:item_start + 64], "big")
        data_start = item_start + data_rel_offset
        data_len = int.from_bytes(b[data_start:data_start + 32], "big")
        data = b[data_start + 32:data_start + 32 + data_len]
        results.append((success, "0x" + data.hex()))
    return results


class CandidateProcessLock:
    """Enforces single candidate process concurrency on the host via an exclusive non-blocking lock."""

    def __init__(self, lock_file: pathlib.Path):
        self.lock_file = lock_file
        self._fd: Optional[Any] = None

    def acquire(self):
        self.lock_file.parent.mkdir(parents=True, exist_ok=True)
        self._fd = open(self.lock_file, "a+")
        try:
            fcntl.flock(self._fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, OSError):
            if self._fd:
                self._fd.close()
                self._fd = None
            raise RuntimeError(f"CANDIDATE_ALREADY_RUNNING: Process lock {self.lock_file} already held by another candidate.")

    def release(self):
        if self._fd:
            try:
                fcntl.flock(self._fd.fileno(), fcntl.LOCK_UN)
                self._fd.close()
            except Exception:
                pass
            self._fd = None


class EndpointPaused(RuntimeError):
    pass


class HostRateLimiter:
    """Enforces cross-process per-endpoint rate limits (<= 1.0 rps) and host aggregate limits (<= 1.8 rps,

    leaving headroom for legacy observer's ~150 req/h = 0.042 rps to stay strictly <= 2.0 rps).
    """

    def __init__(self,
                 state_file: pathlib.Path,
                 min_endpoint_interval: float = 1.05,
                 min_host_interval: float = 0.56):
        self.state_file = state_file
        self.lock_file = state_file.with_suffix(".lock")
        self.min_endpoint_interval = min_endpoint_interval
        self.min_host_interval = min_host_interval

    def wait_and_dispatch(self, endpoint_alias: str):
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.lock_file, "a+") as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            try:
                state: Dict[str, Any] = {}
                if self.state_file.exists():
                    try:
                        state = json.loads(self.state_file.read_text(encoding="utf-8"))
                    except Exception:
                        state = {}
                now = time.time()
                pause = state.get("endpoint_pauses", {}).get(endpoint_alias, 0.0)
                if isinstance(pause, dict):
                    if "until_epoch" not in pause:
                        raise RuntimeError("invalid shared endpoint pause")
                    pause = pause["until_epoch"]
                if isinstance(pause, bool) or not isinstance(pause, (int, float)) or not math.isfinite(pause) or pause < 0:
                    raise RuntimeError("invalid shared endpoint pause")
                if pause > now:
                    raise EndpointPaused(endpoint_alias)
                last_host = float(state.get("last_host_dispatch", 0.0))
                last_ep = float(state.get("last_endpoint_dispatch", {}).get(endpoint_alias, 0.0))

                delay_host = max(0.0, self.min_host_interval - (now - last_host))
                delay_ep = max(0.0, self.min_endpoint_interval - (now - last_ep))
                delay = max(delay_host, delay_ep)

                if delay > 0:
                    time.sleep(delay)
                    now = time.time()

                if "last_endpoint_dispatch" not in state or not isinstance(state["last_endpoint_dispatch"], dict):
                    state["last_endpoint_dispatch"] = {}
                state["last_endpoint_dispatch"][endpoint_alias] = now
                state["last_host_dispatch"] = now

                tmp = self.state_file.with_suffix(".tmp")
                tmp.write_text(json.dumps(state), encoding="utf-8")
                os.replace(tmp, self.state_file)
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


class ConnectionGate:
    """Connection Gate managing outbound RPC and GraphQL requests with rate limits,

    method-level permission tracking, backoff, endpoint fallback, and key2 CU capping.
    """

    def __init__(self,
                 endpoints: Optional[List[Tuple[str, str]]] = None,
                 key2_secret: str = "",
                 journal_path: Optional[pathlib.Path] = None,
                 gate_state_file: Optional[pathlib.Path] = None,
                 host_rate_limiter: Optional[HostRateLimiter] = None,
                 key2_cap_cu: int = KEY2_TASK_CU_CAP,
                 no_key2: bool = False,
                 free_router: Optional[Any] = None):
        profile = getattr(free_router, "profile", {})
        self.no_key2 = no_key2 or (not bool(key2_secret)) or (isinstance(profile, dict) and profile.get("provider") == "drpc_paid")
        self.free_router = free_router
        if endpoints is not None:
            self.endpoints = [(alias, url) for alias, url in endpoints if not (self.no_key2 and alias == "key2")]
        else:
            self.endpoints = [
                ("publicnode", "https://base-rpc.publicnode.com"),
                ("drpc", "https://base.drpc.org"),
                ("base_org", "https://mainnet.base.org")
            ]
            if not self.no_key2 and key2_secret:
                self.endpoints.append(("key2", f"https://base-mainnet.g.alchemy.com/v2/{key2_secret}"))

        self.key2_secret = "" if self.no_key2 else key2_secret
        self.journal_path = journal_path or pathlib.Path("/home/u00/mev-research/gen/ga4_base_scope/runtime/ats-budget-journal.jsonl")
        self.gate_state_file = gate_state_file
        self.key2_cap_cu = key2_cap_cu

        # Cross-process rate limiter (<= 1.0 rps per endpoint, <= 1.8 rps host aggregate)
        if host_rate_limiter:
            self.rate_limiter = host_rate_limiter
        else:
            self.rate_limiter = HostRateLimiter(pathlib.Path(tempfile.gettempdir()) / "c112_host_rate_limiter.json")

        # State
        self.active_endpoint_idx = 0
        self.run_id = f"c112-base-shadow-{os.getpid()}"
        self.call_count_key2 = 0
        self.key2_cu_spent_this_task = 0

        # Endpoint tracking: alias -> state dict
        self.endpoint_states: Dict[str, Dict[str, Any]] = {}
        for alias, url in self.endpoints:
            self.endpoint_states[alias] = {
                "alias": alias,
                "url": url,
                "consecutive_backoffs": 0,
                "backoff_until": 0.0,
                "total_requests": 0,
                "total_errors": 0,
                "in_flight": 0
            }

        # Method-level disabled methods: alias -> set of method names
        self.disabled_methods: Dict[str, Set[str]] = {alias: set() for alias, _ in self.endpoints}

        # Per-hour counts: hour_str -> {alias: count}
        self.hourly_counts: Dict[str, Dict[str, int]] = {}

        if self.gate_state_file and self.gate_state_file.exists():
            self._load_state()

    def _current_hour_str(self) -> str:
        return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:00:00Z")

    def _record_hour_count(self, alias: str):
        h = self._current_hour_str()
        if h not in self.hourly_counts:
            self.hourly_counts[h] = {}
        self.hourly_counts[h][alias] = self.hourly_counts[h].get(alias, 0) + 1

    def _persist_state(self):
        if not self.gate_state_file:
            return
        self.gate_state_file.parent.mkdir(parents=True, exist_ok=True)
        active_alias = self.endpoints[self.active_endpoint_idx][0] if self.endpoints else "none"
        data = {
            "active_endpoint_idx": self.active_endpoint_idx,
            "active_alias": active_alias,
            "endpoints": {
                k: {
                    "consecutive_backoffs": v["consecutive_backoffs"],
                    "backoff_until": v["backoff_until"],
                    "total_requests": v["total_requests"],
                    "total_errors": v["total_errors"],
                    "disabled_methods": list(self.disabled_methods.get(k, set()))
                }
                for k, v in self.endpoint_states.items()
            },
            "hourly_counts": self.hourly_counts,
            "key2_cu_spent_this_task": self.key2_cu_spent_this_task,
            "updated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat()
        }
        tmp = self.gate_state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2))
        os.replace(tmp, self.gate_state_file)

    def _load_state(self):
        try:
            data = json.loads(self.gate_state_file.read_text())
            loaded_idx = data.get("active_endpoint_idx", 0)
            self.hourly_counts = data.get("hourly_counts", {})
            self.key2_cu_spent_this_task = data.get("key2_cu_spent_this_task", 0)
            for k, v in data.get("endpoints", {}).items():
                if k in self.endpoint_states:
                    self.endpoint_states[k]["consecutive_backoffs"] = v.get("consecutive_backoffs", 0)
                    self.endpoint_states[k]["backoff_until"] = v.get("backoff_until", 0.0)
                    self.endpoint_states[k]["total_requests"] = v.get("total_requests", 0)
                    self.endpoint_states[k]["total_errors"] = v.get("total_errors", 0)
                    if "disabled_methods" in v and k in self.disabled_methods:
                        self.disabled_methods[k] = set(v.get("disabled_methods", []))

            # If no_key2 is active, make sure key2 is never active
            if self.no_key2:
                self.endpoints = [(alias, url) for alias, url in self.endpoints if alias != "key2"]
                if (loaded_idx >= len(self.endpoints) or
                    data.get("active_alias") == "key2" or
                    (loaded_idx < len(self.endpoints) and self.endpoints[loaded_idx][0] == "key2")):
                    self.active_endpoint_idx = 0
                else:
                    self.active_endpoint_idx = loaded_idx
            else:
                self.active_endpoint_idx = loaded_idx if loaded_idx < len(self.endpoints) else 0
        except Exception:
            pass

    def _check_and_advance_endpoint(self, method: str = ""):
        """Advances active endpoint if current is backed off or has method disabled."""
        now = time.time()
        for _ in range(len(self.endpoints)):
            alias, url = self.endpoints[self.active_endpoint_idx]
            st = self.endpoint_states.get(alias)
            if not url or not st:
                self.active_endpoint_idx = (self.active_endpoint_idx + 1) % len(self.endpoints)
                continue
            if method and method in self.disabled_methods.get(alias, set()):
                # Method disabled on this endpoint; advance
                self.active_endpoint_idx = (self.active_endpoint_idx + 1) % len(self.endpoints)
                continue
            if st["backoff_until"] <= now:
                return  # Current is usable
            if st["consecutive_backoffs"] >= 3:
                self.active_endpoint_idx = (self.active_endpoint_idx + 1) % len(self.endpoints)
            else:
                return

    def _handle_error_backoff(self, alias: str):
        st = self.endpoint_states.get(alias)
        if not st:
            return
        st["consecutive_backoffs"] += 1
        st["total_errors"] += 1
        backoff_sec = min(900.0, 30.0 * (2 ** (st["consecutive_backoffs"] - 1)))
        st["backoff_until"] = time.time() + backoff_sec
        if st["consecutive_backoffs"] >= 3:
            self.active_endpoint_idx = (self.active_endpoint_idx + 1) % len(self.endpoints)
        self._persist_state()

    def _handle_success(self, alias: str):
        st = self.endpoint_states.get(alias)
        if not st:
            return
        st["consecutive_backoffs"] = 0
        st["backoff_until"] = 0.0
        self._persist_state()

    def _post_keepalive(self, alias: str, url: str, payload: bytes) -> Tuple[int, bytes]:
        """POST over a persistent HTTPS connection; drops on error."""
        import http.client
        import urllib.parse
        if not hasattr(self, "_conns"):
            self._conns = {}
        u = urllib.parse.urlsplit(url)
        path = (u.path or "/") + (("?" + u.query) if u.query else "")
        conn = self._conns.get(alias)
        if conn is None:
            conn = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=15)
            self._conns[alias] = conn
        try:
            conn.request("POST", path, body=payload,
                         headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0",
                                  "Connection": "keep-alive"})
            resp = conn.getresponse()
            body = resp.read()
            if resp.getheader("Connection", "").lower() == "close":
                conn.close()
                self._conns.pop(alias, None)
            return resp.status, body
        except Exception:
            try:
                conn.close()
            finally:
                self._conns.pop(alias, None)
            raise

    def rpc_call(self, method: str, params: list, preferred_endpoint: Optional[str] = None) -> Any:
        """Dispatches JSON-RPC call through the gate with retry across fallback endpoints,

        method-level 403 deactivation, and cross-process rate limiting.
        """
        if method in ("eth_call", "eth_blockNumber", "eth_getLogs") and self.free_router is not None:
            profile = getattr(self.free_router, "profile", {})
            paid = isinstance(profile, dict) and profile.get("provider") == "drpc_paid"
            try:
                call_rpc = getattr(self.free_router, "call_rpc", None)
                if callable(call_rpc): keyed_res = call_rpc(method, params)
                elif method == "eth_call": keyed_res = self.free_router.call_eth_call(params)
                else: keyed_res = None
                if keyed_res is not None:
                    return keyed_res
                if paid:
                    raise RuntimeError(f"DRPC_PAID_{method}_UNAVAILABLE")
            except Exception as exc:
                if paid:
                    raise RuntimeError(f"DRPC_PAID_{method}_UNAVAILABLE") from exc

        max_endpoint_rotations = len(self.endpoints) * 3
        rotations = 0
        last_archive_err = False

        # If a preferred endpoint is requested and usable, switch active to it
        if preferred_endpoint:
            for idx, (alias, _) in enumerate(self.endpoints):
                if alias == preferred_endpoint and method not in self.disabled_methods.get(alias, set()):
                    self.active_endpoint_idx = idx
                    break

        while rotations < max_endpoint_rotations:
            self._check_and_advance_endpoint(method=method)
            alias, url = self.endpoints[self.active_endpoint_idx]
            st = self.endpoint_states.get(alias)
            now = time.time()

            if not url or not st:
                self.active_endpoint_idx = (self.active_endpoint_idx + 1) % len(self.endpoints)
                rotations += 1
                continue

            if method in self.disabled_methods.get(alias, set()):
                self.active_endpoint_idx = (self.active_endpoint_idx + 1) % len(self.endpoints)
                rotations += 1
                continue

            if st["backoff_until"] > now:
                if st["consecutive_backoffs"] >= 3:
                    self.active_endpoint_idx = (self.active_endpoint_idx + 1) % len(self.endpoints)
                    rotations += 1
                    continue
                wait_sec = min(30.0, st["backoff_until"] - now)
                time.sleep(max(0.1, wait_sec))
                continue

            # Check key2 budget cap if alias == 'key2'
            cu = CU_COST.get(method, DEFAULT_CU_COST)
            if alias == "key2":
                if self.no_key2 or not self.key2_secret:
                    self._handle_error_backoff("key2")
                    rotations += 1
                    continue
                if self.key2_cu_spent_this_task + cu > self.key2_cap_cu:
                    raise RuntimeError(f"KEY2_TASK_CU_CAP_EXCEEDED: {self.key2_cu_spent_this_task + cu} > {self.key2_cap_cu}")

                self.journal_path.parent.mkdir(parents=True, exist_ok=True)
                with self.journal_path.open("a+") as jf:
                    fcntl.flock(jf, fcntl.LOCK_EX)
                    try:
                        jf.seek(0)
                        prior = [json.loads(line) for line in jf if line.strip()]
                        used_cum = sum(int(x.get("cu_reserved", 0)) for x in prior)
                        self.call_count_key2 += 1
                        req_id = f"{self.run_id}-{self.call_count_key2:06d}"
                        payload_dict = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
                        payload_bytes = json.dumps(payload_dict, separators=(",", ":")).encode("utf-8")
                        req_sha = hashlib.sha256(payload_bytes).hexdigest()
                        now_utc = dt.datetime.now(dt.timezone.utc).isoformat()
                        jf.seek(0, os.SEEK_END)
                        jf.write(json.dumps({
                            "run": self.run_id,
                            "request_id": req_id,
                            "method": method,
                            "params": params,
                            "request_body_sha256": req_sha,
                            "cu_reserved": cu,
                            "cumulative_cu_reserved": used_cum + cu,
                            "dispatch_utc": now_utc,
                            "status": "PRE"
                        }) + "\n")
                        jf.flush()
                        os.fsync(jf.fileno())
                    finally:
                        fcntl.flock(jf, fcntl.LOCK_UN)
                self.key2_cu_spent_this_task += cu

            # Cross-process Rate limiting: endpoint <= 1.0 rps, host aggregate <= 1.8 rps
            try:
                self.rate_limiter.wait_and_dispatch(alias)
            except EndpointPaused:
                self.active_endpoint_idx = (self.active_endpoint_idx + 1) % len(self.endpoints)
                rotations += 1
                continue

            req_payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                                     separators=(",", ":")).encode("utf-8")

            st["in_flight"] = 1
            st["total_requests"] += 1
            self._record_hour_count(alias)

            status_code = 0
            body = b""
            try:
                status_code, body = self._post_keepalive(alias, url, req_payload)
                st["in_flight"] = 0
                if status_code >= 400:
                    raise urllib.error.HTTPError(url, status_code, "HTTP error", {}, None)
            except urllib.error.HTTPError as e:
                st["in_flight"] = 0
                status_code = e.code
                body_str = (body.decode("utf-8", errors="replace") if isinstance(body, bytes) else str(body)).lower()
                print(f"[gate] {alias} {method} HTTP {status_code} bytes_out={len(req_payload)} body={body[:200]!r}", file=sys.stderr, flush=True)

                is_archive_msg = any(x in body_str for x in ["archive", "personal token", "pruned", "missing trie node"])
                if status_code == 403 and is_archive_msg:
                    if method == "eth_getTransactionReceipt":
                        # Specific method refusal on publicnode: disable eth_getTransactionReceipt without poisoning other methods
                        self.disabled_methods[alias].add("eth_getTransactionReceipt")
                        st["total_errors"] += 1
                        self._persist_state()
                        print(f"[gate] Permanently disabled {method} on {alias} due to 403 archive token; rotating endpoint", file=sys.stderr, flush=True)
                        self.active_endpoint_idx = (self.active_endpoint_idx + 1) % len(self.endpoints)
                        rotations += 1
                        continue
                    elif method == "eth_getLogs":
                        # Deep getLogs archive gap: do not poison endpoint for head queries, rotate
                        self.active_endpoint_idx = (self.active_endpoint_idx + 1) % len(self.endpoints)
                        rotations += 1
                        last_archive_err = True
                        continue
                    else:
                        # Other archive depth refusal
                        self.active_endpoint_idx = (self.active_endpoint_idx + 1) % len(self.endpoints)
                        rotations += 1
                        continue

                self._handle_error_backoff(alias)
                rotations += 1
                continue
            except Exception as e:
                st["in_flight"] = 0
                print(f"[gate] {alias} {method} NET {type(e).__name__}: {str(e)[:200]} bytes_out={len(req_payload)}", file=sys.stderr, flush=True)
                self._handle_error_backoff(alias)
                rotations += 1
                continue

            # Parse JSON-RPC
            try:
                resp_obj = json.loads(body.decode("utf-8") if isinstance(body, bytes) else str(body))
            except Exception:
                self._handle_error_backoff(alias)
                rotations += 1
                continue

            if "error" in resp_obj and resp_obj["error"]:
                err = resp_obj["error"]
                err_str = json.dumps(err).lower()
                print(f"[gate] {alias} {method} RPC_ERR {err_str[:200]}", file=sys.stderr, flush=True)
                is_archive_rpc = any(x in err_str for x in ["archive", "personal token", "pruned", "missing trie node", "historical state"])
                if is_archive_rpc:
                    if method == "eth_getTransactionReceipt":
                        self.disabled_methods[alias].add("eth_getTransactionReceipt")
                        st["total_errors"] += 1
                        self._persist_state()
                        self.active_endpoint_idx = (self.active_endpoint_idx + 1) % len(self.endpoints)
                        rotations += 1
                        continue
                    elif method == "eth_getLogs":
                        self.active_endpoint_idx = (self.active_endpoint_idx + 1) % len(self.endpoints)
                        rotations += 1
                        last_archive_err = True
                        continue
                    else:
                        self.active_endpoint_idx = (self.active_endpoint_idx + 1) % len(self.endpoints)
                        rotations += 1
                        continue

                if any(x in err_str for x in ["429", "rate limit", "limit exceeded", "request limit reached", "-32005", "-32011"]):
                    self._handle_error_backoff(alias)
                    rotations += 1
                    continue
                # Other JSON-RPC error
                raise RuntimeError(f"RPC_ERROR: {err}")

            self._handle_success(alias)
            return resp_obj.get("result")

        if last_archive_err:
            raise RuntimeError("ARCHIVE_RANGE_EXCEEDED: ALL_RPC_ENDPOINTS_EXHAUSTED")
        raise RuntimeError("ALL_RPC_ENDPOINTS_EXHAUSTED")

    def graphql_call(self, query: str, variables: Optional[dict] = None) -> Any:
        """Executes Morpho GraphQL request with rate limiting."""
        url = "https://blue-api.morpho.org/graphql"
        # Enforce rate limit across host
        self.rate_limiter.wait_and_dispatch("graphql")

        req_payload = json.dumps({"query": query, "variables": variables or {}}).encode("utf-8")
        http_req = urllib.request.Request(
            url,
            data=req_payload,
            headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
            method="POST"
        )
        self._record_hour_count("graphql")

        with urllib.request.urlopen(http_req, timeout=30) as resp:
            body = resp.read()
        resp_obj = json.loads(body)
        if "errors" in resp_obj and resp_obj["errors"]:
            raise RuntimeError(f"GRAPHQL_ERROR: {resp_obj['errors']}")
        return resp_obj.get("data")


class MorphoBlueShadowObserver:
    """Core passive observer tracking Morpho Blue on Base."""

    def __init__(self,
                 gate: ConnectionGate,
                 out_dir: pathlib.Path,
                 runtime_dir: pathlib.Path,
                 earliest_landing_delay_blocks: int = 1,
                 max_stall_retries: int = 3,
                 max_lag_skip_threshold: int = 300,
                 skip_head_offset: int = 5,
                 receipt_store: Optional[Any] = None):
        self.gate = gate
        self.out_dir = out_dir
        self.runtime_dir = runtime_dir
        self.earliest_landing_delay_blocks = earliest_landing_delay_blocks
        self.max_stall_retries = max_stall_retries
        self.max_lag_skip_threshold = max_lag_skip_threshold
        self.skip_head_offset = skip_head_offset

        if receipt_store is not None:
            if not hasattr(receipt_store, "enqueue") or not callable(getattr(receipt_store, "enqueue")):
                raise TypeError("receipt_store must provide a callable enqueue method")
            for prop in ("pending_count", "verified_txs", "fee_total"):
                if not hasattr(receipt_store, prop):
                    raise TypeError(f"receipt_store missing required property: {prop}")
            if getattr(receipt_store, "_broken", False):
                raise ValueError("receipt_store is in broken state")
        self.receipt_store = receipt_store

        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.runtime_dir.mkdir(parents=True, exist_ok=True)

        self.positions_liq_file = self.out_dir / "positions_liq.jsonl"
        self.liquidations_file = self.out_dir / "liquidations.jsonl"
        self.morpho_events_file = self.out_dir / "morpho_events.jsonl"
        self.oracle_updates_file = self.out_dir / "oracle_updates.jsonl"
        self.gaps_file = self.out_dir / "gaps.jsonl"
        self.hourly_summary_file = self.out_dir / "hourly_summary.json"
        self.heartbeat_file = self.runtime_dir / "heartbeat.json"
        self.cursor_file = self.runtime_dir / "cursor.json"
        self.candidate_lock = CandidateProcessLock(pathlib.Path(tempfile.gettempdir()) / "c112_candidate_observer.lock")
        self.last_head_read_time = 0.0
        self.last_head_attempt_time = 0.0
        self.last_heartbeat_time = 0.0
        self.last_weth_price_usd = 2500.0
        self.last_weth_price_is_fallback = True

        # Per-block receipt cache: block_num -> {tx_hash_lower: receipt_dict}
        self._block_receipts_cache: Dict[int, Dict[str, Dict[str, Any]]] = {}
        self._paid_morpho_logs_by_block: Dict[int, List[Dict[str, Any]]] = {}
        self.morpho_events_processed = 0
        self.blocks_with_morpho_events = 0

        # In-memory tracking
        self.markets: Dict[str, Dict[str, Any]] = {}
        # (market_id, user_address) -> position dict
        self.positions: Dict[Tuple[str, str], Dict[str, Any]] = {}
        # (market_id, user_address) -> B0 event info
        self.b0_transitions: Dict[Tuple[str, str], Dict[str, Any]] = {}
        # feed_address -> set of market_ids
        self.feed_to_markets: Dict[str, Set[str]] = {}
        self.tracked_feeds: List[str] = []

        # Metrics & Cursor State
        self.blocks_processed = 0
        self.last_processed_block = 0
        self.head_block = 0
        self.last_success_at_utc: Optional[str] = None
        self.consecutive_block_failures = 0
        self.failing_block: Optional[int] = None
        self.gaps: List[Dict[str, Any]] = []
        self.lag_records: List[float] = []
        self.total_liquidations = 0
        self.reachable_liquidations = 0
        self.gross_estimate_usd_sum = 0.0
        self.net_estimate_usd_sum = 0.0

        self.stop_requested = False
        self.last_graphql_refresh = 0.0
        self.feed_logs_enabled = False

        self._load_cursor_and_gaps()

    def _load_cursor_and_gaps(self):
        """Loads persisted cursor state and gap history across restarts.

        Ensures cursor never regresses behind any recorded gap even if interrupted between gap write and cursor write.
        """
        if self.gaps_file.exists():
            try:
                loaded_gaps = []
                for line in self.gaps_file.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        loaded_gaps.append(json.loads(line))
                self.gaps = loaded_gaps
            except Exception:
                pass

        if self.cursor_file.exists():
            try:
                c = json.loads(self.cursor_file.read_text(encoding="utf-8"))
                self.last_processed_block = max(self.last_processed_block, int(c.get("last_processed_block", 0)))
                self.blocks_processed = max(self.blocks_processed, int(c.get("blocks_processed", 0)))
                self.head_block = max(self.head_block, int(c.get("head_block", 0)))
                self.last_success_at_utc = c.get("last_success_at_utc") or self.last_success_at_utc
                self.consecutive_block_failures = int(c.get("consecutive_block_failures", 0))
                self.failing_block = c.get("failing_block")
            except Exception:
                pass
        elif self.heartbeat_file.exists():
            try:
                hb = json.loads(self.heartbeat_file.read_text(encoding="utf-8"))
                self.last_processed_block = max(self.last_processed_block, int(hb.get("last_processed_block", 0)))
                self.blocks_processed = max(self.blocks_processed, int(hb.get("blocks_processed", 0)))
            except Exception:
                pass

        # Never regress behind already recorded gaps if interrupted after writing gaps.jsonl
        if self.gaps:
            max_gap_to = max(int(g.get("to_block", 0)) for g in self.gaps)
            if self.last_processed_block < max_gap_to:
                self.last_processed_block = max_gap_to
                self.consecutive_block_failures = 0
                self.failing_block = None

    def _persist_cursor(self):
        """Persists cursor and stall state atomically."""
        data = {
            "last_processed_block": self.last_processed_block,
            "blocks_processed": self.blocks_processed,
            "head_block": self.head_block,
            "last_success_at_utc": self.last_success_at_utc,
            "consecutive_block_failures": self.consecutive_block_failures,
            "failing_block": self.failing_block,
            "gaps_count": len(self.gaps),
            "updated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat()
        }
        tmp = self.cursor_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.cursor_file)

    def _record_gap_and_advance(self, from_block: int, to_block: int, reason: str):
        """Records an explicit non-overlapping gap [from_block, to_block] first, then advances cursor to to_block."""
        if to_block < from_block:
            return
        # Ensure non-overlapping with prior gaps and never regressing cursor
        if self.gaps:
            last_gap_to = max(int(g["to_block"]) for g in self.gaps)
            if from_block <= last_gap_to:
                from_block = last_gap_to + 1
        if from_block <= self.last_processed_block:
            from_block = self.last_processed_block + 1
        if to_block < from_block:
            return

        gap_entry = {
            "from_block": from_block,
            "to_block": to_block,
            "missing_blocks": to_block - from_block + 1,
            "reason": reason[:200],
            "status": "UNBACKFILLED_GAP",
            "recorded_at_utc": dt.datetime.now(dt.timezone.utc).isoformat()
        }
        # Step 1: Write and fsync gap entry first
        with self.gaps_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(gap_entry) + "\n")
            f.flush()
            os.fsync(f.fileno())
        self.gaps.append(gap_entry)

        # Step 2: Advance cursor to to_block and persist atomically
        # Skipped blocks are NOT incremented in blocks_processed and never treated as 0-event healthy blocks.
        self.last_processed_block = to_block
        self.consecutive_block_failures = 0
        self.failing_block = None
        self._persist_cursor()

    def bootstrap_universe(self):
        """Fetches active markets and borrow positions from Morpho GraphQL and verifies samples on-chain."""
        # 1. Fetch markets on Base with borrowAssets >= 1
        query_markets = """
        query($first: Int!, $skip: Int!) {
          markets(first: $first, skip: $skip, where: { chainId_in: [8453], borrowAssets_gte: 1 }) {
            pageInfo { countTotal count skip }
            items {
              marketId
              lltv
              oracle {
                address
                data {
                  __typename
                  ... on MorphoChainlinkOracleData {
                    baseFeedOne { address }
                    baseFeedTwo { address }
                    quoteFeedOne { address }
                    quoteFeedTwo { address }
                  }
                  ... on MorphoChainlinkOracleV2Data {
                    baseFeedOne { address }
                    baseFeedTwo { address }
                    quoteFeedOne { address }
                    quoteFeedTwo { address }
                  }
                }
              }
              loanAsset { address symbol decimals price { usd } }
              collateralAsset { address symbol decimals price { usd } }
              state {
                borrowAssets
                borrowShares
                supplyAssets
                supplyShares
                fee
              }
            }
          }
        }
        """
        skip = 0
        all_markets = []
        while True:
            data = self.gate.graphql_call(query_markets, {"first": 200, "skip": skip})
            markets_page = data.get("markets", {})
            items = markets_page.get("items", [])
            all_markets.extend(items)
            total = markets_page.get("pageInfo", {}).get("countTotal", 0)
            skip += len(items)
            if not items or skip >= total:
                break

        for m in all_markets:
            mid = m["marketId"].lower()
            oracle_info = m.get("oracle") or {}
            oracle_addr = (oracle_info.get("address") or "").lower()
            feeds = set()
            oracle_data = oracle_info.get("data")
            if oracle_data and isinstance(oracle_data, dict):
                for k in ["baseFeedOne", "baseFeedTwo", "quoteFeedOne", "quoteFeedTwo"]:
                    f_obj = oracle_data.get(k)
                    if f_obj and isinstance(f_obj, dict) and f_obj.get("address"):
                        addr = f_obj["address"].lower()
                        if addr != "0x0000000000000000000000000000000000000000":
                            feeds.add(addr)

            loan = m.get("loanAsset") or {}
            coll = m.get("collateralAsset") or {}
            state = m.get("state") or {}

            self.markets[mid] = {
                "market_id": mid,
                "lltv": int(m.get("lltv", 0)),
                "oracle": oracle_addr,
                "feeds": list(feeds),
                "loan_address": (loan.get("address") or "").lower(),
                "loan_symbol": loan.get("symbol") or "UNKNOWN",
                "loan_decimals": int(loan.get("decimals") or 18),
                "loan_price_usd": float(loan.get("price", {}).get("usd") or 1.0) if loan.get("price") else 1.0,
                "collateral_address": (coll.get("address") or "").lower(),
                "collateral_symbol": coll.get("symbol") or "UNKNOWN",
                "collateral_decimals": int(coll.get("decimals") or 18),
                "collateral_price_usd": float(coll.get("price", {}).get("usd") or 0.0) if coll.get("price") else 0.0,
                "total_borrow_assets": int(state.get("borrowAssets") or 0),
                "total_borrow_shares": int(state.get("borrowShares") or 0),
                "last_update": 0,
                "borrow_rate_view": 0,
                "oracle_price": 0,
            }
            for f in feeds:
                self.feed_to_markets.setdefault(f, set()).add(mid)

        self.tracked_feeds = list(self.feed_to_markets.keys())

        # 2. Fetch positions with borrowShares > 0 ordered by HealthFactor ascending (up to 5000 positions)
        query_positions = """
        query($first: Int!, $skip: Int!) {
          marketPositions(first: $first, skip: $skip, where: { chainId_in: [8453], borrowShares_gte: "1" }, orderBy: HealthFactor, orderDirection: Asc) {
            pageInfo { countTotal count skip }
            items {
              user { address }
              market { marketId }
              healthFactor
              state {
                borrowShares
                collateral
                borrowAssets
              }
            }
          }
        }
        """
        pos_skip = 0
        total_pos_fetched = 0
        max_bootstrap_positions = 5000
        while total_pos_fetched < max_bootstrap_positions:
            data = self.gate.graphql_call(query_positions, {"first": 1000, "skip": pos_skip})
            p_data = data.get("marketPositions", {})
            items = p_data.get("items", [])
            for it in items:
                mid = it["market"]["marketId"].lower()
                user = it["user"]["address"].lower()
                st = it.get("state") or {}
                bs = int(st.get("borrowShares") or 0)
                col = int(st.get("collateral") or 0)
                if bs > 0 and (mid, user) not in self.positions:  # c2 edit: never overwrite fresher on-chain state
                    self.positions[(mid, user)] = {
                        "market_id": mid,
                        "borrower": user,
                        "borrow_shares": bs,
                        "collateral": col,
                        "last_hf": float(it.get("healthFactor") or 999.0)
                    }
            count = len(items)
            pos_skip += count
            total_pos_fetched += count
            if not items or pos_skip >= p_data.get("pageInfo", {}).get("countTotal", 0):
                break

        self.last_graphql_refresh = time.time()

        # 3. Verify on-chain samples via eth_call
        self._verify_samples()

    def _verify_samples(self):
        """Verifies markets and sample of 20 positions on-chain."""
        # Sample 20 markets
        sample_markets = list(self.markets.keys())[:20]
        multicall_calls = []
        for mid in sample_markets:
            multicall_calls.append((MORPHO_BLUE, True, SEL_ID_TO_MARKET_PARAMS + mid[2:]))
            multicall_calls.append((MORPHO_BLUE, True, SEL_MARKET + mid[2:]))

        # Sample 20 positions
        sample_pos = list(self.positions.keys())[:20]
        for mid, user in sample_pos:
            multicall_calls.append((MORPHO_BLUE, True, SEL_POSITION + mid[2:] + user.removeprefix("0x").rjust(64, "0")))

        if not multicall_calls:
            return

        payload = encode_aggregate3(multicall_calls)
        res_raw = self.gate.rpc_call("eth_call", [{"to": MULTICALL3, "data": payload}, "latest"])
        decoded = decode_aggregate3(res_raw)

        # Update sampled market totals
        idx = 0
        for mid in sample_markets:
            succ_p, data_p = decoded[idx]
            succ_m, data_m = decoded[idx + 1]
            idx += 2
            if succ_m and len(data_m) >= 2 + 64 * 5:
                raw_b = bytes.fromhex(data_m.removeprefix("0x"))
                tba = int.from_bytes(raw_b[64:96], "big")
                tbs = int.from_bytes(raw_b[96:128], "big")
                last_up = int.from_bytes(raw_b[128:160], "big")
                self.markets[mid]["total_borrow_assets"] = tba
                self.markets[mid]["total_borrow_shares"] = tbs
                self.markets[mid]["last_update"] = last_up

        for mid, user in sample_pos:
            succ_pos, data_pos = decoded[idx]
            idx += 1
            if succ_pos and len(data_pos) >= 2 + 64 * 3:
                raw_b = bytes.fromhex(data_pos.removeprefix("0x"))
                bs = int.from_bytes(raw_b[32:64], "big")
                col = int.from_bytes(raw_b[64:96], "big")
                self.positions[(mid, user)]["borrow_shares"] = bs
                self.positions[(mid, user)]["collateral"] = col

    def _get_weth_price_usd(self, block_tag: str = "latest") -> float:
        """Fetches ETH price in USD from Uniswap V3 WETH/USDC pool slot0."""
        try:
            slot0_data = self.gate.rpc_call("eth_call", [{"to": UNISWAP_V3_WETH_USDC_POOL, "data": SEL_UNISWAP_SLOT0}, block_tag], preferred_endpoint="drpc")
            price = decode_uniswap_v3_slot0(slot0_data)
            return price if price > 0 else 2500.0
        except Exception:
            return 2500.0

    @staticmethod
    def _validate_receipt(receipt: Any, block_num: int, tx_hash: str, expected_block_hash: Optional[str] = None) -> bool:
        """Validates receipt matches blockNumber, blockHash, transactionHash and contains valid gas fields."""
        if not isinstance(receipt, dict):
            return False
        r_tx = receipt.get("transactionHash")
        r_bn_hex = receipt.get("blockNumber")
        r_bh = receipt.get("blockHash")
        if not r_tx or not isinstance(r_tx, str) or r_tx.lower() != tx_hash.lower():
            return False
        if not r_bn_hex or not isinstance(r_bn_hex, str):
            return False
        try:
            if int(r_bn_hex, 16) != block_num:
                return False
        except Exception:
            return False
        if not r_bh or not isinstance(r_bh, str) or len(r_bh) < 66:
            return False
        if expected_block_hash and r_bh.lower() != expected_block_hash.lower():
            return False
        gas_used_hex = receipt.get("gasUsed")
        eff_gas_hex = receipt.get("effectiveGasPrice") or receipt.get("gasPrice")
        if not gas_used_hex or not isinstance(gas_used_hex, str):
            return False
        if not eff_gas_hex or not isinstance(eff_gas_hex, str):
            return False
        try:
            gu = int(gas_used_hex, 16)
            egp = int(eff_gas_hex, 16)
            if gu <= 0 or egp < 0:
                return False
            if "l1Fee" in receipt and receipt["l1Fee"] is not None:
                int(receipt["l1Fee"], 16)
            elif receipt.get("type") != "0x7e":  # not L1 deposit tx
                return False
        except Exception:
            return False
        return True

    def _fetch_block_receipts(self, block_num: int, expected_block_hash: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
        """Fetches and caches all receipts for block_num via publicnode eth_getBlockReceipts(<fixed blockNumber>)."""
        hex_b = hex(block_num)
        receipts_map: Dict[str, Dict[str, Any]] = {}
        try:
            raw = self.gate.rpc_call("eth_getBlockReceipts", [hex_b], preferred_endpoint="publicnode")
            if raw and isinstance(raw, list):
                for r in raw:
                    if not isinstance(r, dict):
                        continue
                    r_tx = r.get("transactionHash")
                    if r_tx and self._validate_receipt(r, block_num, r_tx, expected_block_hash):
                        r_copy = dict(r)
                        r_copy["_fetch_method"] = "getBlockReceipts"
                        receipts_map[r_tx.lower()] = r_copy
        except Exception as e:
            print(f"[receipt] eth_getBlockReceipts failed for block {block_num}: {e}", file=sys.stderr, flush=True)

        return receipts_map

    def get_transaction_receipt(self, block_num: int, tx_hash: str, expected_block_hash: Optional[str] = None) -> Dict[str, Any]:
        """Fetches transaction receipt for tx_hash at block_num.

        1. Checks block cache for publicnode eth_getBlockReceipts(<fixed blockNumber>) indexed by txHash.
        2. Fallback to https://base.drpc.org single eth_getTransactionReceipt.
        3. Fail closed: raises RuntimeError if neither provides valid verified evidence (no faked 0 gas).
        """
        tx_hash_lower = tx_hash.lower()
        for cached_block in tuple(self._block_receipts_cache):
            if cached_block != block_num:
                self._block_receipts_cache.pop(cached_block, None)

        # Step 1: Query per-block receipts cache or fetch via eth_getBlockReceipts
        if block_num not in self._block_receipts_cache:
            self._block_receipts_cache[block_num] = self._fetch_block_receipts(block_num, expected_block_hash)

        cached_receipts = self._block_receipts_cache.get(block_num, {})
        if tx_hash_lower in cached_receipts:
            rc = cached_receipts[tx_hash_lower]
            if self._validate_receipt(rc, block_num, tx_hash, expected_block_hash):
                return rc

        # Step 2: Fallback to https://base.drpc.org single eth_getTransactionReceipt
        print(f"[receipt] Falling back to drpc eth_getTransactionReceipt for {tx_hash} at block {block_num}", file=sys.stderr, flush=True)
        try:
            single_rc = self.gate.rpc_call("eth_getTransactionReceipt", [tx_hash], preferred_endpoint="drpc")
            if single_rc and self._validate_receipt(single_rc, block_num, tx_hash, expected_block_hash):
                rc_copy = dict(single_rc)
                rc_copy["_fetch_method"] = "drpc_single"
                self._block_receipts_cache.setdefault(block_num, {})[tx_hash_lower] = rc_copy
                return rc_copy
        except Exception as e:
            print(f"[receipt] drpc fallback failed for {tx_hash} at block {block_num}: {e}", file=sys.stderr, flush=True)

        # Step 3: Fail closed - never pretend 0 gas or invent values without evidence
        raise RuntimeError(f"RECEIPT_FETCH_FAILED: Verification failed for tx {tx_hash} at block {block_num}")

    def process_block(self, block_num: int):
        """Processes one Base block sequentially."""
        hex_b = hex(block_num)
        now_ts = time.time()
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()

        # 1. Block timestamp comes from the per-block Multicall3 bundle below (c2 edit: saves one request per block)
        block_ts = None
        lag_sec = 0.0

        # 2a. Fetch Morpho Blue logs for this block
        morpho_logs = self._paid_morpho_logs_by_block.pop(block_num) if block_num in self._paid_morpho_logs_by_block else self.gate.rpc_call("eth_getLogs", [{
            "fromBlock": hex_b,
            "toBlock": hex_b,
            "address": MORPHO_BLUE,
            "topics": [[
                TOPIC_LIQUIDATE,
                TOPIC_BORROW,
                TOPIC_REPAY,
                TOPIC_SUPPLY_COLLATERAL,
                TOPIC_WITHDRAW_COLLATERAL,
                TOPIC_ACCRUE_INTEREST
            ]]
        }], preferred_endpoint="publicnode") or []

        # 2d. Fetch oracle updates on tracked feeds for this block
        # c2 edit: per-block feed getLogs disabled by default (publicnode returns 403 for a ~160-address list);
        # oracle updates are tagged offline only around blocks with liquidations.
        if self.tracked_feeds and self.feed_logs_enabled:
            oracle_logs = self.gate.rpc_call("eth_getLogs", [{
                "fromBlock": hex_b,
                "toBlock": hex_b,
                "address": self.tracked_feeds,
                "topics": [[TOPIC_ANSWER_UPDATED, TOPIC_NEW_TRANSMISSION]]
            }]) or []
            for ol in oracle_logs:
                feed_addr = ol["address"].lower()
                row = {
                    "block": block_num,
                    "block_hash": ol.get("blockHash"),
                    "tx_hash": ol.get("transactionHash"),
                    "log_index": int(ol.get("logIndex", "0x0"), 16),
                    "feed": feed_addr,
                    "topic0": ol["topics"][0].lower(),
                    "data": ol.get("data"),
                    "observed_at_utc": now_iso,
                    "lag_sec": round(lag_sec, 3)
                }
                with self.oracle_updates_file.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(row) + "\n")

        # Track touched positions and markets
        touched_positions: Set[Tuple[str, str]] = set()
        touched_markets: Set[str] = set()
        liquidate_events: List[Dict[str, Any]] = []

        if morpho_logs:
            for log in morpho_logs:
                m_tx = log.get("transactionHash")
                if m_tx:
                    is_liquidation = bool(log.get("topics") and log["topics"][0].lower() == TOPIC_LIQUIDATE)
                    if is_liquidation and self.receipt_store is not None:
                        enq_log = dict(log)
                        try:
                            self.receipt_store.enqueue(enq_log)
                        except Exception as e:
                            self.stop_requested = True
                            self.write_heartbeat(force=True)
                            raise RuntimeError(f"RECEIPT_PENDING_ENQUEUE_FAILED: {e}") from e
                        rc = None
                    elif is_liquidation:
                        rc = self.get_transaction_receipt(block_num, m_tx, expected_block_hash=log.get("blockHash"))
                    else:
                        rc = None

                    self.morpho_events_processed += 1
                    receipt_method = rc.get("_fetch_method", "UNKNOWN") if rc else (
                        "RECEIPT_PENDING_STORE" if (is_liquidation and self.receipt_store is not None) else "NOT_REQUESTED_NON_LIQUIDATION"
                    )
                    raw_log_index = log.get("logIndex", "0x0")
                    log_idx = int(raw_log_index, 16) if isinstance(raw_log_index, str) else int(raw_log_index)
                    ev_row = {
                        "canonical": "UNVERIFIED",
                        "block": block_num,
                        "tx_hash": m_tx,
                        "topic0": log.get("topics", [""])[0].lower() if log.get("topics") else "",
                        "block_hash": rc.get("blockHash") if rc else log.get("blockHash"),
                        "log_index": log_idx,
                        "gas_used": int(rc["gasUsed"], 16) if rc else "UNKNOWN",
                        "effective_gas_price": int(rc.get("effectiveGasPrice", rc.get("gasPrice")), 16) if rc else "UNKNOWN",
                        "l1_fee": int(rc["l1Fee"], 16) if rc and "l1Fee" in rc else (0 if rc else "UNKNOWN"),
                        "receipt_method": receipt_method,
                        "observed_at_utc": now_iso
                    }
                    with self.morpho_events_file.open("a", encoding="utf-8") as f:
                        f.write(json.dumps(ev_row) + "\n")
            self.blocks_with_morpho_events += 1

        for log in morpho_logs:
            topics = [t.lower() for t in log.get("topics", [])]
            if not topics:
                continue
            top0 = topics[0]
            mid = topics[1].lower() if len(topics) > 1 else ""
            if not mid:
                continue
            touched_markets.add(mid)

            if top0 == TOPIC_LIQUIDATE:
                liquidate_events.append(log)
                if len(topics) > 3:
                    borrower = "0x" + topics[3][26:].lower()
                    touched_positions.add((mid, borrower))
            elif top0 in (TOPIC_BORROW, TOPIC_REPAY, TOPIC_SUPPLY_COLLATERAL, TOPIC_WITHDRAW_COLLATERAL):
                if len(topics) > 3:
                    borrower = "0x" + topics[3][26:].lower()
                    touched_positions.add((mid, borrower))

        # 2b. c2 edit: refresh price + totals for EVERY market with a tracked position each block,
        # so a crash that moves HF from >1.10 to <1 inside one block is still caught.
        # c2 edit r2: full refresh every FULL_REFRESH_BLOCKS blocks; otherwise only markets holding a position
        # with HF < NEAR_HF (a move from 1.5 to <1 needs a -33% price move inside one minute).
        if self.blocks_processed % FULL_REFRESH_BLOCKS == 0:
            danger_markets: Set[str] = {mid for (mid, _b) in self.positions}
        else:
            danger_markets = {mid for (mid, _b), p0 in self.positions.items()
                              if p0.get("hf_src") != "chain" or p0.get("last_hf", 999.0) < NEAR_HF}

        # c2 edit: snapshot pre-block HF of positions liquidated in this block (for k=0 inference)
        pre_block_hf = {}
        for log in morpho_logs:
            t = [x.lower() for x in log.get("topics", [])]
            if t and t[0] == TOPIC_LIQUIDATE and len(t) > 3:
                key = (t[1], "0x" + t[3][26:])
                pos0 = self.positions.get(key)
                if pos0 is not None:
                    pre_block_hf[key] = (pos0.get("last_hf", 999.0), pos0.get("hf_src", "api"))

        markets_to_refresh = touched_markets | danger_markets

        # 2. Multicall3 bundle for price, market totals, and touched positions
        multicall_calls = [(MULTICALL3, False, SEL_MC3_BLOCK_TS)]
        market_query_order = []
        for mid in markets_to_refresh:
            if mid in self.markets:
                oracle_addr = self.markets[mid]["oracle"]
                if oracle_addr and oracle_addr != "0x0000000000000000000000000000000000000000":
                    multicall_calls.append((oracle_addr, True, SEL_PRICE))
                else:
                    multicall_calls.append((MULTICALL3, True, "0x"))
                multicall_calls.append((MORPHO_BLUE, True, SEL_MARKET + mid[2:]))
                market_query_order.append(mid)

        pos_query_order = []
        for (mid, borrower) in touched_positions:
            multicall_calls.append((MORPHO_BLUE, True, SEL_POSITION + mid[2:] + borrower.removeprefix("0x").rjust(64, "0")))
            pos_query_order.append((mid, borrower))

        # T161: Coalesce WETH/USDC pool slot0 into existing block MC3 if liquidate_events exist
        weth_slot0_idx: Optional[int] = None
        if liquidate_events:
            weth_slot0_idx = len(multicall_calls)
            multicall_calls.append((UNISWAP_V3_WETH_USDC_POOL, True, SEL_UNISWAP_SLOT0))

        eth_usd_price: float = 2500.0
        eth_usd_price_is_fallback: bool = True

        if multicall_calls:
            payload = encode_aggregate3(multicall_calls)
            res_raw = self.gate.rpc_call("eth_call", [{"to": MULTICALL3, "data": payload}, hex_b], preferred_endpoint="drpc")
            decoded = decode_aggregate3(res_raw)

            succ_ts, data_ts = decoded[0]
            if not succ_ts or len(data_ts) < 66:
                raise RuntimeError(f"BLOCK_TS_UNAVAILABLE_{block_num}")
            block_ts = int(data_ts[2:66], 16)
            lag_sec = max(0.0, now_ts - block_ts)
            self.lag_records.append(lag_sec)
            d_idx = 1
            for mid in market_query_order:
                succ_price, data_price = decoded[d_idx]
                succ_market, data_market = decoded[d_idx + 1]
                d_idx += 2
                if succ_price and len(data_price) >= 66:
                    self.markets[mid]["oracle_price"] = int(data_price[2:66], 16)
                if succ_market and len(data_market) >= 2 + 64 * 5:
                    raw_b = bytes.fromhex(data_market.removeprefix("0x"))
                    tba = int.from_bytes(raw_b[64:96], "big")
                    tbs = int.from_bytes(raw_b[96:128], "big")
                    last_up = int.from_bytes(raw_b[128:160], "big")
                    self.markets[mid]["total_borrow_assets"] = tba
                    self.markets[mid]["total_borrow_shares"] = tbs
                    self.markets[mid]["last_update"] = last_up

            for (mid, borrower) in pos_query_order:
                succ_pos, data_pos = decoded[d_idx]
                d_idx += 1
                if succ_pos and len(data_pos) >= 2 + 64 * 3:
                    raw_b = bytes.fromhex(data_pos.removeprefix("0x"))
                    bs = int.from_bytes(raw_b[32:64], "big")
                    col = int.from_bytes(raw_b[64:96], "big")
                    if (mid, borrower) not in self.positions:
                        self.positions[(mid, borrower)] = {
                            "market_id": mid,
                            "borrower": borrower,
                            "borrow_shares": bs,
                            "collateral": col,
                            "last_hf": 999.0
                        }
                    else:
                        self.positions[(mid, borrower)]["borrow_shares"] = bs
                        self.positions[(mid, borrower)]["collateral"] = col

            if weth_slot0_idx is not None and weth_slot0_idx < len(decoded):
                succ_slot0, data_slot0 = decoded[weth_slot0_idx]
                if succ_slot0 and len(data_slot0) >= 66:
                    p = decode_uniswap_v3_slot0(data_slot0)
                    if p > 0.0:
                        eth_usd_price = p
                        eth_usd_price_is_fallback = False
                    else:
                        eth_usd_price = 2500.0
                        eth_usd_price_is_fallback = True
                else:
                    eth_usd_price = 2500.0
                    eth_usd_price_is_fallback = True

        self.last_weth_price_usd = eth_usd_price
        self.last_weth_price_is_fallback = eth_usd_price_is_fallback

        # 2c. Recalculate HF locally for positions in markets that were updated
        for (mid, borrower), pos in self.positions.items():
            if mid not in markets_to_refresh or mid not in self.markets:
                continue
            m = self.markets[mid]
            oracle_price = m.get("oracle_price", 0)
            if oracle_price <= 0:
                continue

            # Continuous interest accrual from elapsed time if last_update < block_ts
            tba = m["total_borrow_assets"]
            tbs = m["total_borrow_shares"]
            lltv = m["lltv"]

            prior_hf = pos.get("last_hf", 999.0)
            prior_src = pos.get("hf_src", "api")
            hf_w, borrow_assets, max_borrow = health_factor_wad(
                pos["collateral"], oracle_price, lltv, pos["borrow_shares"], tba, tbs
            )
            hf_float = float(hf_w) / float(WAD) if hf_w < 2**255 else 999.0
            pos["last_hf"] = hf_float
            pos["hf_src"] = "chain"

            # Check transition to HF < 1 (liquidatable)
            if hf_float < 1.0 and (prior_hf >= 1.0 or prior_src != "chain"):
                if (mid, borrower) not in self.b0_transitions:
                    b0_record = {
                        "canonical": "UNVERIFIED",
                        "market_id": mid,
                        "borrower": borrower,
                        "first_liq_block_B0": block_num,
                        "block_timestamp": block_ts,
                        "observed_at_utc": now_iso,
                        "lag_sec": round(lag_sec, 3),
                        "hf_at_b0": round(hf_float, 6),
                        "b0_censored": prior_src != "chain",  # c2 edit: already <1 at first on-chain evaluation -> B0 is an upper bound
                        "borrow_assets_raw": str(borrow_assets),
                        "max_borrow_raw": str(max_borrow)
                    }
                    self.b0_transitions[(mid, borrower)] = b0_record
                    with self.positions_liq_file.open("a", encoding="utf-8") as f:
                        f.write(json.dumps(b0_record) + "\n")

        # 3. Process Liquidate events (Winners analysis)
        if liquidate_events:
            # Note: eth_usd_price was coalesced into per-block MC3 bundle (zero extra paid RPC calls).
            # Fallback 2500.0 is used if slot0 subcall failed or returned <= 0; fallback is not measured price.
            for le in liquidate_events:
                topics = [t.lower() for t in le.get("topics", [])]
                mid = topics[1] if len(topics) > 1 else ""
                liquidator = "0x" + topics[2][26:].lower() if len(topics) > 2 else ""
                borrower = "0x" + topics[3][26:].lower() if len(topics) > 3 else ""
                data_words = bytes.fromhex(le.get("data", "").removeprefix("0x"))
                repaid_assets = int.from_bytes(data_words[0:32], "big") if len(data_words) >= 32 else 0
                repaid_shares = int.from_bytes(data_words[32:64], "big") if len(data_words) >= 64 else 0
                seized_assets = int.from_bytes(data_words[64:96], "big") if len(data_words) >= 96 else 0

                # Query transaction receipt for gasUsed, effectiveGasPrice, l1Fee via verified helper
                tx_hash = le.get("transactionHash")
                if not tx_hash:
                    continue
                receipt = self.get_transaction_receipt(block_num, tx_hash, expected_block_hash=le.get("blockHash")) if self.receipt_store is None else None
                gas_used = int(receipt["gasUsed"], 16) if receipt else None
                effective_gas_price = int(receipt.get("effectiveGasPrice", receipt.get("gasPrice", "0x0")), 16) if receipt else None
                l1_fee = (int(receipt["l1Fee"], 16) if "l1Fee" in receipt else 0) if receipt else None

                gas_cost_eth = (gas_used * effective_gas_price + l1_fee) / 10**18 if receipt else None
                gas_estimate_usd = gas_cost_eth * eth_usd_price if receipt else None

                # Determine B0 and k
                b0_info = self.b0_transitions.get((mid, borrower))
                b0_source = "transition"
                pre = pre_block_hf.get((mid, borrower))
                if not b0_info and pre is not None and pre[1] == "chain" and pre[0] >= 1.0:
                    b0_info = {"first_liq_block_B0": block_num, "b0_censored": False}
                    b0_source = "intra_block"
                if b0_info:
                    b0_block = int(b0_info["first_liq_block_B0"])
                    k = block_num - b0_block
                    earliest_landing_block = b0_block + self.earliest_landing_delay_blocks
                    reachable = (block_num >= earliest_landing_block)
                else:
                    b0_block = "UNKNOWN"
                    k = "UNKNOWN"
                    earliest_landing_block = "UNKNOWN"
                    reachable = "UNKNOWN"

                # Offline estimate
                m_info = self.markets.get(mid, {})
                lltv_wad = m_info.get("lltv", 0)
                lif = calculate_lif(lltv_wad)
                loan_dec = m_info.get("loan_decimals", 18)
                coll_dec = m_info.get("collateral_decimals", 18)
                loan_price_usd = m_info.get("loan_price_usd", 1.0)
                coll_price_usd = m_info.get("collateral_price_usd", 0.0)

                repaid_float = repaid_assets / (10**loan_dec)
                seized_float = seized_assets / (10**coll_dec)

                gross_estimate_usd = repaid_float * (lif - 1.0) * loan_price_usd
                seized_value_usd = seized_float * coll_price_usd if coll_price_usd > 0 else repaid_float * lif * loan_price_usd
                swap_cost_estimate_usd = seized_value_usd * SWAP_COST_ASSUMPTION
                net_estimate_usd = gross_estimate_usd - gas_estimate_usd - swap_cost_estimate_usd if receipt else None

                liq_row = {
                    "canonical": "UNVERIFIED",
                    "block": block_num,
                    "tx_index": int(le.get("transactionIndex", "0x0"), 16),
                    "tx_hash": tx_hash,
                    "block_hash": le.get("blockHash"),
                    "log_index": int(le["logIndex"], 16) if isinstance(le["logIndex"], str) else le["logIndex"],
                    "liquidator": liquidator,
                    "borrower": borrower,
                    "market_id": mid,
                    "repaid_assets": str(repaid_assets),
                    "seized_assets": str(seized_assets),
                    "first_liq_block_B0": b0_block,
                    "b0_source": b0_source if b0_info else "UNKNOWN",
                    "b0_censored": b0_info.get("b0_censored", False) if b0_info else "UNKNOWN",
                    "k_distance": k,
                    "earliest_landing_block": earliest_landing_block,
                    "reachable": reachable,
                    "lif_estimate": round(lif, 6),
                    "gross_estimate_usd": round(gross_estimate_usd, 4),
                    "gas_estimate_usd": round(gas_estimate_usd, 4) if receipt else "UNKNOWN",
                    "swap_cost_estimate_usd": round(swap_cost_estimate_usd, 4),
                    "net_estimate_usd": round(net_estimate_usd, 4) if receipt else "UNKNOWN",
                    "receipt_method": receipt.get("_fetch_method", "UNKNOWN") if receipt else "RECEIPT_PENDING_STORE",
                    "observed_at_utc": now_iso,
                    "lag_sec": round(lag_sec, 3)
                }

                with self.liquidations_file.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(liq_row) + "\n")

                self.total_liquidations += 1
                if reachable is True:
                    self.reachable_liquidations += 1
                self.gross_estimate_usd_sum += gross_estimate_usd
                if receipt:
                    self.net_estimate_usd_sum += net_estimate_usd

        # Only mark block completed when all RPC steps succeeded
        self.last_processed_block = block_num
        self.blocks_processed += 1
        self.last_success_at_utc = now_iso
        self.consecutive_block_failures = 0
        self.failing_block = None
        self._persist_cursor()

    def write_hourly_summary(self):
        """Generates hourly summary json report."""
        lags_sorted = sorted(self.lag_records) if self.lag_records else [0.0]
        p50_idx = int(0.50 * (len(lags_sorted) - 1))
        p95_idx = int(0.95 * (len(lags_sorted) - 1))
        p50 = lags_sorted[p50_idx]
        p95 = lags_sorted[p95_idx]

        reachable_share = (self.reachable_liquidations / self.total_liquidations
                           if self.total_liquidations > 0 else "UNKNOWN")
        lag_blocks = max(0, self.head_block - self.last_processed_block) if self.head_block > 0 and self.last_processed_block > 0 else 0

        summary = {
            "window_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "blocks_processed": self.blocks_processed,
            "last_processed_block": self.last_processed_block,
            "head_block": self.head_block,
            "lag_blocks": lag_blocks,
            "last_success_at_utc": self.last_success_at_utc,
            "gaps_count": len(self.gaps),
            "missing_blocks_total": sum(int(g.get("missing_blocks", 0)) for g in self.gaps),
            "lag_p50_sec": round(p50, 3),
            "lag_p95_sec": round(p95, 3),
            "total_liquidations_observed": self.total_liquidations,
            "reachable_liquidations": self.reachable_liquidations,
            "reachable_share": round(reachable_share, 4) if isinstance(reachable_share, float) else reachable_share,
            "gross_estimate_usd_sum": round(self.gross_estimate_usd_sum, 2),
            "net_estimate_usd_sum": round(self.net_estimate_usd_sum, 2) if self.receipt_store is None else "UNKNOWN",
            "gate_counts": {k: v["total_requests"] for k, v in self.gate.endpoint_states.items()},
            "gate_errors": {k: v["total_errors"] for k, v in self.gate.endpoint_states.items()},
            "key2_cu_spent": self.gate.key2_cu_spent_this_task
        }
        if self.receipt_store is not None:
            summary.update(receipt_pending_count=self.receipt_store.pending_count, verified_receipt_fee_wei=self.receipt_store.fee_total, receipt_profit_projection="UNKNOWN", counts_scope="session")
        tmp = self.hourly_summary_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(summary, indent=2))
        os.replace(tmp, self.hourly_summary_file)

    def write_heartbeat(self, force: bool = False, min_interval_s: float = 10.0):
        """Writes heartbeat file throttled at min_interval_s (default 10s) with explicit chain freshness and gap status."""
        now = time.time()
        now_valid = isinstance(now, (int, float)) and not isinstance(now, bool) and math.isfinite(now) and now > 0
        intv = min_interval_s if (isinstance(min_interval_s, (int, float)) and not isinstance(min_interval_s, bool) and math.isfinite(min_interval_s) and min_interval_s > 0) else 10.0
        if not force and now_valid and (0 <= (now - self.last_heartbeat_time) < intv):
            return

        lag_blocks = max(0, self.head_block - self.last_processed_block) if self.head_block > 0 and self.last_processed_block > 0 else 0
        is_stalled = (self.consecutive_block_failures > 0) or (lag_blocks > self.max_lag_skip_threshold)
        gap_status = "STALLED" if is_stalled else ("HAS_GAPS" if self.gaps else "CLEAN")

        # Head read age & freshness evaluation: conservative non-fresh on unknown/NaN/Inf/bool/<=0/future/negative
        is_valid_time = (
            now_valid
            and isinstance(self.last_head_read_time, (int, float))
            and not isinstance(self.last_head_read_time, bool)
            and math.isfinite(self.last_head_read_time)
            and self.last_head_read_time > 0
            and self.head_block > 0
        )
        head_read_age_s = (now - float(self.last_head_read_time)) if is_valid_time else None
        if head_read_age_s is not None and (head_read_age_s < 0 or not math.isfinite(head_read_age_s)):
            head_read_age_s = None
        head_stale = (head_read_age_s is None) or (head_read_age_s >= 30.0)

        hb = {
            "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "last_processed_block": self.last_processed_block,
            "head_block": self.head_block,
            "head_read_age_s": round(head_read_age_s, 3) if head_read_age_s is not None else None,
            "head_stale": head_stale,
            "lag_blocks": lag_blocks,
            "last_success_at_utc": self.last_success_at_utc,
            "data_fresh": (lag_blocks < 150 and (not head_stale)
                           and self.consecutive_block_failures == 0 and self.last_success_at_utc is not None
                           and self.head_block > 0 and self.last_processed_block > 0),
            "gap_status": gap_status,
            "gaps_count": len(self.gaps),
            "missing_blocks_total": sum(int(g.get("missing_blocks", 0)) for g in self.gaps),
            "last_gap": self.gaps[-1] if self.gaps else None,
            "consecutive_block_failures": self.consecutive_block_failures,
            "failing_block": self.failing_block,
            "blocks_processed": self.blocks_processed,
            "blocks_with_morpho_events": self.blocks_with_morpho_events,
            "morpho_events_processed": self.morpho_events_processed,
            "markets_tracked": len(self.markets),
            "positions_tracked": len(self.positions),
            "b0_transitions_count": len(self.b0_transitions),
            "active_endpoint": self.gate.endpoints[self.gate.active_endpoint_idx][0] if self.gate.endpoints else "none",
            "total_requests": sum(v["total_requests"] for v in self.gate.endpoint_states.values())
        }
        tmp = self.heartbeat_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(hb, indent=2))
        os.replace(tmp, self.heartbeat_file)
        self.last_heartbeat_time = now if now_valid else time.time()

    def get_fresh_lag(self) -> Optional[int]:
        now = time.time()
        is_valid_time = (
            isinstance(self.last_head_read_time, (int, float))
            and not isinstance(self.last_head_read_time, bool)
            and math.isfinite(self.last_head_read_time)
            and self.last_head_read_time > 0
            and self.head_block > 0
            and self.last_processed_block > 0
        )
        if not is_valid_time:
            return None
        head_read_age_s = now - float(self.last_head_read_time)
        if not math.isfinite(head_read_age_s) or head_read_age_s < 0 or head_read_age_s >= 30.0:
            return None
        return max(0, self.head_block - self.last_processed_block)

    def _paid_profile_enabled(self) -> bool:
        profile = getattr(self.gate.free_router, "profile", {})
        return isinstance(profile, dict) and profile.get("provider") == "drpc_paid"

    def _paid_mainpath_unavailable(self, exc: Exception) -> bool:
        """Fail closed when the paid-only mainpath cannot honor its CU reserve."""
        return self._paid_profile_enabled() and "DRPC_PAID_" in str(exc)

    def _prefetch_paid_morpho_logs(self, first: int, last: int):
        if last - first + 1 < 2 or last - first + 1 > 20:
            raise RuntimeError("PAID_LOG_RANGE_OUTSIDE_2_20")
        raw = self.gate.rpc_call("eth_getLogs", [{
            "fromBlock": hex(first), "toBlock": hex(last), "address": MORPHO_BLUE,
            "topics": [[TOPIC_LIQUIDATE, TOPIC_BORROW, TOPIC_REPAY, TOPIC_SUPPLY_COLLATERAL,
                        TOPIC_WITHDRAW_COLLATERAL, TOPIC_ACCRUE_INTEREST]]
        }], preferred_endpoint="publicnode")
        if not isinstance(raw, list):
            raise RuntimeError("PAID_LOGS_UNKNOWN")
        ordered, seen, hashes = [], set(), {}
        for log in raw:
            if not isinstance(log, dict):
                raise RuntimeError("PAID_LOG_MALFORMED")
            try:
                block, txi, logi = (int(log[k], 16) for k in ("blockNumber", "transactionIndex", "logIndex"))
            except (KeyError, TypeError, ValueError):
                raise RuntimeError("PAID_LOG_INDEX_UNKNOWN") from None
            block_hash, tx_hash = log.get("blockHash"), log.get("transactionHash")
            if not first <= block <= last or not isinstance(block_hash, str) or len(block_hash) != 66 or not block_hash.startswith("0x") or any(c not in "0123456789abcdefABCDEF" for c in block_hash[2:]) or not isinstance(tx_hash, str) or len(tx_hash) != 66 or not tx_hash.startswith("0x") or any(c not in "0123456789abcdefABCDEF" for c in tx_hash[2:]):
                raise RuntimeError("PAID_LOG_BLOCK_OR_HASH_INVALID")
            if block in hashes and hashes[block] != block_hash.lower():
                raise RuntimeError("PAID_LOG_REORG_CONFLICT")
            hashes[block] = block_hash.lower()
            key = (block_hash.lower(), tx_hash.lower(), logi)
            if key in seen:
                prior = next(existing for _, existing in ordered if (existing["blockHash"].lower(), existing["transactionHash"].lower(), int(existing["logIndex"], 16)) == key)
                if prior != log:
                    raise RuntimeError("PAID_LOG_DUPLICATE_CONFLICT")
                continue
            seen.add(key)
            ordered.append(((block, txi, logi), log))
        ordered.sort(key=lambda pair: pair[0])
        for block, expected_hash in hashes.items():
            self.poll_head(min_interval_s=4.0)
            self.write_heartbeat()
            if self.stop_requested:
                raise RuntimeError("PAID_LOG_PREFETCH_STOP_REQUESTED")
        for block in range(first, last + 1):
            self._paid_morpho_logs_by_block[block] = []
        for _, log in ordered:
            self._paid_morpho_logs_by_block[int(log["blockNumber"], 16)].append(log)

    def _process_one_block(self, block: int) -> bool:
        if self.stop_requested:
            return False
        try:
            self.process_block(block)
            return True
        except Exception as exc:
            err_str = str(exc)
            if self.failing_block == block:
                self.consecutive_block_failures += 1
            else:
                self.failing_block = block
                self.consecutive_block_failures = 1
            self._persist_cursor()
            print(f"Block processing error at {block} (attempt {self.consecutive_block_failures}): {exc}", file=sys.stderr)
            lag = self.head_block - block
            if self._paid_mainpath_unavailable(exc) or err_str.startswith("RECEIPT_PENDING_"):
                self.stop_requested = True
                self.write_heartbeat()
                return False
            is_archive_err = ("ARCHIVE_RANGE_EXCEEDED" in err_str or "GETLOGS_ARCHIVE" in err_str)
            if self.consecutive_block_failures >= self.max_stall_retries and (is_archive_err or lag >= self.max_lag_skip_threshold):
                target = max(block + 1, self.head_block - self.skip_head_offset)
                if target - 1 >= block:
                    self._record_gap_and_advance(block, target - 1, reason=err_str)
            self.write_heartbeat()
            return False

    def poll_head(self, min_interval_s: float = 4.0, force: bool = False) -> Optional[int]:
        """Polls current chain head via eth_blockNumber respecting the 4s cadence.

        Single blocking RPC/rate limit cannot guarantee an exact 4s upper bound,
        but checks at batch/block boundaries prevent head reads from stalling during catchup.
        Timing and head values are updated ONLY on actual successful RPC response.
        Failures/429/timeouts/budget exhaustion leave last_head_read_time untouched so
        stale age is accurately reported in heartbeat.
        """
        if self.stop_requested:
            return None

        now = time.time()
        now_valid = isinstance(now, (int, float)) and not isinstance(now, bool) and math.isfinite(now) and now > 0
        if not now_valid:
            return None

        # Enforce rate/cadence threshold: do not poll if elapsed < min_interval_s
        if not force and self.last_head_read_time > 0 and (now - self.last_head_read_time) < min_interval_s:
            return None
        if not force and self.last_head_attempt_time > 0 and (now - self.last_head_attempt_time) < min_interval_s:
            return None

        self.last_head_attempt_time = now
        try:
            head_hex = self.gate.rpc_call("eth_blockNumber", [], preferred_endpoint="drpc")
            if not isinstance(head_hex, str) or not head_hex.startswith("0x"):
                raise ValueError(f"INVALID_HEAD_HEX: {head_hex!r}")
            try:
                curr_head = int(head_hex, 16)
            except (ValueError, TypeError) as parse_err:
                raise ValueError(f"MALFORMED_HEAD_INT: {head_hex!r}") from parse_err

            # Reject zero or negative head
            if curr_head <= 0:
                raise ValueError(f"REJECTED_ZERO_OR_NEGATIVE_HEAD: {curr_head}")

            # Reject head regression relative to existing positive head_block
            if self.head_block > 0 and curr_head < self.head_block:
                raise ValueError(f"REJECTED_REGRESSIVE_HEAD: curr_head {curr_head} < head_block {self.head_block}")

            succ_time = time.time()
            succ_valid = (
                isinstance(succ_time, (int, float))
                and not isinstance(succ_time, bool)
                and math.isfinite(succ_time)
                and succ_time > 0
            )
            if not succ_valid:
                raise ValueError(f"NON_FINITE_OR_INVALID_CLOCK: {succ_time}")

            if succ_time < now:
                raise ValueError("CLOCK_REGRESSION_DURING_HEAD_RPC")

            # Clock regression check: succ_time cannot regress before previous last_head_read_time
            if self.last_head_read_time > 0 and succ_time < self.last_head_read_time:
                raise ValueError(f"CLOCK_REGRESSION_DETECTED: succ_time {succ_time} < last_head_read_time {self.last_head_read_time}")

            self.last_head_read_time = succ_time
            self.head_block = curr_head
            return curr_head
        except Exception as exc:
            print(f"RPC blockNumber error: {exc}", file=sys.stderr)
            # Emit heartbeat so stall/failure is visible with untouched last_head_read_time
            self.write_heartbeat()
            if self._paid_mainpath_unavailable(exc):
                self.stop_requested = True
            return None

    def catchup_to_head(self, curr_head: int):
        """Processes bounded 2-20 block windows for the paid log mainpath with active head scheduling."""
        if curr_head <= 0:
            return
        self.head_block = max(self.head_block, curr_head)
        if self.last_processed_block <= 0:
            self.last_processed_block = curr_head - 1
            self._persist_cursor()

        if curr_head <= self.last_processed_block:
            return

        first = self.last_processed_block + 1
        if self._paid_profile_enabled():
            while first < curr_head and not self.stop_requested:
                # Check head refresh at batch boundary
                sched_head = self.poll_head(min_interval_s=4.0)
                if sched_head is not None and sched_head > curr_head:
                    curr_head = sched_head
                if self.stop_requested:
                    break

                last = min(curr_head, first + 19)
                try:
                    self._prefetch_paid_morpho_logs(first, last)
                except Exception as exc:
                    if self.failing_block == first:
                        self.consecutive_block_failures += 1
                    else:
                        self.failing_block = first
                        self.consecutive_block_failures = 1
                    self._persist_cursor()
                    print(f"Paid log window {first}-{last} unavailable: {type(exc).__name__}:{exc}", file=sys.stderr)
                    if self._paid_mainpath_unavailable(exc):
                        self.stop_requested = True
                    self.write_heartbeat()
                    break
                for block in range(first, last + 1):
                    if not self._process_one_block(block):
                        return
                    # Check head refresh at per-block boundary
                    sched_head = self.poll_head(min_interval_s=4.0)
                    if sched_head is not None and sched_head > curr_head:
                        curr_head = sched_head
                    self.write_heartbeat()
                    if self.stop_requested:
                        return
                first = last + 1
            return
        for block in range(first, curr_head + 1):
            if not self._process_one_block(block):
                break
            sched_head = self.poll_head(min_interval_s=4.0)
            if sched_head is not None and sched_head > curr_head:
                curr_head = sched_head
            self.write_heartbeat()
            if self.stop_requested:
                break

    def run(self, max_duration_sec: Optional[float] = None):
        """Poll-based event loop: checks eth_blockNumber every 4s, tracks gaps on stall."""
        # Enforce candidate process serialization on host
        self.candidate_lock.acquire()
        try:
            print(f"[{dt.datetime.now(dt.timezone.utc).isoformat()}] Bootstrapping Morpho Blue universe...")
            self.bootstrap_universe()
            print(f"[{dt.datetime.now(dt.timezone.utc).isoformat()}] Universe loaded: {len(self.markets)} markets, {len(self.positions)} positions.")

            # Initialize starting block only if no persisted cursor exists
            start_block = self.poll_head(force=True)
            if start_block is None or self.stop_requested:
                print(f"[{dt.datetime.now(dt.timezone.utc).isoformat()}] Failed to poll starting head block or stop requested (stop_requested={self.stop_requested}). Exiting safely.", file=sys.stderr)
                self.write_heartbeat(force=True)
                return

            if self.last_processed_block <= 0:
                self.last_processed_block = start_block - 1
                self._persist_cursor()
            print(f"[{dt.datetime.now(dt.timezone.utc).isoformat()}] Starting poll loop from cursor {self.last_processed_block} (head {start_block})...")

            start_time = time.time()
            last_summary_time = time.time()
            self.write_heartbeat(force=True)

            while not self.stop_requested:
                loop_now = time.time()
                if max_duration_sec and (loop_now - start_time) >= max_duration_sec:
                    print(f"[{dt.datetime.now(dt.timezone.utc).isoformat()}] Max duration reached ({max_duration_sec}s). Exiting...")
                    break

                # 30-min GraphQL universe refresh
                if loop_now - self.last_graphql_refresh >= 1800:
                    try:
                        self.bootstrap_universe()
                    except Exception as e:
                        print(f"GraphQL refresh warning: {e}", file=sys.stderr)

                # Query current head via unified scheduler helper (respecting 4s cadence)
                curr_head = self.poll_head(min_interval_s=4.0)
                if self.stop_requested:
                    break
                target_head = curr_head if curr_head is not None else self.head_block
                if target_head > 0:
                    self.catchup_to_head(target_head)

                # Heartbeat every 10s (covers empty catchup and steady-state loop)
                self.write_heartbeat()
                if self.gate.free_router is not None and hasattr(self.gate.free_router, "daily_close_if_due"):
                    self.gate.free_router.daily_close_if_due()

                # Low-frequency summary along run path, decoupled from catchup heartbeats
                if time.time() - last_summary_time >= 10.0:
                    self.write_hourly_summary()
                    last_summary_time = time.time()

                # Four-second cadence bounds paid head calls to 21,600 per UTC day.
                # Sleep remaining interval since last head read/attempt to avoid burst or excessive idle
                now_after_loop = time.time()
                ref_time = max(self.last_head_read_time, self.last_head_attempt_time)
                elapsed_since_ref = (now_after_loop - ref_time) if ref_time > 0 else 4.0
                sleep_sec = max(0.1, 4.0 - elapsed_since_ref) if (ref_time > 0 and elapsed_since_ref < 4.0) else 0.5
                time.sleep(sleep_sec)

            # Final summaries on exit
            self.write_hourly_summary()
            self.write_heartbeat(force=True)
            self._persist_cursor()
            self.gate._persist_state()
            print(f"[{dt.datetime.now(dt.timezone.utc).isoformat()}] Observer stopped. Blocks processed: {self.blocks_processed}.")
        finally:
            self.candidate_lock.release()



def read_secret_key2() -> str:
    """Reads ATS_ALCHEMY_KEY2 from env or ~/.config/ats/secrets.env."""
    key = os.environ.get("ATS_ALCHEMY_KEY2", "")
    if key:
        return key
    secret_file = pathlib.Path.home() / ".config/ats/secrets.env"
    if secret_file.exists():
        for line in secret_file.read_text().splitlines():
            line = line.strip()
            if line.startswith("ATS_ALCHEMY_KEY2="):
                val = line.split("=", 1)[1].strip().strip('"').strip("'")
                return val
    return ""


def main():
    parser = argparse.ArgumentParser(description="Task C112-A: Base Morpho Blue Passive Shadow Observer")
    parser.add_argument("--out", type=pathlib.Path, default=pathlib.Path("out"), help="Output directory")
    parser.add_argument("--runtime", type=pathlib.Path, default=pathlib.Path("runtime"), help="Runtime state directory")
    parser.add_argument("--duration", type=float, default=None, help="Execution duration limit in seconds")
    parser.add_argument("--earliest-delay", type=int, default=1, help="Earliest landing block delay (+N blocks)")
    parser.add_argument("--no-key2", action="store_true", help="Free endpoints only: never load or use key2 (tier-1 10/12 ruling)")
    parser.add_argument("--max-stall-retries", type=int, default=3, help="Max consecutive retries on a stalled block before recording gap")
    parser.add_argument("--max-lag-skip", type=int, default=300, help="Lag threshold in blocks to trigger gap skip when stalled")
    parser.add_argument("--skip-head-offset", type=int, default=5, help="Offset from head_block when jumping after stall")
    parser.add_argument("--drpc-free-keyed-profile", type=pathlib.Path, default=None, help="Path to DRPC Free Keyed profile JSON")
    parser.add_argument("--drpc-paid-profile", type=pathlib.Path, default=None, help="Path to local DRPC Paid read-only RPC profile JSON")
    parser.add_argument("--receipt-pending-journal", type=pathlib.Path, default=None, help="Explicit path to receipt pending store journal")
    args = parser.parse_args()

    if args.receipt_pending_journal is not None and not args.no_key2:
        parser.error("--receipt-pending-journal requires --no-key2")

    store = None
    if args.receipt_pending_journal is not None:
        try:
            from tools.onchain_research.observer_receipt_pending import PendingStore
        except ImportError:
            from observer_receipt_pending import PendingStore
        store = PendingStore(str(args.receipt_pending_journal))

    try:
        free_router = None
        if args.drpc_paid_profile and args.drpc_free_keyed_profile:
            parser.error("choose at most one DRPC keyed profile")
        if args.drpc_paid_profile:
            try:
                from tools.onchain_research import drpc_free_keyed_transport as dtrans
            except ImportError:
                import drpc_free_keyed_transport as dtrans
            free_router = dtrans.load_drpc_paid_profile(args.drpc_paid_profile)
            if free_router is None:
                parser.error("invalid or disabled DRPC paid profile; public fallback is forbidden")
        if getattr(args, "drpc_free_keyed_profile", None):
            try:
                from tools.onchain_research import drpc_free_keyed_transport as dtrans
            except ImportError:
                import drpc_free_keyed_transport as dtrans
            free_router = dtrans.load_drpc_free_profile(args.drpc_free_keyed_profile)

        key2_secret = "" if args.no_key2 else read_secret_key2()
        gate = ConnectionGate(
            key2_secret=key2_secret,
            gate_state_file=args.runtime / "gate.json",
            no_key2=args.no_key2,
            free_router=free_router
        )
        observer = MorphoBlueShadowObserver(
            gate=gate,
            out_dir=args.out,
            runtime_dir=args.runtime,
            earliest_landing_delay_blocks=args.earliest_delay,
            max_stall_retries=args.max_stall_retries,
            max_lag_skip_threshold=args.max_lag_skip,
            skip_head_offset=args.skip_head_offset,
            receipt_store=store
        )
        if free_router is not None and hasattr(free_router, "bind_lag_provider") and hasattr(observer, "get_fresh_lag"):
            free_router.bind_lag_provider(observer.get_fresh_lag)

        def _sig_handler(sig, frame):
            print(f"\nCaught signal {sig}, stopping gracefully...")
            observer.stop_requested = True

        signal.signal(signal.SIGINT, _sig_handler)
        signal.signal(signal.SIGTERM, _sig_handler)

        observer.run(max_duration_sec=args.duration)
    finally:
        if store is not None:
            store.close()


if __name__ == "__main__":
    main()


