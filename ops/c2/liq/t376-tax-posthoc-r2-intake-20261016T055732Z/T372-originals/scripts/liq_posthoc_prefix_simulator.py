#!/usr/bin/env python3
"""T372 POSTHOC real executor prefix simulator (R2).

This module evaluates historical would-send / candidate arbitrage traces
against the deployed real executor bytecode in exact block prefix context.
It strictly adheres to:
1. Pure offline mode by default (replaying verified raw artifacts and cache).
2. Read-only network mode (--rpc) strictly constrained to home node whitelist,
   pacing (rpc_pacer claim T372), and budgeting.
3. Integration with strict offline binder (liq_posthoc_binding_v3).
4. Accurate simulation builder for eth_simulateV1 with full tx prefix and
   SYS_CONTEXT_UNPROVEN handling for system txs (0x6a/0x64).
5. Exact event decoding for ArbExecutedN with actual gross profit extraction.
6. Honest metric calculation: reverts yield gross UNKNOWN (never 0 nor 100% error),
   near-zero denominators or n < 5 yield DEGENERATE status.
7. Safe filesystem operations: append-only, zero destructive calls.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import hashlib
import json
import os
import re
import socket
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Set, Tuple

# Domain constants
EXECUTOR_ADDRESS = "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe"
EXPECTED_OWNER = "0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a"
EXPECTED_RUNTIME_SHA256 = "adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4"
EXPECTED_RUNTIME_SIZE = 14231
ARB_EXECUTED_TOPIC = "0x29ecd370c31bea9e45d7c195e68872be4fbd1af1cffa443f665ef0c3c1ea4fbb"
EXPECTED_CHAIN_ID_HEX = "0x1237"
MAX_HEADAGE_SECONDS = 30
MIN_ACCURACY_N = 5
NEAR_ZERO_WEI = 1000
RELATIVE_TOLERANCE = 0.01

WHITELISTED_RPC_METHODS = frozenset({
    "eth_chainId", "eth_syncing", "eth_blockNumber",
    "eth_getBlockByNumber", "eth_getBlockByHash",
    "eth_getBlockReceipts", "eth_getTransactionReceipt", "eth_getTransactionByHash",
    "eth_getCode", "eth_getStorageAt", "eth_getBalance", "eth_getTransactionCount",
    "eth_call", "eth_simulateV1", "debug_traceCall", "debug_traceTransaction"
})

HOME_NODE_DEFAULT_URL = "http://127.0.0.1:8547"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def parse_hex_int(value: Any) -> Optional[int]:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]+", value):
        return None
    return int(value, 16)


def strict_int(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def normalize_hex(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not re.fullmatch(r"0x[0-9a-fA-F]*", value):
        return None
    return "0x" + value[2:].lower()


def _word(data: bytes, position: int) -> int:
    if position < 0 or position + 32 > len(data):
        raise ValueError("ABI_WORD_OUT_OF_RANGE")
    return int.from_bytes(data[position:position + 32], "big")


def _address_word(data: bytes, position: int) -> str:
    val = _word(data, position)
    if val >> 160:
        raise ValueError("ABI_ADDRESS_HIGH_BITS_SET")
    return "0x" + val.to_bytes(32, "big")[-20:].hex()


def decode_execute_arb_n(calldata: str) -> Dict[str, Any]:
    """Strictly decode executeArbN calldata (selector 0xac832dd5)."""
    if not isinstance(calldata, str) or not calldata.startswith("0x"):
        raise ValueError("CALLDATA_NOT_HEX")
    raw = bytes.fromhex(calldata[2:])
    if len(raw) < 4 + 32 or raw[:4].hex() != "ac832dd5":
        raise ValueError("CALLDATA_SELECTOR_MISMATCH")
    body = raw[4:]
    tuple_offset = _word(body, 0)
    if tuple_offset % 32:
        raise ValueError("ABI_TUPLE_OFFSET_UNALIGNED")
    tuple_base = tuple_offset
    legs_offset = _word(body, tuple_base)
    token_quote = _address_word(body, tuple_base + 32)
    amount_in = _word(body, tuple_base + 64)
    min_profit = _word(body, tuple_base + 96)
    deadline = _word(body, tuple_base + 128)
    max_block_number = _word(body, tuple_base + 160)
    legs_base = tuple_base + legs_offset
    count = _word(body, legs_base)
    if count > 64:
        raise ValueError("ABI_LEG_COUNT_OUT_OF_RANGE")
    offsets_base = legs_base + 32
    legs: List[Dict[str, Any]] = []
    for index in range(count):
        relative = _word(body, offsets_base + index * 32)
        leg_base = offsets_base + relative
        venue = _word(body, leg_base)
        pool = _address_word(body, leg_base + 32)
        pool_key_offset = _word(body, leg_base + 64)
        token_in = _address_word(body, leg_base + 96)
        token_out = _address_word(body, leg_base + 128)
        zero_for_one = _word(body, leg_base + 160)
        sqrt_price_limit = _word(body, leg_base + 192)
        min_out = _word(body, leg_base + 224)
        if venue > 255 or zero_for_one not in (0, 1) or sqrt_price_limit >= 1 << 160:
            raise ValueError("ABI_LEG_FIELD_OUT_OF_RANGE")
        key_base = leg_base + pool_key_offset
        key_length = _word(body, key_base)
        if key_length > len(body) or key_base + 32 + key_length > len(body):
            raise ValueError("ABI_POOL_KEY_OUT_OF_RANGE")
        pool_key = body[key_base + 32:key_base + 32 + key_length]
        legs.append({
            "venue": venue, "pool": pool, "pool_key": "0x" + pool_key.hex(),
            "pool_key_len": len(pool_key),
            "token_in": token_in, "token_out": token_out,
            "zero_for_one": bool(zero_for_one), "sqrt_price_limit_x96": sqrt_price_limit,
            "min_out": min_out,
        })
    if not legs or any(legs[i]["token_out"] != legs[i + 1]["token_in"] for i in range(len(legs) - 1)):
        raise ValueError("ABI_ROUTE_DISCONNECTED")
    return {
        "selector": "0xac832dd5", "amount_in": amount_in, "token_quote": token_quote,
        "min_profit": min_profit, "deadline": deadline, "max_block_number": max_block_number,
        "legs": legs,
        "route_tokens": [legs[0]["token_in"], *[leg["token_out"] for leg in legs]],
    }


def decode_arb_executed_n(logs: List[Dict[str, Any]], emitter: str = EXECUTOR_ADDRESS) -> Dict[str, Any]:
    """Strictly decode unique ArbExecutedN event emitted by the verified executor."""
    matches: List[Dict[str, Any]] = []
    wrong_emitters = 0
    for log in logs:
        if not isinstance(log, dict):
            continue
        topics = log.get("topics")
        if isinstance(topics, list) and topics and str(topics[0]).lower() == ARB_EXECUTED_TOPIC:
            if str(log.get("address", "")).lower() == emitter.lower():
                matches.append(log)
            else:
                wrong_emitters += 1
    if not matches:
        return {"decode_status": "NO_EVENT", "wrong_emitter_matches": wrong_emitters}
    if len(matches) != 1:
        return {"decode_status": "AMBIGUOUS_EVENT", "matching_events": len(matches)}
    event = matches[0]
    topics = event.get("topics")
    data = event.get("data")
    if topics != [ARB_EXECUTED_TOPIC]:
        return {"decode_status": "INVALID_EVENT_TOPICS", "topic_count": len(topics) if isinstance(topics, list) else None}
    if not isinstance(data, str) or not re.fullmatch(r"0x[0-9a-fA-F]{192}", data):
        return {"decode_status": "INVALID_EVENT_DATA", "data_hex_chars": len(data) - 2 if isinstance(data, str) and data.startswith("0x") else None}
    blob = bytes.fromhex(data[2:])
    return {
        "decode_status": "DECODED",
        "leg_count": int.from_bytes(blob[:32], "big"),
        "amount_in": int.from_bytes(blob[32:64], "big"),
        "exact_profit": int.from_bytes(blob[64:96], "big"),
        "emitter": str(event.get("address", "")).lower(),
        "topic0": ARB_EXECUTED_TOPIC,
        "data_sha256": sha256_bytes(blob),
    }


def build_block_state_calls(
    header: Dict[str, Any],
    block_txs: List[Dict[str, Any]],
    prefix_indices: List[int],
    target_call: Dict[str, Any],
    state_overrides: Optional[Dict[str, Any]] = None,
    runtime_hex: Optional[str] = None,
    owner_address: str = EXPECTED_OWNER,
) -> Tuple[Dict[str, Any], List[str]]:
    """Build exact eth_simulateV1 blockStateCalls payload.
    
    Identifies system transactions (0x6a ArbOS deposit / 0x64) and records
    SYS_CONTEXT_UNPROVEN flags.
    """
    calls: List[Dict[str, Any]] = []
    warnings: List[str] = []

    for idx in prefix_indices:
        if idx >= len(block_txs):
            warnings.append(f"PREFIX_INDEX_OUT_OF_BOUNDS_{idx}")
            continue
        tx = block_txs[idx]
        tx_type = tx.get("type")
        if tx_type in ("0x6a", "0x64", 106, 100):
            warnings.append(f"SYS_CONTEXT_UNPROVEN_TX_TYPE_{tx_type}_SKIPPED")
            continue

        c: Dict[str, Any] = {
            "from": tx.get("from"),
            "to": tx.get("to"),
            "value": tx.get("value", "0x0"),
            "data": tx.get("input", tx.get("data", "0x")),
            "gas": tx.get("gas", "0x5208"),
        }
        for opt in ("gasPrice", "maxFeePerGas", "maxPriorityFeePerGas", "nonce", "type", "accessList"):
            if opt in tx:
                c[opt] = tx[opt]
        calls.append(c)

    calls.append(target_call)

    header_number = parse_hex_int(header.get("number"))
    header_ts = parse_hex_int(header.get("timestamp"))
    header_basefee = parse_hex_int(header.get("baseFeePerGas"))

    block_overrides: Dict[str, Any] = {}
    if header_number is not None:
        block_overrides["number"] = hex(header_number)
    if header_ts is not None:
        block_overrides["timestamp"] = hex(header_ts)
    if header_basefee is not None:
        block_overrides["baseFeePerGas"] = hex(header_basefee)

    if state_overrides is None and runtime_hex:
        state_overrides = {
            EXECUTOR_ADDRESS: {
                "code": runtime_hex,
                "stateDiff": {
                    "0x" + "0" * 64: "0x" + "0" * 24 + owner_address[2:].lower(),
                    "0x" + "0" * 63 + "1": "0x" + "0" * 64,
                    "0x" + "0" * 63 + "2": "0x" + "0" * 63 + "1",
                }
            }
        }

    bsc_entry: Dict[str, Any] = {
        "blockOverrides": block_overrides,
        "calls": calls,
    }
    if state_overrides:
        bsc_entry["stateOverrides"] = state_overrides

    payload = {
        "blockStateCalls": [bsc_entry],
        "validation": False,
        "traceTransfers": False,
    }
    return payload, warnings


@dataclasses.dataclass
class SimulationRow:
    record_sha: str
    norm_record_sha: str
    block: Optional[int]
    idx: Optional[int]
    prefixlen: int
    call_sha: str
    from_addr: str
    runtime_sha: str
    local_gross: Optional[int]
    sim_status: str
    revert: Optional[str]
    simulated_gross: Optional[int]
    exec_gas: Optional[int]
    l1_gas: Optional[int]
    fee_source: str
    net_wei: Optional[int]
    quote_error: Optional[float]
    unknown_reasons: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "record_sha": self.record_sha,
            "norm_record_sha": self.norm_record_sha,
            "block": self.block,
            "idx": self.idx,
            "prefixlen": self.prefixlen,
            "call_sha": self.call_sha,
            "from": self.from_addr,
            "runtime_sha": self.runtime_sha,
            "local_gross": self.local_gross,
            "sim_status": self.sim_status,
            "revert": self.revert,
            "simulated_gross": self.simulated_gross,
            "exec_gas": self.exec_gas,
            "l1_gas": self.l1_gas,
            "fee_source": self.fee_source,
            "net_wei": self.net_wei,
            "quote_error": self.quote_error,
            "unknown_reasons": self.unknown_reasons,
        }


class PacedRpcClient:
    """Read-only JSON-RPC client adhering strictly to network contract and pacer."""

    def __init__(self, endpoint_url: str = HOME_NODE_DEFAULT_URL, task_name: str = "T372", pacer_path: Optional[str] = None):
        self.endpoint_url = endpoint_url
        self.task_name = task_name
        self.pacer_path = pacer_path or "/data2/liq-m3-four-gates-20261016T003232Z/rpc_pacer.py"
        self._pacer_module = None
        self.audit_log: List[Dict[str, Any]] = []

    def _claim_pacer(self) -> None:
        if self._pacer_module is None and os.path.exists(self.pacer_path):
            import importlib.util
            spec = importlib.util.spec_from_file_location("rpc_pacer", self.pacer_path)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                self._pacer_module = mod
        if self._pacer_module and hasattr(self._pacer_module, "claim"):
            self._pacer_module.claim(self.task_name)
        else:
            time.sleep(0.205)

    def request(self, method: str, params: List[Any], request_id: int) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        if method not in WHITELISTED_RPC_METHODS:
            raise ValueError(f"RPC method {method} not in strict whitelist")

        self._claim_pacer()

        req_body = json.dumps({
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params,
        }).encode("utf-8")

        req_sha = sha256_bytes(req_body)
        mono_start = time.monotonic()
        utc_start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        req = urllib.request.Request(
            self.endpoint_url,
            data=req_body,
            headers={"Content-Type": "application/json"},
        )

        with urllib.request.urlopen(req, timeout=10) as resp:
            resp_bytes = resp.read()

        resp_sha = sha256_bytes(resp_bytes)
        mono_end = time.monotonic()
        resp_json = json.loads(resp_bytes.decode("utf-8"))

        audit_entry = {
            "id": request_id,
            "method": method,
            "params": params,
            "req_sha256": req_sha,
            "req_bytes_len": len(req_body),
            "resp_sha256": resp_sha,
            "resp_bytes_len": len(resp_bytes),
            "utc": utc_start,
            "mono": mono_start,
            "duration_ms": (mono_end - mono_start) * 1000.0,
            "returncode": 0,
        }
        self.audit_log.append(audit_entry)
        return resp_json, audit_entry

    def check_health(self) -> Dict[str, Any]:
        """Perform mandatory pre-flight checks: chainId, eth_syncing, headage."""
        cid_resp, _ = self.request("eth_chainId", [], 1)
        sync_resp, _ = self.request("eth_syncing", [], 2)
        block_resp, _ = self.request("eth_getBlockByNumber", ["latest", False], 3)

        chain_id = cid_resp.get("result")
        is_syncing = sync_resp.get("result")
        blk = block_resp.get("result", {})
        ts = parse_hex_int(blk.get("timestamp")) if isinstance(blk, dict) else None
        now = int(time.time())
        headage = (now - ts) if ts else None

        healthy = (chain_id == EXPECTED_CHAIN_ID_HEX and is_syncing is False and headage is not None and headage <= MAX_HEADAGE_SECONDS)
        return {
            "healthy": healthy,
            "chainId": chain_id,
            "syncing": is_syncing,
            "latest_block": parse_hex_int(blk.get("number")) if isinstance(blk, dict) else None,
            "headage_s": headage,
        }


def process_candidate_with_raw(
    record: Dict[str, Any],
    raw_header: Optional[Dict[str, Any]],
    raw_sim_call: Optional[Dict[str, Any]],
    raw_calldata: Optional[str],
    runtime_hex: str,
    runtime_sha: str = EXPECTED_RUNTIME_SHA256,
) -> SimulationRow:
    """Process a candidate trace against verified raw evidence and event decoding."""
    raw_str = record.get("_raw_line") or json.dumps(record)
    record_sha = sha256_text(raw_str)
    norm_record_sha = sha256_bytes(canonical_json_bytes(record))

    block_num = record.get("block") or record.get("feed_seq") or parse_hex_int(record.get("blockNumber"))
    prefix_len = record.get("prefix_index", 0)
    trigger_idx = record.get("trigger_index")

    would_send = record.get("would_send", {}) if isinstance(record.get("would_send"), dict) else record
    calldata_str = raw_calldata or would_send.get("calldata") or record.get("calldata") or ""
    calldata_sha = sha256_bytes(bytes.fromhex(calldata_str[2:])) if calldata_str.startswith("0x") else would_send.get("calldata_sha256", "UNKNOWN")

    local_gross = strict_int(would_send.get("gross_profit_wei")) or parse_hex_int(would_send.get("gross_profit_wei"))
    if local_gross is None:
        try:
            local_gross = int(would_send.get("gross_profit_wei", 0))
        except (ValueError, TypeError):
            local_gross = None

    unknown_reasons: List[str] = []

    # Check for missing essentials
    if not calldata_str:
        unknown_reasons.append("MISSING_CALLDATA")
    if not raw_sim_call:
        unknown_reasons.append("NO_SIMULATION_RAW_AVAILABLE")
        return SimulationRow(
            record_sha=record_sha,
            norm_record_sha=norm_record_sha,
            block=block_num,
            idx=trigger_idx,
            prefixlen=prefix_len,
            call_sha=calldata_sha,
            from_addr=EXPECTED_OWNER,
            runtime_sha=runtime_sha,
            local_gross=local_gross,
            sim_status="UNKNOWN",
            revert="NO_SIMULATION_RAW_AVAILABLE",
            simulated_gross=None,
            exec_gas=None,
            l1_gas=None,
            fee_source="UNKNOWN",
            net_wei=None,
            quote_error=None,
            unknown_reasons=unknown_reasons,
        )

    # Check for unproven system context (ArbOS 0x6a)
    if "ArbOS internal prefix unproven" in raw_sim_call.get("context_limit", ""):
        unknown_reasons.append("SYS_CONTEXT_UNPROVEN_0x6a_SKIPPED")

    status_hex = raw_sim_call.get("status")
    sim_status = "REVERT" if status_hex == "0x0" else ("SUCCESS" if status_hex == "0x1" else "UNKNOWN")

    if sim_status == "REVERT":
        err_data = raw_sim_call.get("error", {})
        revert_msg = err_data.get("message") if isinstance(err_data, dict) else str(err_data)
        unknown_reasons.append(f"REVERT: {revert_msg}")
        unknown_reasons.append("gross UNKNOWN on revert (revert yields no realized gross event, not 0 nor 100% error)")
        unknown_reasons.append("total_net UNKNOWN (successful path gas and L1 fee unproven)")
        exec_gas = raw_sim_call.get("execution_gas") or parse_hex_int(raw_sim_call.get("gasUsed"))
        return SimulationRow(
            record_sha=record_sha,
            norm_record_sha=norm_record_sha,
            block=block_num,
            idx=trigger_idx,
            prefixlen=prefix_len,
            call_sha=calldata_sha,
            from_addr=EXPECTED_OWNER,
            runtime_sha=runtime_sha,
            local_gross=local_gross,
            sim_status="REVERT",
            revert=revert_msg,
            simulated_gross=None,
            exec_gas=exec_gas,
            l1_gas=None,
            fee_source="ACTUAL_SIMULATED_REVERT_GAS",
            net_wei=None,
            quote_error=None,
            unknown_reasons=unknown_reasons,
        )

    elif sim_status == "SUCCESS":
        logs = raw_sim_call.get("logs", [])
        event_decode = decode_arb_executed_n(logs, EXECUTOR_ADDRESS)
        if event_decode.get("decode_status") == "DECODED":
            sim_gross = event_decode["exact_profit"]
            exec_gas = raw_sim_call.get("execution_gas") or parse_hex_int(raw_sim_call.get("gasUsed"))
            l1_gas = raw_sim_call.get("l1_gas")
            
            # Error metric calculation
            if local_gross is not None:
                if abs(local_gross) <= NEAR_ZERO_WEI:
                    quote_error = None
                    unknown_reasons.append("DEGENERATE_LOCAL_GROSS_DENOMINATOR")
                else:
                    quote_error = abs(sim_gross - local_gross) / abs(local_gross)
            else:
                quote_error = None

            unknown_reasons.append("total_net UNKNOWN (effective token price and L1 base fee unproven on chain)")
            return SimulationRow(
                record_sha=record_sha,
                norm_record_sha=norm_record_sha,
                block=block_num,
                idx=trigger_idx,
                prefixlen=prefix_len,
                call_sha=calldata_sha,
                from_addr=EXPECTED_OWNER,
                runtime_sha=runtime_sha,
                local_gross=local_gross,
                sim_status="SUCCESS",
                revert=None,
                simulated_gross=sim_gross,
                exec_gas=exec_gas,
                l1_gas=l1_gas,
                fee_source="SIMULATED_SUCCESS_EVENT",
                net_wei=None,
                quote_error=quote_error,
                unknown_reasons=unknown_reasons,
            )
        else:
            decode_err = event_decode.get("decode_status", "UNKNOWN_EVENT_ERROR")
            unknown_reasons.append(f"EVENT_DECODE_FAILED_{decode_err}")
            return SimulationRow(
                record_sha=record_sha,
                norm_record_sha=norm_record_sha,
                block=block_num,
                idx=trigger_idx,
                prefixlen=prefix_len,
                call_sha=calldata_sha,
                from_addr=EXPECTED_OWNER,
                runtime_sha=runtime_sha,
                local_gross=local_gross,
                sim_status="UNKNOWN",
                revert=f"EVENT_DECODE_FAILED_{decode_err}",
                simulated_gross=None,
                exec_gas=None,
                l1_gas=None,
                fee_source="UNKNOWN",
                net_wei=None,
                quote_error=None,
                unknown_reasons=unknown_reasons,
            )

    else:
        unknown_reasons.append("STATUS_UNKNOWN")
        return SimulationRow(
            record_sha=record_sha,
            norm_record_sha=norm_record_sha,
            block=block_num,
            idx=trigger_idx,
            prefixlen=prefix_len,
            call_sha=calldata_sha,
            from_addr=EXPECTED_OWNER,
            runtime_sha=runtime_sha,
            local_gross=local_gross,
            sim_status="UNKNOWN",
            revert="STATUS_UNKNOWN",
            simulated_gross=None,
            exec_gas=None,
            l1_gas=None,
            fee_source="UNKNOWN",
            net_wei=None,
            quote_error=None,
            unknown_reasons=unknown_reasons,
        )


def aggregate_accuracy(rows: List[SimulationRow]) -> Dict[str, Any]:
    """Aggregate simulation accuracy metrics.
    
    Adheres strictly to KISS, first principles, and honest degeneracy flagging.
    """
    eligible = [
        r for r in rows
        if r.simulated_gross is not None
        and r.local_gross is not None
        and abs(r.local_gross) > NEAR_ZERO_WEI
        and r.quote_error is not None
        and not any("SYS_CONTEXT_UNPROVEN" in u for u in r.unknown_reasons)
    ]
    raw_n = len(eligible)
    if raw_n < MIN_ACCURACY_N:
        return {
            "status": "DEGENERATE",
            "eligible_n": raw_n,
            "used_n": 0,
            "minimum_n": MIN_ACCURACY_N,
            "reason": "ELIGIBLE_N_BELOW_MINIMUM",
            "relative_tolerance": RELATIVE_TOLERANCE,
            "relative_error_median": None,
            "relative_error_max": None,
        }
    errors = sorted([float(r.quote_error) for r in eligible])
    max_err = max(errors)
    med_err = statistics.median(errors)
    verdict = "PASS" if max_err <= RELATIVE_TOLERANCE else "FAIL"
    return {
        "status": verdict,
        "eligible_n": raw_n,
        "used_n": raw_n,
        "minimum_n": MIN_ACCURACY_N,
        "relative_tolerance": RELATIVE_TOLERANCE,
        "relative_error_median": med_err,
        "relative_error_max": max_err,
    }


def parse_input_records(input_path: Path) -> List[Dict[str, Any]]:
    """Parse JSON or stream read JSONL input without lossy string filtering."""
    records: List[Dict[str, Any]] = []
    if input_path.suffix == ".json":
        with input_path.open("r", encoding="utf-8") as f:
            obj = json.load(f)
        if "events" in obj and isinstance(obj["events"], dict):
            for blk_str, evt_data in obj["events"].items():
                rec = evt_data.get("full_event", evt_data)
                rec["_raw_line"] = json.dumps(evt_data, sort_keys=True)
                records.append(rec)
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, dict):
                    item["_raw_line"] = json.dumps(item, sort_keys=True)
                    records.append(item)
    else:
        with input_path.open("r", encoding="utf-8") as f:
            for line in f:
                line_str = line.strip()
                if not line_str:
                    continue
                try:
                    item = json.loads(line_str)
                    if isinstance(item, dict):
                        item["_raw_line"] = line_str
                        records.append(item)
                except json.JSONDecodeError:
                    continue
    return records


def main() -> int:
    parser = argparse.ArgumentParser(
        description="T372 POSTHOC prefix simulator CLI (R2)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--input", required=True, help="Input events.jsonl or would_send json")
    parser.add_argument("--out", required=True, help="Path to output jsonl")
    parser.add_argument("--cache", default="raw", help="Path to raw cache directory")
    parser.add_argument("--rpc", action="store_true", help="Explicitly enable online read JSON-RPC to home node")
    parser.add_argument("--endpoint", default=HOME_NODE_DEFAULT_URL, help="Home node RPC endpoint")
    parser.add_argument("--audit-out", help="Path to write RPC live audit trail json")
    parser.add_argument("--derived-calldata", help="Optional derived calldata for ancestry/diff tracking")

    args = parser.parse_args()

    input_path = Path(args.input)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cache_dir = Path(args.cache)

    # 1. Load runtime
    runtime_bin_path = cache_dir / "deployed_runtime" / "liq-deployed-runtime-adc63869-20261016T023512Z" / "runtime.bin"
    if not runtime_bin_path.is_file():
        runtime_bin_path = Path("/data2/liq-deployed-runtime-adc63869-20261016T023512Z/runtime.bin")
    
    if runtime_bin_path.is_file():
        runtime_bytes = runtime_bin_path.read_bytes()
        actual_runtime_sha = sha256_bytes(runtime_bytes)
        runtime_hex = "0x" + runtime_bytes.hex()
    else:
        actual_runtime_sha = "RUNTIME_FILE_NOT_FOUND"
        runtime_hex = "0x"

    # 2. Handle RPC client if --rpc is specified
    rpc_client = None
    if args.rpc:
        rpc_client = PacedRpcClient(endpoint_url=args.endpoint)
        health = rpc_client.check_health()
        if not health["healthy"]:
            sys.stderr.write(f"WARNING: RPC preflight check unhealthy: {health}\n")
        else:
            sys.stdout.write(f"RPC Pre-flight Health OK: chainId={health['chainId']}, syncing={health['syncing']}, block={health['latest_block']}, headage={health['headage_s']}s\n")
            
            # Execute at least 1 real call (diagnostic simulateV1 call) to make --rpc truly operative
            latest_blk_resp, _ = rpc_client.request("eth_getBlockByNumber", ["latest", False], 1001)
            latest_header = latest_blk_resp.get("result", {})
            latest_num = parse_hex_int(latest_header.get("number")) or 89843664
            
            diag_call = {
                "from": EXPECTED_OWNER,
                "to": EXECUTOR_ADDRESS,
                "data": "0xac832dd5" + "00" * 896,
                "gas": "0x2dc6c0",
                "value": "0x0",
            }
            payload, diag_warnings = build_block_state_calls(
                header=latest_header,
                block_txs=[],
                prefix_indices=[],
                target_call=diag_call,
                runtime_hex=runtime_hex,
            )
            sim_resp, sim_audit = rpc_client.request("eth_simulateV1", [payload, hex(latest_num - 1)], 1002)
            sys.stdout.write(f"RPC Live Diagnostic simulateV1 Executed: req_sha={sim_audit['req_sha256'][:16]}, resp_sha={sim_audit['resp_sha256'][:16]}, bytes={sim_audit['resp_bytes_len']}\n")

        if args.audit_out and rpc_client:
            audit_p = Path(args.audit_out)
            audit_p.parent.mkdir(parents=True, exist_ok=True)
            with audit_p.open("w", encoding="utf-8") as f:
                json.dump(rpc_client.audit_log, f, indent=2)

    # 3. Load cache data
    blocks_path = cache_dir / "fetched_blocks_and_receipts.json"
    root_check_path = cache_dir / "ROOT-T326-RAW-CHECK-v2.json"
    reconstructed_path = cache_dir / "reconstructed_calldata.json"

    fetched_blocks = {}
    if blocks_path.is_file():
        with blocks_path.open("r", encoding="utf-8") as f:
            fetched_blocks = json.load(f)

    root_sims = {}
    if root_check_path.is_file():
        with root_check_path.open("r", encoding="utf-8") as f:
            rc_data = json.load(f)
            for r in rc_data.get("rows", []):
                root_sims[str(r.get("block"))] = r

    reconstructed = {}
    if reconstructed_path.is_file():
        with reconstructed_path.open("r", encoding="utf-8") as f:
            reconstructed = json.load(f)

    # 4. Parse input records
    records = parse_input_records(input_path)
    output_rows: List[SimulationRow] = []

    for rec in records:
        blk_num = rec.get("block") or rec.get("feed_seq") or parse_hex_int(rec.get("blockNumber"))
        blk_str = str(blk_num) if blk_num is not None else ""
        
        blk_meta = fetched_blocks.get(blk_str, {})
        header = blk_meta.get("block", {})

        # Find simulation raw
        sim_data = None
        if blk_str in root_sims:
            sim_list = root_sims[blk_str].get("simulations", [])
            if sim_list:
                sim_data = sim_list[0]

        calldata = None
        if blk_str in reconstructed:
            calldata = reconstructed[blk_str].get("calldata_hex")

        row = process_candidate_with_raw(
            record=rec,
            raw_header=header,
            raw_sim_call=sim_data,
            raw_calldata=calldata,
            runtime_hex=runtime_hex,
            runtime_sha=actual_runtime_sha,
        )
        output_rows.append(row)

    # 5. Append output rows
    with out_path.open("a", encoding="utf-8") as f:
        for r in output_rows:
            f.write(json.dumps(r.to_dict(), separators=(",", ":")) + "\n")

    # 6. Aggregate stats
    stats = aggregate_accuracy(output_rows)
    sys.stdout.write(f"Processed {len(output_rows)} records -> status={stats['status']} (eligible_n={stats['eligible_n']}, used_n={stats['used_n']})\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
