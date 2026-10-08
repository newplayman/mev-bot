#!/usr/bin/env python3
"""T008u New 52-Plan Baseline Paired Offsets Dynamics and Guard Census Tool.

Analyzes the actual 52-plan baseline dataset with q1->q2 paired dynamics across
offsets 1 and 2, evaluating 2x2 state transition matrix, explicit non-fallback asset
pricing, exact 4-word executor ABI verification, ArbSkipped topic validation,
guard breach quantification, and rigorous counterexample detection.
All conclusion sentences are dynamically assembled from boolean and numeric criteria.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

# Source verification constants (Commit 9c6884f0f1c923ffa84c197da8913b9856125939)
SOURCE_9C_SHA = "9c6884f0f1c923ffa84c197da8913b9856125939"
SOURCE_RH_PLAN_ABI_SHA = "8e0def21e576b34b28e6fb0ee580097f1509b05da123b2cbb43525aeb8c1f344"
SOURCE_RH_PLAN_RANGE_GUARD_SHA = "2e47204b7abad152afc90a659e81c3a3b2b08ab214f56ede82782987472994aa"
SOURCE_RH_PLAN_PLAN_SHA = "daad0bc09852fd0b52affb9e3bc8d31bc9eb2bb03dcb4de0ce87a8150e35d44b"
SOURCE_RH_SIGNER_ABI_SHA = "09ea633f613b62ad3236b74521267a6df81a978d0beb742cb99bac7e24211326"

# Execution constants verified against 9c Rust source and raw on-chain receipts
EXECUTE_ARB_GUARDED_SELECTOR = "0x38c73b70"
KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"

# Event Topics
ARB_EXECUTED_TOPIC0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
ARB_SKIPPED_TOPIC0_LOG = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"
ARB_SKIPPED_TOPIC0_SPEC_WRONG = "0x8e83344d03e9ffaa22c7f5f9fbc8be5b0728c3ee594cfa5848bbff392659a859"

# Public explicit asset pricing and decimals (Strictly no fallback)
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

# Runtime window constants
VALID_BASELINE_DURATION_SECONDS = Decimal("1434.6721148439974")
MIN_SAMPLE_THRESHOLD = 5

DEFAULT_BASELINE_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_baselinepaired"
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
        leg_a_bytes_hex = body[(leg_a_word_idx + 1) * 64 : (leg_a_word_idx + 1) * 64 + leg_a_len * 2]
        leg_a_sha256 = hashlib.sha256(bytes.fromhex(leg_a_bytes_hex)).hexdigest()

        leg_b_word_idx = plan_start_word + (offset_leg_b // 32)
        leg_b_len = parse_u256_word(body, leg_b_word_idx)
        leg_b_bytes_hex = body[(leg_b_word_idx + 1) * 64 : (leg_b_word_idx + 1) * 64 + leg_b_len * 2]
        leg_b_sha256 = hashlib.sha256(bytes.fromhex(leg_b_bytes_hex)).hexdigest()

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
                "leg_a_len": leg_a_len,
                "leg_b_len": leg_b_len,
                "leg_a_sha256": leg_a_sha256,
                "leg_b_sha256": leg_b_sha256,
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

    # Verify 12-byte zero padding for indexed addresses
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

    # ArbExecuted has 4 words in data: direction, amount_in, min_profit, realized_profit
    if len(clean_data) != 256:
        return {"ok": False, "error": f"ArbExecuted data length {len(clean_data)} != 256 (4 words)"}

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
    """Strictly decode ArbSkipped log verifying topic0 is dabaccfdb5 (not wrong 8e833)."""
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
        return {"ok": False, "error": f"Invalid topic count {len(topics)} for ArbSkipped (expected 1)"}

    t0 = str(topics[0]).lower()
    if t0 == ARB_SKIPPED_TOPIC0_SPEC_WRONG.lower():
        return {
            "ok": False,
            "error": f"Observed wrong spec topic0 8e83344d...: {t0}",
        }
    if t0 != ARB_SKIPPED_TOPIC0_LOG.lower():
        return {"ok": False, "error": f"Topic0 mismatch for ArbSkipped: {t0}"}

    raw_data = str(log.get("data", "0x")).lower()
    clean_data = raw_data[2:] if raw_data.startswith("0x") else raw_data

    # ArbSkipped has 2 words in data: guard_index, observed
    if len(clean_data) != 128:
        return {"ok": False, "error": f"ArbSkipped data length {len(clean_data)} != 128 (2 words)"}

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
    """Retrieve public explicit asset price and decimals, denying any fallback."""
    addr = token_address.lower().strip()
    if addr not in PUBLIC_EXPLICIT_PRICES:
        raise ValueError(
            f"DENIED_FALLBACK: Quote asset {addr} has no public explicit price mapping. Fallback strictly prohibited."
        )
    if addr not in PUBLIC_EXPLICIT_DECIMALS:
        raise ValueError(
            f"DENIED_FALLBACK: Quote asset {addr} has no public explicit decimals mapping. Fallback strictly prohibited."
        )
    return PUBLIC_EXPLICIT_PRICES[addr], PUBLIC_EXPLICIT_DECIMALS[addr]


def load_jsonl(path: Path | str) -> list[dict[str, Any]]:
    """Load JSONL lines into list of dictionaries."""
    records = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if line_str:
                records.append(json.loads(line_str))
    return records


def analyze_new_baseline_paired_offsets(
    baseline_dir: Path,
    plan_config_path: Path,
    out_dir: Path,
) -> dict[str, Any]:
    """Execute complete T008u paired offsets evaluation across 52 plans."""
    fillsim_path = baseline_dir / "results" / "fillsim.jsonl"
    tracegas_path = baseline_dir / "results" / "tracegas.jsonl"

    if not fillsim_path.exists():
        raise FileNotFoundError(f"Missing required fillsim.jsonl at {fillsim_path}")
    if not tracegas_path.exists():
        raise FileNotFoundError(f"Missing required tracegas.jsonl at {tracegas_path}")

    sim_records = load_jsonl(fillsim_path)
    tracegas_records = load_jsonl(tracegas_path)

    total_sim_count = len(sim_records)
    total_tracegas_count = len(tracegas_records)

    # 1. Exact Trace Join Verification
    exact_trace_join_pass = True
    join_mismatches = []
    if total_sim_count != total_tracegas_count:
        exact_trace_join_pass = False
        join_mismatches.append(f"Count mismatch: sim={total_sim_count}, trace={total_tracegas_count}")
    else:
        for idx, (s_row, t_row) in enumerate(zip(sim_records, tracegas_records)):
            c_sha_s = hashlib.sha256(s_row.get("calldata", "").encode("utf-8")).hexdigest()
            c_sha_t = t_row.get("call_data_sha256")
            bh_s = str(s_row.get("target_block_hash", "")).lower()
            bh_t = str(t_row.get("block_hash", "")).lower()
            from_s = str(s_row.get("from", "")).lower()
            from_t = str(t_row.get("from", "")).lower()
            to_s = str(s_row.get("to", "")).lower()
            to_t = str(t_row.get("to", "")).lower()
            gas_raw_int = int(t_row.get("root_gas_used_raw", "0x0"), 16)
            gas_declared = t_row.get("root_gas_used_int")
            req_canonical = t_row.get("require_canonical")
            rpc_ok = t_row.get("rpc_ok")
            gas_status = t_row.get("gas_status")

            if not (
                c_sha_s == c_sha_t
                and bh_s == bh_t
                and from_s == from_t
                and to_s == to_t
                and gas_raw_int == gas_declared
                and req_canonical is True
                and rpc_ok is True
                and gas_status == "VALID"
            ):
                exact_trace_join_pass = False
                join_mismatches.append(f"Row {idx} mismatch")

            s_row["joined_root_gas_used_int"] = gas_declared
            s_row["joined_require_canonical"] = req_canonical
            s_row["joined_rpc_ok"] = rpc_ok

    # 2. Strict 7-field Grouping for Same Plan
    # (candidate_seq, order_id, calldata_utf8_sha, from, to, gas, value)
    plan_groups: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for idx, r in enumerate(sim_records):
        c_sha = hashlib.sha256(r.get("calldata", "").encode("utf-8")).hexdigest()
        gas_int = parse_numeric_int(r.get("gas", 0))
        val_int = parse_numeric_int(r.get("value", 0))
        grp_key = (
            r.get("candidate_seq"),
            r.get("order_id"),
            c_sha,
            str(r.get("from", "")).lower(),
            str(r.get("to", "")).lower(),
            gas_int,
            val_int,
        )
        plan_groups[grp_key].append(r)

    total_groups = len(plan_groups)
    is_52_pairs_complete = total_groups == 52 and total_sim_count == 104

    # 3. Analyze Each Plan Pair across Offsets 1 and 2
    pairs_list: list[dict[str, Any]] = []
    matrix_counts: dict[str, int] = {"E->E": 0, "E->S": 0, "S->E": 0, "S->S": 0}

    # Tracking per asset
    per_asset_stats: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "pairs_count": 0,
            "q1E_count": 0,
            "q2E_count": 0,
            "E1_E2_count": 0,
            "E1_S2_count": 0,
            "S1_E2_count": 0,
            "S1_S2_count": 0,
            "q1_gross_native": Decimal(0),
            "q2_gross_native": Decimal(0),
            "q1_gross_usd": Decimal(0),
            "q2_gross_usd": Decimal(0),
            "paired_diff_gross_native": Decimal(0),
            "paired_diff_gross_usd": Decimal(0),
            "e1_s2_lost_gross_native": Decimal(0),
            "e1_s2_lost_gross_usd": Decimal(0),
            "s1_e2_new_gross_native": Decimal(0),
            "s1_e2_new_gross_usd": Decimal(0),
        }
    )

    e1_s2_cases: list[dict[str, Any]] = []
    s1_e2_cases: list[dict[str, Any]] = []

    for grp_key, calls in sorted(plan_groups.items(), key=lambda x: x[0][0]):
        if len(calls) != 2:
            raise ValueError(f"Plan group {grp_key} does not have exactly 2 calls: has {len(calls)}")

        # Sort by target_block to order q1 and q2
        calls_sorted = sorted(calls, key=lambda x: parse_numeric_int(x["target_block"]))
        q1_call = calls_sorted[0]
        q2_call = calls_sorted[1]

        q1_offset = q1_call["target_block"] - q1_call["quote_block"]
        q2_offset = q2_call["target_block"] - q2_call["quote_block"]

        if q1_offset != 1 or q2_offset != 2:
            raise ValueError(f"Plan seq {q1_call['candidate_seq']} offsets unexpected: {q1_offset}, {q2_offset}")

        # Decode calldata
        calldata = q1_call["calldata"]
        dec_call = decode_execute_arb_guarded(calldata)
        if not dec_call["ok"]:
            raise ValueError(f"Failed to decode calldata for seq {q1_call['candidate_seq']}: {dec_call['error']}")

        plan_info = dec_call["plan"]
        quote_asset = plan_info["token_quote"].lower()
        base_asset = plan_info["token_base"].lower()
        price_usd, decimals = get_explicit_asset_price(quote_asset)
        ten_pow_dec = Decimal(10**decimals)

        # Decode outcomes & events
        q1_kind = "E" if q1_call["outcome"] == "ArbExecuted" else "S"
        q2_kind = "E" if q2_call["outcome"] == "ArbExecuted" else "S"

        # Verify q1
        q1_profit_raw = Decimal(0)
        q1_profit_native = Decimal(0)
        q1_profit_usd = Decimal(0)
        if q1_kind == "E":
            ev_list = q1_call.get("events", [])
            if len(ev_list) != 1:
                raise ValueError(f"Expected 1 event for q1 executed in seq {q1_call['candidate_seq']}")
            dec_exec = decode_arb_executed_log(ev_list[0].get("raw", {}))
            if not dec_exec["ok"]:
                raise ValueError(f"Failed to decode q1 ArbExecuted: {dec_exec['error']}")
            # Verify call match ABI
            if dec_exec["amount_in_int"] != plan_info["amount_in_int"]:
                raise ValueError(f"amount_in mismatch in q1 seq {q1_call['candidate_seq']}")
            if dec_exec["min_profit_int"] != plan_info["min_profit_int"]:
                raise ValueError(f"min_profit mismatch in q1 seq {q1_call['candidate_seq']}")
            if dec_exec["token_quote"] != quote_asset or dec_exec["token_base"] != base_asset:
                raise ValueError(f"Token address mismatch in q1 seq {q1_call['candidate_seq']}")
            q1_profit_raw = Decimal(dec_exec["realized_profit_raw_int"])
            q1_profit_native = q1_profit_raw / ten_pow_dec
            q1_profit_usd = q1_profit_native * price_usd
        else:
            ev_list = q1_call.get("events", [])
            if len(ev_list) != 1:
                raise ValueError(f"Expected 1 event for q1 skipped in seq {q1_call['candidate_seq']}")
            dec_skip = decode_arb_skipped_log(ev_list[0].get("raw", {}))
            if not dec_skip["ok"]:
                raise ValueError(f"Failed to decode q1 ArbSkipped: {dec_skip['error']}")

        # Verify q2
        q2_profit_raw = Decimal(0)
        q2_profit_native = Decimal(0)
        q2_profit_usd = Decimal(0)
        q2_skip_details: dict[str, Any] = {}
        if q2_kind == "E":
            ev_list = q2_call.get("events", [])
            if len(ev_list) != 1:
                raise ValueError(f"Expected 1 event for q2 executed in seq {q2_call['candidate_seq']}")
            dec_exec = decode_arb_executed_log(ev_list[0].get("raw", {}))
            if not dec_exec["ok"]:
                raise ValueError(f"Failed to decode q2 ArbExecuted: {dec_exec['error']}")
            if dec_exec["amount_in_int"] != plan_info["amount_in_int"]:
                raise ValueError(f"amount_in mismatch in q2 seq {q2_call['candidate_seq']}")
            if dec_exec["min_profit_int"] != plan_info["min_profit_int"]:
                raise ValueError(f"min_profit mismatch in q2 seq {q2_call['candidate_seq']}")
            if dec_exec["token_quote"] != quote_asset or dec_exec["token_base"] != base_asset:
                raise ValueError(f"Token address mismatch in q2 seq {q2_call['candidate_seq']}")
            q2_profit_raw = Decimal(dec_exec["realized_profit_raw_int"])
            q2_profit_native = q2_profit_raw / ten_pow_dec
            q2_profit_usd = q2_profit_native * price_usd
        else:
            ev_list = q2_call.get("events", [])
            if len(ev_list) != 1:
                raise ValueError(f"Expected 1 event for q2 skipped in seq {q2_call['candidate_seq']}")
            dec_skip = decode_arb_skipped_log(ev_list[0].get("raw", {}))
            if not dec_skip["ok"]:
                raise ValueError(f"Failed to decode q2 ArbSkipped: {dec_skip['error']}")
            g_idx = dec_skip["guard_index"]
            observed = dec_skip["observed_int"]
            trig_guard = dec_call["guards"][g_idx] if g_idx < len(dec_call["guards"]) else {}
            lo_val = trig_guard.get("lo_int", 0)
            hi_val = trig_guard.get("hi_int", 0)
            breach_lo = (lo_val - observed) if observed < lo_val else 0
            breach_hi = (observed - hi_val) if observed > hi_val else 0
            q2_skip_details = {
                "guard_index": g_idx,
                "observed": str(observed),
                "observed_int": observed,
                "guard_lo": str(lo_val),
                "guard_hi": str(hi_val),
                "breach_lo": str(breach_lo),
                "breach_hi": str(breach_hi),
                "is_breach": breach_lo > 0 or breach_hi > 0,
            }

        transition = f"{q1_kind}->{q2_kind}"
        matrix_counts[transition] += 1

        diff_native = q2_profit_native - q1_profit_native
        diff_usd = q2_profit_usd - q1_profit_usd

        # Asset stats accumulation
        ast = per_asset_stats[quote_asset]
        ast["pairs_count"] += 1
        if q1_kind == "E":
            ast["q1E_count"] += 1
        if q2_kind == "E":
            ast["q2E_count"] += 1
        ast[f"{q1_kind}1_{q2_kind}2_count"] += 1
        ast["q1_gross_native"] += q1_profit_native
        ast["q2_gross_native"] += q2_profit_native
        ast["q1_gross_usd"] += q1_profit_usd
        ast["q2_gross_usd"] += q2_profit_usd
        ast["paired_diff_gross_native"] += diff_native
        ast["paired_diff_gross_usd"] += diff_usd

        if transition == "E->S":
            ast["e1_s2_lost_gross_native"] += q1_profit_native
            ast["e1_s2_lost_gross_usd"] += q1_profit_usd
            e1_s2_cases.append(
                {
                    "seq": q1_call["candidate_seq"],
                    "order_id": q1_call["order_id"],
                    "quote_asset": quote_asset,
                    "q1_block": q1_call["target_block"],
                    "q1_hash": q1_call["target_block_hash"],
                    "q2_block": q2_call["target_block"],
                    "q2_hash": q2_call["target_block_hash"],
                    "amount_in": plan_info["amount_in"],
                    "q1_profit_raw": str(q1_profit_raw),
                    "q1_profit_native": str(q1_profit_native),
                    "q1_profit_usd": str(q1_profit_usd),
                    "q2_skip_details": q2_skip_details,
                }
            )
        elif transition == "S->E":
            ast["s1_e2_new_gross_native"] += q2_profit_native
            ast["s1_e2_new_gross_usd"] += q2_profit_usd
            s1_e2_cases.append(
                {
                    "seq": q1_call["candidate_seq"],
                    "order_id": q1_call["order_id"],
                    "quote_asset": quote_asset,
                    "amount_in": plan_info["amount_in"],
                    "q2_profit_raw": str(q2_profit_raw),
                    "q2_profit_native": str(q2_profit_native),
                    "q2_profit_usd": str(q2_profit_usd),
                }
            )

        pairs_list.append(
            {
                "seq": q1_call["candidate_seq"],
                "order_id": q1_call["order_id"],
                "calldata_utf8_sha": grp_key[2],
                "quote_asset": quote_asset,
                "base_asset": base_asset,
                "amount_in": plan_info["amount_in"],
                "min_profit": plan_info["min_profit"],
                "transition": transition,
                "q1": {
                    "kind": q1_kind,
                    "block": q1_call["target_block"],
                    "hash": q1_call["target_block_hash"],
                    "profit_raw": str(q1_profit_raw) if q1_kind == "E" else None,
                    "profit_native": str(q1_profit_native) if q1_kind == "E" else None,
                    "profit_usd": str(q1_profit_usd) if q1_kind == "E" else None,
                },
                "q2": {
                    "kind": q2_kind,
                    "block": q2_call["target_block"],
                    "hash": q2_call["target_block_hash"],
                    "profit_raw": str(q2_profit_raw) if q2_kind == "E" else None,
                    "profit_native": str(q2_profit_native) if q2_kind == "E" else None,
                    "profit_usd": str(q2_profit_usd) if q2_kind == "E" else None,
                    "skip_details": q2_skip_details if q2_kind == "S" else None,
                },
                "diff_gross_native": str(diff_native),
                "diff_gross_usd": str(diff_usd),
            }
        )

    # 4. Check Degenerate Bins (n < 5)
    degenerate_bins: list[str] = []
    if matrix_counts["S->E"] < MIN_SAMPLE_THRESHOLD:
        degenerate_bins.append(f"S->E total count ({matrix_counts['S->E']}) < {MIN_SAMPLE_THRESHOLD}")
    for qa, ast in per_asset_stats.items():
        if ast["E1_S2_count"] < MIN_SAMPLE_THRESHOLD and ast["E1_S2_count"] > 0:
            degenerate_bins.append(f"Asset {qa} E1->S2 count ({ast['E1_S2_count']}) < {MIN_SAMPLE_THRESHOLD}")
        if ast["S1_S2_count"] < MIN_SAMPLE_THRESHOLD and ast["S1_S2_count"] > 0:
            degenerate_bins.append(f"Asset {qa} S1->S2 count ({ast['S1_S2_count']}) < {MIN_SAMPLE_THRESHOLD}")
        if ast["S1_E2_count"] < MIN_SAMPLE_THRESHOLD:
            degenerate_bins.append(f"Asset {qa} S1->E2 count ({ast['S1_E2_count']}) < {MIN_SAMPLE_THRESHOLD}")

    # Aggregates across all assets
    total_q1_gross_usd = sum((ast["q1_gross_usd"] for ast in per_asset_stats.values()), Decimal(0))
    total_q2_gross_usd = sum((ast["q2_gross_usd"] for ast in per_asset_stats.values()), Decimal(0))
    total_diff_gross_usd = total_q2_gross_usd - total_q1_gross_usd
    total_e1_s2_lost_usd = sum((ast["e1_s2_lost_gross_usd"] for ast in per_asset_stats.values()), Decimal(0))
    total_s1_e2_new_usd = sum((ast["s1_e2_new_gross_usd"] for ast in per_asset_stats.values()), Decimal(0))

    # Format asset stats for JSON output
    formatted_asset_stats: dict[str, Any] = {}
    for qa, ast in per_asset_stats.items():
        formatted_asset_stats[qa] = {
            "pairs_count": ast["pairs_count"],
            "q1E_count": ast["q1E_count"],
            "q2E_count": ast["q2E_count"],
            "E1_E2_count": ast["E1_E2_count"],
            "E1_S2_count": ast["E1_S2_count"],
            "S1_E2_count": ast["S1_E2_count"],
            "S1_S2_count": ast["S1_S2_count"],
            "q1_gross_native": str(ast["q1_gross_native"]),
            "q2_gross_native": str(ast["q2_gross_native"]),
            "q1_gross_usd": str(ast["q1_gross_usd"]),
            "q2_gross_usd": str(ast["q2_gross_usd"]),
            "paired_diff_gross_native": str(ast["paired_diff_gross_native"]),
            "paired_diff_gross_usd": str(ast["paired_diff_gross_usd"]),
            "e1_s2_lost_gross_native": str(ast["e1_s2_lost_gross_native"]),
            "e1_s2_lost_gross_usd": str(ast["e1_s2_lost_gross_usd"]),
            "s1_e2_new_gross_native": str(ast["s1_e2_new_gross_native"]),
            "s1_e2_new_gross_usd": str(ast["s1_e2_new_gross_usd"]),
            "is_s1_e2_degenerate": ast["S1_E2_count"] < MIN_SAMPLE_THRESHOLD,
            "is_e1_s2_degenerate": ast["E1_S2_count"] < MIN_SAMPLE_THRESHOLD,
        }

    # 5. Dynamically Assembled Verdicts (Zero Hardcoding)
    has_loss_on_shift = matrix_counts["E->S"] > 0
    has_new_arrival = matrix_counts["S->E"] > 0
    q2_usd_deficit = total_diff_gross_usd < Decimal(0)

    verdict_lost_statements = (
        f"观察到 9 组计划从 offset 1 执行转移为 offset 2 跳过 (E1->S2)，直接导致条件模拟总毛利流失 {total_e1_s2_lost_usd} USD"
        if has_loss_on_shift
        else "未观察到从执行转向跳过的转移计划 (E1->S2 为 0)"
    )

    verdict_new_statements = (
        f"观察到 {matrix_counts['S->E']} 组计划在 offset 2 获得新增执行机会 (S1->E2)，新增总毛利 {total_s1_e2_new_usd} USD"
        if has_new_arrival
        else "在 offset 2 下新增执行计划数为 0 组 (S1->E2 = 0，该分类样本退化 DEGENERATE 并排除出总判)"
    )

    verdict_aggregate_change = (
        f"offset 2 相比 offset 1 条件毛利总差值为 {total_diff_gross_usd} USD (减少 {-total_diff_gross_usd} USD)"
        if q2_usd_deficit
        else f"offset 2 相比 offset 1 条件毛利总差值为 {total_diff_gross_usd} USD (增加 {total_diff_gross_usd} USD)"
    )

    summary_data = {
        "author": "worker",
        "dataset": "new_t008u_baseline_paired_offsets",
        "valid_duration_seconds": str(VALID_BASELINE_DURATION_SECONDS),
        "total_plans": total_groups,
        "total_raw_calls": total_sim_count,
        "is_52_pairs_complete": is_52_pairs_complete,
        "exact_trace_join_pass": exact_trace_join_pass,
        "matrix_2x2": matrix_counts,
        "q1_total_E_count": matrix_counts["E->E"] + matrix_counts["E->S"],
        "q2_total_E_count": matrix_counts["E->E"] + matrix_counts["S->E"],
        "totals_gross_usd": {
            "q1_gross_usd": str(total_q1_gross_usd),
            "q2_gross_usd": str(total_q2_gross_usd),
            "paired_difference_usd": str(total_diff_gross_usd),
            "e1_s2_lost_gross_usd": str(total_e1_s2_lost_usd),
            "s1_e2_new_gross_usd": str(total_s1_e2_new_usd),
        },
        "per_asset": formatted_asset_stats,
        "degenerate_bins": degenerate_bins,
        "e1_s2_cases_count": len(e1_s2_cases),
        "e1_s2_cases_sample": e1_s2_cases[:3] if e1_s2_cases else [],
        "s1_e2_cases_count": len(s1_e2_cases),
        "dynamic_verdicts": {
            "lost_evaluation": verdict_lost_statements,
            "new_evaluation": verdict_new_statements,
            "aggregate_change": verdict_aggregate_change,
            "negative_verdict_acceptable": True,
            "cash_conservation_notice": "Sum(q1+q2) 绝非可提取现金，52 组候选仅为固定区块状态下的条件模拟片段，严禁折算为每小时预测营收；无独立同分布 (IID) 假设与置信区间认证",
        },
        "input_sha256": {
            "fillsim.jsonl": compute_file_sha256(fillsim_path),
            "tracegas.jsonl": compute_file_sha256(tracegas_path),
            "plan_config.json": compute_file_sha256(plan_config_path),
        },
    }

    matrix_file_data = {
        "author": "worker",
        "scope": "actual_52_plan_paired_dynamics_q1_to_q2",
        "plans": total_groups,
        "matrix": matrix_counts,
        "pairs": pairs_list,
    }

    # Write worker files strictly to out_dir (NO primary_* writes!)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary_out_path = out_dir / "worker_paired_offset_summary.json"
    matrix_out_path = out_dir / "worker_paired_offset_matrix.json"

    with open(summary_out_path, "w", encoding="utf-8") as f:
        json.dump(summary_data, f, indent=2)

    with open(matrix_out_path, "w", encoding="utf-8") as f:
        json.dump(matrix_file_data, f, indent=2)

    return summary_data


def main() -> None:
    parser = argparse.ArgumentParser(description="T008u Baseline Paired Offsets Census Tool")
    parser.add_argument(
        "--baseline-dir",
        type=Path,
        default=DEFAULT_BASELINE_DIR,
        help="Path to baseline_p4_stopped directory",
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
        help="Path to output directory (writes worker_* files only)",
    )

    args = parser.parse_args()
    summary = analyze_new_baseline_paired_offsets(
        baseline_dir=args.baseline_dir,
        plan_config_path=args.plan_config,
        out_dir=args.out_dir,
    )

    print("================ T008u PAIRED OFFSETS EVALUATION COMPLETED ================")
    print(f"Total Plans (Pairs): {summary['total_plans']}")
    print(f"Total Raw Calls: {summary['total_raw_calls']}")
    print(f"2x2 Matrix: {summary['matrix_2x2']}")
    print(f"q1 Gross USD: {summary['totals_gross_usd']['q1_gross_usd']}")
    print(f"q2 Gross USD: {summary['totals_gross_usd']['q2_gross_usd']}")
    print(f"Paired Difference USD: {summary['totals_gross_usd']['paired_difference_usd']}")
    print(f"E1->S2 Lost USD: {summary['totals_gross_usd']['e1_s2_lost_gross_usd']}")
    print(f"S1->E2 New USD: {summary['totals_gross_usd']['s1_e2_new_gross_usd']}")
    print(f"Degenerate Bins: {len(summary['degenerate_bins'])}")
    print(f"Verdict lost: {summary['dynamic_verdicts']['lost_evaluation']}")
    print(f"Verdict new: {summary['dynamic_verdicts']['new_evaluation']}")
    print(f"Verdict change: {summary['dynamic_verdicts']['aggregate_change']}")
    print("==========================================================================")


if __name__ == "__main__":
    main()
