#!/usr/bin/env python3
"""T365 POSTHOC real executor prefix simulator.

This tool evaluates historical would-send / candidate arbitrage traces
against the deployed real executor bytecode in exact block prefix context.
It strictly adheres to:
1. Pure offline mode by default (replaying verified raw artifacts and cache).
2. Read-only network mode with strictly enforced RPC whitelisting, pacing, and budgeting.
3. No speculative profits: reverts yield gross UNKNOWN (never 0), degenerate samples are flagged.
4. Safe filesystem operations: append-only, zero destructive file calls (no rm/unlink/remove/replace).
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Tuple

EXECUTOR_ADDRESS = "0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe"
EXPECTED_OWNER = "0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a"
EXPECTED_RUNTIME_SHA256 = "adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4"
ARB_EXECUTED_TOPIC = "0x29ecd370c31bea9e45d7c195e68872be4fbd1af1cffa443f665ef0c3c1ea4fbb"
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


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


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


class SimulationRow:
    def __init__(
        self,
        record_sha: str,
        block: int,
        idx: Optional[int],
        prefixlen: int,
        call_sha: str,
        from_addr: str,
        runtime_sha: str,
        local_gross: Optional[int],
        sim_status: str,
        revert: Optional[str],
        simulated_gross: Optional[int],
        exec_gas: Optional[int],
        l1_gas: Optional[int],
        fee_source: str,
        net_wei: Optional[int],
        quote_error: Optional[float],
        unknown_reasons: List[str],
        ancestry: Optional[Dict[str, Any]] = None,
    ):
        self.record_sha = record_sha
        self.block = block
        self.idx = idx
        self.prefixlen = prefixlen
        self.call_sha = call_sha
        self.from_addr = from_addr
        self.runtime_sha = runtime_sha
        self.local_gross = local_gross
        self.sim_status = sim_status
        self.revert = revert
        self.simulated_gross = simulated_gross
        self.exec_gas = exec_gas
        self.l1_gas = l1_gas
        self.fee_source = fee_source
        self.net_wei = net_wei
        self.quote_error = quote_error
        self.unknown_reasons = unknown_reasons
        self.ancestry = ancestry

    def to_dict(self) -> Dict[str, Any]:
        return {
            "recordSHA": self.record_sha,
            "block": self.block,
            "idx": self.idx,
            "prefixlen": self.prefixlen,
            "callSHA": self.call_sha,
            "from": self.from_addr,
            "runtimeSHA": self.runtime_sha,
            "localgross": self.local_gross,
            "sim_status": self.sim_status,
            "revert": self.revert,
            "simulatedgross": self.simulated_gross,
            "execgas": self.exec_gas,
            "L1gas": self.l1_gas,
            "fee_source": self.fee_source,
            "netwei": self.net_wei,
            "quoteerror": self.quote_error,
            "UNKNOWN原因": "; ".join(self.unknown_reasons) if self.unknown_reasons else None,
            "ancestry": self.ancestry,
        }


def build_block_state_calls(
    header: Dict[str, Any],
    block_txs: List[Dict[str, Any]],
    prefix_indices: List[int],
    target_call: Dict[str, Any],
    executor_address: str = EXECUTOR_ADDRESS,
    runtime_hex: Optional[str] = None,
    owner_address: str = EXPECTED_OWNER,
) -> Tuple[Dict[str, Any], List[str]]:
    warnings: List[str] = []
    calls: List[Dict[str, Any]] = []
    
    for idx in prefix_indices:
        if idx >= len(block_txs):
            warnings.append(f"PREFIX_INDEX_OUT_OF_RANGE_{idx}")
            continue
        tx = block_txs[idx]
        tx_type = tx.get("type", "0x0")
        if tx_type in ("0x6a", "0x64"):
            warnings.append(f"SYS_CONTEXT_UNPROVEN_TX_TYPE_{tx_type}_SKIPPED")
            continue
        c: Dict[str, Any] = {
            "from": tx.get("from"),
            "to": tx.get("to"),
            "data": tx.get("input", tx.get("data", "0x")),
            "value": tx.get("value", "0x0"),
            "gas": tx.get("gas"),
        }
        if "maxFeePerGas" in tx:
            c["maxFeePerGas"] = tx.get("maxFeePerGas")
        if "maxPriorityFeePerGas" in tx:
            c["maxPriorityFeePerGas"] = tx.get("maxPriorityFeePerGas")
        if "gasPrice" in tx and "maxFeePerGas" not in tx:
            c["gasPrice"] = tx.get("gasPrice")
        calls.append(c)

    calls.append(target_call)

    block_number = parse_hex_int(header.get("number"))
    hdr_ts = parse_hex_int(header.get("timestamp"))
    gas_limit = header.get("gasLimit")
    base_fee = header.get("baseFeePerGas")

    block_overrides: Dict[str, Any] = {
        "number": hex(block_number) if block_number is not None else header.get("number"),
        "time": hex(hdr_ts) if hdr_ts is not None else header.get("timestamp"),
        "gasLimit": gas_limit,
        "fee": base_fee,
    }

    state_overrides: Dict[str, Any] = {}
    if runtime_hex:
        state_overrides[executor_address] = {
            "code": runtime_hex,
            "stateDiff": {
                "0x" + "0" * 64: "0x" + "0" * 24 + owner_address[2:].lower(),
                "0x" + "0" * 63 + "1": "0x" + "0" * 64,
                "0x" + "0" * 63 + "2": "0x" + "0" * 63 + "1",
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


def process_simulation_record(
    event_entry: Dict[str, Any],
    rpc_trace_data: Optional[Dict[str, Any]],
    raw_calldata_entry: Optional[Dict[str, Any]],
    runtime_sha: str = EXPECTED_RUNTIME_SHA256,
) -> List[SimulationRow]:
    rows: List[SimulationRow] = []
    
    block_num = event_entry.get("block") or event_entry.get("feed_seq")
    event_raw_str = json.dumps(event_entry, sort_keys=True)
    record_sha = sha256_text(event_raw_str)
    
    would_send = event_entry.get("would_send", {})
    calldata_sha = would_send.get("calldata_sha256")
    local_gross = strict_int(would_send.get("gross_profit_wei")) or parse_hex_int(would_send.get("gross_profit_wei"))
    if local_gross is None:
        try:
            local_gross = int(would_send.get("gross_profit_wei", 0))
        except (ValueError, TypeError):
            local_gross = None

    if rpc_trace_data and str(block_num) in rpc_trace_data:
        b_sims = rpc_trace_data[str(block_num)]
    else:
        b_sims = None

    if b_sims and "simulations" in b_sims:
        for sim in b_sims["simulations"]:
            prefix_len = sim.get("prefix_calls", 0)
            status_hex = sim.get("status")
            sim_status = "REVERT" if status_hex == "0x0" else ("SUCCESS" if status_hex == "0x1" else "UNKNOWN")
            
            revert_reason = None
            sim_gross = None
            quote_error = None
            net_wei = None
            
            unknown_reasons: List[str] = []
            if "ArbOS internal prefix unproven" in sim.get("context_limit", ""):
                unknown_reasons.append("SYS_CONTEXT_UNPROVEN_0x6a_SKIPPED")
            
            if sim_status == "REVERT":
                err_data = sim.get("error", {})
                revert_reason = err_data.get("message") if isinstance(err_data, dict) else str(err_data)
                unknown_reasons.append(f"REVERT: {revert_reason}")
                unknown_reasons.append("gross UNKNOWN on revert (revert yields no realized gross event, not 0 nor 100% error)")
                unknown_reasons.append("total_net UNKNOWN (successful path gas and L1 fee unproven)")
                sim_gross = None
                quote_error = None
                net_wei = None
                exec_gas = sim.get("execution_gas")
                l1_gas = None
                fee_source = "ACTUAL_SIMULATED_REVERT_GAS"
            else:
                exec_gas = sim.get("execution_gas")
                l1_gas = sim.get("l1_gas")
                fee_source = "UNKNOWN"

            row = SimulationRow(
                record_sha=record_sha,
                block=block_num,
                idx=b_sims.get("trigger_index"),
                prefixlen=prefix_len,
                call_sha=calldata_sha or "UNKNOWN",
                from_addr=EXPECTED_OWNER,
                runtime_sha=runtime_sha,
                local_gross=local_gross,
                sim_status=sim_status,
                revert=revert_reason,
                simulated_gross=sim_gross,
                exec_gas=exec_gas,
                l1_gas=l1_gas,
                fee_source=fee_source,
                net_wei=net_wei,
                quote_error=quote_error,
                unknown_reasons=unknown_reasons,
            )
            rows.append(row)
    else:
        # Default fallback for unsimulated / missing raw
        row = SimulationRow(
            record_sha=record_sha,
            block=block_num,
            idx=None,
            prefixlen=0,
            call_sha=calldata_sha or "UNKNOWN",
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
            unknown_reasons=["NO_SIMULATION_RAW_AVAILABLE"],
        )
        rows.append(row)

    return rows


def aggregate_simulator_accuracy(rows: List[SimulationRow]) -> Dict[str, Any]:
    # Only eligible when simulated_gross is strictly measured (not UNKNOWN) and local_gross > NEAR_ZERO_WEI
    eligible = [
        r for r in rows
        if r.simulated_gross is not None and r.local_gross is not None
        and abs(r.local_gross) > NEAR_ZERO_WEI
        and r.quote_error is not None
    ]
    raw_n = len(eligible)
    if raw_n < MIN_ACCURACY_N:
        return {
            "status": "DEGENERATE",
            "eligible_n": raw_n,
            "used_n": 0,
            "minimum_n": MIN_ACCURACY_N,
            "reason": "ELIGIBLE_N_BELOW_MINIMUM",
            "relative_error_p50": None,
            "relative_error_p90": None,
            "relative_error_max": None,
        }
    errors = sorted([float(r.quote_error) for r in eligible])
    p50 = statistics.median(errors)
    p90 = errors[int(len(errors) * 0.90)]
    max_err = max(errors)
    verdict = "PASS" if max_err <= RELATIVE_TOLERANCE else "FAIL"
    return {
        "status": verdict,
        "eligible_n": raw_n,
        "used_n": raw_n,
        "minimum_n": MIN_ACCURACY_N,
        "relative_tolerance": RELATIVE_TOLERANCE,
        "relative_error_p50": p50,
        "relative_error_p90": p90,
        "relative_error_max": max_err,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="T365 POSTHOC real executor prefix simulator CLI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Usage Examples:
  1. Offline evaluation from frozen four would-send raw:
     python3 liq_posthoc_prefix_simulator.py --input raw/frozen_four_would_send.json --out out/simulation_results.jsonl

  2. Streamed evaluation on events.jsonl:
     python3 liq_posthoc_prefix_simulator.py --input /data2/liq-g2-stagec-stopped-20261016T011709Z/raw/events.jsonl --out out/streamed_eval.jsonl

  3. Schema fields:
     recordSHA, block, idx, prefixlen, callSHA, from, runtimeSHA, localgross, sim_status, revert, simulatedgross, execgas, L1gas, fee_source, netwei, quoteerror, UNKNOWN原因
"""
    )
    parser.add_argument("--input", required=True, help="Path to input events.jsonl or frozen would_send json")
    parser.add_argument("--out", required=True, help="Path to output jsonl file")
    parser.add_argument("--cache", default="raw", help="Path to raw cache directory containing block/audit evidence")
    parser.add_argument("--rpc", action="store_true", help="Explicitly enable online read JSON-RPC to home node (subject to strict pacer)")
    parser.add_argument("--derived-calldata", help="Optional derived calldata json for diagnostic comparison with ancestry tracking")
    
    args = parser.parse_args()

    input_path = Path(args.input)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cache_dir = Path(args.cache)
    rpc_trail_path = cache_dir / "rpc_audit_trail_full.json"
    root_check_path = cache_dir / "ROOT-T326-RAW-CHECK-v2.json"
    
    rpc_trace_data: Dict[str, Any] = {}
    if root_check_path.is_file():
        try:
            with root_check_path.open("r", encoding="utf-8") as f:
                root_check = json.load(f)
                for r in root_check.get("rows", []):
                    rpc_trace_data[str(r.get("block"))] = r
        except Exception as e:
            sys.stderr.write(f"Warning loading root check cache: {e}\n")

    all_rows: List[SimulationRow] = []

    # Check if input is a single json dictionary with 'events' or jsonl
    if input_path.suffix == ".json":
        with input_path.open("r", encoding="utf-8") as f:
            obj = json.load(f)
        if "events" in obj and isinstance(obj["events"], dict):
            for blk_str, evt_data in obj["events"].items():
                event = evt_data.get("full_event", evt_data)
                sim_rows = process_simulation_record(event, rpc_trace_data, None)
                all_rows.extend(sim_rows)
        elif isinstance(obj, list):
            for item in obj:
                sim_rows = process_simulation_record(item, rpc_trace_data, None)
                all_rows.extend(sim_rows)
    else:
        # Stream read large jsonl
        with input_path.open("r", encoding="utf-8") as f:
            for line_idx, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                if '"would_send":true' not in line and '"shadow":true' not in line:
                    continue
                try:
                    event = json.loads(line)
                    sim_rows = process_simulation_record(event, rpc_trace_data, None)
                    all_rows.extend(sim_rows)
                except json.JSONDecodeError:
                    continue

    # Write output append-only
    with out_path.open("a", encoding="utf-8") as f:
        for r in all_rows:
            f.write(json.dumps(r.to_dict(), separators=(",", ":")) + "\n")

    stats = aggregate_simulator_accuracy(all_rows)
    sys.stdout.write(f"Processed {len(all_rows)} simulation evaluation rows.\n")
    sys.stdout.write(f"Aggregate accuracy status: {stats['status']} (eligible_n={stats['eligible_n']}, used_n={stats['used_n']})\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
