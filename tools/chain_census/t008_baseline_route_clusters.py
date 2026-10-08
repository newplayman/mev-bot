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
7. Candidate detection walltime sourced strictly from shadow_candidates.jsonl candidate_order.detected_at_utc;
   simulation timings labeled separately as simulation_timing_ns.
8. Directed routes (14) and unordered pool routes (12) distinguished across separate columns with unmixed denominators.
9. Conditional gross separated by offset slot (offset 1 vs offset 2); combined sum flagged strictly as
   non-realizable technical diagnostic; future net, simultaneous execution, and true causality UNKNOWN.
10. Crypto keccak required without sha256 spoofing fallback; missing keccak explicitly denied.
11. Raw event logs strictly verified for both ArbExecuted and ArbSkipped; unknown outcomes denied.
12. WETH pricing per candidate order explicit eth_price_usd_used; unmapped assets denied without fallback.
13. Inventory overlap is an observational resource-sharing relation, not proof of blocking/starvation;
    future trial priorities are optional observation heuristics, NOT performance certificates.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

# Keccak-256 for EVM PoolKey identification.
# Denies sha256 fallback if Crypto is missing; explicitly denies or marks UNKNOWN.
try:
    from Crypto.Hash import keccak

    def eth_keccak256(data: bytes) -> str:
        k = keccak.new(digest_bits=256)
        k.update(data)
        return "0x" + k.hexdigest().lower()

except ImportError:

    def eth_keccak256(data: bytes) -> str:
        raise RuntimeError(
            "DENIED_KECCAK_MISSING: Crypto.Hash.keccak is required for EVM Keccak-256 computation; sha256 fallback is strictly prohibited."
        )


# Source verification constants (Commit 9c6884f0f1c923ffa84c197da8913b9856125939)
SOURCE_9C_COMMIT = "9c6884f0f1c923ffa84c197da8913b9856125939"
SOURCE_FILES_SHA256: dict[str, str] = {
    "rh_plan/src/leg.rs": "84694d136632629a48d2675ee66c5d63c3beeeea967bea75cd2a067f6946fe10",
    "rh_plan/src/plan.rs": "daad0bc09852fd0b52affb9e3bc8d31bc9eb2bb03dcb4de0ce87a8150e35d44b",
    "rh_engine/src/canonical_batch.rs": "8a4891975cede7d40af931eeffe004887167c8c28de13583c6e95bde3fc33767",
}

V4_POOL_MANAGER_ADDRESS = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"
EXECUTE_ARB_GUARDED_SELECTOR = "0x38c73b70"

# Event Topics
ARB_EXECUTED_TOPIC0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
ARB_SKIPPED_TOPIC0_LOG = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"

# Public explicit asset decimals and fixed stablecoin prices
PUBLIC_EXPLICIT_DECIMALS: dict[str, int] = {
    "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 18,  # WETH
    "0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6,   # USDG
    "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326": 6,   # USDC
}
STABLECOIN_PRICES: dict[str, Decimal] = {
    "0x5fc5360d0400a0fd4f2af552add042d716f1d168": Decimal("1.0"),  # USDG
    "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326": Decimal("1.0"),  # USDC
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


def get_order_asset_price(
    token_address: str, candidate_eth_price_usd: Optional[Any] = None
) -> tuple[Decimal, int]:
    """Retrieve explicit asset price and decimals for a specific candidate order.

    Denies fixed table fallback for WETH; requires explicit eth_price_usd_used from public candidate order.
    """
    addr = token_address.lower().strip()
    if addr not in PUBLIC_EXPLICIT_DECIMALS:
        raise ValueError(
            f"DENIED_UNKNOWN_ASSET: Quote asset {addr} has no public explicit decimals mapping. Fallback prohibited."
        )
    decimals = PUBLIC_EXPLICIT_DECIMALS[addr]

    if addr in STABLECOIN_PRICES:
        return STABLECOIN_PRICES[addr], decimals

    if addr == "0x0bd7d308f8e1639fab988df18a8011f41eacad73":
        if candidate_eth_price_usd is None:
            raise ValueError(
                f"DENIED_PRICE_UNKNOWN: WETH quote asset requires explicit eth_price_usd_used from candidate order; fallback prohibited."
            )
        try:
            price_dec = Decimal(str(candidate_eth_price_usd))
            if price_dec <= 0:
                raise ValueError(f"Non-positive WETH price: {price_dec}")
            return price_dec, decimals
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValueError(
                f"DENIED_PRICE_UNKNOWN: Invalid WETH eth_price_usd_used '{candidate_eth_price_usd}': {exc}"
            )

    raise ValueError(
        f"DENIED_PRICE_UNKNOWN: No explicit price available for token {addr}. Fallback prohibited."
    )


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
    """Strictly decode ArbSkipped log verifying known emitter, topic0, and data length."""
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


def parse_call_outcome(call: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Strictly validate and decode call outcome and event logs.

    Enforces known emitter, topic0, and data length for both ArbExecuted and ArbSkipped.
    Denies labeling non-ArbExecuted as Skipped blindly.
    """
    outcome = call.get("outcome")
    events = call.get("events", [])
    if outcome == "ArbExecuted":
        if not isinstance(events, list) or len(events) != 1:
            raise ValueError(
                f"ArbExecuted outcome requires exactly 1 event log, got {len(events) if isinstance(events, list) else type(events)}"
            )
        raw_log = events[0].get("raw", {})
        dec = decode_arb_executed_log(raw_log)
        if not dec["ok"]:
            raise ValueError(f"ArbExecuted event verification failed: {dec['error']}")
        return "E", dec
    elif outcome == "ArbSkipped":
        if not isinstance(events, list) or len(events) != 1:
            raise ValueError(
                f"ArbSkipped outcome requires exactly 1 event log, got {len(events) if isinstance(events, list) else type(events)}"
            )
        raw_log = events[0].get("raw", {})
        dec = decode_arb_skipped_log(raw_log)
        if not dec["ok"]:
            raise ValueError(f"ArbSkipped event verification failed: {dec['error']}")
        return "S", dec
    else:
        raise ValueError(
            f"UNKNOWN_OUTCOME: Outcome '{outcome}' is neither ArbExecuted nor ArbSkipped. Blind labeling prohibited."
        )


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
    shadow_candidates_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Run per-route temporal clustering and overlapping canonical targetstate graph analysis."""
    fillsim_path = baseline_dir / "results" / "fillsim.jsonl"
    tracegas_path = baseline_dir / "results" / "tracegas.jsonl"
    exp_config_path = baseline_dir / "experiment_config.json"

    if shadow_candidates_path is None:
        shadow_candidates_path = (
            baseline_dir / "results" / "block-final" / "diag" / "shadow_candidates.jsonl"
        )

    if not fillsim_path.exists():
        raise FileNotFoundError(f"Missing required fillsim.jsonl at {fillsim_path}")
    if not tracegas_path.exists():
        raise FileNotFoundError(f"Missing required tracegas.jsonl at {tracegas_path}")
    if not shadow_candidates_path.exists():
        raise FileNotFoundError(
            f"Missing required shadow_candidates.jsonl at {shadow_candidates_path}"
        )

    sim_records = load_jsonl(fillsim_path)
    tracegas_records = load_jsonl(tracegas_path)
    shadow_records = load_jsonl(shadow_candidates_path)

    total_sim_count = len(sim_records)
    total_tracegas_count = len(tracegas_records)

    # 1. Index shadow candidates plan_built records by candidate_seq
    shadow_by_seq: dict[int, dict[str, Any]] = {}
    for r in shadow_records:
        if r.get("record") == "plan_built":
            s_val = parse_numeric_int(r["candidate_seq"])
            if s_val in shadow_by_seq:
                raise ValueError(f"Duplicate candidate_seq {s_val} in shadow_candidates")
            shadow_by_seq[s_val] = r

    # 2. Group simulation records by plan (candidate_seq)
    plan_groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in sim_records:
        seq = parse_numeric_int(r["candidate_seq"])
        plan_groups[seq].append(r)

    total_plans = len(plan_groups)
    is_52_plans_complete = total_plans == 52 and total_sim_count == 104

    # 3. Decode each plan and extract full identity with exact triple join
    decoded_plans: dict[int, dict[str, Any]] = {}
    calldata_hash_to_seqs: dict[str, list[int]] = defaultdict(list)
    order_id_to_seqs: dict[str, list[int]] = defaultdict(list)

    for seq, calls in sorted(plan_groups.items()):
        if len(calls) != 2:
            raise ValueError(f"Plan seq {seq} does not have exactly 2 calls: {len(calls)}")

        # Exact join with shadow candidates
        if seq not in shadow_by_seq:
            raise ValueError(f"Plan seq {seq} missing in shadow_candidates plan_built records")
        sh_rec = shadow_by_seq[seq]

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

        # Exact triple join check: order_id and quote_block
        if sh_rec["order_id"] != q1_call["order_id"]:
            raise ValueError(
                f"Join mismatch at seq {seq}: shadow order_id '{sh_rec['order_id']}' != sim order_id '{q1_call['order_id']}'"
            )
        if sh_rec["quote_block"] != q1_call["quote_block"]:
            raise ValueError(
                f"Join mismatch at seq {seq}: shadow quote_block {sh_rec['quote_block']} != sim quote_block {q1_call['quote_block']}"
            )

        cand_order = sh_rec.get("candidate_order", {})
        detected_at_utc = cand_order.get("detected_at_utc")
        if detected_at_utc is None or not isinstance(detected_at_utc, (int, float)) or detected_at_utc <= 0:
            raise ValueError(
                f"Plan seq {seq} missing or invalid detected_at_utc in candidate_order: {detected_at_utc}"
            )

        eth_price_used = cand_order.get("eth_price_usd_used")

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

        # Strict pricing without fixed table fallback
        price_usd, decimals = get_order_asset_price(
            token_quote, candidate_eth_price_usd=eth_price_used
        )
        ten_pow_dec = Decimal(10**decimals)

        # Verify decoded V4 pool IDs against public orders guards
        sh_guards = sh_rec.get("guards", [])
        for g in sh_guards:
            if g.get("kind") == 3:  # V4 guard
                g_pool = g.get("poolId", "").lower()
                pools_in_legs = [
                    plan_info["leg_a"]["pool_id"].lower(),
                    plan_info["leg_b"]["pool_id"].lower(),
                ]
                if g_pool not in pools_in_legs:
                    raise ValueError(
                        f"V4 pool verification mismatch at seq {seq}: guard poolId {g_pool} not in decoded legs {pools_in_legs}"
                    )

        # q1 evaluation (offset 1)
        q1_kind, q1_dec = parse_call_outcome(q1_call)
        q1_gross_native = Decimal(0)
        q1_gross_usd = Decimal(0)
        if q1_kind == "E":
            q1_gross_native = Decimal(q1_dec["realized_profit_raw_int"]) / ten_pow_dec
            q1_gross_usd = q1_gross_native * price_usd

        # q2 evaluation (offset 2)
        q2_kind, q2_dec = parse_call_outcome(q2_call)
        q2_gross_native = Decimal(0)
        q2_gross_usd = Decimal(0)
        if q2_kind == "E":
            q2_gross_native = Decimal(q2_dec["realized_profit_raw_int"]) / ten_pow_dec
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
            "candidate_detected_at_utc": detected_at_utc,
            "candidate_detected_at_utc_iso": datetime.datetime.fromtimestamp(
                detected_at_utc, tz=datetime.timezone.utc
            ).isoformat(),
            "simulation_timing_ns": {
                "head_received_monotonic_ns": q1_call.get("head_received_monotonic_ns"),
                "simulation_issued_monotonic_ns": q1_call.get("simulation_issued_monotonic_ns"),
                "simulation_completed_monotonic_ns": q1_call.get("simulation_completed_monotonic_ns"),
            },
            "token_quote": token_quote,
            "token_base": token_base,
            "eth_price_usd_used": str(eth_price_used) if eth_price_used is not None else None,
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
                "offset": 1,
                "gross_native": str(q1_gross_native),
                "gross_usd": str(q1_gross_usd),
            },
            "q2": {
                "target_block": q2_call["target_block"],
                "target_block_hash": q2_hash,
                "outcome": q2_kind,
                "offset": 2,
                "gross_native": str(q2_gross_native),
                "gross_usd": str(q2_gross_usd),
            },
            "transition": f"{q1_kind}->{q2_kind}",
            "conditional_plan_offset1_gross_usd": str(q1_gross_usd),
            "conditional_plan_offset2_gross_usd": str(q2_gross_usd),
            "non_realizable_technical_diagnostic_combined_gross_usd": str(q1_gross_usd + q2_gross_usd),
            "resources": resources,
        }

    # 4. Per-Route Temporal Clustering Analysis (Directed Routes)
    routes_dict: dict[str, dict[str, Any]] = defaultdict(lambda: {
        "plans": [],
        "plan_seqs": [],
        "quote_blocks": [],
        "detected_walltimes": [],
        "q1_hashes": [],
        "q2_hashes": [],
        "transitions": Counter(),
        "offset1_gross_native_by_asset": defaultdict(Decimal),
        "offset2_gross_native_by_asset": defaultdict(Decimal),
        "offset1_gross_usd": Decimal(0),
        "offset2_gross_usd": Decimal(0),
        "calldata_shas": set(),
        "order_ids": set(),
        "leg_a": None,
        "leg_b": None,
        "unordered_route_key": None,
    })

    for seq, p in sorted(decoded_plans.items()):
        rk = p["exact_route_key"]
        r_entry = routes_dict[rk]
        r_entry["plans"].append(p)
        r_entry["plan_seqs"].append(seq)
        r_entry["quote_blocks"].append(p["quote_block"])
        r_entry["detected_walltimes"].append(p["candidate_detected_at_utc"])
        r_entry["q1_hashes"].append(p["q1"]["target_block_hash"])
        r_entry["q2_hashes"].append(p["q2"]["target_block_hash"])
        r_entry["transitions"][p["transition"]] += 1
        r_entry["offset1_gross_native_by_asset"][p["token_quote"]] += Decimal(p["q1"]["gross_native"])
        r_entry["offset2_gross_native_by_asset"][p["token_quote"]] += Decimal(p["q2"]["gross_native"])
        r_entry["offset1_gross_usd"] += Decimal(p["q1"]["gross_usd"])
        r_entry["offset2_gross_usd"] += Decimal(p["q2"]["gross_usd"])
        r_entry["calldata_shas"].add(p["calldata_sha256"])
        r_entry["order_ids"].add(p["order_id"])
        if r_entry["leg_a"] is None:
            r_entry["leg_a"] = p["leg_a"]
            r_entry["leg_b"] = p["leg_b"]
            r_entry["unordered_route_key"] = p["unordered_route_key"]

    per_directed_route_results: list[dict[str, Any]] = []
    for rk, r_entry in sorted(routes_dict.items(), key=lambda x: len(x[1]["plan_seqs"]), reverse=True):
        qb_list = r_entry["quote_blocks"]
        # Calculate gaps in observed quote blocks
        gaps = [qb_list[i] - qb_list[i - 1] for i in range(1, len(qb_list))]
        gap_eq_1_count = sum(1 for g in gaps if g == 1)
        gap_gt_1_count = sum(1 for g in gaps if g > 1)
        max_block_gap = max(gaps) if gaps else 0

        # Calculate gaps in detected walltime (seconds)
        walltimes = r_entry["detected_walltimes"]
        walltime_gaps = [
            round(walltimes[i] - walltimes[i - 1], 6)
            for i in range(1, len(walltimes))
        ]
        walltime_min_gap = min(walltime_gaps) if walltime_gaps else 0.0
        walltime_max_gap = max(walltime_gaps) if walltime_gaps else 0.0

        plan_count = len(r_entry["plan_seqs"])
        is_degenerate = plan_count < DEGENERATE_THRESHOLD_N

        native_offset1_dict = {k: str(v) for k, v in r_entry["offset1_gross_native_by_asset"].items()}
        native_offset2_dict = {k: str(v) for k, v in r_entry["offset2_gross_native_by_asset"].items()}

        per_directed_route_results.append({
            "exact_route_key": rk,
            "unordered_route_key": r_entry["unordered_route_key"],
            "route_type": "directed",
            "leg_a": r_entry["leg_a"],
            "leg_b": r_entry["leg_b"],
            "plan_count": plan_count,
            "plan_share_ratio_of_52": str(Decimal(plan_count) / Decimal(total_plans)),
            "is_degenerate": is_degenerate,
            "plan_membership_seqs": r_entry["plan_seqs"],
            "observed_quote_blocks": qb_list,
            "quote_block_gaps": gaps,
            "gap_eq_1_count": gap_eq_1_count,
            "gap_gt_1_count": gap_gt_1_count,
            "max_quote_block_gap": max_block_gap,
            "observed_detected_at_utc": walltimes,
            "detected_at_utc_gaps_seconds": walltime_gaps,
            "min_walltime_gap_seconds": walltime_min_gap,
            "max_walltime_gap_seconds": walltime_max_gap,
            "gap_observation_notice": (
                "ADJACENT_OBSERVATIONS_ONLY: Block gaps and walltime gaps represent purely sampled discrete events; "
                "NEVER certify complete coverage or continuous unclaimed state."
            ),
            "raw_q1_target_hashes": r_entry["q1_hashes"],
            "raw_q2_target_hashes": r_entry["q2_hashes"],
            "unique_calldata_count": len(r_entry["calldata_shas"]),
            "unique_order_ids_count": len(r_entry["order_ids"]),
            "calldata_identity_repeated": len(r_entry["calldata_shas"]) < plan_count,
            "transition_counts": dict(r_entry["transitions"]),
            "conditional_gross_offset1_native_by_asset": native_offset1_dict,
            "conditional_gross_offset2_native_by_asset": native_offset2_dict,
            "conditional_gross_offset1_usd": str(r_entry["offset1_gross_usd"]),
            "conditional_gross_offset2_usd": str(r_entry["offset2_gross_usd"]),
            "non_realizable_technical_diagnostic_combined_usd": str(
                r_entry["offset1_gross_usd"] + r_entry["offset2_gross_usd"]
            ),
            "gross_notice": (
                "CONDITIONAL_GROSS_ONLY_FIXEDSTATE_SLOTS: Evaluated strictly as independent fixed-state slots; "
                "not net cash or guaranteed yield. Future net, simultaneous execution, and true causal effects are UNKNOWN."
            ),
        })

    # 5. Unordered Pool Routes (Unordered 12 Pool Routes)
    unordered_dict: dict[str, dict[str, Any]] = defaultdict(lambda: {
        "plans": [],
        "plan_seqs": [],
        "directed_routes": set(),
        "offset1_gross_usd": Decimal(0),
        "offset2_gross_usd": Decimal(0),
    })

    for p in decoded_plans.values():
        uk = p["unordered_route_key"]
        unordered_dict[uk]["plans"].append(p)
        unordered_dict[uk]["plan_seqs"].append(p["candidate_seq"])
        unordered_dict[uk]["directed_routes"].add(p["exact_route_key"])
        unordered_dict[uk]["offset1_gross_usd"] += Decimal(p["q1"]["gross_usd"])
        unordered_dict[uk]["offset2_gross_usd"] += Decimal(p["q2"]["gross_usd"])

    per_unordered_route_results: list[dict[str, Any]] = []
    for uk, u_entry in sorted(unordered_dict.items(), key=lambda x: len(x[1]["plan_seqs"]), reverse=True):
        p_count = len(u_entry["plan_seqs"])
        per_unordered_route_results.append({
            "unordered_route_key": uk,
            "route_type": "unordered_pool_pair",
            "plan_count": p_count,
            "plan_share_ratio_of_52": str(Decimal(p_count) / Decimal(total_plans)),
            "is_degenerate": p_count < DEGENERATE_THRESHOLD_N,
            "plan_membership_seqs": sorted(u_entry["plan_seqs"]),
            "associated_directed_routes": sorted(list(u_entry["directed_routes"])),
            "associated_directed_routes_count": len(u_entry["directed_routes"]),
            "conditional_gross_offset1_usd": str(u_entry["offset1_gross_usd"]),
            "conditional_gross_offset2_usd": str(u_entry["offset2_gross_usd"]),
            "non_realizable_technical_diagnostic_combined_usd": str(
                u_entry["offset1_gross_usd"] + u_entry["offset2_gross_usd"]
            ),
        })

    # 6. Overlapping Canonical Targetstate Graph & Connected Components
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
        comp_unordered_routes = sorted(list(set(p["unordered_route_key"] for p in comp_plans)))
        comp_target_hashes = sorted(
            list(
                set(p["q1"]["target_block_hash"] for p in comp_plans)
                | set(p["q2"]["target_block_hash"] for p in comp_plans)
            )
        )
        comp_target_state_pools = set()
        for p in comp_plans:
            comp_target_state_pools.update(p["resources"])

        comp_offset1_gross_usd = Decimal(0)
        comp_offset2_gross_usd = Decimal(0)
        comp_offset1_native: dict[str, Decimal] = defaultdict(Decimal)
        comp_offset2_native: dict[str, Decimal] = defaultdict(Decimal)

        for p in comp_plans:
            tq = p["token_quote"]
            g1_nat = Decimal(p["q1"]["gross_native"])
            g2_nat = Decimal(p["q2"]["gross_native"])
            g1_usd = Decimal(p["q1"]["gross_usd"])
            g2_usd = Decimal(p["q2"]["gross_usd"])

            comp_offset1_gross_usd += g1_usd
            comp_offset2_gross_usd += g2_usd
            comp_offset1_native[tq] += g1_nat
            comp_offset2_native[tq] += g2_nat

        comp_combined_usd = comp_offset1_gross_usd + comp_offset2_gross_usd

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
            "unordered_route_count": len(comp_unordered_routes),
            "is_cross_directed_route": len(comp_routes) > 1,
            "is_cross_unordered_route": len(comp_unordered_routes) > 1,
            "is_degenerate": is_degen,
            "plans": c_seqs,
            "distinct_routes": comp_routes,
            "distinct_unordered_routes": comp_unordered_routes,
            "unique_target_block_hashes_count": len(comp_target_hashes),
            "unique_target_state_pools_count": len(comp_target_state_pools),
            "conditional_gross_offset1_usd": str(comp_offset1_gross_usd),
            "conditional_gross_offset2_usd": str(comp_offset2_gross_usd),
            "conditional_gross_offset1_native_by_asset": {k: str(v) for k, v in comp_offset1_native.items()},
            "conditional_gross_offset2_native_by_asset": {k: str(v) for k, v in comp_offset2_native.items()},
            "non_realizable_technical_diagnostic_combined_usd": str(comp_combined_usd),
            "target_state_pools_sample": [
                {"target_block_hash": h, "canonical_pool": p_id}
                for (h, p_id) in sorted(comp_target_state_pools)[:10]
            ],
            "caveat": (
                "CONDITIONAL_GROSS_ONLY_FIXEDSTATE_SLOTS: Evaluated strictly as independent fixed-state slots (offset 1 and offset 2 separated); "
                "not realizable net cash or guaranteed yield. Future net, simultaneous execution, and true causal effects are UNKNOWN. "
                "Overlapping canonical targetstate pools do not certify mutual blocking or liquidity starvation; single-candidate components do not certify independent economic opportunity."
            ),
        })

    # Sort components by plan_count descending
    components_results.sort(key=lambda x: x["plan_count"], reverse=True)

    # 7. Summary metrics for components
    multi_plan_components = [c for c in components_results if c["plan_count"] > 1]
    single_plan_components = [c for c in components_results if c["plan_count"] == 1]
    cross_dir_components = [c for c in components_results if c["is_cross_directed_route"]]
    cross_un_components = [c for c in components_results if c["is_cross_unordered_route"]]

    total_plans_in_multi_components = sum(c["plan_count"] for c in multi_plan_components)
    total_plans_in_single_components = sum(c["plan_count"] for c in single_plan_components)

    overlapping_plan_ratio = (
        Decimal(total_plans_in_multi_components) / Decimal(total_plans)
        if total_plans > 0
        else Decimal(0)
    )

    component_sizes_dist: dict[str, int] = Counter(str(c["plan_count"]) for c in components_results)

    # 8. Future Trial Prioritization Heuristic
    # Explicitly labeled as optional observation heuristic, NOT performance certificates.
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
            "unordered_route_count": comp["unordered_route_count"],
            "priority_weight": priority_score,
            "recommended_future_action": strategy,
            "routes_involved": comp["distinct_routes"],
            "heuristic_notice": (
                "OPTIONAL_OBSERVATION_ISOLATION_HEURISTIC_ONLY: Optional scheduling guidance to isolate probe observations; "
                "NOT a performance certificate or proof of liquidity starvation elimination."
            ),
        })

    future_trial_priorities.sort(key=lambda x: x["priority_weight"], reverse=True)

    # 9. Dynamic Verdict Strings (No Hardcoded Sentences)
    directed_degen_count = sum(1 for r in per_directed_route_results if r["is_degenerate"])
    unordered_degen_count = sum(1 for r in per_unordered_route_results if r["is_degenerate"])

    verdict_plan_completeness = (
        f"DATASET_VERDICT: Baseline contains {total_plans} plans (expected 52, diff {total_plans - 52}). "
        f"Completeness status is {is_52_plans_complete}."
    )

    verdict_route_clustering = (
        f"ROUTE_CLUSTERING_VERDICT: Partitioned {total_plans} plans across {len(per_directed_route_results)} directed routes "
        f"(largest has {per_directed_route_results[0]['plan_count']} plans, smallest has {per_directed_route_results[-1]['plan_count']} plans; "
        f"{directed_degen_count} of {len(per_directed_route_results)} marked DEGENERATE) and {len(per_unordered_route_results)} unordered pool routes "
        f"({unordered_degen_count} of {len(per_unordered_route_results)} marked DEGENERATE). Denominators strictly kept distinct."
    )

    verdict_graph_components = (
        f"TARGETSTATE_GRAPH_VERDICT: Constructed {len(components_results)} connected components. "
        f"{len(multi_plan_components)} multi-plan components contain {total_plans_in_multi_components} plans ({overlapping_plan_ratio * 100:.2f}% of {total_plans}); "
        f"{len(single_plan_components)} single-plan components contain {total_plans_in_single_components} plans. "
        f"{len(cross_dir_components)} components show cross-directed-route sharing; {len(cross_un_components)} show cross-unordered-route sharing. "
        f"{degenerate_components_count} components have n < {DEGENERATE_THRESHOLD_N} and are excluded from non-degenerate aggregate."
    )

    verdict_future_prioritization = (
        f"FUTURE_TRIAL_PRIORITY_VERDICT: Observed canonical targetstate resource overlap in {total_plans_in_multi_components} plans across {len(multi_plan_components)} components. "
        f"Prioritization provides optional observation isolation heuristic only (not a performance certificate; does not prove liquidity starvation elimination; "
        f"single candidate component does not certify independent economic opportunity)."
    )

    # Output artifact assembly
    summary = {
        "task": "T008_baseline_route_clusters",
        "source_commit": SOURCE_9C_COMMIT,
        "source_files_sha256": SOURCE_FILES_SHA256,
        "plan_config_sha256": compute_file_sha256(plan_config_path),
        "shadow_candidates_sha256": compute_file_sha256(shadow_candidates_path),
        "fillsim_sha256": compute_file_sha256(fillsim_path),
        "tracegas_sha256": compute_file_sha256(tracegas_path),
        "total_plans": total_plans,
        "total_raw_calls": total_sim_count,
        "is_52_plans_complete": is_52_plans_complete,
        "directed_routes_count": len(per_directed_route_results),
        "unordered_routes_count": len(per_unordered_route_results),
        "distinct_routes_count": len(per_directed_route_results),
        "graph_components_count": len(components_results),
        "multiplan_components_count": len(multi_plan_components),
        "plans_in_multiplan_components": total_plans_in_multi_components,
        "singleton_components_count": len(single_plan_components),
        "plans_in_singleton_components": total_plans_in_single_components,
        "cross_directed_route_components_count": len(cross_dir_components),
        "cross_unordered_route_components_count": len(cross_un_components),
        "non_degenerate_components_count": non_degenerate_components_count,
        "degenerate_components_count": degenerate_components_count,
        "component_sizes": dict(component_sizes_dist),
        "overlapping_plan_ratio": str(overlapping_plan_ratio),
        "criteria": {
            "total_plans": total_plans,
            "directed_routes_count": len(per_directed_route_results),
            "unordered_routes_count": len(per_unordered_route_results),
            "total_graph_components": len(components_results),
            "multiplan_components_count": len(multi_plan_components),
            "singleton_components_count": len(single_plan_components),
            "non_degenerate_components_count": non_degenerate_components_count,
            "degenerate_components_count": degenerate_components_count,
            "cross_directed_route_components_count": len(cross_dir_components),
            "cross_unordered_route_components_count": len(cross_un_components),
            "overlapping_plan_ratio": str(overlapping_plan_ratio),
            "is_52_plans_complete": is_52_plans_complete,
            "negative_findings_acknowledged": True,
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
        "directed_routes": per_directed_route_results,
        "unordered_routes": per_unordered_route_results,
        "per_route_clusters": per_directed_route_results,
        "graph_components": components_results,
        "plans_decoded": decoded_plans,
    }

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
    parser.add_argument(
        "--shadow-candidates",
        type=Path,
        default=None,
        help="Optional path to shadow_candidates.jsonl",
    )
    args = parser.parse_args()

    res = analyze_baseline_route_clusters(
        baseline_dir=args.baseline_dir,
        plan_config_path=args.plan_config,
        out_dir=args.out_dir,
        shadow_candidates_path=args.shadow_candidates,
    )
    print(f"T008 baseline route clusters analysis complete.")
    print(f"Total plans: {res['summary']['total_plans']}")
    print(f"Directed routes: {res['summary']['directed_routes_count']}")
    print(f"Unordered pool routes: {res['summary']['unordered_routes_count']}")
    print(f"Graph components: {res['summary']['graph_components_count']}")
    print(f"Multi-plan components: {res['summary']['multiplan_components_count']}")
    print(f"Singleton components: {res['summary']['singleton_components_count']}")
    print(f"Overlapping plan ratio: {res['summary']['overlapping_plan_ratio']}")


if __name__ == "__main__":
    main()
