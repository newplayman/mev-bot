#!/usr/bin/env python3
"""t008_nearstate_probe.py: bounded state availability probe for near historical blocks (N, N-1, N-8, N-32, N-64, N-127).

Specification compliance:
1. Driver only targets RPC http://127.0.0.1:18600.
2. Mandatory fresh 1s health guard (--health-file) + mandatory pause file check (--pause-file).
   P4 pause file existence triggers SystemExit(42) immediately with no automatic restart.
   Unhealthy health-file fails closed BEFORE upstream dispatch.
3. Method allowlist strictly enforced: eth_blockNumber, eth_getBlockByNumber, eth_call only.
4. All reads NO state override; V3 slot0() exact selector 0x3850c7bd.
5. Evaluates two real canonical Uniswap V3 pools across 6 offsets (<= 12 state calls + 6 headers)
   within finite 90s wall clock budget. No frequency cap.
6. Fixed N and blockhash recorded for each offset; tracks actual timings and node head at call.
   Head advancement during probe is recorded; retention guarantee 128 is NEVER claimed.
7. Exact 7-word slot0 parser (uint160 sqrtPriceX96, int24 tick, uint16 observationIndex,
   uint16 observationCardinality, uint16 observationCardinalityNext, uint8 feeProtocol, bool unlocked).
8. Tri-state classification:
   - HISTORICAL_AVAILABLE: actual block header exists + valid slot0 decoded with sqrtPriceX96 > 0.
   - NODE_UNHEALTHY: failed health check before upstream or node health error.
   - COVERAGE_GAP / PRUNED_UNAVAILABLE: block pruned or node lacks historical state (no falsification).
   - UNKNOWN: HTTP/network/timeout/decode error.
9. No pre-written conclusions: assembled entirely from numeric verdict variables.
10. Degenerate metrics (e.g., zero denominators, n < min_sample) isolated as DEGENERATE.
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
SLOT0_SELECTOR = "0x3850c7bd"
DEFAULT_OFFSETS = (0, 1, 8, 32, 64, 127)
DEFAULT_V3_POOLS = (
    "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
    "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a",
)
MAX_STATE_CALLS = 12
MAX_WALL_BUDGET_S = 90.0
HEALTH_MAX_AGE_S = 1.0


class GuardViolationError(Exception):
    """Raised when an RPC safety guard is violated."""


class UnhealthyFailClosedError(Exception):
    """Raised when external health guard check fails before upstream dispatch."""


class WallBudgetExceededError(Exception):
    """Raised when the 90-second finite wall clock budget is exhausted."""


def check_pause_file(pause_path: Optional[str]) -> None:
    """Checks if P4 pause file exists. Exits with 42 immediately without auto-restore."""
    if pause_path and os.path.exists(pause_path):
        sys.stderr.write(f"P4 pause file detected at {pause_path}, exiting immediately with code 42\n")
        sys.stderr.flush()
        sys.exit(42)


def check_health_file(
    health_path: Optional[str],
    now_wall: Optional[float] = None,
    max_age_s: float = HEALTH_MAX_AGE_S,
) -> Tuple[bool, str]:
    """Validates external health file for freshness (< max_age_s, default 1.0s) and health status.

    Returns (is_healthy, reason).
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


def decode_v3_slot0(hex_str: Any) -> Dict[str, Any]:
    """Decodes Uniswap V3 slot0() ABI output (exact 7 words / 224 bytes / 448 hex characters).

    Returns a dictionary of parsed fields or raises ValueError if invalid.
    Fields:
    - sqrtPriceX96: uint160
    - tick: int24 (signed)
    - observationIndex: uint16
    - observationCardinality: uint16
    - observationCardinalityNext: uint16
    - feeProtocol: uint8
    - unlocked: bool
    """
    if not isinstance(hex_str, str):
        raise ValueError(f"slot0 hex output must be str, got {type(hex_str).__name__}")

    raw = hex_str.strip()
    if raw.startswith("0x") or raw.startswith("0X"):
        raw = raw[2:]

    if len(raw) != 448:
        raise ValueError(f"slot0 hex length must be exactly 448 chars (224 bytes), got {len(raw)}")

    words = [raw[i : i + 64] for i in range(0, 448, 64)]

    # word 0: sqrtPriceX96 uint160
    sqrt_price = int(words[0], 16)
    if sqrt_price < 0 or sqrt_price >= (1 << 160):
        raise ValueError(f"sqrtPriceX96 out of uint160 bounds: {sqrt_price}")

    # word 1: tick int24
    # EVM returns sign-extended 256-bit representation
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


class NearstateRpcClient:
    """Read-only JSON-RPC client strictly bounded to local gate with health and pause guards."""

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
        # Primary: reject attempts to weaken the safety bounds.
        if not health_file or not pause_file:
            raise GuardViolationError("Mandatory health and pause paths")
        if not math.isfinite(max_health_age_s) or not 0 < max_health_age_s <= 1.0:
            raise GuardViolationError("Health age must be finite and <= 1s")
        if not math.isfinite(wall_budget_s) or not 0 < wall_budget_s <= 90.0:
            raise GuardViolationError("Wall budget must be finite and <= 90s")
        self.rpc_url = rpc_url
        self.pause_file = pause_file
        self.health_file = health_file
        self.max_health_age_s = max_health_age_s
        self.wall_budget_s = wall_budget_s
        self.transport_fn = transport_fn or self._default_transport

        self.start_mono = time.monotonic()
        self.calls_count = 0
        self.state_calls_count = 0

    def _default_transport(self, url: str, body: bytes, timeout_s: float) -> bytes:
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return resp.read()

    def check_guards(self) -> None:
        """Enforces P4 pause check and fresh health check before dispatching RPC call."""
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
        """Dispatches an allowlisted read-only RPC call under safety guards.

        Returns (result, error_dict, call_meta).
        """
        if method not in ALLOWED_METHODS:
            raise GuardViolationError(
                f"Method {method!r} rejected. Only {sorted(ALLOWED_METHODS)} are allowed."
            )

        if method == "eth_call":
            if len(params) != 2:
                raise GuardViolationError(
                    f"eth_call requires exactly 2 parameters [tx_dict, block_ref], got {len(params)} (NO state override allowed)"
                )
            tx_obj = params[0]
            if not isinstance(tx_obj, dict):
                raise GuardViolationError("eth_call first param must be dict")
            # Forbid stateOverride / stateOverrides / blockOverrides in any form
            forbidden_keys = {"stateOverride", "state_override", "stateOverrides", "blockOverrides"}
            if any(k in tx_obj for k in forbidden_keys):
                raise GuardViolationError("State overrides explicitly prohibited")
            data_val = tx_obj.get("data", "")
            if str(data_val).lower() != SLOT0_SELECTOR.lower():
                raise GuardViolationError(f"eth_call data selector must match {SLOT0_SELECTOR}, got {data_val}")
            self.state_calls_count += 1
            if self.state_calls_count > MAX_STATE_CALLS:
                raise GuardViolationError(
                    f"Exceeded max state calls budget: {self.state_calls_count} > {MAX_STATE_CALLS}"
                )

        self.calls_count += 1
        t_call_mono = time.monotonic()
        t_call_wall = time.time()

        # Guard evaluation immediately prior to upstream transmission
        self.check_guards()

        payload = {
            "jsonrpc": "2.0",
            "id": self.calls_count,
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


def run_nearstate_probe(
    rpc_client: NearstateRpcClient,
    pools: Tuple[str, ...] = DEFAULT_V3_POOLS,
    offsets: Tuple[int, ...] = DEFAULT_OFFSETS,
    fixed_head: Optional[int] = None,
) -> Dict[str, Any]:
    """Runs bounded state availability measurement for actual N, N-1, N-8, N-32, N-64, N-127."""
    start_wall = time.time()
    start_mono = time.monotonic()

    # 1. Obtain initial head N
    initial_head_num: Optional[int] = None
    head_meta: Optional[Dict[str, Any]] = None

    if fixed_head is not None:
        initial_head_num = int(fixed_head)
    else:
        res, err, meta = rpc_client.call("eth_blockNumber", [])
        head_meta = meta
        if err or res is None:
            raise RuntimeError(f"Failed to fetch initial eth_blockNumber: error={err}")
        initial_head_num = int(res, 16) if isinstance(res, str) else int(res)

    fixed_n = initial_head_num

    offset_records: List[Dict[str, Any]] = []
    total_state_calls = 0
    available_state_calls = 0
    unavailable_pruned_calls = 0
    unhealthy_state_calls = 0
    unknown_error_calls = 0

    head_advancement_observed = False
    max_head_observed = fixed_n

    for offset in offsets:
        target_block = fixed_n - offset
        if target_block < 0:
            offset_records.append({
                "offset": offset,
                "target_block": target_block,
                "status": "DEGENERATE_NEGATIVE_BLOCK",
                "degenerate": True,
            })
            continue

        target_hex = hex(target_block)
        offset_entry: Dict[str, Any] = {
            "offset": offset,
            "target_block": target_block,
            "target_hex": target_hex,
            "header": None,
            "header_hash": None,
            "pool_calls": {},
            "offset_status": "PENDING",
        }

        # Query block header
        h_res, h_err, h_meta = rpc_client.call("eth_getBlockByNumber", [target_hex, False])
        offset_entry["header_call_meta"] = h_meta
        if h_err:
            offset_entry["header_error"] = h_err
            offset_entry["offset_status"] = "HEADER_ERROR"
        elif h_res is None:
            offset_entry["offset_status"] = "HEADER_MISSING"
        else:
            block_hash = h_res.get("hash")
            offset_entry["header_hash"] = block_hash
            offset_entry["header"] = {
                "hash": block_hash,
                "number": int(h_res.get("number", "0"), 16) if isinstance(h_res.get("number"), str) else h_res.get("number"),
                "timestamp": int(h_res.get("timestamp", "0"), 16) if isinstance(h_res.get("timestamp"), str) else h_res.get("timestamp"),
            }

        # Query slot0 for each pool at this fixed block
        for pool in pools:
            total_state_calls += 1
            call_record: Dict[str, Any] = {
                "pool": pool,
                "target_block": target_block,
                "target_hex": target_hex,
                "result_raw": None,
                "decoded_slot0": None,
                "availability": "UNKNOWN",
                "call_meta": None,
                "error": None,
            }

            try:
                c_res, c_err, c_meta = rpc_client.call(
                    "eth_call",
                    [{"to": pool, "data": SLOT0_SELECTOR}, target_hex],
                )
                call_record["call_meta"] = c_meta

                if c_err:
                    call_record["error"] = c_err
                    err_msg = str(c_err.get("message", "")).lower()
                    if "historical state" in err_msg or "pruned" in err_msg or "missing trie node" in err_msg:
                        call_record["availability"] = "COVERAGE_GAP_PRUNED"
                        unavailable_pruned_calls += 1
                    else:
                        call_record["availability"] = "UNAVAILABLE_RPC_ERROR"
                        unknown_error_calls += 1
                elif c_res is None or c_res == "0x" or c_res == "":
                    call_record["availability"] = "UNKNOWN_NULL_RESULT"
                    unknown_error_calls += 1
                else:
                    call_record["result_raw"] = c_res
                    try:
                        slot0_data = decode_v3_slot0(c_res)
                        call_record["decoded_slot0"] = slot0_data
                        header_valid = (offset_entry.get("header") is not None
                            and offset_entry["header"]["number"] == target_block
                            and isinstance(offset_entry.get("header_hash"), str)
                            and re.fullmatch(r"0x[0-9a-fA-F]{64}", offset_entry["header_hash"]) is not None)
                        if not header_valid:
                            call_record["availability"] = "UNKNOWN_HEADER_PROVENANCE"
                            unknown_error_calls += 1
                        elif slot0_data["sqrtPriceX96"] > 0 and -887272 <= slot0_data["tick"] <= 887272:
                            call_record["availability"] = "HISTORICAL_AVAILABLE"
                            available_state_calls += 1
                        else:
                            call_record["availability"] = "DECODE_OUT_OF_BOUNDS"
                            unknown_error_calls += 1
                    except Exception as dex:
                        call_record["availability"] = "DECODE_ERROR"
                        call_record["decode_exception"] = str(dex)
                        unknown_error_calls += 1

            except UnhealthyFailClosedError as uex:
                call_record["availability"] = "NODE_UNHEALTHY_FAIL_CLOSED"
                call_record["error"] = {"message": str(uex), "type": "UnhealthyFailClosedError"}
                unhealthy_state_calls += 1
            except Exception as oex:
                call_record["availability"] = "UNKNOWN_EXCEPTION"
                call_record["error"] = {"message": str(oex), "type": type(oex).__name__}
                unknown_error_calls += 1

            offset_entry["pool_calls"][pool] = call_record

        # Check if all pools available at this offset
        pool_statuses = [c["availability"] for c in offset_entry["pool_calls"].values()]
        if all(s == "HISTORICAL_AVAILABLE" for s in pool_statuses):
            offset_entry["offset_status"] = "ALL_AVAILABLE"
        elif any(s == "HISTORICAL_AVAILABLE" for s in pool_statuses):
            offset_entry["offset_status"] = "PARTIAL_AVAILABLE"
        elif any(s == "COVERAGE_GAP_PRUNED" for s in pool_statuses):
            offset_entry["offset_status"] = "PRUNED_GAP"
        elif any(s == "NODE_UNHEALTHY_FAIL_CLOSED" for s in pool_statuses):
            offset_entry["offset_status"] = "UNHEALTHY_ABORT"
        else:
            offset_entry["offset_status"] = "UNAVAILABLE"

        offset_records.append(offset_entry)

    # Re-check current head to record head advancement during probe
    final_head_num = fixed_n
    try:
        f_res, _, _ = rpc_client.call("eth_blockNumber", [])
        if f_res is not None:
            final_head_num = int(f_res, 16) if isinstance(f_res, str) else int(f_res)
            if final_head_num > fixed_n:
                head_advancement_observed = True
                max_head_observed = final_head_num
    except Exception:
        pass

    wall_duration_s = time.time() - start_wall
    mono_duration_s = time.monotonic() - start_mono

    # Build verdict metrics without hardcoded sentences
    degenerate_reasons: List[str] = []
    if total_state_calls == 0:
        degenerate_reasons.append("DEGENERATE: zero_total_state_calls")
    if len(offsets) < 2:
        degenerate_reasons.append("DEGENERATE: insufficient_offset_sample_size")

    availability_fraction = (
        float(available_state_calls) / float(total_state_calls)
        if total_state_calls > 0
        else 0.0
    )
    pruned_fraction = (
        float(unavailable_pruned_calls) / float(total_state_calls)
        if total_state_calls > 0
        else 0.0
    )
    unhealthy_fraction = (
        float(unhealthy_state_calls) / float(total_state_calls)
        if total_state_calls > 0
        else 0.0
    )

    # Assemble dynamic conclusion string
    conclusion_parts = [
        f"测量固定基准块 N={fixed_n}，目标偏移量集合={list(offsets)}，评估池数量={len(pools)}。",
        f"总计划状态调用={total_state_calls}，实际可用数={available_state_calls}（占比={availability_fraction * 100.0:.2f}%），"
        f"历史状态缺失/剪枝数={unavailable_pruned_calls}（占比={pruned_fraction * 100.0:.2f}%），"
        f"节点不健康中断数={unhealthy_state_calls}（占比={unhealthy_fraction * 100.0:.2f}%），"
        f"未知/解码错误数={unknown_error_calls}。",
        f"探测期间观测到的起止区块跨度=[{fixed_n}, {max_head_observed}]（区块差值={max_head_observed - fixed_n}），"
        f"头部前进记录={head_advancement_observed}。严格约束：严禁标记128块保存保证（retention_guarantee_128=FALSE）。",
    ]

    if degenerate_reasons:
        conclusion_parts.append(
            f"退化判据列表（已显式标记并隔离）: [{', '.join(degenerate_reasons)}]."
        )
    else:
        if available_state_calls == total_state_calls:
            conclusion_parts.append("判定：在本次狭窄池与时间范围内，所测全部偏移量历史状态均可读（不构成全局或持续保留保证）。")
        elif available_state_calls == 0:
            conclusion_parts.append("判定：本次无已证可读状态；不健康或未知调用不能证明状态不可读。")
        else:
            conclusion_parts.append(
                f"判定：历史状态存在部分可读断层，成功调用 {available_state_calls}/{total_state_calls}，差值={total_state_calls - available_state_calls}。"
            )

    assembled_conclusion = " ".join(conclusion_parts)

    return {
        "schema_version": "t008_nearstate_probe/1.0",
        "provenance": {
            "rpc_url": rpc_client.rpc_url,
            "wall_start_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start_wall)),
            "wall_duration_s": round(wall_duration_s, 4),
            "mono_duration_s": round(mono_duration_s, 4),
            "wall_budget_limit_s": MAX_WALL_BUDGET_S,
            "health_max_age_s": rpc_client.max_health_age_s,
        },
        "probe_parameters": {
            "fixed_head_n": fixed_n,
            "final_head_observed": max_head_observed,
            "head_delta": max_head_observed - fixed_n,
            "head_advancement_observed": head_advancement_observed,
            "offsets": list(offsets),
            "pools": list(pools),
            "retention_guarantee_128_claimed": False,
        },
        "metrics": {
            "total_state_calls": total_state_calls,
            "available_state_calls": available_state_calls,
            "unavailable_pruned_calls": unavailable_pruned_calls,
            "unhealthy_state_calls": unhealthy_state_calls,
            "unknown_error_calls": unknown_error_calls,
            "availability_fraction": round(availability_fraction, 6),
            "pruned_fraction": round(pruned_fraction, 6),
            "unhealthy_fraction": round(unhealthy_fraction, 6),
        },
        "degenerate_reasons": degenerate_reasons,
        "is_degenerate": len(degenerate_reasons) > 0,
        "assembled_conclusion": assembled_conclusion,
        "offset_records": offset_records,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Near-state historical block availability probe.")
    p.add_argument("--rpc-url", default=ALLOWED_RPC_URL, help=f"Allowed RPC URL (strictly {ALLOWED_RPC_URL})")
    p.add_argument("--health-file", required=True, help="Path to mandatory health status JSON file")
    p.add_argument("--pause-file", required=True, help="Path to mandatory P4 pause file")
    p.add_argument("--max-health-age-s", type=float, default=HEALTH_MAX_AGE_S, help="Maximum allowed age of health file (default 1.0s)")
    p.add_argument("--wall-budget-s", type=float, default=MAX_WALL_BUDGET_S, help="Maximum wall clock budget (default 90.0s)")
    p.add_argument("--pools", nargs="+", default=list(DEFAULT_V3_POOLS), help="List of V3 pool addresses to probe")
    p.add_argument("--offsets", nargs="+", type=int, default=list(DEFAULT_OFFSETS), help="Block offsets from head (e.g. 0 1 8 32 64 127)")
    p.add_argument("--fixed-head", type=int, default=None, help="Optional fixed head block number override")
    p.add_argument("--out", default=None, help="Output JSON artifact path")
    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    # Immediate pause file check
    check_pause_file(args.pause_file)

    # Initialize client with guards
    client = NearstateRpcClient(
        rpc_url=args.rpc_url,
        pause_file=args.pause_file,
        health_file=args.health_file,
        max_health_age_s=args.max_health_age_s,
        wall_budget_s=args.wall_budget_s,
    )

    try:
        report = run_nearstate_probe(
            rpc_client=client,
            pools=tuple(args.pools),
            offsets=tuple(args.offsets),
            fixed_head=args.fixed_head,
        )
    except SystemExit:
        raise
    except Exception as ex:
        sys.stderr.write(f"Probe execution failed: {ex}\n")
        sys.exit(1)

    out_data = json.dumps(report, indent=2, ensure_ascii=False)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(out_data + "\n")
        print(f"Artifact written to {args.out}")
    else:
        print(out_data)


if __name__ == "__main__":
    main()
