#!/usr/bin/env python3
"""
BSC Pool Metadata Fetcher (R14-BSCANA).
Offline-capable metadata crawler for pools flagged as 'metadata missing' in
reports/BSC_FORWARD_ANALYSIS.json.
Enforces:
  1. Calls token0(), token1(), factory(), fee() (fee only on V3 pools or allowFailure in multicall),
     and token decimals(), symbol().
  2. All function selectors are computed dynamically using keccak-256 (no hardcoded selector hex).
  3. Uses tools.bsc_rpc_client.BscRpcClient for audit logging and strict rate limiting (<= 0.2 req/s).
  4. Global call cap enforced (--max-calls default 500).
  5. Calls executed strictly against 'latest' state.
  6. Incremental merge and atomic file write into data/bsc_pool_meta.json.
  7. Multicall3 batching via aggregate3((address,bool,bytes)[]) with eth_getCode validation.
  8. Zero execution during standard test suite (write-only / mock-tested).
"""

import os
import sys
import json
import time
import argparse
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple, Callable, Set
from Crypto.Hash import keccak

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_rpc_client import BscRpcClient, AUDIT_LOG_FILE, DATA_RAW_DIR

DEFAULT_ENDPOINT_ALIAS = "bsc-rpc.publicnode.com"
DEFAULT_HTTP_URL = "https://bsc-rpc.publicnode.com"
DEFAULT_META_FILE = ROOT / "data" / "bsc_pool_meta.json"
DEFAULT_ANALYSIS_FILE = ROOT / "reports" / "BSC_FORWARD_ANALYSIS.json"

MIN_FETCH_INTERVAL_SEC = 5.0  # <= 0.2 req/s
DEFAULT_MAX_CALLS = 500
DEFAULT_BATCH_SIZE = 150

MULTICALL3_ADDRESS = "0xcA11bde05977b3631167028862bE2a173976CA11"


def compute_selector(func_signature: str) -> str:
    """Computes standard 4-byte EVM selector dynamically via keccak256."""
    k = keccak.new(digest_bits=256)
    k.update(func_signature.strip().encode("utf-8"))
    # Extract first 4 bytes (8 hex characters)
    return "0x" + k.hexdigest()[:8]


# Dynamically compute all needed selectors at runtime
SELECTOR_TOKEN0 = compute_selector("token0()")
SELECTOR_TOKEN1 = compute_selector("token1()")
SELECTOR_FACTORY = compute_selector("factory()")
SELECTOR_FEE = compute_selector("fee()")
SELECTOR_DECIMALS = compute_selector("decimals()")
SELECTOR_SYMBOL = compute_selector("symbol()")
SELECTOR_AGGREGATE3 = compute_selector("aggregate3((address,bool,bytes)[])")


def is_valid_32byte_word(hex_res: Optional[str]) -> bool:
    """Validates that a returned hex string is exactly a 32-byte (64 hex char) EVM word."""
    if not hex_res or not isinstance(hex_res, str):
        return False
    raw = hex_res[2:] if hex_res.startswith("0x") else hex_res
    if len(raw) != 64:
        return False
    try:
        bytes.fromhex(raw)
        return True
    except ValueError:
        return False


def decode_address_result(hex_res: Optional[str]) -> Optional[str]:
    """Decodes standard 32-byte word returned by eth_call into 20-byte address."""
    if not hex_res or not isinstance(hex_res, str):
        return None
    raw = hex_res[2:] if hex_res.startswith("0x") else hex_res
    if len(raw) >= 40:
        addr = ("0x" + raw[-40:]).lower()
        if addr == "0x0000000000000000000000000000000000000000":
            return None
        return addr
    return None


def decode_uint_result(hex_res: Optional[str]) -> Optional[int]:
    """Decodes standard 32-byte unsigned integer returned by eth_call."""
    if not hex_res or not isinstance(hex_res, str):
        return None
    try:
        return int(hex_res, 16)
    except Exception:
        return None


def decode_string_result(hex_res: Optional[str]) -> Optional[str]:
    """Decodes dynamic string or bytes32 returned by eth_call."""
    if not hex_res or not isinstance(hex_res, str):
        return None
    raw = hex_res[2:] if hex_res.startswith("0x") else hex_res
    if not raw:
        return None

    # Handle standard dynamic ABI string (offset, length, data)
    if len(raw) >= 128:
        try:
            offset = int(raw[:64], 16) * 2
            if offset + 64 <= len(raw):
                str_len = int(raw[offset : offset + 64], 16)
                if 0 <= str_len <= 1000 and offset + 64 + str_len * 2 <= len(raw) + 64:
                    data_hex = raw[offset + 64 : offset + 64 + str_len * 2]
                    res = bytes.fromhex(data_hex).decode("utf-8", errors="replace").strip()
                    if res:
                        return res
        except Exception:
            pass

    # Fallback: treat as bytes32 or null-terminated ASCII
    try:
        raw_bytes = bytes.fromhex(raw[:64])
        cleaned = raw_bytes.split(b"\x00")[0].decode("utf-8", errors="replace").strip()
        if cleaned:
            return cleaned
    except Exception:
        pass

    return None


def encode_aggregate3_calldata(calls: List[Tuple[str, bool, str]]) -> str:
    """Encodes calls into Multicall3.aggregate3((address target, bool allowFailure, bytes callData)[]) calldata.

    Each call in calls is a tuple (target_address, allow_failure, call_data_hex).
    All selectors and calldata must be dynamically calculated.
    """
    selector = compute_selector("aggregate3((address,bool,bytes)[])")
    n = len(calls)
    tuple_payloads: List[str] = []
    for target, allow_failure, call_data in calls:
        t_clean = target.lower().replace("0x", "")
        t_word = f"{t_clean:>064s}"
        af_word = f"{(1 if allow_failure else 0):064x}"
        offset_word = f"{96:064x}"
        cd_raw = call_data[2:] if call_data.startswith("0x") else call_data
        cd_bytes = bytes.fromhex(cd_raw) if cd_raw else b""
        cd_len_word = f"{len(cd_bytes):064x}"
        pad_len = (32 - len(cd_bytes) % 32) % 32
        cd_data_hex = cd_bytes.hex() + ("00" * pad_len)
        tuple_payloads.append(t_word + af_word + offset_word + cd_len_word + cd_data_hex)

    offsets: List[int] = []
    cur_off = n * 32
    for tp in tuple_payloads:
        offsets.append(cur_off)
        cur_off += len(tp) // 2

    offsets_hex = "".join(f"{off:064x}" for off in offsets)
    tuples_hex = "".join(tuple_payloads)
    return selector + f"{32:064x}" + f"{n:064x}" + offsets_hex + tuples_hex


def decode_aggregate3_result(hex_res: Optional[str]) -> List[Tuple[bool, str]]:
    """Decodes returnData from Multicall3.aggregate3 into a list of (success, return_data_hex)."""
    if not hex_res or not isinstance(hex_res, str):
        return []
    raw = hex_res[2:] if hex_res.startswith("0x") else hex_res
    if len(raw) < 128:
        return []
    try:
        arr_offset = int(raw[:64], 16) * 2
        count = int(raw[arr_offset : arr_offset + 64], 16)
        results: List[Tuple[bool, str]] = []
        for i in range(count):
            off_hex = raw[arr_offset + 64 + i * 64 : arr_offset + 64 + (i + 1) * 64]
            elem_start = arr_offset + 64 + int(off_hex, 16) * 2
            success = int(raw[elem_start : elem_start + 64], 16) != 0
            ret_offset = int(raw[elem_start + 64 : elem_start + 128], 16) * 2
            bytes_head = elem_start + ret_offset
            bytes_len = int(raw[bytes_head : bytes_head + 64], 16)
            ret_data = "0x" + raw[bytes_head + 64 : bytes_head + 64 + bytes_len * 2]
            results.append((success, ret_data))
        return results
    except Exception:
        return []


class RateLimitedRpcClient(BscRpcClient):
    """BscRpcClient subclass with interval >= 5.0s (<= 0.2 req/s) and call counter."""

    def __init__(
        self,
        audit_file: Optional[Path] = None,
        raw_dir: Optional[Path] = None,
        min_interval_sec: float = MIN_FETCH_INTERVAL_SEC,
        clock_fn: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        super().__init__(audit_file=audit_file, raw_dir=raw_dir)
        self.min_interval_sec = min_interval_sec
        self.clock_fn = clock_fn
        self.sleep_fn = sleep_fn
        self.calls_executed = 0

    def _wait_for_rate_limit(self, endpoint_alias: str):
        now = self.clock_fn()
        cooldown = self.cooldown_until.get(endpoint_alias, 0.0)
        if now < cooldown:
            wait_sec = cooldown - now
            raise RuntimeError(
                f"Endpoint {endpoint_alias} is in cooldown for another {wait_sec:.1f}s"
            )

        last_time = self.last_request_time.get(endpoint_alias, 0.0)
        elapsed = now - last_time
        if elapsed < self.min_interval_sec:
            sleep_time = self.min_interval_sec - elapsed
            self.sleep_fn(sleep_time)

    def call(
        self,
        endpoint_alias: str,
        url: str,
        method: str,
        params: list,
        req_id: int = 1,
        timeout: float = 10.0,
    ) -> Dict[str, Any]:
        self._wait_for_rate_limit(endpoint_alias)
        res = super().call(
            endpoint_alias=endpoint_alias,
            url=url,
            method=method,
            params=params,
            req_id=req_id,
            timeout=timeout,
        )
        self.last_request_time[endpoint_alias] = self.clock_fn()
        self.calls_executed += 1
        return res


class PoolMetaFetcher:
    """Orchestrates pool metadata probing against 'latest' state with strict call caps."""

    def __init__(
        self,
        endpoint_alias: str = DEFAULT_ENDPOINT_ALIAS,
        url: str = DEFAULT_HTTP_URL,
        meta_file: Path = DEFAULT_META_FILE,
        max_calls: int = DEFAULT_MAX_CALLS,
        client: Optional[RateLimitedRpcClient] = None,
        clock_fn: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.endpoint_alias = endpoint_alias
        self.url = url
        self.meta_file = Path(meta_file)
        self.max_calls = max_calls
        self.clock_fn = clock_fn
        self.sleep_fn = sleep_fn
        self.client = client or RateLimitedRpcClient(
            clock_fn=clock_fn, sleep_fn=sleep_fn
        )
        self.split_retries = 0

        self.pool_meta: Dict[str, Any] = self._load_existing_meta()
        self.token_cache: Dict[str, Dict[str, Any]] = {}
        self._prime_token_cache()

    def _load_existing_meta(self) -> Dict[str, Any]:
        if self.meta_file.exists():
            try:
                with open(self.meta_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        res = {}
                        for k, v in data.items():
                            k_lower = k.lower()
                            if k_lower.startswith("_"):
                                res[k_lower] = v
                                continue
                            if isinstance(v, dict) and "pool_status" not in v:
                                if v.get("token0") and v.get("token1"):
                                    v["pool_status"] = "OK" if v.get("factory") else "FACTORY_UNKNOWN"
                                else:
                                    v["pool_status"] = "NOT_A_PAIR"
                            res[k_lower] = v
                        return res
            except Exception:
                pass
        return {}

    def _prime_token_cache(self):
        for pool, meta in self.pool_meta.items():
            if pool.startswith("_") or not isinstance(meta, dict):
                continue
            if meta.get("pool_status") == "NOT_A_PAIR":
                continue
            t0 = meta.get("token0")
            if t0 and "token0_decimals" in meta:
                self.token_cache[t0.lower()] = {
                    "decimals": meta.get("token0_decimals"),
                    "symbol": meta.get("token0_symbol"),
                }
            t1 = meta.get("token1")
            if t1 and "token1_decimals" in meta:
                self.token_cache[t1.lower()] = {
                    "decimals": meta.get("token1_decimals"),
                    "symbol": meta.get("token1_symbol"),
                }

    def _compute_summary(self) -> Dict[str, Any]:
        counts = {"OK": 0, "NOT_A_PAIR": 0, "FACTORY_UNKNOWN": 0}
        total = 0
        for k, v in self.pool_meta.items():
            if k.startswith("_") or not isinstance(v, dict):
                continue
            total += 1
            st = v.get("pool_status", "UNKNOWN")
            if st in counts:
                counts[st] += 1
            else:
                counts[st] = counts.get(st, 0) + 1
        return {
            "total_pools": total,
            "status_counts": counts,
            "split_retries": getattr(self, "split_retries", 0),
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        }

    def _atomic_save_meta(self):
        self.meta_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.meta_file.with_suffix(".tmp")
        self.pool_meta["_summary"] = self._compute_summary()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.pool_meta, f, indent=2)
        tmp.replace(self.meta_file)

    def _eth_call(self, to_addr: str, call_data: str) -> Optional[str]:
        if self.client.calls_executed >= self.max_calls:
            raise RuntimeError(
                f"Call cap reached: {self.client.calls_executed} >= {self.max_calls}"
            )

        res = self.client.call(
            endpoint_alias=self.endpoint_alias,
            url=self.url,
            method="eth_call",
            params=[{"to": to_addr, "data": call_data}, "latest"],
        )
        if res.get("ok"):
            return res.get("result")
        return None

    def verify_multicall3_code(self) -> None:
        """Verifies Multicall3 contract has bytecode on-chain.

        Raises RuntimeError immediately on empty code without falling back to individual calls.
        """
        if self.client.calls_executed >= self.max_calls:
            raise RuntimeError(
                f"Call cap reached before multicall verification: {self.client.calls_executed} >= {self.max_calls}"
            )

        res = self.client.call(
            endpoint_alias=self.endpoint_alias,
            url=self.url,
            method="eth_getCode",
            params=[MULTICALL3_ADDRESS, "latest"],
        )
        if not res.get("ok"):
            raise RuntimeError(
                f"eth_getCode failed for Multicall3 at {MULTICALL3_ADDRESS}: {res.get('error', 'unknown error')}"
            )
        code = res.get("result")
        if not code or not isinstance(code, str) or code.lower() in ("0x", "0x0", "") or len(code.strip()) <= 2:
            raise RuntimeError(
                f"FATAL: Multicall3 contract has NO code at {MULTICALL3_ADDRESS}. "
                "Aborting execution per Rule: do NOT fallback to individual calls."
            )

    def _call_multicall_aggregate3(
        self, calls: List[Tuple[str, bool, str]]
    ) -> Tuple[bool, List[Tuple[bool, str]]]:
        """Executes a single Multicall3.aggregate3 call with call cap checking.

        Returns (success, results_list).
        If the aggregate3 call itself fails (HTTP error, JSON-RPC error, or revert),
        returns (False, []).
        """
        if not calls:
            return True, []
        if self.client.calls_executed >= self.max_calls:
            raise RuntimeError(
                f"Call cap reached: {self.client.calls_executed} >= {self.max_calls}"
            )

        calldata = encode_aggregate3_calldata(calls)
        res = self.client.call(
            endpoint_alias=self.endpoint_alias,
            url=self.url,
            method="eth_call",
            params=[{"to": MULTICALL3_ADDRESS, "data": calldata}, "latest"],
        )
        if not res.get("ok") or res.get("error") is not None:
            return False, []

        result_hex = res.get("result")
        if not result_hex or not isinstance(result_hex, str):
            return False, []

        decoded = decode_aggregate3_result(result_hex)
        if len(decoded) != len(calls):
            return False, []

        return True, decoded

    def _multicall_aggregate3(self, calls: List[Tuple[str, bool, str]]) -> List[Tuple[bool, str]]:
        """Executes a single Multicall3.aggregate3 call with call cap checking."""
        ok, res = self._call_multicall_aggregate3(calls)
        if ok:
            return res
        return [(False, "0x") for _ in calls]

    def fetch_token_details(self, token_address: str) -> Dict[str, Any]:
        t_addr = token_address.lower()
        if t_addr in self.token_cache:
            return self.token_cache[t_addr]

        decimals_raw = self._eth_call(t_addr, SELECTOR_DECIMALS)
        decimals = decode_uint_result(decimals_raw)

        symbol_raw = self._eth_call(t_addr, SELECTOR_SYMBOL)
        symbol = decode_string_result(symbol_raw)

        meta = {"decimals": decimals, "symbol": symbol}
        self.token_cache[t_addr] = meta
        return meta

    def fetch_pool(self, pool_address: str, is_v3: bool = False) -> Optional[Dict[str, Any]]:
        p_addr = pool_address.lower()
        if p_addr in self.pool_meta:
            existing = self.pool_meta[p_addr]
            if isinstance(existing, dict):
                if existing.get("pool_status") == "NOT_A_PAIR":
                    return existing
                if existing.get("token0"):
                    return existing

        # Call token0()
        t0_res = self._eth_call(p_addr, SELECTOR_TOKEN0)
        t0_valid = is_valid_32byte_word(t0_res)
        t0_addr = decode_address_result(t0_res) if t0_valid else None
        if t0_addr is None:
            t0_valid = False

        # Call token1()
        t1_res = self._eth_call(p_addr, SELECTOR_TOKEN1)
        t1_valid = is_valid_32byte_word(t1_res)
        t1_addr = decode_address_result(t1_res) if t1_valid else None
        if t1_addr is None:
            t1_valid = False

        if not t0_valid or not t1_valid:
            failed_fns = []
            if not t0_valid:
                failed_fns.append("token0")
            if not t1_valid:
                failed_fns.append("token1")
            entry = {
                "address": p_addr,
                "pool_status": "NOT_A_PAIR",
                "failed_function": ",".join(failed_fns),
                "version": "UNKNOWN",
                "token0": None,
                "token1": None,
                "factory": None,
                "fee": None,
                "token0_decimals": None,
                "token0_symbol": None,
                "token1_decimals": None,
                "token1_symbol": None,
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            self.pool_meta[p_addr] = entry
            self._atomic_save_meta()
            return entry

        # Call factory()
        fac_res = self._eth_call(p_addr, SELECTOR_FACTORY)
        fac_valid = is_valid_32byte_word(fac_res)
        fac_addr = decode_address_result(fac_res) if fac_valid else None
        pool_status = "OK" if fac_addr else "FACTORY_UNKNOWN"

        # Call fee() only if V3
        fee_val = None
        if is_v3:
            fee_res = self._eth_call(p_addr, SELECTOR_FEE)
            fee_val = decode_uint_result(fee_res)
        else:
            fee_val = 2500

        # Query decimals and symbol for token0 and token1
        t0_info = self.fetch_token_details(t0_addr)
        t1_info = self.fetch_token_details(t1_addr)

        entry = {
            "address": p_addr,
            "pool_status": pool_status,
            "version": "V3" if is_v3 else "V2",
            "token0": t0_addr,
            "token1": t1_addr,
            "factory": fac_addr,
            "fee": fee_val,
            "token0_decimals": t0_info.get("decimals"),
            "token0_symbol": t0_info.get("symbol"),
            "token1_decimals": t1_info.get("decimals"),
            "token1_symbol": t1_info.get("symbol"),
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        }

        self.pool_meta[p_addr] = entry
        self._atomic_save_meta()
        return entry

    def fetch_missing_pools_multicall(
        self, missing_pools: List[Dict[str, Any]], batch_size: int = DEFAULT_BATCH_SIZE
    ) -> Dict[str, Any]:
        """Batch fetches missing pool metadata using Multicall3.aggregate3."""
        # 1. Enforce Multicall3 contract existence check first (no fallback)
        self.verify_multicall3_code()

        # 2. Sort missing pools descending by activity (log_count)
        sorted_pools = sorted(
            missing_pools,
            key=lambda x: (x.get("log_count", 0) if isinstance(x, dict) else 0),
            reverse=True,
        )

        completed = 0
        failed = 0
        halt_reason = "ALL_COMPLETED"
        pending_tokens_to_fetch: Set[str] = set()

        # Each pool requires 4 subcalls: token0, token1, factory, fee
        subcalls_per_pool = 4
        pools_per_batch = max(1, batch_size // subcalls_per_pool)

        # Filter out already known pools
        pools_to_query = []
        for p_item in sorted_pools:
            addr = p_item.get("address") if isinstance(p_item, dict) else str(p_item)
            addr = addr.lower()
            if addr in self.pool_meta:
                meta = self.pool_meta[addr]
                if isinstance(meta, dict):
                    if meta.get("pool_status") == "NOT_A_PAIR":
                        continue
                    if meta.get("token0"):
                        continue

            v_str = str(p_item.get("version", "")).upper() if isinstance(p_item, dict) else ""
            is_v3 = "V3" in v_str or "INFINITY" in v_str
            pools_to_query.append((addr, is_v3))

        queue: List[List[Tuple[str, bool]]] = [
            pools_to_query[i : i + pools_per_batch]
            for i in range(0, len(pools_to_query), pools_per_batch)
        ]

        while queue:
            if self.client.calls_executed >= self.max_calls:
                halt_reason = "MAX_CALLS_REACHED"
                break

            batch = queue.pop(0)
            if not batch:
                continue

            calls: List[Tuple[str, bool, str]] = []
            for p_addr, _ in batch:
                # All subcalls allowFailure=True per Requirement 1
                calls.append((p_addr, True, SELECTOR_TOKEN0))
                calls.append((p_addr, True, SELECTOR_TOKEN1))
                calls.append((p_addr, True, SELECTOR_FACTORY))
                calls.append((p_addr, True, SELECTOR_FEE))

            try:
                ok, results = self._call_multicall_aggregate3(calls)
            except Exception as e:
                if "Call cap reached" in str(e):
                    halt_reason = "MAX_CALLS_REACHED"
                    break
                raise

            if not ok or len(results) != len(calls):
                # The batch aggregate3 failed as a whole (HTTP / JSON-RPC error)!
                if len(batch) > 1:
                    self.split_retries += 1
                    mid = len(batch) // 2
                    left = batch[:mid]
                    right = batch[mid:]
                    queue.insert(0, right)
                    queue.insert(0, left)
                    continue
                else:
                    # Single pool failed to query via aggregate3
                    failed += 1
                    continue

            # Parse results (4 results per pool)
            for j, (p_addr, hint_v3) in enumerate(batch):
                r_base = j * subcalls_per_pool

                res_t0_ok, res_t0_data = results[r_base]
                res_t1_ok, res_t1_data = results[r_base + 1]
                res_fac_ok, res_fac_data = results[r_base + 2]
                res_fee_ok, res_fee_data = results[r_base + 3]

                t0_valid = res_t0_ok and is_valid_32byte_word(res_t0_data)
                t0_addr = decode_address_result(res_t0_data) if t0_valid else None
                if t0_addr is None:
                    t0_valid = False

                t1_valid = res_t1_ok and is_valid_32byte_word(res_t1_data)
                t1_addr = decode_address_result(res_t1_data) if t1_valid else None
                if t1_addr is None:
                    t1_valid = False

                # Requirement 1: token0/token1 任一失败或返回长度!=32 -> 该地址标 NOT_A_PAIR (记录失败的函数名)，不再为其查询代币
                if not t0_valid or not t1_valid:
                    failed_fns = []
                    if not t0_valid:
                        failed_fns.append("token0")
                    if not t1_valid:
                        failed_fns.append("token1")
                    failed_fn_str = ",".join(failed_fns)

                    entry = {
                        "address": p_addr,
                        "pool_status": "NOT_A_PAIR",
                        "failed_function": failed_fn_str,
                        "version": "UNKNOWN",
                        "token0": None,
                        "token1": None,
                        "factory": None,
                        "fee": None,
                        "token0_decimals": None,
                        "token0_symbol": None,
                        "token1_decimals": None,
                        "token1_symbol": None,
                        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                    }
                    self.pool_meta[p_addr] = entry
                    # Do NOT query tokens for this address!
                    continue

                # factory 失败记 FACTORY_UNKNOWN 但若 token0/token1 成功仍算有效池
                fac_valid = res_fac_ok and is_valid_32byte_word(res_fac_data)
                fac_addr = decode_address_result(res_fac_data) if fac_valid else None
                if fac_addr is None:
                    pool_status = "FACTORY_UNKNOWN"
                    fac_addr = None
                else:
                    pool_status = "OK"

                # fee 失败正常 (V2)
                fee_val = None
                is_v3_detected = False
                if res_fee_ok and is_valid_32byte_word(res_fee_data):
                    fee_val = decode_uint_result(res_fee_data)
                    if fee_val is not None:
                        is_v3_detected = True

                if not is_v3_detected and not hint_v3:
                    fee_val = 2500  # Default V2 fee

                entry = {
                    "address": p_addr,
                    "pool_status": pool_status,
                    "version": "V3" if (is_v3_detected or hint_v3) else "V2",
                    "token0": t0_addr,
                    "token1": t1_addr,
                    "factory": fac_addr,
                    "fee": fee_val,
                    "token0_decimals": None,
                    "token0_symbol": None,
                    "token1_decimals": None,
                    "token1_symbol": None,
                    "updated_at_utc": datetime.now(timezone.utc).isoformat(),
                }
                self.pool_meta[p_addr] = entry
                completed += 1

                if t0_addr not in self.token_cache:
                    pending_tokens_to_fetch.add(t0_addr)
                if t1_addr not in self.token_cache:
                    pending_tokens_to_fetch.add(t1_addr)

        # Batch query newly discovered tokens: decimals() and symbol()
        tokens_list = sorted(list(pending_tokens_to_fetch))
        subcalls_per_token = 2
        tokens_per_batch = max(1, batch_size // subcalls_per_token)
        tokens_queue = [
            tokens_list[i : i + tokens_per_batch]
            for i in range(0, len(tokens_list), tokens_per_batch)
        ]

        while tokens_queue:
            if self.client.calls_executed >= self.max_calls:
                halt_reason = "MAX_CALLS_REACHED"
                break

            t_batch = tokens_queue.pop(0)
            if not t_batch:
                continue

            t_calls: List[Tuple[str, bool, str]] = []
            for t_addr in t_batch:
                t_calls.append((t_addr, True, SELECTOR_DECIMALS))
                t_calls.append((t_addr, True, SELECTOR_SYMBOL))

            try:
                ok, t_results = self._call_multicall_aggregate3(t_calls)
            except Exception as e:
                if "Call cap reached" in str(e):
                    halt_reason = "MAX_CALLS_REACHED"
                    break
                raise

            if not ok or len(t_results) != len(t_calls):
                if len(t_batch) > 1:
                    self.split_retries += 1
                    mid = len(t_batch) // 2
                    tokens_queue.insert(0, t_batch[mid:])
                    tokens_queue.insert(0, t_batch[:mid])
                    continue
                else:
                    continue

            for j, t_addr in enumerate(t_batch):
                r_base = j * subcalls_per_token
                dec_ok, dec_data = t_results[r_base]
                sym_ok, sym_data = t_results[r_base + 1]

                decimals = (
                    decode_uint_result(dec_data)
                    if (dec_ok and is_valid_32byte_word(dec_data))
                    else None
                )
                symbol = decode_string_result(sym_data) if sym_ok else None

                self.token_cache[t_addr] = {
                    "decimals": decimals,
                    "symbol": symbol,
                }

        # Apply token details back into pool metadata
        for p_addr, meta in self.pool_meta.items():
            if p_addr.startswith("_") or not isinstance(meta, dict):
                continue
            if meta.get("pool_status") == "NOT_A_PAIR":
                continue
            t0 = meta.get("token0")
            if t0 and t0 in self.token_cache:
                meta["token0_decimals"] = self.token_cache[t0].get("decimals")
                meta["token0_symbol"] = self.token_cache[t0].get("symbol")
            t1 = meta.get("token1")
            if t1 and t1 in self.token_cache:
                meta["token1_decimals"] = self.token_cache[t1].get("decimals")
                meta["token1_symbol"] = self.token_cache[t1].get("symbol")

        self._atomic_save_meta()

        summary = self._compute_summary()
        return {
            "completed": completed,
            "failed": failed,
            "calls_executed": self.client.calls_executed,
            "halt_reason": halt_reason,
            "total_pools_in_meta": summary["total_pools"],
            "status_counts": summary["status_counts"],
            "split_retries": self.split_retries,
            "multicall": True,
        }

    def fetch_missing_pools(
        self,
        missing_pools: List[Dict[str, Any]],
        multicall: bool = False,
        batch_size: int = DEFAULT_BATCH_SIZE,
    ) -> Dict[str, Any]:
        """Iterates through missing pools list until completed or max_calls cap reached."""
        if multicall:
            return self.fetch_missing_pools_multicall(missing_pools, batch_size=batch_size)

        # Sequential fetch mode
        sorted_pools = sorted(
            missing_pools,
            key=lambda x: (x.get("log_count", 0) if isinstance(x, dict) else 0),
            reverse=True,
        )

        completed = 0
        failed = 0
        halt_reason = "ALL_COMPLETED"

        for p_item in sorted_pools:
            if self.client.calls_executed >= self.max_calls:
                halt_reason = "MAX_CALLS_REACHED"
                break

            addr = p_item.get("address") if isinstance(p_item, dict) else str(p_item)
            is_v3 = False
            if isinstance(p_item, dict):
                v_str = str(p_item.get("version", "")).upper()
                is_v3 = "V3" in v_str or "INFINITY" in v_str

            try:
                res = self.fetch_pool(addr, is_v3=is_v3)
                if res and res.get("pool_status") in ("OK", "FACTORY_UNKNOWN"):
                    completed += 1
                else:
                    failed += 1
            except Exception as e:
                failed += 1
                if "Call cap reached" in str(e):
                    halt_reason = "MAX_CALLS_REACHED"
                    break

        summary = self._compute_summary()
        return {
            "completed": completed,
            "failed": failed,
            "calls_executed": self.client.calls_executed,
            "halt_reason": halt_reason,
            "total_pools_in_meta": summary["total_pools"],
            "status_counts": summary["status_counts"],
            "split_retries": self.split_retries,
            "multicall": False,
        }


def load_missing_pools_from_report(report_path: Path) -> List[Dict[str, Any]]:
    if not report_path.exists():
        return []
    try:
        with open(report_path, "r", encoding="utf-8") as f:
            rep = json.load(f)
            missing = rep.get("pool_state_reconstruction", {}).get(
                "missing_metadata_pools_list", []
            )
            top_pools = rep.get("coverage", {}).get("top_50_active_pools", [])
            log_counts = {
                p["pool_address"].lower(): p.get("log_count", 0)
                for p in top_pools
                if isinstance(p, dict) and "pool_address" in p
            }

            result: List[Dict[str, Any]] = []
            for item in missing:
                if isinstance(item, dict):
                    addr = str(item.get("address", "")).lower()
                    cnt = item.get("log_count")
                    if cnt is None:
                        cnt = log_counts.get(addr, 0)
                    result.append({
                        "address": addr,
                        "log_count": cnt,
                        "version": item.get("version", "V2"),
                    })
                elif isinstance(item, str):
                    addr = item.lower()
                    result.append({
                        "address": addr,
                        "log_count": log_counts.get(addr, 0),
                        "version": "V2",
                    })

            # Sort descending by activity
            result.sort(key=lambda x: x.get("log_count", 0), reverse=True)
            return result
    except Exception:
        return []


def main():
    parser = argparse.ArgumentParser(
        description="BSC Pool Metadata Fetcher (Offline-audited, write-only)."
    )
    parser.add_argument(
        "--analysis-report",
        default=str(DEFAULT_ANALYSIS_FILE),
        help="Path to BSC_FORWARD_ANALYSIS.json",
    )
    parser.add_argument(
        "--output-meta",
        default=str(DEFAULT_META_FILE),
        help="Target data/bsc_pool_meta.json",
    )
    parser.add_argument(
        "--endpoint-alias",
        default=DEFAULT_ENDPOINT_ALIAS,
        help="Public node alias",
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_HTTP_URL,
        help="Endpoint HTTP URL",
    )
    parser.add_argument(
        "--max-calls",
        type=int,
        default=DEFAULT_MAX_CALLS,
        help="Max eth_call requests per execution (default: 500)",
    )
    parser.add_argument(
        "--multicall",
        action="store_true",
        help="Enable Multicall3.aggregate3 batch fetching",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help="Subcall batch size for Multicall3 (default: 150)",
    )
    args = parser.parse_args()

    missing_pools = load_missing_pools_from_report(Path(args.analysis_report))
    print(f"[*] Found {len(missing_pools)} missing metadata pools in report.")
    fetcher = PoolMetaFetcher(
        endpoint_alias=args.endpoint_alias,
        url=args.url,
        meta_file=Path(args.output_meta),
        max_calls=args.max_calls,
    )
    res = fetcher.fetch_missing_pools(
        missing_pools, multicall=args.multicall, batch_size=args.batch_size
    )
    print(f"[+] Pool metadata fetch completed: {res}")


if __name__ == "__main__":
    main()
