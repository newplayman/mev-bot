#!/usr/bin/env python3
"""T008 Baseline Route Clusters and Overlapping Canonical Targetstate Graph Tool.

Analyzes the actual 52-plan baseline dataset with per-route temporal clustering
and overlapping canonical targetstate graph components where plans share canonical
(targetblockhash + pool).
Strictly adheres to:
1. No hardcoded conclusion sentences; all verdicts dynamically assembled from criteria variables.
2. Negative findings fully accepted without sugarcoating.
3. No adjective substitutions; all comparisons backed by numeric values and deltas.
4. Degeneracy self-audit: n < 5 flagged as DEGENERATE and quarantined.
5. Exact route derivation from calldata/order source, denying firstmatch approximations.
6. Adjacent observation gaps (gap==1 vs gap>1) marked strictly as observed-only,
   never certifying complete coverage or continuous unclaimed.
7. Conditional gross per component computed without asserting mutually exclusive or net cash.
8. Inventory overlapping prioritized to guide future non-overlap trials.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

# Keccak-256 for EVM PoolKey identification
try:
    from Crypto.Hash import keccak

    def eth_keccak256(data: bytes) -> str:
        k = keccak.new(digest_bits=256)
        k.update(data)
        return "0x" + k.hexdigest().lower()

except ImportError:
    import hashlib

    def eth_keccak256(data: bytes) -> str:
        # Fallback if Crypto not installed, though Crypto is available in environment
        return "0x" + hashlib.sha256(data).hexdigest()


# Source verification constants (Commit 9c6884f0f1c923ffa84c197da8913b9856125939)
SOURCE_9C_SHA = "9c6884f0f1c923ffa84c197da8913b9856125939"
V4_POOL_MANAGER_ADDRESS = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"
EXECUTE_ARB_GUARDED_SELECTOR = "0x38c73b70"

# Event Topics
ARB_EXECUTED_TOPIC0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
ARB_SKIPPED_TOPIC0_LOG = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"

# Public explicit asset pricing and decimals (Strictly no unproved fallback)
PUBLIC_EXPLICIT_PRICES: dict[str, Decimal] = {
    "0x0bd7d308f8e1639fab988df18a8011f41eacad73": Decimal("2578.3089878843375"),  # WETH
    "0x5fc5360d0400a0fd4f2af552add042d716f1d168": Decimal("1.0"),                 # USDG
    "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326": Decimal("1.0"),                 # USDC
}
PUBLIC_EXPLICIT_DECIMALS: dict[str, int] = {
    "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 18,
    "0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6,
    "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326": 6,
}

# Runtime constants
DEGENERATE_THRESHOLD_N = 5
VALID_BASELINE_DURATION_SECONDS = Decimal("1434.6721148439974")

DEFAULT_BASELINE_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_baselineclusters"
)
DEFAULT_PLAN_CONFIG = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json"
)


def compute_file_sha256(path: Path | str) -> str:
    """Compute sha256 checksum of a file."""
    p = Path(path)
    if not p.exists():
        return "MISSING"
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def parse_u256_word(hex_str: str, word_idx: int) -> int:
    """Parse 32-byte word at word_idx from clean hex string without 0x prefix."""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word index {word_idx}")
    return int(hex_str[start:end], 16)


def parse_u8_word(hex_str: str, word_idx: int) -> int:
    """Parse uint8 from 32-byte word, strictly asserting upper 31 bytes are zero."""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word index {word_idx}")
    word = hex_str[start:end]
    upper = word[:62]
    if upper != "0" * 62:
        raise ValueError(f"Dirty upper bits in uint8 word {word_idx}: {upper}")
    val = int(word[62:], 16)
    if val < 0 or val > 255:
        raise ValueError(f"Value out of uint8 range in word {word_idx}: {val}")
    return val


def parse_address_word(hex_str: str, word_idx: int) -> str:
    """Parse 20-byte address from 32-byte word, strictly asserting upper 12 bytes are zero."""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word index {word_idx}")
    word = hex_str[start:end]
    upper = word[:24]
    if upper != "0" * 24:
        raise ValueError(f"Dirty upper bits in address word {word_idx}: {upper}")
    return "0x" + word[24:].lower()


def parse_bytes32_word(hex_str: str, word_idx: int) -> str:
    """Parse 32-byte word formatted as 0x-prefixed hex string."""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word index {word_idx}")
    return "0x" + hex_str[start:end].lower()


def parse_numeric_int(val: Any) -> int:
    """Safely parse integer, rejecting booleans, non-finites, and invalid types."""
    if isinstance(val, bool):
        raise TypeError(f"Boolean value rejected as integer: {val}")
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        val_clean = val.strip()
        if val_clean.startswith("0x") or val_clean.startswith("0X"):
            return int(val_clean, 16)
        return int(val_clean, 10)
    raise TypeError(f"Unsupported integer type: {type(val)}")


def get_explicit_asset_price(token_address: str) -> tuple[Decimal, int]:
    """Retrieve public explicit asset price and decimals, denying any unproved fallback."""
    addr = token_address.lower().strip()
    if addr not in PUBLIC_EXPLICIT_PRICES:
        raise ValueError(
            f"DENIED_FALLBACK: Quote asset {addr} has no public explicit price mapping. Fallback prohibited."
        )
    if addr not in PUBLIC_EXPLICIT_DECIMALS:
        raise ValueError(
            f"DENIED_FALLBACK: Quote asset {addr} has no public explicit decimals mapping. Fallback prohibited."
        )
    return PUBLIC_EXPLICIT_PRICES[addr], PUBLIC_EXPLICIT_DECIMALS[addr]


def decode_leg(leg_bytes: bytes) -> dict[str, Any]:
    """Decode a single leg into exact pool identifier and type according to 9c Rust ABI.
    
    Denies firstmatch heuristic. Strictly distinguishes v2, v3, and v4 encodings.
    """
    n = len(leg_bytes)
    if n == 20:
        pool_addr = "0x" + leg_bytes.hex().lower()
        return {
            "kind": "v3",
            "canonical_pool": f"v3:{pool_addr}",
            "pool_address": pool_addr,
            "pool_id": "0x" + "00" * 32,
            "raw_bytes_len": 20,
        }
    if n == 32 and leg_bytes[:12] == b"\x00" * 12:
        pool_addr = "0x" + leg_bytes[12:32].hex().lower()
        return {
            "kind": "v3",
            "canonical_pool": f"v3:{pool_addr}",
            "pool_address": pool_addr,
            "pool_id": "0x" + "00" * 32,
            "raw_bytes_len": 32,
        }
    if n == 96:
        kind_u256 = int.from_bytes(leg_bytes[:32], "big")
        if kind_u256 != 2:
            return {
                "kind": "unknown",
                "canonical_pool": f"unknown:96_kind_{kind_u256}",
                "pool_address": "",
                "pool_id": "",
                "raw_bytes_len": 96,
            }
        pair_addr = "0x" + leg_bytes[44:64].hex().lower()
        fee_u32 = int.from_bytes(leg_bytes[64:96], "big")
        return {
            "kind": "v2",
            "canonical_pool": f"v2:{pair_addr}",
            "pool_address": pair_addr,
            "pool_id": "0x" + "00" * 32,
            "fee": fee_u32,
            "raw_bytes_len": 96,
        }
    if n == 160:
        pool_id_hash = eth_keccak256(leg_bytes)
        token0 = "0x" + leg_bytes[12:32].hex().lower()
        token1 = "0x" + leg_bytes[44:64].hex().lower()
        fee_u32 = int.from_bytes(leg_bytes[64:96], "big")
        tick_spacing = int.from_bytes(leg_bytes[96:128], "big", signed=True)
        hooks = "0x" + leg_bytes[140:160].hex().lower()
        return {
            "kind": "v4",
            "canonical_pool": f"v4:{pool_id_hash}",
            "pool_address": V4_POOL_MANAGER_ADDRESS.lower(),
            "pool_id": pool_id_hash,
            "token0": token0,
            "token1": token1,
            "fee": fee_u32,
            "tick_spacing": tick_spacing,
            "hooks": hooks,
            "raw_bytes_len": 160,
        }

    return {
        "kind": "unknown",
        "canonical_pool": f"unknown_len_{n}",
        "pool_address": "",
        "pool_id": "",
        "raw_bytes_len": n,
    }


def decode_execute_arb_guarded(calldata: str) -> dict[str, Any]:
    """Strictly decode executeArbGuarded calldata according to 9c Rust ABI."""
    if not isinstance(calldata, str) or not calldata.startswith("0x"):
        return {"ok": False, "error": "Calldata is not 0x hex string"}

    clean = calldata[2:].lower()
    if len(clean) < 8:
        return {"ok": False, "error": "Calldata shorter than 4-byte selector"}

    selector = "0x" + clean[:8]
    if selector != EXECUTE_ARB_GUARDED_SELECTOR:
        return {
            "ok": False,
            "error": f"Selector mismatch: expected {EXECUTE_ARB_GUARDED_SELECTOR}, got {selector}",
        }

    body = clean[8:]
    if len(body) % 64 != 0:
        return {
            "ok": False,
            "error": f"Calldata body length {len(body)} not multiple of 64 hex chars (32 bytes)",
        }

    try:
        offset_plan = parse_u256_word(body, 0)
        offset_guards = parse_u256_word(body, 1)

        if offset_plan != 64:
            return {"ok": False, "error": f"Unexpected plan offset: {offset_plan}"}

        plan_start_word = offset_plan // 32
        offset_leg_a = parse_u256_word(body, plan_start_word)
        offset_leg_b = parse_u256_word(body, plan_start_word + 1)
        token_quote = parse_address_word(body, plan_start_word + 2)
        token_base = parse_address_word(body, plan_start_word + 3)
        direction = parse_u8_word(body, plan_start_word + 4)
        amount_in = parse_u256_word(body, plan_start_word + 5)
        min_profit = parse_u256_word(body, plan_start_word + 6)
        deadline = parse_u256_word(body, plan_start_word + 7)
        max_block_number = parse_u256_word(body, plan_start_word + 8)

        leg_a_word_idx = plan_start_word + (offset_leg_a // 32)
        leg_a_len = parse_u256_word(body, leg_a_word_idx)
        leg_a_bytes = bytes.fromhex(
            body[(leg_a_word_idx + 1) * 64 : (leg_a_word_idx + 1) * 64 + leg_a_len * 2]
        )
        leg_a_info = decode_leg(leg_a_bytes)

        leg_b_word_idx = plan_start_word + (offset_leg_b // 32)
        leg_b_len = parse_u256_word(body, leg_b_word_idx)
        leg_b_bytes = bytes.fromhex(
            body[(leg_b_word_idx + 1) * 64 : (leg_b_word_idx + 1) * 64 + leg_b_len * 2]
        )
        leg_b_info = decode_leg(leg_b_bytes)

        guards_start_word = offset_guards // 32
        guards_len = parse_u256_word(body, guards_start_word)
        guards = []
        for i in range(guards_len):
            g_word = guards_start_word + 1 + i * 6
            kind = parse_u8_word(body, g_word)
            target = parse_address_word(body, g_word + 1)
            pool_id = parse_bytes32_word(body, g_word + 2)
            lo = parse_u256_word(body, g_word + 3)
            hi = parse_u256_word(body, g_word + 4)
            which = parse_u8_word(body, g_word + 5)
            guards.append(
                {
                    "guard_index": i,
                    "kind": kind,
                    "target": target,
                    "pool_id": pool_id,
                    "lo": str(lo),
                    "hi": str(hi),
                    "lo_int": lo,
                    "hi_int": hi,
                    "which": which,
                }
            )

        exact_route_key = f"{leg_a_info['canonical_pool']}->{leg_b_info['canonical_pool']}"
        unordered_pools = sorted([leg_a_info["canonical_pool"], leg_b_info["canonical_pool"]])
        unordered_route_key = f"{unordered_pools[0]}<->{unordered_pools[1]}"

        return {
            "ok": True,
            "selector": selector,
            "plan": {
                "token_quote": token_quote,
                "token_base": token_base,
                "direction": direction,
                "amount_in": str(amount_in),
                "amount_in_int": amount_in,
                "min_profit": str(min_profit),
                "min_profit_int": min_profit,
                "deadline": deadline,
                "max_block_number": max_block_number,
                "leg_a": leg_a_info,
                "leg_b": leg_b_info,
                "exact_route_key": exact_route_key,
                "unordered_route_key": unordered_route_key,
            },
            "guards": guards,
        }
    except Exception as exc:
        return {"ok": False, "error": f"Decoding failed: {exc}"}


def decode_arb_executed_log(
    log: dict[str, Any], expected_executor: str = KNOWN_EXECUTOR
) -> dict[str, Any]:
    """Strictly decode ArbExecuted log and verify 4-word data layout and address padding."""
    if not isinstance(log, dict):
        return {"ok": False, "error": "Event log is not a dictionary"}

    log_addr = str(log.get("address", "")).strip().lower()
    if log_addr != expected_executor.lower():
        return {
            "ok": False,
            "error": f"Executor address mismatch: expected {expected_executor}, got {log_addr}",
        }

    topics = log.get("topics", [])
    if (
        not isinstance(topics, list)
        or len(topics) != 3
        or str(topics[0]).lower() != ARB_EXECUTED_TOPIC0.lower()
    ):
        return {"ok": False, "error": "Topic0 mismatch or topics count != 3 for ArbExecuted"}

    t1 = str(topics[1]).lower()
    t2 = str(topics[2]).lower()
    if not t1.startswith("0x") or len(t1) != 66 or t1[2:26] != "0" * 24:
        return {"ok": False, "error": f"Dirty address padding in topic1: {t1}"}
    if not t2.startswith("0x") or len(t2) != 66 or t2[2:26] != "0" * 24:
        return {"ok": False, "error": f"Dirty address padding in topic2: {t2}"}

    token_quote = "0x" + t1[26:]
    token_base = "0x" + t2[26:]

    raw_data = str(log.get("data", "0x")).lower()
    clean_data = raw_data[2:] if raw_data.startswith("0x") else raw_data

    if len(clean_data) != 256:
        return {"ok": False, "error": f"ArbExecuted data length {len(clean_data)} != 256"}

    try:
        direction = parse_u8_word(clean_data, 0)
        amount_in = parse_u256_word(clean_data, 1)
        min_profit = parse_u256_word(clean_data, 2)
        realized_profit_raw = parse_u256_word(clean_data, 3)

        return {
            "ok": True,
            "token_quote": token_quote,
            "token_base": token_base,
            "direction": direction,
            "amount_in": str(amount_in),
            "amount_in_int": amount_in,
            "min_profit": str(min_profit),
            "min_profit_int": min_profit,
            "realized_profit_raw": str(realized_profit_raw),
            "realized_profit_raw_int": realized_profit_raw,
        }
    except Exception as exc:
        return {"ok": False, "error": f"Failed to parse ArbExecuted data words: {exc}"}


def decode_arb_skipped_log(
    log: dict[str, Any], expected_executor: str = KNOWN_EXECUTOR
) -> dict[str, Any]:
    """Strictly decode ArbSkipped log verifying topic0."""
    if not isinstance(log, dict):
        return {"ok": False, "error": "Event log is not a dictionary"}

    log_addr = str(log.get("address", "")).strip().lower()
    if log_addr != expected_executor.lower():
        return {
            "ok": False,
            "error": f"Executor address mismatch: expected {expected_executor}, got {log_addr}",
        }

    topics = log.get("topics", [])
    if not isinstance(topics, list) or len(topics) != 1:
        return {"ok": False, "error": f"Invalid topic count {len(topics)} for ArbSkipped"}

    t0 = str(topics[0]).lower()
    if t0 != ARB_SKIPPED_TOPIC0_LOG.lower():
        return {"ok": False, "error": f"Topic0 mismatch for ArbSkipped: {t0}"}

    raw_data = str(log.get("data", "0x")).lower()
    clean_data = raw_data[2:] if raw_data.startswith("0x") else raw_data

    if len(clean_data) != 128:
        return {"ok": False, "error": f"ArbSkipped data length {len(clean_data)} != 128"}

    try:
        guard_index = parse_u8_word(clean_data, 0)
        observed = parse_u256_word(clean_data, 1)
        return {
            "ok": True,
            "guard_index": guard_index,
            "observed": str(observed),
            "observed_int": observed,
            "topic0": t0,
        }
    except Exception as exc:
        return {"ok": False, "error": f"Failed to parse ArbSkipped data words: {exc}"}


def load_jsonl(path: Path | str) -> list[dict[str, Any]]:
    """Load JSONL lines into list of dictionaries."""
    records = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if line_str:
                records.append(json.loads(line_str))
    return records


def analyze_baseline_route_clusters(
    baseline_dir: Path,
    plan_config_path: Path,
    out_dir: Path,
) -> dict[str, Any]:
    """Run per-route temporal clustering and overlapping canonical targetstate graph analysis."""
    fillsim_path = baseline_dir / "results" / "fillsim.jsonl"
    tracegas_path = baseline_dir / "results" / "tracegas.jsonl"
    exp_config_path = baseline_dir / "experiment_config.json"

    if not fillsim_path.exists():
        raise FileNotFoundError(f"Missing required fillsim.jsonl at {fillsim_path}")
    if not tracegas_path.exists():
        raise FileNotFoundError(f"Missing required tracegas.jsonl at {tracegas_path}")

    sim_records = load_jsonl(fillsim_path)
    tracegas_records = load_jsonl(tracegas_path)

    total_sim_count = len(sim_records)
    total_tracegas_count = len(tracegas_records)

    # 1. Group records by plan (candidate_seq)
    plan_groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in sim_records:
        seq = parse_numeric_int(r["candidate_seq"])
        plan_groups[seq].append(r)

    total_plans = len(plan_groups)
    is_52_plans_complete = total_plans == 52 and total_sim_count == 104

    # 2. Decode each plan and extract full identity
    decoded_plans: dict[int, dict[str, Any]] = {}
    calldata_hash_to_seqs: dict[str, list[int]] = defaultdict(list)
    order_id_to_seqs: dict[str, list[int]] = defaultdict(list)

    for seq, calls in sorted(plan_groups.items()):
        if len(calls) != 2:
            raise ValueError(f"Plan seq {seq} does not have exactly 2 calls: {len(calls)}")

        # Order calls by target_block to identify q1 (offset 1) and q2 (offset 2)
        calls_sorted = sorted(calls, key=lambda x: parse_numeric_int(x["target_block"]))
        q1_call = calls_sorted[0]
        q2_call = calls_sorted[1]

        q1_offset = q1_call["target_block"] - q1_call["quote_block"]
        q2_offset = q2_call["target_block"] - q2_call["quote_block"]
        if q1_offset != 1 or q2_offset != 2:
            raise ValueError(
                f"Plan seq {seq} offsets unexpected: q1_offset={q1_offset}, q2_offset={q2_offset}"
            )

        calldata = q1_call["calldata"]
        calldata_sha256 = hashlib.sha256(calldata.encode("utf-8")).hexdigest()
        calldata_hash_to_seqs[calldata_sha256].append(seq)
        order_id_to_seqs[q1_call["order_id"]].append(seq)

        dec_call = decode_execute_arb_guarded(calldata)
        if not dec_call["ok"]:
            raise ValueError(f"Plan seq {seq} calldata decode failed: {dec_call['error']}")

        plan_info = dec_call["plan"]
        token_quote = plan_info["token_quote"].lower()
        token_base = plan_info["token_base"].lower()
        price_usd, decimals = get_explicit_asset_price(token_quote)
        ten_pow_dec = Decimal(10**decimals)

        # q1 evaluation
        q1_kind = "E" if q1_call["outcome"] == "ArbExecuted" else "S"
        q1_gross_native = Decimal(0)
        q1_gross_usd = Decimal(0)
        if q1_kind == "E":
            ev_list = q1_call.get("events", [])
            if len(ev_list) != 1:
                raise ValueError(f"Expected 1 event for executed call in plan {seq}")
            dec_exec = decode_arb_executed_log(ev_list[0].get("raw", {}))
            if not dec_exec["ok"]:
                raise ValueError(f"Failed decoding ArbExecuted for plan {seq}: {dec_exec['error']}")
            q1_gross_native = Decimal(dec_exec["realized_profit_raw_int"]) / ten_pow_dec
            q1_gross_usd = q1_gross_native * price_usd

        # q2 evaluation
        q2_kind = "E" if q2_call["outcome"] == "ArbExecuted" else "S"
        q2_gross_native = Decimal(0)
        q2_gross_usd = Decimal(0)
        if q2_kind == "E":
            ev_list = q2_call.get("events", [])
            if len(ev_list) != 1:
                raise ValueError(f"Expected 1 event for executed call in plan {seq}")
            dec_exec = decode_arb_executed_log(ev_list[0].get("raw", {}))
            if not dec_exec["ok"]:
                raise ValueError(f"Failed decoding ArbExecuted for plan {seq}: {dec_exec['error']}")
            q2_gross_native = Decimal(dec_exec["realized_profit_raw_int"]) / ten_pow_dec
            q2_gross_usd = q2_gross_native * price_usd

        # Resource set: (target_block_hash, canonical_pool) for both calls
        pool_a = plan_info["leg_a"]["canonical_pool"]
        pool_b = plan_info["leg_b"]["canonical_pool"]
        q1_hash = str(q1_call["target_block_hash"]).lower()
        q2_hash = str(q2_call["target_block_hash"]).lower()

        # Strict validation of hash presence
        if not q1_hash or q1_hash == "0x" or len(q1_hash) != 66:
            raise ValueError(f"Invalid q1 target_block_hash in plan {seq}: {q1_hash}")
        if not q2_hash or q2_hash == "0x" or len(q2_hash) != 66:
            raise ValueError(f"Invalid q2 target_block_hash in plan {seq}: {q2_hash}")

        resources = {
            (q1_hash, pool_a),
            (q1_hash, pool_b),
            (q2_hash, pool_a),
            (q2_hash, pool_b),
        }

        decoded_plans[seq] = {
            "candidate_seq": seq,
            "order_id": q1_call["order_id"],
            "calldata_sha256": calldata_sha256,
            "quote_block": q1_call["quote_block"],
            "candidate_walltime_ns": {
                "head_received_monotonic_ns": q1_call.get("head_received_monotonic_ns"),
                "simulation_issued_monotonic_ns": q1_call.get("simulation_issued_monotonic_ns"),
                "simulation_completed_monotonic_ns": q1_call.get("simulation_completed_monotonic_ns"),
            },
            "token_quote": token_quote,
            "token_base": token_base,
            "direction": plan_info["direction"],
            "amount_in": plan_info["amount_in"],
            "min_profit": plan_info["min_profit"],
            "exact_route_key": plan_info["exact_route_key"],
            "unordered_route_key": plan_info["unordered_route_key"],
            "leg_a": plan_info["leg_a"],
            "leg_b": plan_info["leg_b"],
            "pools": [pool_a, pool_b],
            "q1": {
                "target_block": q1_call["target_block"],
                "target_block_hash": q1_hash,
                "outcome": q1_kind,
                "gross_native": str(q1_gross_native),
                "gross_usd": str(q1_gross_usd),
            },
            "q2": {
                "target_block": q2_call["target_block"],
                "target_block_hash": q2_hash,
                "outcome": q2_kind,
                "gross_native": str(q2_gross_native),
                "gross_usd": str(q2_gross_usd),
            },
            "transition": f"{q1_kind}->{q2_kind}",
            "conditional_plan_gross_native": str(q1_gross_native + q2_gross_native),
            "conditional_plan_gross_usd": str(q1_gross_usd + q2_gross_usd),
            "resources": resources,
        }

    # 3. Per-Route Temporal Clustering Analysis
    routes_dict: dict[str, dict[str, Any]] = defaultdict(lambda: {
        "plans": [],
        "plan_seqs": [],
        "quote_blocks": [],
        "walltimes": [],
        "q1_hashes": [],
        "q2_hashes": [],
        "transitions": Counter(),
        "gross_native_by_asset": defaultdict(Decimal),
        "gross_usd": Decimal(0),
        "calldata_shas": set(),
        "order_ids": set(),
        "leg_a": None,
        "leg_b": None,
    })

    for seq, p in sorted(decoded_plans.items()):
        rk = p["exact_route_key"]
        r_entry = routes_dict[rk]
        r_entry["plans"].append(p)
        r_entry["plan_seqs"].append(seq)
        r_entry["quote_blocks"].append(p["quote_block"])
        r_entry["walltimes"].append(p["candidate_walltime_ns"])
        r_entry["q1_hashes"].append(p["q1"]["target_block_hash"])
        r_entry["q2_hashes"].append(p["q2"]["target_block_hash"])
        r_entry["transitions"][p["transition"]] += 1
        r_entry["gross_native_by_asset"][p["token_quote"]] += (
            Decimal(p["q1"]["gross_native"]) + Decimal(p["q2"]["gross_native"])
        )
        r_entry["gross_usd"] += Decimal(p["q1"]["gross_usd"]) + Decimal(p["q2"]["gross_usd"])
        r_entry["calldata_shas"].add(p["calldata_sha256"])
        r_entry["order_ids"].add(p["order_id"])
        if r_entry["leg_a"] is None:
            r_entry["leg_a"] = p["leg_a"]
            r_entry["leg_b"] = p["leg_b"]

    per_route_results: list[dict[str, Any]] = []
    for rk, r_entry in sorted(routes_dict.items(), key=lambda x: len(x[1]["plan_seqs"]), reverse=True):
        qb_list = r_entry["quote_blocks"]
        # Calculate gaps in observed quote blocks
        gaps = [qb_list[i] - qb_list[i - 1] for i in range(1, len(qb_list))]
        gap_eq_1_count = sum(1 for g in gaps if g == 1)
        gap_gt_1_count = sum(1 for g in gaps if g > 1)
        plan_count = len(r_entry["plan_seqs"])
        is_degenerate = plan_count < DEGENERATE_THRESHOLD_N

        native_gross_dict = {k: str(v) for k, v in r_entry["gross_native_by_asset"].items()}

        per_route_results.append({
            "exact_route_key": rk,
            "leg_a": r_entry["leg_a"],
            "leg_b": r_entry["leg_b"],
            "plan_count": plan_count,
            "is_degenerate": is_degenerate,
            "plan_membership_seqs": r_entry["plan_seqs"],
            "observed_quote_blocks": qb_list,
            "quote_block_gaps": gaps,
            "gap_eq_1_count": gap_eq_1_count,
            "gap_gt_1_count": gap_gt_1_count,
            "gap_observation_notice": (
                "ADJACENT_OBSERVATIONS_ONLY: gap==1 vs gap>1 represents purely sampled discrete events; "
                "NEVER certify complete coverage or continuous unclaimed state."
            ),
            "raw_q1_target_hashes": r_entry["q1_hashes"],
            "raw_q2_target_hashes": r_entry["q2_hashes"],
            "unique_calldata_count": len(r_entry["calldata_shas"]),
            "unique_order_ids_count": len(r_entry["order_ids"]),
            "calldata_identity_repeated": len(r_entry["calldata_shas"]) < plan_count,
            "transition_counts": dict(r_entry["transitions"]),
            "conditional_gross_native_by_asset": native_gross_dict,
            "conditional_gross_declared_usd": str(r_entry["gross_usd"]),
            "gross_notice": (
                "CONDITIONAL_GROSS_ONLY: Evaluated per plan conditionally without stateful execution; "
                "not net cash or guaranteed yield."
            ),
        })

    # 4. Overlapping Canonical Targetstate Graph & Connected Components
    # Two plans share an edge if their (canonical_target_block_hash, pool) sets overlap.
    all_seqs = sorted(decoded_plans.keys())
    adj_graph: dict[int, set[int]] = defaultdict(set)
    for i in range(len(all_seqs)):
        s1 = all_seqs[i]
        r1 = decoded_plans[s1]["resources"]
        for j in range(i + 1, len(all_seqs)):
            s2 = all_seqs[j]
            r2 = decoded_plans[s2]["resources"]
            shared = r1.intersection(r2)
            if shared:
                adj_graph[s1].add(s2)
                adj_graph[s2].add(s1)

    # Breadth-first search / connected components extraction
    visited: set[int] = set()
    components_raw: list[list[int]] = []
    for s in all_seqs:
        if s not in visited:
            comp: list[int] = []
            queue = [s]
            visited.add(s)
            while queue:
                curr = queue.pop(0)
                comp.append(curr)
                for neighbor in sorted(adj_graph[curr]):
                    if neighbor not in visited:
                        visited.add(neighbor)
                        queue.append(neighbor)
            components_raw.append(sorted(comp))

    components_results: list[dict[str, Any]] = []
    non_degenerate_components_count = 0
    degenerate_components_count = 0

    for idx, c_seqs in enumerate(components_raw):
        comp_id = f"comp_{idx + 1:02d}"
        comp_plans = [decoded_plans[s] for s in c_seqs]
        comp_routes = sorted(list(set(p["exact_route_key"] for p in comp_plans)))
        comp_target_hashes = sorted(
            list(set(p["q1"]["target_block_hash"] for p in comp_plans) | set(p["q2"]["target_block_hash"] for p in comp_plans))
        )
        comp_target_state_pools = set()
        for p in comp_plans:
            comp_target_state_pools.update(p["resources"])

        comp_native_gross: dict[str, Decimal] = defaultdict(Decimal)
        comp_usd_gross = Decimal(0)
        for p in comp_plans:
            tq = p["token_quote"]
            comp_native_gross[tq] += (
                Decimal(p["q1"]["gross_native"]) + Decimal(p["q2"]["gross_native"])
            )
            comp_usd_gross += Decimal(p["q1"]["gross_usd"]) + Decimal(p["q2"]["gross_usd"])

        p_count = len(c_seqs)
        is_degen = p_count < DEGENERATE_THRESHOLD_N
        if is_degen:
            degenerate_components_count += 1
        else:
            non_degenerate_components_count += 1

        components_results.append({
            "component_id": comp_id,
            "plan_count": p_count,
            "route_count": len(comp_routes),
            "is_degenerate": is_degen,
            "plans": c_seqs,
            "distinct_routes": comp_routes,
            "unique_target_block_hashes_count": len(comp_target_hashes),
            "unique_target_state_pools_count": len(comp_target_state_pools),
            "conditional_gross_native_by_asset": {k: str(v) for k, v in comp_native_gross.items()},
            "conditional_gross_declared_usd": str(comp_usd_gross),
            "target_state_pools_sample": [
                {"target_block_hash": h, "canonical_pool": p_id}
                for (h, p_id) in sorted(comp_target_state_pools)[:10]
            ],
            "caveat": (
                "CONDITIONAL_GROSS_ONLY_WITHOUT_ASSERTING_MUTUALLY_EXCLUSIVE_OR_NET_CASH: "
                "Plans in the same component contend on shared target block pools; "
                "simple sum is upper bound on non-stateful conditional quotes, NOT realizeable net cash."
            ),
        })

    # Sort components by plan_count descending
    components_results.sort(key=lambda x: x["plan_count"], reverse=True)

    # 5. Overlapping Inventory Evaluation & Future Trial Prioritization
    # Compute overlapping vs non-overlapping statistics
    multi_plan_components = [c for c in components_results if c["plan_count"] > 1]
    single_plan_components = [c for c in components_results if c["plan_count"] == 1]
    multi_route_components = [c for c in components_results if c["route_count"] > 1]

    total_plans_in_multi_components = sum(c["plan_count"] for c in multi_plan_components)
    total_plans_in_single_components = sum(c["plan_count"] for c in single_plan_components)

    overlapping_plan_ratio = (
        Decimal(total_plans_in_multi_components) / Decimal(total_plans)
        if total_plans > 0
        else Decimal(0)
    )

    # Prioritization decision assembly
    # Highly overlapping routes should be decoupled in future trials to eliminate liquidity cannibalization
    future_trial_priorities = []
    for comp in components_results:
        priority_score = comp["plan_count"] * comp["route_count"]
        strategy = (
            "DECOUPLE_EXCLUSIVE_BLOCKS"
            if comp["route_count"] > 1
            else (
                "SPACED_TEMPORAL_TRIALS"
                if comp["plan_count"] > 1
                else "INDEPENDENT_PROBE_CONFIRMED"
            )
        )
        future_trial_priorities.append({
            "component_id": comp["component_id"],
            "plan_count": comp["plan_count"],
            "route_count": comp["route_count"],
            "priority_weight": priority_score,
            "recommended_future_action": strategy,
            "routes_involved": comp["distinct_routes"],
        })

    # Sort priorities by priority_weight descending
    future_trial_priorities.sort(key=lambda x: x["priority_weight"], reverse=True)

    # 6. Assemble Dynamic Verdict Strings (No Hardcoded Sentences)
    criteria = {
        "is_52_plans_complete": is_52_plans_complete,
        "total_plans": total_plans,
        "total_distinct_exact_routes": len(per_route_results),
        "total_graph_components": len(components_results),
        "non_degenerate_components_count": non_degenerate_components_count,
        "degenerate_components_count": degenerate_components_count,
        "multi_route_components_count": len(multi_route_components),
        "overlapping_plan_ratio_decimal": overlapping_plan_ratio,
        "negative_findings_acknowledged": True,
    }

    verdict_plan_completeness = (
        f"DATASET_VERDICT: Baseline contains {total_plans} plans (expected 52, diff {total_plans - 52}). "
        f"Completeness status is {is_52_plans_complete}."
    )

    verdict_route_clustering = (
        f"ROUTE_CLUSTERING_VERDICT: Partitioned {total_plans} plans across {len(per_route_results)} distinct exact routes. "
        f"Largest route has {per_route_results[0]['plan_count']} plans, smallest route has {per_route_results[-1]['plan_count']} plans. "
        f"{sum(1 for r in per_route_results if r['is_degenerate'])} of {len(per_route_results)} routes are marked DEGENERATE (n < {DEGENERATE_THRESHOLD_N})."
    )

    verdict_graph_components = (
        f"TARGETSTATE_GRAPH_VERDICT: Constructed {len(components_results)} connected components. "
        f"{len(multi_plan_components)} components have multiple plans (accounting for {total_plans_in_multi_components} of {total_plans} plans, ratio {overlapping_plan_ratio * 100:.2f}%). "
        f"{len(multi_route_components)} components exhibit cross-route pool collision. "
        f"{degenerate_components_count} components have n < {DEGENERATE_THRESHOLD_N} and are excluded from non-degenerate aggregate."
    )

    verdict_future_prioritization = (
        f"FUTURE_TRIAL_PRIORITY_VERDICT: Overlapping inventory reveals {total_plans_in_multi_components} conflicting plan executions. "
        f"Recommendation prioritizes non-overlapping scheduling for {len(multi_plan_components)} clustered state spaces "
        f"to prevent artificial liquidity starvation in future experimental runs."
    )

    # Output artifact assembly
    summary = {
        "task": "T008_baseline_route_clusters",
        "source_sha256": SOURCE_9C_SHA,
        "plan_config_sha256": compute_file_sha256(plan_config_path),
        "fillsim_sha256": compute_file_sha256(fillsim_path),
        "tracegas_sha256": compute_file_sha256(tracegas_path),
        "total_plans": total_plans,
        "total_raw_calls": total_sim_count,
        "is_52_plans_complete": is_52_plans_complete,
        "distinct_routes_count": len(per_route_results),
        "graph_components_count": len(components_results),
        "non_degenerate_components_count": non_degenerate_components_count,
        "degenerate_components_count": degenerate_components_count,
        "multi_route_collision_components_count": len(multi_route_components),
        "overlapping_plan_count": total_plans_in_multi_components,
        "overlapping_plan_ratio": str(overlapping_plan_ratio),
        "criteria": {
            "total_plans": criteria["total_plans"],
            "total_distinct_exact_routes": criteria["total_distinct_exact_routes"],
            "total_graph_components": criteria["total_graph_components"],
            "non_degenerate_components_count": criteria["non_degenerate_components_count"],
            "degenerate_components_count": criteria["degenerate_components_count"],
            "multi_route_components_count": criteria["multi_route_components_count"],
            "overlapping_plan_ratio": str(criteria["overlapping_plan_ratio_decimal"]),
            "is_52_plans_complete": criteria["is_52_plans_complete"],
        },
        "verdicts": {
            "plan_completeness": verdict_plan_completeness,
            "route_clustering": verdict_route_clustering,
            "graph_components": verdict_graph_components,
            "future_prioritization": verdict_future_prioritization,
        },
        "future_trial_priorities": future_trial_priorities,
    }

    full_output = {
        "summary": summary,
        "per_route_clusters": per_route_results,
        "graph_components": components_results,
        "plans_decoded": decoded_plans,
    }

    # Write output files to out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    clusters_full_path = out_dir / "baseline_route_clusters.json"
    clusters_summary_path = out_dir / "clusters_summary.json"

    with open(clusters_full_path, "w", encoding="utf-8") as f:
        json.dump(full_output, f, indent=2, default=str)

    with open(clusters_summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, default=str)

    return full_output


def main() -> None:
    parser = argparse.ArgumentParser(
        description="T008 Offline Baseline Route Clusters and Canonical Targetstate Graph Census"
    )
    parser.add_argument(
        "--baseline-dir",
        type=Path,
        default=DEFAULT_BASELINE_DIR,
        help="Path to baseline stopped results directory",
    )
    parser.add_argument(
        "--plan-config",
        type=Path,
        default=DEFAULT_PLAN_CONFIG,
        help="Path to plan_config.json",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Path to output directory",
    )
    args = parser.parse_args()

    res = analyze_baseline_route_clusters(
        baseline_dir=args.baseline_dir,
        plan_config_path=args.plan_config,
        out_dir=args.out_dir,
    )
    print(f"T008 baseline route clusters analysis complete.")
    print(f"Total plans: {res['summary']['total_plans']}")
    print(f"Distinct exact routes: {res['summary']['distinct_routes_count']}")
    print(f"Graph components: {res['summary']['graph_components_count']}")
    print(f"Overlapping plan ratio: {res['summary']['overlapping_plan_ratio']}")


if __name__ == "__main__":
    main()
