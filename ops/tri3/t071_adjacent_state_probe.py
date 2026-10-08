#!/usr/bin/env python3
"""t071_adjacent_state_probe.py: three adjacent fixed-hash multi-field state measurement probe.

Specification compliance:
1. Bounded readonly driver strictly targeting http://127.0.0.1:18600.
2. Mandatory fresh 1s health guard (--health-file) + mandatory pause file check (--pause-file).
   P4 pause file existence triggers SystemExit(42) immediately without auto-restore.
   Unhealthy health file fails closed BEFORE EACH upstream dispatch.
   Strict health validation: fail_closed must be False, status must be 'ALIGNED_HEALTHY',
   healthy must be True, timestamp must be finite numeric within 1.0s, no bool/NaN/Inf/future>0.5s.
   If transient/absent/unhealthy, abort UNKNOWN without retry/bypass thresholds.
3. Method allowlist strictly enforced: eth_blockNumber, eth_getBlockByNumber, eth_call only.
   No keys/from/wallet/signing/arbitrary addresses.
   Two hardcoded known pair pools:
   - 0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca
   - 0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a
4. Finite wall clock budget max 60.0s, total RPC subcalls <= 64, HTTP timeout <= 8.0s, no retries.
   Budget cannot be reset.
5. Capture current head H, then N = H - 2.
   Fetch exact 3 headers N, N+1, N+2 and verify actual block numbers, hash validity,
   and parentHash adjacency: header(N+1).parentHash == header(N).hash and header(N+2).parentHash == header(N+1).hash.
6. ONE batch 36 eth_call:
   6 fields: slot0, liquidity, fee, tickSpacing, token0, token1
   x 2 pools
   x 3 block hashes (N, N+1, N+2)
   with EIP-1898 blockref {"blockHash": hash, "requireCanonical": True}.
   No stateOverride / blockOverrides permitted.
7. Strict ID validation: duplicate detection, missing ID detection, RPC error detection.
   Strict ABI static widths and sign extension:
   - slot0: 7 words (224 bytes) -> sqrtPriceX96, tick, obsIndex, obsCard, obsCardNext, feeProtocol, unlocked
   - liquidity: uint128
   - fee: uint24
   - tickSpacing: int24
   - token0, token1: non-zero address, padding verified, token0 < token1, same ordered across pools.
8. Post-batch head check: re-query 3 headers N, N+1, N+2 and final head H_final.
   Verify hashes and parent hashes remain matching.
9. Missing state/errors retain UNKNOWN anchors, no latest/numeric fallback/stateoverride.
   Per-anchor independently recognized, no fake merging.
10. Exact all raw req/resp dispatch times and guard status retained in OUT file only.
11. Offline Fraction diagnostic per fully verified anchor:
    Reciprocal spot-fee product: S0^2 / S1^2 * (1 - f0/1e6) * (1 - f1/1e6), both directions margin bps.
    Strict fractions.Fraction arithmetic.
    Adjacent positive point counts tracked.
    Honest boundary: trigger causal / execute amount / PnL / our EV remains UNKNOWN.
12. Dynamic conclusion sentence assembly from numeric criteria variables.
    Degenerate criteria (zero denominator, n too small) explicitly marked DEGENERATE and isolated.
    Negative conclusions accepted without whitewashing.
    No adjectives replacing calculations.
"""
from __future__ import annotations

import argparse
from fractions import Fraction
import json
import math
import os
import re
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
import urllib.error
import urllib.request

ALLOWED_RPC_URL = "http://127.0.0.1:18600"
ALLOWED_METHODS = frozenset({"eth_blockNumber", "eth_getBlockByNumber", "eth_call"})
MAX_WALL_BUDGET_S = 60.0
MAX_RPC_SUBCALLS = 64
HEALTH_MAX_AGE_S = 1.0
HTTP_TIMEOUT_S = 8.0

KNOWN_PAIR_POOLS: Tuple[str, str] = (
    "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
    "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
)

# Canonical 4-byte function selectors verified offline
V3_SELECTORS: Dict[str, str] = {
    "slot0": "0x3850c7bd",
    "liquidity": "0x1a686502",
    "fee": "0xddca3f43",
    "tickSpacing": "0xd0c93a7c",
    "token0": "0x0dfe1681",
    "token1": "0xd21220a7",
}

CALL_FIELDS_ORDER: Tuple[str, ...] = ("slot0", "liquidity", "fee", "tickSpacing", "token0", "token1")


class GuardViolationError(Exception):
    """Raised when an RPC safety guard is violated."""


class UnhealthyFailClosedError(Exception):
    """Raised when external health guard check fails before upstream dispatch."""


class WallBudgetExceededError(Exception):
    """Raised when the 60.0-second finite wall clock budget is exhausted."""


class SubcallBudgetExceededError(Exception):
    """Raised when the 64 subcalls budget is exceeded."""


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
    """Validates external health file for freshness and exact health status.

    Strict rules:
    - Path must exist and contain non-empty valid JSON dict.
    - Timestamp must be numeric float/int, not bool, finite (not NaN, not Inf).
    - Future timestamp > 0.5s is rejected.
    - Stale file (age > max_age_s, max 1.0s) is rejected.
    - fail_closed must be exactly False.
    - status must be exactly 'ALIGNED_HEALTHY'.
    - healthy must be exactly True.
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
        return False, f"health_file_future_timestamp_ahead={ts_float - now:.4f}s>0.5s"

    age = now - ts_float
    if age > max_age_s:
        return False, f"health_file_stale_age={age:.4f}s>limit={max_age_s:.4f}s"

    fail_closed = data.get("fail_closed")
    if fail_closed is not False:
        return False, f"health_fail_closed_not_false={fail_closed}"

    status = data.get("status")
    if status != "ALIGNED_HEALTHY":
        return False, f"health_status_not_aligned_healthy={status}"

    healthy = data.get("healthy")
    if healthy is not True:
        return False, f"health_healthy_not_true={healthy}"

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
    """Decodes tickSpacing() int24 (32 bytes word)."""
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

class AdjacentStateRpcClient:
    """Read-only JSON-RPC client strictly bounded to local gate with pause/health guards and budgets."""

    def __init__(
        self,
        rpc_url: str = ALLOWED_RPC_URL,
        pause_file: Optional[str] = None,
        health_file: Optional[str] = None,
        max_health_age_s: float = HEALTH_MAX_AGE_S,
        wall_budget_s: float = MAX_WALL_BUDGET_S,
        http_timeout_s: float = HTTP_TIMEOUT_S,
        transport_fn: Optional[Callable[[str, bytes, float], bytes]] = None,
    ):
        if rpc_url != ALLOWED_RPC_URL:
            raise GuardViolationError(f"RPC URL rejected: {rpc_url!r}. Only {ALLOWED_RPC_URL} is permitted.")
        if not health_file or not pause_file:
            raise GuardViolationError("Mandatory health and pause paths must be specified.")
        if isinstance(max_health_age_s, bool) or not math.isfinite(max_health_age_s) or not 0 < max_health_age_s <= 1.0:
            raise GuardViolationError("Health age must be finite numeric > 0 and <= 1.0s")
        if isinstance(wall_budget_s, bool) or not math.isfinite(wall_budget_s) or not 0 < wall_budget_s <= 60.0:
            raise GuardViolationError("Wall budget must be finite numeric > 0 and <= 60.0s")
        if isinstance(http_timeout_s, bool) or not math.isfinite(http_timeout_s) or not 0 < http_timeout_s <= 8.0:
            raise GuardViolationError("HTTP timeout must be finite numeric > 0 and <= 8.0s")

        self.rpc_url = rpc_url
        self.pause_file = pause_file
        self.health_file = health_file
        self.max_health_age_s = max_health_age_s
        self.wall_budget_s = wall_budget_s
        self.http_timeout_s = http_timeout_s
        self.transport_fn = transport_fn or self._default_transport

        self.start_mono = time.monotonic()
        self.dispatches_count = 0
        self.subcalls_count = 0
        self.guard_logs: List[Dict[str, Any]] = []

    def _default_transport(self, url: str, body: bytes, timeout_s: float) -> bytes:
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return resp.read()

    def check_guards(self, context: str = "dispatch") -> Dict[str, Any]:
        """Enforces P4 pause check and fresh health check before EACH dispatch."""
        now_mono = time.monotonic()
        elapsed = now_mono - self.start_mono
        if elapsed > self.wall_budget_s:
            raise WallBudgetExceededError(
                f"Finite wall budget exhausted: elapsed {elapsed:.3f}s > limit {self.wall_budget_s:.3f}s"
            )

        # Pause file check: immediate exit 42 if present
        check_pause_file(self.pause_file)

        # Health file check: strict ALIGNED_HEALTHY and fail_closed=False
        healthy, reason = check_health_file(self.health_file, max_age_s=self.max_health_age_s)
        guard_log_entry = {
            "context": context,
            "elapsed_s": round(elapsed, 4),
            "healthy": healthy,
            "reason": reason,
            "check_wall": time.time(),
        }
        self.guard_logs.append(guard_log_entry)

        if not healthy:
            raise UnhealthyFailClosedError(f"Fail-closed before dispatch ({context}): {reason}")

        return guard_log_entry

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

        # Guard check before dispatch
        self.check_guards(context=f"call_{method}")

        self.subcalls_count += 1
        self.dispatches_count += 1

        t_call_mono = time.monotonic()
        t_call_wall = time.time()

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

        timeout_effective = min(self.http_timeout_s, timeout_remain)

        meta: Dict[str, Any] = {
            "method": method,
            "params": params,
            "call_wall": t_call_wall,
            "duration_ms": 0.0,
            "status": "INIT",
            "request_payload": payload,
        }

        try:
            raw_resp = self.transport_fn(self.rpc_url, body, timeout_effective)
            meta["duration_ms"] = round((time.monotonic() - t_call_mono) * 1000.0, 3)
            resp = json.loads(raw_resp.decode("utf-8"))
            if not isinstance(resp, dict):
                meta["status"] = "INVALID_RESPONSE_TYPE"
                return None, {"message": f"Expected dict response, got {type(resp).__name__}"}, meta
            if resp.get("id") != payload["id"] or isinstance(resp.get("id"), bool):
                meta["status"] = "ID_MISMATCH"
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
        {"id": int, "to": str, "data": str, "block_ref": {"blockHash": str, "requireCanonical": True}}
        """
        n_calls = len(batch_requests)
        if n_calls == 0:
            raise GuardViolationError("Batch requests list cannot be empty")
        if self.subcalls_count + n_calls > MAX_RPC_SUBCALLS:
            raise SubcallBudgetExceededError(
                f"Exceeded max RPC subcalls budget: {self.subcalls_count + n_calls} > {MAX_RPC_SUBCALLS}"
            )

        # Validate each subcall
        forbidden_keys = {"stateOverride", "state_override", "stateOverrides", "blockOverrides"}
        seen_ids = set()
        rpc_payload_list = []

        for req in batch_requests:
            req_id = req["id"]
            if not isinstance(req_id, int) or isinstance(req_id, bool):
                raise GuardViolationError("Batch id must be integer")
            if req.get("data") not in V3_SELECTORS.values():
                raise GuardViolationError(f"Data {req.get('data')} not in valid V3 selectors")
            pool_to = str(req.get("to")).lower()
            if pool_to not in [p.lower() for p in KNOWN_PAIR_POOLS]:
                raise GuardViolationError(f"Target pool {pool_to} not in hardcoded KNOWN_PAIR_POOLS")
            if req_id in seen_ids:
                raise GuardViolationError(f"Duplicate batch request id {req_id}")
            seen_ids.add(req_id)

            if any(k in req for k in forbidden_keys):
                raise GuardViolationError("State overrides explicitly prohibited")

            block_ref = req["block_ref"]
            if not isinstance(block_ref, dict) or "blockHash" not in block_ref or block_ref.get("requireCanonical") is not True:
                raise GuardViolationError("Batch call must use EIP-1898 blockref {'blockHash': ..., 'requireCanonical': True}")

            if set(block_ref) != {"blockHash", "requireCanonical"} or not re.fullmatch(r"0x[0-9a-fA-F]{64}", str(block_ref["blockHash"])):
                raise GuardViolationError("Invalid pinned block reference")

            tx_obj = {"to": pool_to, "data": req["data"]}
            rpc_payload_list.append({
                "jsonrpc": "2.0",
                "id": req_id,
                "method": "eth_call",
                "params": [tx_obj, block_ref],
            })

        # Guard check before batch dispatch
        self.check_guards(context=f"batch_eth_call_{n_calls}")

        self.subcalls_count += n_calls
        self.dispatches_count += 1

        t_call_mono = time.monotonic()
        t_call_wall = time.time()

        body = json.dumps(rpc_payload_list).encode("utf-8")
        timeout_remain = self.wall_budget_s - (time.monotonic() - self.start_mono)
        if timeout_remain <= 0:
            raise WallBudgetExceededError("Wall budget exhausted")

        timeout_effective = min(self.http_timeout_s, timeout_remain)

        meta: Dict[str, Any] = {
            "dispatch_wall": t_call_wall,
            "duration_ms": 0.0,
            "subcall_count": n_calls,
            "status": "INIT",
            "request_count": len(rpc_payload_list),
        }

        try:
            raw_resp = self.transport_fn(self.rpc_url, body, timeout_effective)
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
                if isinstance(item_id, bool) or not isinstance(item_id, int):
                    continue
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
# Offline Fraction Diagnostic Calculation
# ---------------------------------------------------------------------------

def calculate_spot_fee_margins(
    s0: int,
    s1: int,
    f0: int,
    f1: int,
) -> Dict[str, Any]:
    """Calculates reciprocal spot-fee product and margins in bps using exact Fraction arithmetic.

    Ratio 0 -> 1: (S0^2 / S1^2) * ((10^6 - f0) / 10^6) * ((10^6 - f1) / 10^6)
    Margin 0 -> 1 (bps): (Ratio 0 -> 1 - 1) * 10000

    Ratio 1 -> 0: (S1^2 / S0^2) * ((10^6 - f0) / 10^6) * ((10^6 - f1) / 10^6)
    Margin 1 -> 0 (bps): (Ratio 1 -> 0 - 1) * 10000

    If s0 == 0 or s1 == 0, marks as DEGENERATE.
    """
    if s0 <= 0 or s1 <= 0:
        return {
            "status": "DEGENERATE",
            "reason": f"DEGENERATE: zero_or_negative_sqrtPriceX96 (s0={s0}, s1={s1})",
            "ratio_0_to_1": None,
            "margin_bps_0_to_1": None,
            "ratio_1_to_0": None,
            "margin_bps_1_to_0": None,
            "has_positive_margin": False,
        }

    if f0 < 0 or f0 >= 1000000 or f1 < 0 or f1 >= 1000000:
        return {
            "status": "DEGENERATE",
            "reason": f"DEGENERATE: fee_out_of_bounds (f0={f0}, f1={f1})",
            "ratio_0_to_1": None,
            "margin_bps_0_to_1": None,
            "ratio_1_to_0": None,
            "margin_bps_1_to_0": None,
            "has_positive_margin": False,
        }

    # Exact Fraction calculations
    frac_s0_sq = Fraction(s0 * s0)
    frac_s1_sq = Fraction(s1 * s1)
    fee_factor_0 = Fraction(1000000 - f0, 1000000)
    fee_factor_1 = Fraction(1000000 - f1, 1000000)
    combined_fee = fee_factor_0 * fee_factor_1

    ratio_0_to_1 = (frac_s0_sq / frac_s1_sq) * combined_fee
    margin_bps_0_to_1 = (ratio_0_to_1 - 1) * 10000

    ratio_1_to_0 = (frac_s1_sq / frac_s0_sq) * combined_fee
    margin_bps_1_to_0 = (ratio_1_to_0 - 1) * 10000

    pos_0_to_1 = margin_bps_0_to_1 > 0
    pos_1_to_0 = margin_bps_1_to_0 > 0

    return {
        "status": "OK",
        "ratio_0_to_1": str(ratio_0_to_1),
        "ratio_0_to_1_float": float(ratio_0_to_1),
        "margin_bps_0_to_1": str(margin_bps_0_to_1),
        "margin_bps_0_to_1_float": float(margin_bps_0_to_1),
        "ratio_1_to_0": str(ratio_1_to_0),
        "ratio_1_to_0_float": float(ratio_1_to_0),
        "margin_bps_1_to_0": str(margin_bps_1_to_0),
        "margin_bps_1_to_0_float": float(margin_bps_1_to_0),
        "positive_0_to_1": pos_0_to_1,
        "positive_1_to_0": pos_1_to_0,
        "has_positive_margin": pos_0_to_1 or pos_1_to_0,
    }


# ---------------------------------------------------------------------------
# Adjacent State Probe Core Execution
# ---------------------------------------------------------------------------

def run_adjacent_state_probe(
    rpc_client: AdjacentStateRpcClient,
    pools: Tuple[str, str] = KNOWN_PAIR_POOLS,
    fixed_head: Optional[int] = None,
    fixed_n: Optional[int] = None,
) -> Dict[str, Any]:
    """Executes three adjacent fixed-hash multi-field state measurement probe.

    Steps:
    1. Capture current head H, determine N = H - 2 (or use fixed_n / fixed_head).
    2. Retrieve exact 3 headers: N, N+1, N+2. Verify block numbers and parentHash adjacency:
       header(N+1).parentHash == header(N).hash
       header(N+2).parentHash == header(N+1).hash
    3. ONE batch 36 eth_call (6 fields x 2 pools x 3 hashes) with EIP-1898 blockref.
    4. Post-batch head check: re-query 3 headers N, N+1, N+2 and final head H_final.
       Verify hashes and parent hashes remain matching.
    5. Strict ABI decode of all 36 items; per-anchor independent state recognition.
    6. Offline Fraction diagnostic per fully verified anchor.
    7. Degenerate evaluation and dynamic conclusion sentence assembly.
    """
    start_wall = time.time()
    start_mono = time.monotonic()

    # Step 1: Capture current head H and compute N = H - 2
    if fixed_n is not None:
        anchor_n = int(fixed_n)
        head_h = anchor_n + 2
    elif fixed_head is not None:
        head_h = int(fixed_head)
        anchor_n = head_h - 2
    else:
        res_h, err_h, _ = rpc_client.call("eth_blockNumber", [])
        if err_h or res_h is None:
            raise RuntimeError(f"Failed to fetch initial eth_blockNumber: {err_h}")
        head_h = int(res_h, 16) if isinstance(res_h, str) else int(res_h)
        anchor_n = head_h - 2

    if anchor_n < 0:
        raise RuntimeError(f"Calculated base block N={anchor_n} < 0 (from head H={head_h})")

    adjacent_heights = [anchor_n, anchor_n + 1, anchor_n + 2]

    # Step 2: Fetch 3 headers N, N+1, N+2 and verify parent adjacency
    initial_headers: List[Dict[str, Any]] = []
    initial_hashes: List[str] = []
    initial_parent_hashes: List[str] = []

    for blk_num in adjacent_heights:
        hex_num = hex(blk_num)
        h_res, h_err, _ = rpc_client.call("eth_getBlockByNumber", [hex_num, False])
        if h_err or not h_res or not isinstance(h_res, dict):
            raise RuntimeError(f"Failed to fetch block header for height {blk_num}: {h_err}")

        blk_hash = h_res.get("hash")
        parent_hash = h_res.get("parentHash")
        actual_num = int(h_res.get("number", "0"), 16) if isinstance(h_res.get("number"), str) else h_res.get("number")

        if actual_num != blk_num:
            raise RuntimeError(f"Block number mismatch: requested {blk_num}, got {actual_num}")
        if not isinstance(blk_hash, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", blk_hash):
            raise RuntimeError(f"Invalid block hash format for height {blk_num}: {blk_hash}")
        if not isinstance(parent_hash, str) or not re.fullmatch(r"0x[0-9a-fA-F]{64}", parent_hash):
            raise RuntimeError(f"Invalid parentHash format for height {blk_num}: {parent_hash}")

        initial_headers.append(h_res)
        initial_hashes.append(blk_hash)
        initial_parent_hashes.append(parent_hash)

    # Verify parentHash adjacency on initial headers:
    # header(N+1).parentHash == header(N).hash
    # header(N+2).parentHash == header(N+1).hash
    initial_adj_0_1 = (initial_parent_hashes[1].lower() == initial_hashes[0].lower())
    initial_adj_1_2 = (initial_parent_hashes[2].lower() == initial_hashes[1].lower())
    initial_adjacency_verified = initial_adj_0_1 and initial_adj_1_2

    # Step 3: Prepare ONE batch 36 eth_call
    # 6 fields x 2 pools x 3 hashes
    batch_requests = []
    call_mapping: Dict[int, Dict[str, Any]] = {}
    call_id = 1

    for h_idx, (height, blk_hash) in enumerate(zip(adjacent_heights, initial_hashes)):
        eip1898_blockref = {
            "blockHash": blk_hash,
            "requireCanonical": True,
        }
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
                    "id": call_id,
                    "height": height,
                    "blockHash": blk_hash,
                    "height_index": h_idx,
                    "pool": pool.lower(),
                    "field": field,
                    "selector": selector,
                }
                call_id += 1

    total_batch_calls = len(batch_requests)  # exactly 36

    # Dispatch ONE batch
    batch_raw_responses, batch_meta = rpc_client.batch_eth_call(batch_requests)

    # Step 4: Re-query headers 3 + final head hash parents match
    final_head_res, final_head_err, _ = rpc_client.call("eth_blockNumber", [])
    final_head_num = head_h
    if final_head_res is not None:
        final_head_num = int(final_head_res, 16) if isinstance(final_head_res, str) else int(final_head_res)

    requery_headers: List[Dict[str, Any]] = []
    requery_hashes: List[str] = []
    requery_parent_hashes: List[str] = []
    requery_errors: List[Any] = []

    for blk_num in adjacent_heights:
        hex_num = hex(blk_num)
        rq_res, rq_err, _ = rpc_client.call("eth_getBlockByNumber", [hex_num, False])
        if rq_err or not rq_res or not isinstance(rq_res, dict):
            requery_errors.append({"height": blk_num, "error": rq_err})
            requery_headers.append({})
            requery_hashes.append("")
            requery_parent_hashes.append("")
        else:
            requery_headers.append(rq_res)
            requery_hashes.append(str(rq_res.get("hash", "")))
            requery_parent_hashes.append(str(rq_res.get("parentHash", "")))

    # Recheck match: each requery hash matches initial hash
    requery_hash_matched = all(
        (initial_hashes[i].lower() == requery_hashes[i].lower() and bool(initial_hashes[i]))
        for i in range(3)
    )
    requery_adj_0_1 = (requery_parent_hashes[1].lower() == requery_hashes[0].lower() and bool(requery_hashes[0]))
    requery_adj_1_2 = (requery_parent_hashes[2].lower() == requery_hashes[1].lower() and bool(requery_hashes[1]))
    requery_adjacency_verified = requery_adj_0_1 and requery_adj_1_2

    post_batch_fully_matched = (
        not requery_errors
        and requery_hash_matched
        and requery_adjacency_verified
        and initial_adjacency_verified
    )

    # Step 5: Parse batch responses and strict ABI decode
    eip1898_unsupported_detected = False
    eip1898_error_details: List[str] = []
    valid_decoded_fields_count = 0

    # Structure records by anchor (height) and pool
    # anchor_records[height][pool][field]
    anchor_records: Dict[int, Dict[str, Dict[str, Any]]] = {
        h: {p.lower(): {} for p in pools} for h in adjacent_heights
    }

    for resp in batch_raw_responses:
        r_id = resp.get("id")
        mapping = call_mapping.get(r_id)
        if not mapping:
            continue

        m_height = mapping["height"]
        m_pool = mapping["pool"]
        m_field = mapping["field"]

        rec: Dict[str, Any] = {
            "id": r_id,
            "height": m_height,
            "blockHash": mapping["blockHash"],
            "pool": m_pool,
            "field": m_field,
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
                    if m_field == "slot0":
                        decoded_val = decode_v3_slot0(raw_val)
                    elif m_field == "liquidity":
                        decoded_val = decode_v3_liquidity(raw_val)
                    elif m_field == "fee":
                        decoded_val = decode_v3_fee(raw_val)
                    elif m_field == "tickSpacing":
                        decoded_val = decode_v3_tick_spacing(raw_val)
                    elif m_field in ("token0", "token1"):
                        decoded_val = decode_v3_address(raw_val)
                    else:
                        raise ValueError(f"Unknown field {m_field}")

                    rec["decoded"] = decoded_val
                    rec["status"] = "DECODED"
                    valid_decoded_fields_count += 1
                except Exception as dex:
                    rec["status"] = "DECODE_ERROR"
                    rec["decode_error"] = str(dex)

        anchor_records[m_height][m_pool][m_field] = rec

    # Step 6: Per-anchor state coherence and Fraction diagnostic
    anchor_analysis: Dict[int, Dict[str, Any]] = {}
    verified_anchors_count = 0
    total_positive_margin_points = 0
    anchor_margins: List[Dict[str, Any]] = []

    tokens_consistent_across_all = True
    global_pair_tokens: Optional[Tuple[str, str]] = None

    for h_idx, height in enumerate(adjacent_heights):
        blk_hash = initial_hashes[h_idx]
        pools_data = anchor_records[height]
        anchor_coherent = True
        anchor_reasons = []

        pool0_addr = pools[0].lower()
        pool1_addr = pools[1].lower()

        p0_fields = pools_data.get(pool0_addr, {})
        p1_fields = pools_data.get(pool1_addr, {})

        # Check all 6 fields decoded for both pools
        missing_p0 = [f for f in CALL_FIELDS_ORDER if f not in p0_fields or p0_fields[f]["status"] != "DECODED"]
        missing_p1 = [f for f in CALL_FIELDS_ORDER if f not in p1_fields or p1_fields[f]["status"] != "DECODED"]

        if missing_p0 or missing_p1:
            anchor_coherent = False
            anchor_reasons.append(f"missing_fields:pool0={missing_p0},pool1={missing_p1}")
            anchor_analysis[height] = {
                "height": height,
                "blockHash": blk_hash,
                "anchor_verified": False,
                "reasons": anchor_reasons,
                "fraction_diagnostic": None,
            }
            continue

        # Validate token ordering: token0 < token1 and both pools match
        p0_t0 = p0_fields["token0"]["decoded"]
        p0_t1 = p0_fields["token1"]["decoded"]
        p1_t0 = p1_fields["token0"]["decoded"]
        p1_t1 = p1_fields["token1"]["decoded"]

        if int(p0_t0, 16) >= int(p0_t1, 16):
            anchor_coherent = False
            tokens_consistent_across_all = False
            anchor_reasons.append(f"pool0_token_order_violation:t0={p0_t0}>=t1={p0_t1}")
        if int(p1_t0, 16) >= int(p1_t1, 16):
            anchor_coherent = False
            tokens_consistent_across_all = False
            anchor_reasons.append(f"pool1_token_order_violation:t0={p1_t0}>=t1={p1_t1}")

        if (p0_t0 != p1_t0) or (p0_t1 != p1_t1):
            anchor_coherent = False
            tokens_consistent_across_all = False
            anchor_reasons.append(f"pools_token_mismatch:p0=({p0_t0},{p0_t1})!=p1=({p1_t0},{p1_t1})")
        else:
            if global_pair_tokens is None:
                global_pair_tokens = (p0_t0, p0_t1)
            elif global_pair_tokens != (p0_t0, p0_t1):
                tokens_consistent_across_all = False
                anchor_reasons.append("cross_anchor_tokens_mismatch")

        # Validate L > 0, fee > 0, tickSpacing > 0, sqrtPrice > 0
        s0_val = p0_fields["slot0"]["decoded"]["sqrtPriceX96"]
        s1_val = p1_fields["slot0"]["decoded"]["sqrtPriceX96"]
        l0_val = p0_fields["liquidity"]["decoded"]
        l1_val = p1_fields["liquidity"]["decoded"]
        f0_val = p0_fields["fee"]["decoded"]
        f1_val = p1_fields["fee"]["decoded"]
        ts0_val = p0_fields["tickSpacing"]["decoded"]
        ts1_val = p1_fields["tickSpacing"]["decoded"]

        if l0_val <= 0 or l1_val <= 0:
            anchor_coherent = False
            anchor_reasons.append(f"liquidity_non_positive:l0={l0_val},l1={l1_val}")
        if f0_val <= 0 or f1_val <= 0:
            anchor_coherent = False
            anchor_reasons.append(f"fee_non_positive:f0={f0_val},f1={f1_val}")
        if ts0_val <= 0 or ts1_val <= 0:
            anchor_coherent = False
            anchor_reasons.append(f"tick_spacing_non_positive:ts0={ts0_val},ts1={ts1_val}")
        if s0_val <= 0 or s1_val <= 0:
            anchor_coherent = False
            anchor_reasons.append(f"sqrtPriceX96_non_positive:s0={s0_val},s1={s1_val}")

        # Offline Fraction diagnostic
        diag = calculate_spot_fee_margins(s0_val, s1_val, f0_val, f1_val)
        if diag.get("has_positive_margin"):
            total_positive_margin_points += 1

        anchor_margins.append({
            "height": height,
            "blockHash": blk_hash,
            "diagnostic": diag,
        })

        if anchor_coherent:
            verified_anchors_count += 1

        anchor_analysis[height] = {
            "height": height,
            "blockHash": blk_hash,
            "anchor_verified": anchor_coherent,
            "reasons": anchor_reasons,
            "fraction_diagnostic": diag,
            "slot0_pool0": p0_fields["slot0"]["decoded"],
            "slot0_pool1": p1_fields["slot0"]["decoded"],
            "liquidity_pool0": l0_val,
            "liquidity_pool1": l1_val,
            "fee_pool0": f0_val,
            "fee_pool1": f1_val,
            "tickSpacing_pool0": ts0_val,
            "tickSpacing_pool1": ts1_val,
        }

    wall_duration_s = time.time() - start_wall
    mono_duration_s = time.monotonic() - start_mono

    # Step 7: Degeneracy evaluation
    degenerate_reasons: List[str] = []
    if total_batch_calls == 0:
        degenerate_reasons.append("DEGENERATE: zero_total_batch_calls")
    if len(pools) != 2:
        degenerate_reasons.append(f"DEGENERATE: pools_count_not_2 (count={len(pools)})")
    if len(batch_raw_responses) == 0:
        degenerate_reasons.append("DEGENERATE: empty_batch_responses")

    for am in anchor_margins:
        if am.get("diagnostic", {}).get("status") == "DEGENERATE":
            degenerate_reasons.append(f"DEGENERATE: anchor_{am['height']}_{am['diagnostic']['reason']}")

    is_degenerate = len(degenerate_reasons) > 0

    # Step 8: Dynamic conclusion sentence assembly from numeric variables
    # NO pre-hardcoded conclusions; everything driven by variables.
    head_delta = final_head_num - head_h
    adj_gap_0_1 = adjacent_heights[1] - adjacent_heights[0]
    adj_gap_1_2 = adjacent_heights[2] - adjacent_heights[1]

    conclusion_parts = [
        f"测量三相邻块高度=[{adjacent_heights[0]}, {adjacent_heights[1]}, {adjacent_heights[2]}]"
        f"（间距={adj_gap_0_1},{adj_gap_1_2}），对应区块哈希=[{initial_hashes[0]}, {initial_hashes[1]}, {initial_hashes[2]}]。",
        f"初始父块邻接性校验结果={initial_adjacency_verified}（N+1.parentHash==N.hash: {initial_adj_0_1}, N+2.parentHash==N+1.hash: {initial_adj_1_2}）。",
        f"单批次 EIP-1898 计划状态调用数={total_batch_calls}，实际接收返回数={len(batch_raw_responses)}，"
        f"成功解码字段数={valid_decoded_fields_count}/{total_batch_calls}（差值={total_batch_calls - valid_decoded_fields_count}），"
        f"完整通过多字段自洽校验的锚点数={verified_anchors_count}/3（差值={3 - verified_anchors_count}）。",
        f"探测期间观测到的起止区块跨度=[{head_h}, {final_head_num}]（区块差值={head_delta}），"
        f"批次后复测哈希匹配={requery_hash_matched}，复测父块邻接性匹配={requery_adjacency_verified}，整体无重组认证={post_batch_fully_matched}。",
        f"离线 Fraction 诊断计算：双向正边际点数={total_positive_margin_points}/3，"
        f"代币对跨池跨高度一致性={tokens_consistent_across_all}。",
    ]

    final_verdict: str

    if is_degenerate:
        final_verdict = "DEGENERATE"
        conclusion_parts.append(f"退化判据列表（已显式标记并隔离）: [{', '.join(degenerate_reasons)}].")
    elif eip1898_unsupported_detected:
        final_verdict = "UNKNOWN_EIP1898_UNSUPPORTED"
        conclusion_parts.append("判定：节点未提供合规 EIP-1898 块哈希调用支持（未降级最新块/块高重试），综合状态标记为 UNKNOWN。")
    elif not initial_adjacency_verified:
        final_verdict = "UNVERIFIED_ADJACENCY_MISMATCH"
        conclusion_parts.append(
            f"判定：区块间初始父块哈希邻接链条断裂（初始邻接={initial_adjacency_verified}），邻接样本无法认证。"
        )
    elif not post_batch_fully_matched:
        final_verdict = "UNVERIFIED_REORG_OR_HASH_MISMATCH"
        conclusion_parts.append(
            f"判定：区块头哈希复测前后不匹配或发生重组（哈希匹配={requery_hash_matched}，复测邻接={requery_adjacency_verified}，错误数={len(requery_errors)}），一致性样本无法认证。"
        )
    elif not tokens_consistent_across_all:
        final_verdict = "INCOHERENT_TOKEN_ORDER_OR_PAIR_MISMATCH"
        conclusion_parts.append(
            f"判定：两池代币顺序不满足 token0 < token1 或跨池代币对不匹配（一致性={tokens_consistent_across_all}）。"
        )
    elif verified_anchors_count == 3 and valid_decoded_fields_count == total_batch_calls and batch_meta.get("status") == "OK":
        final_verdict = "ADJACENT_STATE_COHERENT_VERIFIED"
        conclusion_parts.append(
            f"判定：在三个连续相邻高度哈希锁定下，EIP-1898 单批次 {total_batch_calls} 项状态调用均返回有效自洽数据，"
            f"父哈希链严格连续，且相邻正边际点数={total_positive_margin_points}。"
        )
    else:
        final_verdict = "INCOHERENT_OR_PARTIAL"
        conclusion_parts.append(
            f"判定：多字段一致性检查未完全通过，成功解码 {valid_decoded_fields_count}/{total_batch_calls}，"
            f"完全自洽锚点数={verified_anchors_count}/3。"
        )

    conclusion_parts.append(
        "认证边界：相邻正边际点数（如存在）仅反映离线原始现货点位价差持久性，"
        "由于流动性非全范围/跨状态费率与 hook 假设未获链上验证，触发因果性、实际可成交量、PnL 及我方 EV 仍然为 UNKNOWN。"
        "若无实际链上输入仅依赖测试夹具则不构成真实环境证明。"
    )

    assembled_conclusion = " ".join(conclusion_parts)

    return {
        "schema_version": "t071_adjacent_state_probe/1.0",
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
            "http_timeout_s": rpc_client.http_timeout_s,
        },
        "probe_parameters": {
            "initial_head_h": head_h,
            "anchor_n": anchor_n,
            "adjacent_heights": adjacent_heights,
            "initial_hashes": initial_hashes,
            "initial_parent_hashes": initial_parent_hashes,
            "initial_adjacency_verified": initial_adjacency_verified,
            "final_head_observed": final_head_num,
            "head_delta": head_delta,
            "requery_hashes": requery_hashes,
            "requery_parent_hashes": requery_parent_hashes,
            "requery_hash_matched": requery_hash_matched,
            "requery_adjacency_verified": requery_adjacency_verified,
            "post_batch_fully_matched": post_batch_fully_matched,
            "pools": list(pools),
            "selectors": V3_SELECTORS,
        },
        "metrics": {
            "total_batch_calls": total_batch_calls,
            "valid_decoded_fields_count": valid_decoded_fields_count,
            "missing_or_failed_fields_count": total_batch_calls - valid_decoded_fields_count,
            "verified_anchors_count": verified_anchors_count,
            "total_positive_margin_points": total_positive_margin_points,
            "tokens_consistent_across_all": tokens_consistent_across_all,
            "eip1898_unsupported_detected": eip1898_unsupported_detected,
            "final_verdict": final_verdict,
        },
        "batch_meta": batch_meta,
        "guard_logs": rpc_client.guard_logs,
        "degenerate_reasons": degenerate_reasons,
        "is_degenerate": is_degenerate,
        "assembled_conclusion": assembled_conclusion,
        "anchor_analysis": anchor_analysis,
        "anchor_margins": anchor_margins,
        "raw_anchor_records": anchor_records,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Three adjacent fixed-hash multi-field state measurement probe.")
    p.add_argument("--rpc-url", default=ALLOWED_RPC_URL, help=f"Allowed RPC URL (strictly {ALLOWED_RPC_URL})")
    p.add_argument("--health-file", required=True, help="Path to mandatory health status JSON file")
    p.add_argument("--pause-file", required=True, help="Path to mandatory P4 pause file")
    p.add_argument("--max-health-age-s", type=float, default=HEALTH_MAX_AGE_S, help="Maximum allowed age of health file (default 1.0s)")
    p.add_argument("--wall-budget-s", type=float, default=MAX_WALL_BUDGET_S, help="Maximum wall clock budget (default 60.0s)")
    p.add_argument("--http-timeout-s", type=float, default=HTTP_TIMEOUT_S, help="Maximum HTTP timeout (default 8.0s)")
    p.add_argument("--pools", nargs="+", default=list(KNOWN_PAIR_POOLS), help="List of V3 pool addresses to probe")
    p.add_argument("--fixed-head", type=int, default=None, help="Optional fixed head block number override")
    p.add_argument("--fixed-n", type=int, default=None, help="Optional fixed base block N override")
    p.add_argument("--out", required=True, help="Output JSON artifact path (mandatory)")
    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    # Immediate pause file check
    check_pause_file(args.pause_file)

    # Validate pool addresses against hardcoded known pairs
    pools_input = tuple(str(p).lower() for p in args.pools)
    if len(pools_input) != 2 or set(pools_input) != set(p.lower() for p in KNOWN_PAIR_POOLS):
        sys.stderr.write(f"Pools must match hardcoded KNOWN_PAIR_POOLS {KNOWN_PAIR_POOLS}\n")
        sys.exit(1)

    # Initialize client with guards
    client = AdjacentStateRpcClient(
        rpc_url=args.rpc_url,
        pause_file=args.pause_file,
        health_file=args.health_file,
        max_health_age_s=args.max_health_age_s,
        wall_budget_s=args.wall_budget_s,
        http_timeout_s=args.http_timeout_s,
    )

    try:
        report = run_adjacent_state_probe(
            rpc_client=client,
            pools=KNOWN_PAIR_POOLS,
            fixed_head=args.fixed_head,
            fixed_n=args.fixed_n,
        )
    except SystemExit:
        raise
    except Exception as ex:
        sys.stderr.write(f"Adjacent state probe execution failed: {ex}\n")
        sys.exit(1)

    out_data = json.dumps(report, indent=2, ensure_ascii=False)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(out_data + "\n")
    print(f"Artifact written to {args.out}")


if __name__ == "__main__":
    main()
