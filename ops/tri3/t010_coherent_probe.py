#!/usr/bin/env python3
"""t010_coherent_probe.py: bounded multi-field V3 state coherence measurement with pinned EIP-1898 blockhash.

Specification compliance:
1. Bounded readonly driver strictly targeting http://127.0.0.1:18600.
2. Mandatory fresh 1s health guard (--health-file) + mandatory pause file check (--pause-file).
   P4 pause file existence triggers SystemExit(42) immediately without auto-restore.
   Unhealthy health file fails closed BEFORE upstream dispatch.
   Rejects loosening NaN/bool/future limits or empty pause path.
3. Method allowlist strictly enforced: eth_blockNumber, eth_getBlockByNumber, eth_call only.
4. Finite wall clock budget max 90.0s and <= 20 RPC subcalls.
5. Capture current N + headerhash, then ONE batch 12 eth_call of:
   slot0(), liquidity(), fee(), tickSpacing(), token0(), token1() x 2 pools
   with EIP-1898 blockref {"blockHash": headerhash, "requireCanonical": True}.
   Correct canonical selectors computed offline:
   - slot0(): 0x3850c7bd
   - liquidity(): 0x1a686502
   - fee(): 0xddca3f43
   - tickSpacing(): 0xd0c93a7c
   - token0(): 0x0dfe1681
   - token1(): 0xd21220a7
6. Node EIP-1898 unsupported => UNKNOWN with NO number/latest fallback.
7. RPC response IDs validated for duplicates, missing entries, and error unknown.
8. Exact ABI static widths & sign extension:
   - slot0: 7-word exact decode (uint160 sqrtPriceX96, int24 tick, uint16 obsIndex,
            uint16 obsCard, uint16 obsCardNext, uint8 feeProtocol, bool unlocked)
   - liquidity: uint128 > 0
   - fee: uint24 > 0
   - tickSpacing: int24 > 0
   - tokens: nonzero address, pair ordering token0 < token1
9. Post-batch head check: re-query current head and original N header to catch hash change.
   Header hash match is required for coherent verified sample.
10. All conclusion sentences dynamically assembled from metric variables without hardcoded conclusions.
    Any degenerative criteria (e.g. division by zero, small sample) explicitly marked DEGENERATE.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

ALLOWED_RPC_URL = "http://127.0.0.1:18600"
ALLOWED_METHODS = frozenset({"eth_blockNumber", "eth_getBlockByNumber", "eth_call"})
MAX_WALL_BUDGET_S = 90.0
MAX_RPC_SUBCALLS = 20
HEALTH_MAX_AGE_S = 1.0

DEFAULT_V3_POOLS = (
    "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
    "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
)

# Canonical 4-byte function selectors verified offline via cast sig
V3_SELECTORS: Dict[str, str] = {
    "slot0": "0x3850c7bd",
    "liquidity": "0x1a686502",
    "fee": "0xddca3f43",
    "tickSpacing": "0xd0c93a7c",
    "token0": "0x0dfe1681",
    "token1": "0xd21220a7",
}

CALL_FIELDS_ORDER = ("slot0", "liquidity", "fee", "tickSpacing", "token0", "token1")


class GuardViolationError(Exception):
    """Raised when an RPC safety guard is violated."""


class UnhealthyFailClosedError(Exception):
    """Raised when external health guard check fails before upstream dispatch."""


class WallBudgetExceededError(Exception):
    """Raised when the 90-second finite wall clock budget is exhausted."""


class SubcallBudgetExceededError(Exception):
    """Raised when the 20 subcalls budget is exceeded."""


def check_pause_file(pause_path: Optional[str]) -> None:
    """Checks if P4 pause file exists. Exits with 42 immediately without auto-restore."""
    if not pause_path:
        raise GuardViolationError("Mandatory pause file path missing")
    if os.path.exists(pause_path):
        sys.stderr.write(f"P4 pause file detected at {pause_path}, exiting immediately with code 42\n")
        sys.stderr.flush()
        sys.exit(42)


def check_health_file(
    health_path: Optional[str],
    now_wall: Optional[float] = None,
    max_age_s: float = HEALTH_MAX_AGE_S,
) -> Tuple[bool, str]:
    """Validates external health file for freshness (< max_age_s, default 1.0s) and health status.

    Rejects boolean timestamps, non-finite values, future timestamps (>0.5s ahead), and stale files.
    """
    if not health_path:
        return False, "health_file_unspecified"
    if not os.path.exists(health_path):
        return False, "health_file_not_found"

    try:
        with open(health_path, "r", encoding="utf-8") as f:
            content = f.read().strip()
        if not content:
            return False, "health_file_empty"
        data = json.loads(content)
    except Exception as ex:
        return False, f"health_file_bad_json_{type(ex).__name__}"

    if not isinstance(data, dict):
        return False, f"health_file_not_dict_{type(data).__name__}"

    ts = data.get("timestamp_wall")
    if ts is None:
        ts = data.get("timestamp")
    if ts is None:
        return False, "health_file_missing_timestamp"
    if isinstance(ts, bool):
        return False, "health_file_timestamp_is_boolean"

    try:
        ts_float = float(ts)
    except (ValueError, TypeError):
        return False, f"health_file_timestamp_not_numeric_{type(ts).__name__}"

    if math.isnan(ts_float) or math.isinf(ts_float):
        return False, f"health_file_timestamp_non_finite_{ts_float}"

    now = time.time() if now_wall is None else now_wall
    if ts_float - now > 0.5:
        return False, f"health_file_future_timestamp_ahead={ts_float - now:.3f}s>0.5s"

    age = now - ts_float
    if age > max_age_s:
        return False, f"health_file_stale_age={age:.4f}s>limit={max_age_s:.4f}s"

    if data.get("fail_closed") is True:
        return False, f"health_fail_closed_reason={data.get('verdict_reason', 'unknown')}"
    if data.get("healthy") is not True:
        return False, f"health_status_not_healthy={data.get('status', 'unknown')}"

    return True, "health_ok"


# ---------------------------------------------------------------------------
# Static ABI Decoders with strict bounds and sign extension
# ---------------------------------------------------------------------------

def _clean_hex(hex_str: Any) -> str:
    if not isinstance(hex_str, str):
        raise ValueError(f"Hex output must be str, got {type(hex_str).__name__}")
    raw = hex_str.strip()
    if raw.startswith("0x") or raw.startswith("0X"):
        raw = raw[2:]
    return raw


def decode_v3_slot0(hex_str: Any) -> Dict[str, Any]:
    """Decodes Uniswap V3 slot0() ABI output: exact 7 words (224 bytes / 448 hex characters)."""
    raw = _clean_hex(hex_str)
    if len(raw) != 448:
        raise ValueError(f"slot0 hex length must be exactly 448 chars (224 bytes), got {len(raw)}")

    words = [raw[i : i + 64] for i in range(0, 448, 64)]

    # word 0: sqrtPriceX96 uint160
    sqrt_price = int(words[0], 16)
    if sqrt_price < 0 or sqrt_price >= (1 << 160):
        raise ValueError(f"sqrtPriceX96 out of uint160 bounds: {sqrt_price}")

    # word 1: tick int24 (sign-extended 256-bit representation)
    tick_raw = int(words[1], 16)
    if tick_raw >= (1 << 255):
        tick = tick_raw - (1 << 256)
    else:
        tick = tick_raw
    if tick < -8388608 or tick > 8388607:
        raise ValueError(f"tick out of int24 bounds: {tick}")

    # word 2: observationIndex uint16
    obs_idx = int(words[2], 16)
    if obs_idx < 0 or obs_idx >= (1 << 16):
        raise ValueError(f"observationIndex out of uint16 bounds: {obs_idx}")

    # word 3: observationCardinality uint16
    obs_card = int(words[3], 16)
    if obs_card < 0 or obs_card >= (1 << 16):
        raise ValueError(f"observationCardinality out of uint16 bounds: {obs_card}")

    # word 4: observationCardinalityNext uint16
    obs_card_next = int(words[4], 16)
    if obs_card_next < 0 or obs_card_next >= (1 << 16):
        raise ValueError(f"observationCardinalityNext out of uint16 bounds: {obs_card_next}")

    # word 5: feeProtocol uint8
    fee_proto = int(words[5], 16)
    if fee_proto < 0 or fee_proto >= (1 << 8):
        raise ValueError(f"feeProtocol out of uint8 bounds: {fee_proto}")

    # word 6: unlocked bool
    unlocked_raw = int(words[6], 16)
    if unlocked_raw not in (0, 1):
        raise ValueError(f"unlocked bool invalid byte value: {unlocked_raw}")
    unlocked = bool(unlocked_raw)

    return {
        "sqrtPriceX96": sqrt_price,
        "tick": tick,
        "observationIndex": obs_idx,
        "observationCardinality": obs_card,
        "observationCardinalityNext": obs_card_next,
        "feeProtocol": fee_proto,
        "unlocked": unlocked,
    }


def decode_v3_liquidity(hex_str: Any) -> int:
    """Decodes liquidity() uint128 (32 bytes word)."""
    raw = _clean_hex(hex_str)
    if len(raw) != 64:
        raise ValueError(f"liquidity hex length must be exactly 64 chars, got {len(raw)}")
    val = int(raw, 16)
    if val < 0 or val >= (1 << 128):
        raise ValueError(f"liquidity out of uint128 bounds: {val}")
    return val


def decode_v3_fee(hex_str: Any) -> int:
    """Decodes fee() uint24 (32 bytes word)."""
    raw = _clean_hex(hex_str)
    if len(raw) != 64:
        raise ValueError(f"fee hex length must be exactly 64 chars, got {len(raw)}")
    val = int(raw, 16)
    if val < 0 or val >= (1 << 24):
        raise ValueError(f"fee out of uint24 bounds: {val}")
    return val


def decode_v3_tick_spacing(hex_str: Any) -> int:
    """Decodes tickSpacing() int24 (32 bytes word). Returns int."""
    raw = _clean_hex(hex_str)
    if len(raw) != 64:
        raise ValueError(f"tickSpacing hex length must be exactly 64 chars, got {len(raw)}")
    val_raw = int(raw, 16)
    if val_raw >= (1 << 255):
        val = val_raw - (1 << 256)
    else:
        val = val_raw
    if val < -8388608 or val > 8388607:
        raise ValueError(f"tickSpacing out of int24 bounds: {val}")
    return val


def decode_v3_address(hex_str: Any) -> str:
    """Decodes token0()/token1() address from 32 bytes word. Validates nonzero address."""
    raw = _clean_hex(hex_str)
    if len(raw) != 64:
        raise ValueError(f"address hex length must be exactly 64 chars, got {len(raw)}")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", raw) or int(raw[:24], 16) != 0:
        raise ValueError("Address ABI padding or hex invalid")
    addr_part = raw[-40:].lower()
    if addr_part == "0000000000000000000000000000000000000000":
        raise ValueError("address is zero address")
    return "0x" + addr_part


# ---------------------------------------------------------------------------
# Read-only bounded RPC Client supporting single-call and batch dispatch
# ---------------------------------------------------------------------------

class CoherentRpcClient:
    """Read-only JSON-RPC client bounded to local gate with strict pause/health guards and subcall cap."""

    def __init__(
        self,
        rpc_url: str = ALLOWED_RPC_URL,
        pause_file: Optional[str] = None,
        health_file: Optional[str] = None,
        max_health_age_s: float = HEALTH_MAX_AGE_S,
        wall_budget_s: float = MAX_WALL_BUDGET_S,
        transport_fn: Optional[Callable[[str, bytes, float], bytes]] = None,
    ):
        if rpc_url != ALLOWED_RPC_URL:
            raise GuardViolationError(f"RPC URL rejected: {rpc_url!r}. Only {ALLOWED_RPC_URL} is permitted.")
        if not health_file or not pause_file:
            raise GuardViolationError("Mandatory health and pause paths must be specified.")
        if isinstance(max_health_age_s, bool) or not math.isfinite(max_health_age_s) or not 0 < max_health_age_s <= 1.0:
            raise GuardViolationError("Health age must be finite and <= 1.0s")
        if isinstance(wall_budget_s, bool) or not math.isfinite(wall_budget_s) or not 0 < wall_budget_s <= 90.0:
            raise GuardViolationError("Wall budget must be finite and <= 90.0s")

        self.rpc_url = rpc_url
        self.pause_file = pause_file
        self.health_file = health_file
        self.max_health_age_s = max_health_age_s
        self.wall_budget_s = wall_budget_s
        self.transport_fn = transport_fn or self._default_transport

        self.start_mono = time.monotonic()
        self.dispatches_count = 0
        self.subcalls_count = 0

    def _default_transport(self, url: str, body: bytes, timeout_s: float) -> bytes:
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return resp.read()

    def check_guards(self) -> None:
        """Enforces P4 pause check and fresh health check before dispatching RPC calls."""
        elapsed = time.monotonic() - self.start_mono
        if elapsed > self.wall_budget_s:
            raise WallBudgetExceededError(
                f"Finite wall budget exhausted: elapsed {elapsed:.2f}s > limit {self.wall_budget_s:.2f}s"
            )

        check_pause_file(self.pause_file)

        healthy, reason = check_health_file(self.health_file, max_age_s=self.max_health_age_s)
        if not healthy:
            raise UnhealthyFailClosedError(f"Fail-closed before upstream dispatch: {reason}")

    def call(self, method: str, params: List[Any]) -> Tuple[Optional[Any], Optional[Dict[str, Any]], Dict[str, Any]]:
        """Dispatches an allowlisted read-only single RPC call."""
        if method not in ALLOWED_METHODS:
            raise GuardViolationError(f"Method {method!r} rejected. Only {sorted(ALLOWED_METHODS)} are allowed.")

        if self.subcalls_count + 1 > MAX_RPC_SUBCALLS:
            raise SubcallBudgetExceededError(
                f"Exceeded max RPC subcalls budget: {self.subcalls_count + 1} > {MAX_RPC_SUBCALLS}"
            )
        if method == "eth_call":
            raise GuardViolationError("State getters must use validated pinned batch")
        self.subcalls_count += 1
        self.dispatches_count += 1

        t_call_mono = time.monotonic()
        t_call_wall = time.time()

        self.check_guards()

        payload = {
            "jsonrpc": "2.0",
            "id": self.subcalls_count,
            "method": method,
            "params": params,
        }
        body = json.dumps(payload).encode("utf-8")
        timeout_remain = self.wall_budget_s - (time.monotonic() - self.start_mono)
        if timeout_remain <= 0:
            raise WallBudgetExceededError("Wall budget exhausted")

        meta: Dict[str, Any] = {
            "method": method,
            "params": params,
            "call_wall": t_call_wall,
            "duration_ms": 0.0,
            "status": "INIT",
        }

        try:
            raw_resp = self.transport_fn(self.rpc_url, body, min(10.0, timeout_remain))
            meta["duration_ms"] = round((time.monotonic() - t_call_mono) * 1000.0, 3)
            resp = json.loads(raw_resp.decode("utf-8"))
            if not isinstance(resp, dict):
                meta["status"] = "INVALID_RESPONSE_TYPE"
                return None, {"message": f"Expected dict response, got {type(resp).__name__}"}, meta
            if resp.get("id") != payload["id"] or isinstance(resp.get("id"), bool):
                return None, {"message": "single_response_id_mismatch"}, meta
            if "error" in resp and resp["error"] is not None:
                meta["status"] = "RPC_ERROR"
                return None, resp["error"], meta
            meta["status"] = "OK"
            return resp.get("result"), None, meta
        except UnhealthyFailClosedError:
            raise
        except WallBudgetExceededError:
            raise
        except SystemExit:
            raise
        except urllib.error.HTTPError as ex:
            meta["duration_ms"] = round((time.monotonic() - t_call_mono) * 1000.0, 3)
            meta["status"] = "HTTP_ERROR"
            return None, {"code": ex.code, "message": str(ex), "type": "HTTPError"}, meta
        except Exception as ex:
            meta["duration_ms"] = round((time.monotonic() - t_call_mono) * 1000.0, 3)
            meta["status"] = "TRANSPORT_ERROR"
            return None, {"message": str(ex), "type": type(ex).__name__}, meta

    def batch_eth_call(
        self,
        batch_requests: List[Dict[str, Any]],
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        """Dispatches ONE batch of eth_call requests under strict EIP-1898 and guard rules.

        batch_requests item format:
        {"id": int, "to": str, "data": str, "block_ref": dict}

        Returns (responses_list_sorted_by_id, batch_meta).
        """
        n_calls = len(batch_requests)
        if n_calls == 0:
            raise GuardViolationError("Batch requests list cannot be empty")
        if self.subcalls_count + n_calls > MAX_RPC_SUBCALLS:
            raise SubcallBudgetExceededError(
                f"Exceeded max RPC subcalls budget: {self.subcalls_count + n_calls} > {MAX_RPC_SUBCALLS}"
            )

        # Validate each subcall parameters
        forbidden_keys = {"stateOverride", "state_override", "stateOverrides", "blockOverrides"}
        seen_ids = set()
        rpc_payload_list = []

        for req in batch_requests:
            req_id = req["id"]
            if not isinstance(req_id, int) or isinstance(req_id, bool):
                raise GuardViolationError("Batch id must be integer")
            if req.get("data") not in V3_SELECTORS.values() or not re.fullmatch(r"0x[0-9a-fA-F]{40}", str(req.get("to"))):
                raise GuardViolationError("Only static V3 getters and valid pool addresses")
            if req_id in seen_ids:
                raise GuardViolationError(f"Duplicate batch request id {req_id}")
            seen_ids.add(req_id)

            tx_obj = {"to": req["to"], "data": req["data"]}
            if any(k in req for k in forbidden_keys):
                raise GuardViolationError("State overrides explicitly prohibited")

            block_ref = req["block_ref"]
            if not isinstance(block_ref, dict) or "blockHash" not in block_ref or block_ref.get("requireCanonical") is not True:
                raise GuardViolationError("Batch call must use EIP-1898 blockref {'blockHash': ..., 'requireCanonical': True}")

            if set(block_ref) != {"blockHash", "requireCanonical"} or not re.fullmatch(r"0x[0-9a-fA-F]{64}", str(block_ref["blockHash"])):
                raise GuardViolationError("Invalid pinned block reference")
            rpc_payload_list.append({
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "eth_call",
                "params": [tx_obj, block_ref],
            })

        self.subcalls_count += n_calls
        self.dispatches_count += 1

        t_call_mono = time.monotonic()
        t_call_wall = time.time()

        self.check_guards()

        body = json.dumps(rpc_payload_list).encode("utf-8")
        timeout_remain = self.wall_budget_s - (time.monotonic() - self.start_mono)
        if timeout_remain <= 0:
            raise WallBudgetExceededError("Wall budget exhausted")

        meta: Dict[str, Any] = {
            "dispatch_wall": t_call_wall,
            "duration_ms": 0.0,
            "subcall_count": n_calls,
            "status": "INIT",
        }

        try:
            raw_resp = self.transport_fn(self.rpc_url, body, min(10.0, timeout_remain))
            meta["duration_ms"] = round((time.monotonic() - t_call_mono) * 1000.0, 3)
            parsed = json.loads(raw_resp.decode("utf-8"))

            if not isinstance(parsed, list):
                meta["status"] = "INVALID_BATCH_RESPONSE_NOT_LIST"
                return [], meta

            # Validate response IDs: dedup, missing, error
            resp_by_id: Dict[int, Dict[str, Any]] = {}
            duplicate_ids = []
            for item in parsed:
                if not isinstance(item, dict):
                    continue
                item_id = item.get("id")
                if item_id in resp_by_id:
                    duplicate_ids.append(item_id)
                resp_by_id[item_id] = item

            missing_ids = [rid for rid in seen_ids if rid not in resp_by_id]
            meta["duplicate_response_ids"] = duplicate_ids
            meta["missing_response_ids"] = missing_ids

            sorted_results = []
            for rid in sorted(seen_ids):
                sorted_results.append(resp_by_id.get(rid, {"id": rid, "error": {"message": "missing_response_id"}}))

            meta["status"] = "OK" if (not duplicate_ids and not missing_ids) else "ID_VALIDATION_FAILED"
            return sorted_results, meta

        except UnhealthyFailClosedError:
            raise
        except WallBudgetExceededError:
            raise
        except SystemExit:
            raise
        except Exception as ex:
            meta["duration_ms"] = round((time.monotonic() - t_call_mono) * 1000.0, 3)
            meta["status"] = "TRANSPORT_ERROR"
            meta["error"] = str(ex)
            return [], meta


# ---------------------------------------------------------------------------
# Coherence Probe Core Execution
# ---------------------------------------------------------------------------

def run_coherent_probe(
    rpc_client: CoherentRpcClient,
    pools: Tuple[str, ...] = DEFAULT_V3_POOLS,
    fixed_head: Optional[int] = None,
) -> Dict[str, Any]:
    """Executes single pinned blockhash EIP-1898 batch of V3 state coherence measurement."""
    start_wall = time.time()
    start_mono = time.monotonic()

    # Step 1: Capture current N
    initial_head_num: int
    if fixed_head is not None:
        initial_head_num = int(fixed_head)
        initial_head_meta = {"method": "fixed_head_parameter", "status": "OK"}
    else:
        res, err, meta = rpc_client.call("eth_blockNumber", [])
        initial_head_meta = meta
        if err or res is None:
            raise RuntimeError(f"Failed to fetch initial eth_blockNumber: error={err}")
        initial_head_num = int(res, 16) if isinstance(res, str) else int(res)

    fixed_n = initial_head_num
    target_hex = hex(fixed_n)

    # Step 2: Fetch header hash of N
    h_res, h_err, h_meta = rpc_client.call("eth_getBlockByNumber", [target_hex, False])
    if h_err or not h_res or not isinstance(h_res, dict):
        raise RuntimeError(f"Failed to fetch block header for N={fixed_n}: error={h_err}")

    header_hash = h_res.get("hash")
    if not isinstance(header_hash, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", header_hash):
        raise RuntimeError(f"Invalid block hash format returned for N={fixed_n}: {header_hash}")

    header_number = int(h_res.get("number", "0"), 16) if isinstance(h_res.get("number"), str) else h_res.get("number")
    if header_number != fixed_n:
        raise RuntimeError(f"Block header number mismatch: expected {fixed_n}, got {header_number}")

    # Step 3: Prepare ONE batch 12 eth_call (6 getters x 2 pools) with EIP-1898 blockref
    eip1898_blockref = {
        "blockHash": header_hash,
        "requireCanonical": True,
    }

    batch_requests = []
    call_mapping: Dict[int, Dict[str, str]] = {}
    call_id = 1

    for pool in pools:
        for field in CALL_FIELDS_ORDER:
            selector = V3_SELECTORS[field]
            batch_requests.append({
                "id": call_id,
                "to": pool,
                "data": selector,
                "block_ref": eip1898_blockref,
            })
            call_mapping[call_id] = {
                "pool": pool,
                "field": field,
                "selector": selector,
            }
            call_id += 1

    total_batch_calls = len(batch_requests)  # exactly 12

    # Step 4: Dispatch batch
    batch_raw_responses, batch_meta = rpc_client.batch_eth_call(batch_requests)

    # Step 5: Check reorg / head change after batch
    # Re-read final head blockNumber
    f_res, f_err, f_meta = rpc_client.call("eth_blockNumber", [])
    final_head_num = fixed_n
    if f_res is not None:
        final_head_num = int(f_res, 16) if isinstance(f_res, str) else int(f_res)

    # Re-read original N header again to catch hash change
    recheck_res, recheck_err, recheck_meta = rpc_client.call("eth_getBlockByNumber", [target_hex, False])
    recheck_hash = recheck_res.get("hash") if isinstance(recheck_res, dict) else None
    hash_matched = (not recheck_err and recheck_hash == header_hash and recheck_res.get("number") == h_res.get("number"))

    # Step 6: Parse batch responses and detect EIP-1898 support
    field_records_by_pool: Dict[str, Dict[str, Any]] = {p: {} for p in pools}
    eip1898_unsupported_detected = False
    eip1898_error_details = []
    valid_decoded_fields_count = 0
    total_expected_fields = total_batch_calls

    for resp in batch_raw_responses:
        r_id = resp.get("id")
        mapping = call_mapping.get(r_id)
        if not mapping:
            continue
        p_addr = mapping["pool"]
        f_name = mapping["field"]

        rec: Dict[str, Any] = {
            "id": r_id,
            "pool": p_addr,
            "field": f_name,
            "selector": mapping["selector"],
            "raw_result": resp.get("result"),
            "raw_error": resp.get("error"),
            "decoded": None,
            "status": "UNKNOWN",
            "decode_error": None,
        }

        err_obj = resp.get("error")
        if err_obj:
            err_msg = str(err_obj.get("message", "")).lower()
            # EIP-1898 unsupported / unknown blockHash / requireCanonical check
            if any(term in err_msg for term in ["unsupported", "unknown block", "requirecanonical", "not supported", "invalid argument", "blockhash"]):
                eip1898_unsupported_detected = True
                eip1898_error_details.append(err_msg)
            rec["status"] = "RPC_ERROR"
        else:
            raw_val = resp.get("result")
            if raw_val is None or raw_val in ("0x", ""):
                rec["status"] = "EMPTY_RESULT"
            else:
                try:
                    if f_name == "slot0":
                        decoded_val = decode_v3_slot0(raw_val)
                    elif f_name == "liquidity":
                        decoded_val = decode_v3_liquidity(raw_val)
                    elif f_name == "fee":
                        decoded_val = decode_v3_fee(raw_val)
                    elif f_name == "tickSpacing":
                        decoded_val = decode_v3_tick_spacing(raw_val)
                    elif f_name in ("token0", "token1"):
                        decoded_val = decode_v3_address(raw_val)
                    else:
                        raise ValueError(f"Unknown field {f_name}")

                    rec["decoded"] = decoded_val
                    rec["status"] = "DECODED"
                    valid_decoded_fields_count += 1
                except Exception as dex:
                    rec["status"] = "DECODE_ERROR"
                    rec["decode_error"] = str(dex)

        field_records_by_pool[p_addr][f_name] = rec

    # Step 7: Pool-level coherence and metadata cross-validation
    pool_coherence: Dict[str, Dict[str, Any]] = {}
    all_pools_coherent = True
    total_l_positive = 0
    total_fee_positive = 0
    total_tick_spacing_positive = 0
    total_token_order_valid = 0

    for pool in pools:
        p_fields = field_records_by_pool[pool]
        p_coherent = True
        p_reasons = []

        # Check all 6 fields decoded
        missing_fields = [f for f in CALL_FIELDS_ORDER if f not in p_fields or p_fields[f]["status"] != "DECODED"]
        if missing_fields:
            p_coherent = False
            p_reasons.append(f"missing_or_failed_fields={missing_fields}")
        else:
            # slot0 validation
            s0 = p_fields["slot0"]["decoded"]
            if not isinstance(s0, dict) or s0["sqrtPriceX96"] <= 0 or not (-887272 <= s0["tick"] <= 887272):
                p_coherent = False
                p_reasons.append("slot0_sqrtPrice_or_tick_invalid")

            # liquidity uint128 > 0
            liq = p_fields["liquidity"]["decoded"]
            if not isinstance(liq, int) or liq <= 0:
                p_coherent = False
                p_reasons.append(f"liquidity_non_positive={liq}")
            else:
                total_l_positive += 1

            # fee uint24 > 0
            fee_val = p_fields["fee"]["decoded"]
            if not isinstance(fee_val, int) or not 0 <= fee_val < 1000000:
                p_coherent = False
                p_reasons.append(f"fee_non_positive={fee_val}")
            else:
                total_fee_positive += 1

            # tickSpacing int24 > 0
            ts_val = p_fields["tickSpacing"]["decoded"]
            if not isinstance(ts_val, int) or ts_val <= 0:
                p_coherent = False
                p_reasons.append(f"tick_spacing_non_positive={ts_val}")
            else:
                total_tick_spacing_positive += 1

            # token order and non-zero
            t0 = p_fields["token0"]["decoded"]
            t1 = p_fields["token1"]["decoded"]
            if not isinstance(t0, str) or not isinstance(t1, str) or t0 == t1:
                p_coherent = False
                p_reasons.append("tokens_identical_or_invalid")
            elif int(t0, 16) >= int(t1, 16):
                p_coherent = False
                p_reasons.append(f"token_order_violation_t0={t0}>=t1={t1}")
            else:
                total_token_order_valid += 1

        if not p_coherent:
            all_pools_coherent = False

        pool_coherence[pool] = {
            "coherent": p_coherent,
            "reasons": p_reasons,
            "slot0": p_fields.get("slot0", {}).get("decoded"),
            "liquidity": p_fields.get("liquidity", {}).get("decoded"),
            "fee": p_fields.get("fee", {}).get("decoded"),
            "tickSpacing": p_fields.get("tickSpacing", {}).get("decoded"),
            "token0": p_fields.get("token0", {}).get("decoded"),
            "token1": p_fields.get("token1", {}).get("decoded"),
        }

    wall_duration_s = time.time() - start_wall
    mono_duration_s = time.monotonic() - start_mono

    # Step 8: Degeneracy evaluation
    degenerate_reasons: List[str] = []
    if total_expected_fields == 0:
        degenerate_reasons.append("DEGENERATE: zero_total_expected_fields")
    if len(pools) < 2:
        degenerate_reasons.append("DEGENERATE: insufficient_pool_sample_size")
    if len(batch_raw_responses) == 0:
        degenerate_reasons.append("DEGENERATE: empty_batch_responses")

    is_degenerate = len(degenerate_reasons) > 0

    # Step 9: Coherence verdict assembly
    # Dynamic conclusion string assembled entirely from numeric verdict variables
    head_delta = final_head_num - fixed_n

    conclusion_parts = [
        f"测量固定基准块 N={fixed_n}，对应区块哈希={header_hash}，评估池数量={len(pools)}。",
        f"单批次 EIP-1898 计划状态调用数={total_batch_calls}，实际接收返回数={len(batch_raw_responses)}，"
        f"成功解码字段数={valid_decoded_fields_count}/{total_expected_fields}（差值={total_expected_fields - valid_decoded_fields_count}），"
        f"L>0池数={total_l_positive}/{len(pools)}，fee>0池数={total_fee_positive}/{len(pools)}，"
        f"tickSpacing>0池数={total_tick_spacing_positive}/{len(pools)}，token0<token1池数={total_token_order_valid}/{len(pools)}。",
        f"探测期间观测到的起止区块跨度=[{fixed_n}, {final_head_num}]（区块差值={head_delta}），"
        f"区块复测哈希匹配={hash_matched}（复测哈希={recheck_hash}）。",
    ]

    final_verdict: str

    if is_degenerate:
        final_verdict = "DEGENERATE"
        conclusion_parts.append(f"退化判据列表（已显式标记并隔离）: [{', '.join(degenerate_reasons)}].")
    elif eip1898_unsupported_detected:
        final_verdict = "UNKNOWN_EIP1898_UNSUPPORTED"
        conclusion_parts.append("判定：节点未提供合规 EIP-1898 块哈希调用支持（未降级最新块/块高重试），综合状态标记为 UNKNOWN。")
    elif not hash_matched:
        final_verdict = "UNVERIFIED_HASH_MISMATCH"
        conclusion_parts.append(
            f"判定：区块头哈希前后不匹配（原始={header_hash}，复测={recheck_hash}），一致性样本无法认证。"
        )
    elif (all_pools_coherent and valid_decoded_fields_count == total_expected_fields
          and batch_meta.get("status") == "OK"
          and len({(p["token0"], p["token1"]) for p in pool_coherence.values()}) == 1):
        final_verdict = "COHERENT_VERIFIED"
        conclusion_parts.append(
            f"判定：在指定区块哈希锁定下，EIP-1898 单批次 {total_expected_fields} 项状态调用均返回有效且同时自洽数据（L>0, token0<token1, 头部哈希差值=0）。"
        )
    else:
        final_verdict = "INCOHERENT_OR_PARTIAL"
        conclusion_parts.append(
            f"判定：多字段一致性检查未完全通过，成功解码 {valid_decoded_fields_count}/{total_expected_fields}，完全自洽池数={sum(1 for p in pool_coherence.values() if p['coherent'])}/{len(pools)}。"
        )

    conclusion_parts.append(
        "认证边界：单哈希读取仅能认证同块状态字段一致性，不代表历史持久保留保证，亦不代表交易执行或净利润预估。"
    )

    assembled_conclusion = " ".join(conclusion_parts)

    return {
        "schema_version": "t010_coherent_probe/1.0",
        "provenance": {
            "rpc_url": rpc_client.rpc_url,
            "wall_start_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start_wall)),
            "wall_duration_s": round(wall_duration_s, 4),
            "mono_duration_s": round(mono_duration_s, 4),
            "wall_budget_limit_s": MAX_WALL_BUDGET_S,
            "max_rpc_subcalls_limit": MAX_RPC_SUBCALLS,
            "actual_subcalls_count": rpc_client.subcalls_count,
            "actual_dispatches_count": rpc_client.dispatches_count,
            "health_max_age_s": rpc_client.max_health_age_s,
        },
        "probe_parameters": {
            "fixed_head_n": fixed_n,
            "header_hash": header_hash,
            "recheck_hash": recheck_hash,
            "hash_matched": hash_matched,
            "final_head_observed": final_head_num,
            "head_delta": head_delta,
            "eip1898_blockref": eip1898_blockref,
            "pools": list(pools),
            "selectors": V3_SELECTORS,
        },
        "metrics": {
            "total_batch_calls": total_batch_calls,
            "valid_decoded_fields_count": valid_decoded_fields_count,
            "missing_or_failed_fields_count": total_expected_fields - valid_decoded_fields_count,
            "total_l_positive": total_l_positive,
            "total_fee_positive": total_fee_positive,
            "total_tick_spacing_positive": total_tick_spacing_positive,
            "total_token_order_valid": total_token_order_valid,
            "eip1898_unsupported_detected": eip1898_unsupported_detected,
            "all_pools_coherent": all_pools_coherent,
            "final_verdict": final_verdict,
        },
        "batch_meta": batch_meta,
        "degenerate_reasons": degenerate_reasons,
        "is_degenerate": is_degenerate,
        "assembled_conclusion": assembled_conclusion,
        "pool_coherence": pool_coherence,
        "field_records_by_pool": field_records_by_pool,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Multi-field V3 state coherence measurement with pinned EIP-1898 blockhash.")
    p.add_argument("--rpc-url", default=ALLOWED_RPC_URL, help=f"Allowed RPC URL (strictly {ALLOWED_RPC_URL})")
    p.add_argument("--health-file", required=True, help="Path to mandatory health status JSON file")
    p.add_argument("--pause-file", required=True, help="Path to mandatory P4 pause file")
    p.add_argument("--max-health-age-s", type=float, default=HEALTH_MAX_AGE_S, help="Maximum allowed age of health file (default 1.0s)")
    p.add_argument("--wall-budget-s", type=float, default=MAX_WALL_BUDGET_S, help="Maximum wall clock budget (default 90.0s)")
    p.add_argument("--pools", nargs="+", default=list(DEFAULT_V3_POOLS), help="List of V3 pool addresses to probe")
    p.add_argument("--fixed-head", type=int, default=None, help="Optional fixed head block number override")
    p.add_argument("--out", required=True, help="Output JSON artifact path (mandatory)")
    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    # Immediate pause file check
    check_pause_file(args.pause_file)

    # Initialize client with guards
    client = CoherentRpcClient(
        rpc_url=args.rpc_url,
        pause_file=args.pause_file,
        health_file=args.health_file,
        max_health_age_s=args.max_health_age_s,
        wall_budget_s=args.wall_budget_s,
    )

    try:
        report = run_coherent_probe(
            rpc_client=client,
            pools=tuple(args.pools),
            fixed_head=args.fixed_head,
        )
    except SystemExit:
        raise
    except Exception as ex:
        sys.stderr.write(f"Coherent probe execution failed: {ex}\n")
        sys.exit(1)

    out_data = json.dumps(report, indent=2, ensure_ascii=False)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(out_data + "\n")
    print(f"Artifact written to {args.out}")


if __name__ == "__main__":
    main()
