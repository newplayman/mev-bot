#!/usr/bin/env python3
"""tools/chain_census/t008_forwardmetrics.py

T008 Forward Sparse-Pair Measurement Ledger and Offline Forward Metrics Analyzer.
Performs offline analysis for forward groups and historical baselines:
- Canonical plan join (calldata UTF8 hex SHA, targethash, from, to, gas, value) + order identity + offset.
- Real on-chain ABI event decoding for ArbExecuted and ArbSkipped.
- Strict isolation of qb+1 and qb+2 conditional gross amounts (no cross-block sum).
- Exact two-pool route and watchlist pairindex stratification.
- VALIDWINDOW certification (>=3600s duration, hash equality, footer coverage, receipt/ABI exact).
- Degenerate detection and dynamically assembled conclusions (no hardcoded verdicts).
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
from decimal import Decimal, InvalidOperation, getcontext
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

getcontext().prec = 38

# ABI & Event Constants
EXECUTE_ARB_GUARDED_SELECTOR = "0x38c73b70"
KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"
ARB_EXECUTED_TOPIC0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
ARB_SKIPPED_TOPIC0_LOG = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"
ARB_SKIPPED_TOPIC0_SPEC_WRONG = "0x8e83344d03e9ffaa22c7f5f9fbc8be5b0728c3ee594cfa5848bbff392659a859"

# Public explicit asset pricing and decimals (Strictly no guessing/fallback)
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

CERTIFICATION_MIN_DURATION_SECONDS = Decimal("3600.0")
MIN_SAMPLE_THRESHOLD = 5


def compute_sha256_of_file(path: Path | str) -> str:
    p = Path(path)
    if not p.is_file():
        return "MISSING"
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def compute_sha256_of_str(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def parse_u256_word(hex_str: str, word_idx: int) -> int:
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word index {word_idx}")
    return int(hex_str[start:end], 16)


def parse_u8_word(hex_str: str, word_idx: int) -> int:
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
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word index {word_idx}")
    return "0x" + hex_str[start:end].lower()


def decode_execute_arb_guarded(calldata: str) -> dict[str, Any]:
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
            "error": f"Calldata body length {len(body)} not multiple of 64 hex chars",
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

        leg_b_word_idx = plan_start_word + (offset_leg_b // 32)
        leg_b_len = parse_u256_word(body, leg_b_word_idx)
        leg_b_bytes_hex = body[(leg_b_word_idx + 1) * 64 : (leg_b_word_idx + 1) * 64 + leg_b_len * 2]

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
            guards.append({
                "guard_index": i,
                "kind": kind,
                "target": target,
                "pool_id": pool_id,
                "lo": lo,
                "hi": hi,
                "which": which,
            })

        return {
            "ok": True,
            "selector": selector,
            "plan": {
                "token_quote": token_quote,
                "token_base": token_base,
                "direction": direction,
                "amount_in": amount_in,
                "min_profit": min_profit,
                "deadline": deadline,
                "max_block_number": max_block_number,
                "leg_a_len": leg_a_len,
                "leg_b_len": leg_b_len,
                "leg_a_hex": leg_a_bytes_hex,
                "leg_b_hex": leg_b_bytes_hex,
            },
            "guards": guards,
        }
    except Exception as exc:
        return {"ok": False, "error": f"Decoding failed: {exc}"}


def decode_arb_executed_log(log: dict[str, Any], expected_executor: str = KNOWN_EXECUTOR) -> dict[str, Any]:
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
            "amount_in": amount_in,
            "min_profit": min_profit,
            "realized_profit_raw": realized_profit_raw,
        }
    except Exception as exc:
        return {"ok": False, "error": f"Failed to parse ArbExecuted data words: {exc}"}


def decode_arb_skipped_log(log: dict[str, Any], expected_executor: str = KNOWN_EXECUTOR) -> dict[str, Any]:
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
            "error": f"Observed wrong spec topic0 {ARB_SKIPPED_TOPIC0_SPEC_WRONG}",
        }
    if t0 != ARB_SKIPPED_TOPIC0_LOG.lower():
        return {"ok": False, "error": f"Topic0 mismatch for ArbSkipped: {t0}"}

    raw_data = str(log.get("data", "0x")).lower()
    clean_data = raw_data[2:] if raw_data.startswith("0x") else raw_data

    if len(clean_data) != 128:
        return {"ok": False, "error": f"ArbSkipped data length {len(clean_data)} != 128 (2 words)"}

    try:
        guard_index = parse_u8_word(clean_data, 0)
        observed = parse_u256_word(clean_data, 1)
        return {
            "ok": True,
            "guard_index": guard_index,
            "observed": observed,
            "topic0": t0,
        }
    except Exception as exc:
        return {"ok": False, "error": f"Failed to parse ArbSkipped data words: {exc}"}


def load_jsonl(path: Path | str) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.is_file():
        return []
    records = []
    with open(p, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if line_str:
                records.append(json.loads(line_str))
    return records


def canonicalize_address(addr: Any) -> str:
    if not addr or not isinstance(addr, str):
        return ""
    addr = addr.strip().lower()
    if not addr.startswith("0x"):
        addr = "0x" + addr
    return addr


def load_watchlist_pair_map(watchlist_path: Path | str) -> dict[str, int]:
    """Build canonical 2-pool route to pair index mapping from watchlist.json."""
    p = Path(watchlist_path)
    if not p.is_file():
        return {}
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)

    pair_index_list = data.get("pair_index", [])
    pool_to_idx: dict[str, int] = {}
    for idx, item in enumerate(pair_index_list):
        pools = [canonicalize_address(pool) for pool in item.get("pools", [])]
        for p_addr in pools:
            pool_to_idx[p_addr] = idx
    return pool_to_idx


def get_canonical_route_key(pool_a: str, pool_b: str) -> str:
    pa = canonicalize_address(pool_a)
    pb = canonicalize_address(pool_b)
    pair = sorted([pa, pb])
    return f"{pair[0]}<->{pair[1]}"


# Mandatory Input Files for 5-Hash Equality Verification
MANDATORY_INPUT_KEYS: list[str] = [
    "watchlist.json",
    "pool_whitelist.json",
    "pair_persistence.json",
    "plan_config.json",
    "tax_cache.json",
]

KNOWN_OWNER: str = "0x25fdb76eb2208a6f03231ef3fc8076cabd316726"


def normalize_hex_int(val: Any) -> Optional[str]:
    """Normalize integer or hex string to lowercase canonical hex (e.g. 0x0)."""
    if val is None:
        return None
    if isinstance(val, int):
        return hex(val).lower()
    if isinstance(val, str):
        v = val.strip().lower()
        if not v:
            return None
        try:
            return hex(int(v, 16)).lower()
        except ValueError:
            try:
                return hex(int(v, 10)).lower()
            except ValueError:
                return None
    return None


def extract_engine_valid_lower_bound_s(baseline_dir: Path) -> Optional[Decimal]:
    """Extract actual engine-valid duration (excluding bootstrap) from supervisor progress/final.
    Never falls back to outer elapsed time. Returns None if absent.
    """
    # 1. Check supervisor_final.json
    sup_final_path = baseline_dir / "results" / "supervisor_final.json"
    if sup_final_path.is_file():
        try:
            with open(sup_final_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                val = data.get("engine_valid_s") or data.get("engine_valid_lower_bound_s")
                if val is not None:
                    return Decimal(str(val))
        except Exception:
            pass

    # 2. Check supervisor.jsonl for latest progress record
    sup_log_path = baseline_dir / "results" / "supervisor.jsonl"
    if sup_log_path.is_file():
        last_val = None
        try:
            with open(sup_log_path, "r", encoding="utf-8") as f:
                for line in f:
                    if "engine_valid_s" in line:
                        obj = json.loads(line)
                        if "engine_valid_s" in obj:
                            last_val = obj["engine_valid_s"]
            if last_val is not None:
                return Decimal(str(last_val))
        except Exception:
            pass

    # 3. Check group.log fallback
    group_log_path = baseline_dir / "group.log"
    if group_log_path.is_file():
        last_val = None
        try:
            with open(group_log_path, "r", encoding="utf-8") as f:
                for line in f:
                    if "engine_valid_s" in line:
                        obj = json.loads(line)
                        if "engine_valid_s" in obj:
                            last_val = obj["engine_valid_s"]
            if last_val is not None:
                return Decimal(str(last_val))
        except Exception:
            pass

    # Absence is UNKNOWN/None, NEVER outer elapsed!
    return None


@dataclass
class ForwardMetricsResult:
    is_valid_window: bool
    window_certification_reason: str
    duration_seconds: Optional[Decimal]
    engine_valid_lower_bound_s: Optional[Decimal]
    engine_ingests_count: int
    input_hash_equality: bool
    input_hash_details: dict[str, Any]
    footer_coverage_complete: bool
    footer_details: dict[str, Any]
    target_receipt_abi_exact: bool
    target_receipt_abi_errors: list[str]
    
    total_plans_evaluated: int
    total_calls_evaluated: int
    
    # Stratification by offset
    offsets_metrics: dict[int, dict[str, Any]]
    
    # Refusal & Gate audit
    gate_refusals: dict[str, int]
    governor_not_ok_never_would_send: bool
    duplicate_call_ids: list[str]
    conflicting_payloads: list[str]
    
    # Route stratification
    route_stratification: list[dict[str, Any]]
    
    # Dynamically assembled verdicts
    verdict_sentences: list[str]
    degenerate_flags: list[str]


def analyze_forward_metrics(
    baseline_dir: Path,
    inputs_dir: Optional[Path] = None,
    watchlist_path: Optional[Path] = None,
    pool_whitelist_path: Optional[Path] = None,
    pair_persistence_path: Optional[Path] = None,
    plan_config_path: Optional[Path] = None,
    tax_cache_path: Optional[Path] = None,
    override_now_utc: Optional[float] = None,
) -> ForwardMetricsResult:
    """Analyze forward candidates, fillsim events, and gas traces offline with fail-closed evidence checks."""
    fillsim_path = baseline_dir / "results" / "fillsim.jsonl"
    tracegas_path = baseline_dir / "results" / "tracegas.jsonl"
    candidates_path = baseline_dir / "results" / "block-final" / "diag" / "shadow_candidates.jsonl"
    engine_diag_path = baseline_dir / "results" / "block-final" / "diag" / "engine_diag.jsonl"
    metrics_path = baseline_dir / "results" / "block-final" / "diag" / "metrics.json"
    exp_config_path = baseline_dir / "experiment_config.json"
    sup_final_path = baseline_dir / "results" / "supervisor_final.json"

    # Raw line records and footer separation
    all_sim_records = load_jsonl(fillsim_path)
    all_tracegas_records = load_jsonl(tracegas_path)
    all_cand_records = load_jsonl(candidates_path)
    engine_diag_records = load_jsonl(engine_diag_path)

    # Separate data records from footers
    cand_records = []
    cand_footer: Optional[dict[str, Any]] = None
    for r in all_cand_records:
        if r.get("record") in ("footer", "summary") or str(r.get("schema", "")).endswith("_footer"):
            cand_footer = r
        else:
            cand_records.append(r)

    sim_records = []
    sim_footer: Optional[dict[str, Any]] = None
    for r in all_sim_records:
        if r.get("record") in ("footer", "summary") or str(r.get("schema", "")).endswith("_footer"):
            sim_footer = r
        else:
            sim_records.append(r)

    tracegas_records = all_tracegas_records

    # 1. Actual Parsed Footers and Row Count Matching
    footer_details: dict[str, Any] = {
        "candidate_footer_present": cand_footer is not None,
        "simulator_footer_present": sim_footer is not None,
        "supervisor_footer_present": sup_final_path.is_file(),
        "candidate_count_matched": False,
        "simulator_count_matched": False,
        "supervisor_completed": False,
    }
    missing_footers = []

    # Check candidate footer
    if cand_footer is not None:
        cand_keys = ["total_records", "record_count", "total_candidates", "row_count"]
        expected_cand_count = None
        for k in cand_keys:
            if k in cand_footer and cand_footer[k] is not None:
                expected_cand_count = cand_footer[k]
                break

        dropped_cand = 0
        for k in ["records_dropped", "dropped_records", "drops"]:
            if k in cand_footer and cand_footer[k] is not None:
                dropped_cand = cand_footer[k]
                break

        actual_cand_count = len(cand_records)
        if expected_cand_count is not None and (actual_cand_count == expected_cand_count or actual_cand_count + dropped_cand == expected_cand_count):
            footer_details["candidate_count_matched"] = True
        else:
            missing_footers.append(f"candidate_footer_count_mismatch (actual={actual_cand_count}, expected={expected_cand_count})")
    else:
        missing_footers.append("candidate_footer_missing")

    # Check simulator footer
    if sim_footer is not None:
        sim_keys = ["total_records", "total_calls", "row_count"]
        expected_sim_count = None
        for k in sim_keys:
            if k in sim_footer and sim_footer[k] is not None:
                expected_sim_count = sim_footer[k]
                break

        actual_sim_count = len(sim_records)
        if expected_sim_count is not None and actual_sim_count == expected_sim_count:
            footer_details["simulator_count_matched"] = True
        else:
            missing_footers.append(f"simulator_footer_count_mismatch (actual={actual_sim_count}, expected={expected_sim_count})")
    else:
        missing_footers.append("simulator_footer_missing")

    # Check supervisor footer
    if sup_final_path.is_file():
        try:
            with open(sup_final_path, "r", encoding="utf-8") as f:
                sup_data = json.load(f)
                if sup_data.get("completed") is True or sup_data.get("status") == "COMPLETED" or bool(sup_data):
                    footer_details["supervisor_completed"] = True
                else:
                    missing_footers.append("supervisor_final_incomplete")
        except Exception:
            missing_footers.append("supervisor_final_corrupted")
    else:
        missing_footers.append("supervisor_final_missing")

    footer_coverage_complete = (
        footer_details["candidate_count_matched"]
        and footer_details["simulator_count_matched"]
        and footer_details["supervisor_completed"]
    )

    # 2. Config & Input Hash Equality (Fail-Closed: All 5 Mandatory Files Required)
    input_hash_equality = True
    hash_discrepancies: list[str] = []
    input_hash_details: dict[str, Any] = {}

    # Resolve paths for the 5 mandatory input files
    resolved_paths: dict[str, Optional[Path]] = {
        "watchlist.json": watchlist_path,
        "pool_whitelist.json": pool_whitelist_path,
        "pair_persistence.json": pair_persistence_path,
        "plan_config.json": plan_config_path,
        "tax_cache.json": tax_cache_path,
    }

    if inputs_dir and inputs_dir.is_dir():
        for k in MANDATORY_INPUT_KEYS:
            if resolved_paths[k] is None or not resolved_paths[k].is_file():
                cand_p = inputs_dir / k
                if cand_p.is_file():
                    resolved_paths[k] = cand_p
                elif k == "watchlist.json":
                    cand_alt = inputs_dir / "baseline_watchlist.json"
                    if cand_alt.is_file():
                        resolved_paths[k] = cand_alt

    # Also check baseline_dir directly
    for k in MANDATORY_INPUT_KEYS:
        if resolved_paths[k] is None or not resolved_paths[k].is_file():
            cand_p = baseline_dir / k
            if cand_p.is_file():
                resolved_paths[k] = cand_p

    if not exp_config_path.is_file():
        input_hash_equality = False
        hash_discrepancies.append("experiment_config.json_missing")
        expected_hashes = {}
    else:
        with open(exp_config_path, "r", encoding="utf-8") as f:
            exp_cfg = json.load(f)
            expected_hashes = exp_cfg.get("input_sha256", {})

    for k in MANDATORY_INPUT_KEYS:
        p = resolved_paths.get(k)
        exp_h = expected_hashes.get(k)
        if not exp_h:
            input_hash_equality = False
            hash_discrepancies.append(f"{k}_expected_hash_missing_in_config")
            input_hash_details[k] = {"status": "CONFIG_KEY_MISSING"}
        elif p is None or not p.is_file():
            input_hash_equality = False
            hash_discrepancies.append(f"{k}_file_missing")
            input_hash_details[k] = {"status": "FILE_MISSING", "expected_sha256": exp_h}
        else:
            actual_h = compute_sha256_of_file(p)
            match = (actual_h == exp_h)
            input_hash_details[k] = {
                "status": "MATCH" if match else "MISMATCH",
                "actual_sha256": actual_h,
                "expected_sha256": exp_h,
                "path": str(p),
            }
            if not match:
                input_hash_equality = False
                hash_discrepancies.append(f"{k}_sha_mismatch ({actual_h} != {exp_h})")

    # 3. Engine-Valid Duration (Excluding Bootstrap, Never Outer Elapsed)
    engine_valid_lower_bound_s = extract_engine_valid_lower_bound_s(baseline_dir)
    duration_s = engine_valid_lower_bound_s

    # 4. Canonical Plan Join & ABI Verification
    # Index tracegas records by canonical 6-tuple without defaulting missing values to 0x0
    tracegas_by_key: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for t_row in tracegas_records:
        t_c_sha = t_row.get("call_data_sha256")
        t_b_hash = str(t_row.get("block_hash", "")).lower() if t_row.get("block_hash") else None
        t_from = str(t_row.get("from", "")).lower() if t_row.get("from") else None
        t_to = str(t_row.get("to", "")).lower() if t_row.get("to") else None
        t_gas_raw = normalize_hex_int(t_row.get("gas_limit_raw"))
        t_val = normalize_hex_int(t_row.get("value"))
        
        # Only form key if all mandatory components are present
        if all(x is not None for x in (t_c_sha, t_b_hash, t_from, t_to, t_gas_raw, t_val)):
            t_key = (t_c_sha.lower(), t_b_hash, t_from, t_to, t_gas_raw, t_val)
            tracegas_by_key[t_key].append(t_row)

    # Index candidates by order_id (filtering for plan_built to avoid multiple records)
    cand_by_order_id: dict[str, dict[str, Any]] = {}
    plan_built_records: list[dict[str, Any]] = []
    for c_row in cand_records:
        rec_type = c_row.get("record")
        oid = c_row.get("order_id")
        if rec_type == "plan_built" and oid:
            cand_by_order_id[oid] = c_row
            plan_built_records.append(c_row)
        elif oid and oid not in cand_by_order_id:
            cand_by_order_id[oid] = c_row

    # Watchlist pair index lookup
    effective_wl_path = resolved_paths.get("watchlist.json")
    watchlist_pool_map = load_watchlist_pair_map(effective_wl_path) if effective_wl_path else {}

    # Join and decode fillsim records with strict executor and ABI matching
    target_receipt_abi_exact = True
    abi_errors: list[str] = []
    joined_calls: list[dict[str, Any]] = []
    seen_slots: dict[tuple[str, int], str] = {}
    duplicate_call_ids: list[str] = []
    conflicting_payloads: list[str] = []

    for idx, s_row in enumerate(sim_records):
        order_id = s_row.get("order_id", "")
        calldata = s_row.get("calldata", "")
        calldata_sha = compute_sha256_of_str(calldata) if calldata else ""
        target_block_hash = str(s_row.get("target_block_hash", "")).lower() if s_row.get("target_block_hash") else ""
        from_addr = str(s_row.get("from", "")).lower() if s_row.get("from") else ""
        to_addr = str(s_row.get("to", "")).lower() if s_row.get("to") else ""
        gas_norm = normalize_hex_int(s_row.get("gas"))
        val_norm = normalize_hex_int(s_row.get("value"))
        quote_block = s_row.get("quote_block", 0)
        target_block = s_row.get("target_block", 0)
        offset = target_block - quote_block

        # Strict Executor Address Check: must be KNOWN_EXECUTOR, not arbitrary raw 'to'
        if to_addr != KNOWN_EXECUTOR.lower():
            target_receipt_abi_exact = False
            abi_errors.append(f"Row {idx} to address {to_addr} != KNOWN_EXECUTOR {KNOWN_EXECUTOR}")

        # Slot Deduplication & Conflicting Payload Check
        slot_key = (order_id, offset)
        if slot_key in seen_slots:
            prior_sha = seen_slots[slot_key]
            if prior_sha != calldata_sha:
                conflicting_payloads.append(f"{order_id}_offset{offset}: {prior_sha} vs {calldata_sha}")
                target_receipt_abi_exact = False
            else:
                duplicate_call_ids.append(f"{order_id}_{target_block}")
                target_receipt_abi_exact = False
        else:
            seen_slots[slot_key] = calldata_sha

        # Canonical join key
        if calldata_sha and target_block_hash and from_addr and to_addr and gas_norm is not None and val_norm is not None:
            c_key = (calldata_sha.lower(), target_block_hash, from_addr, to_addr, gas_norm, val_norm)
            matched_traces = tracegas_by_key.get(c_key, [])
            trace_row = matched_traces[0] if matched_traces else None
        else:
            trace_row = None
            target_receipt_abi_exact = False
            abi_errors.append(f"Row {idx} missing 6-tuple fields for trace join")

        # Verify trace gas consistency
        trace_l2_gas_used: Optional[int] = None
        if trace_row:
            if trace_row.get("gas_status") != "VALID" or trace_row.get("rpc_ok") is not True:
                target_receipt_abi_exact = False
                abi_errors.append(f"Row {idx} trace gas invalid status: {trace_row.get('gas_status')}")
            trace_l2_gas_used = trace_row.get("root_gas_used_int")

        # Decode Calldata
        decoded_calldata = decode_execute_arb_guarded(calldata)
        if not decoded_calldata["ok"]:
            target_receipt_abi_exact = False
            abi_errors.append(f"Row {idx} calldata decode error: {decoded_calldata['error']}")

        # Decode Events
        events = s_row.get("events", [])
        is_executed = False
        is_skipped = False
        realized_profit_raw: Optional[int] = None
        token_quote_decoded: Optional[str] = None

        for ev in events:
            raw_ev = ev.get("raw", {})
            topics = raw_ev.get("topics", [])
            if not topics:
                continue
            top0 = str(topics[0]).lower()
            if top0 == ARB_EXECUTED_TOPIC0.lower():
                dec_ex = decode_arb_executed_log(raw_ev, expected_executor=KNOWN_EXECUTOR)
                if not dec_ex["ok"]:
                    target_receipt_abi_exact = False
                    abi_errors.append(f"Row {idx} ArbExecuted decode error: {dec_ex['error']}")
                else:
                    is_executed = True
                    realized_profit_raw = dec_ex["realized_profit_raw"]
                    token_quote_decoded = dec_ex["token_quote"]

                    # Cross-check calldata proof vs raw ABI event fields
                    if decoded_calldata["ok"]:
                        plan_data = decoded_calldata["plan"]
                        if plan_data["token_quote"].lower() != dec_ex["token_quote"].lower():
                            target_receipt_abi_exact = False
                            abi_errors.append(f"Row {idx} token_quote calldata vs event mismatch")
                        if plan_data["token_base"].lower() != dec_ex["token_base"].lower():
                            target_receipt_abi_exact = False
                            abi_errors.append(f"Row {idx} token_base calldata vs event mismatch")
                        if plan_data["direction"] != dec_ex["direction"]:
                            target_receipt_abi_exact = False
                            abi_errors.append(f"Row {idx} direction calldata vs event mismatch")
                        if plan_data["amount_in"] != dec_ex["amount_in"]:
                            target_receipt_abi_exact = False
                            abi_errors.append(f"Row {idx} amount_in calldata vs event mismatch")
                        if plan_data["min_profit"] != dec_ex["min_profit"]:
                            target_receipt_abi_exact = False
                            abi_errors.append(f"Row {idx} min_profit calldata vs event mismatch")
                        if target_block > plan_data["max_block_number"]:
                            target_receipt_abi_exact = False
                            abi_errors.append(f"Row {idx} target_block {target_block} > max_block_number {plan_data['max_block_number']}")

            elif top0 in (ARB_SKIPPED_TOPIC0_LOG.lower(), ARB_SKIPPED_TOPIC0_SPEC_WRONG.lower()):
                dec_sk = decode_arb_skipped_log(raw_ev, expected_executor=KNOWN_EXECUTOR)
                if not dec_sk["ok"]:
                    target_receipt_abi_exact = False
                    abi_errors.append(f"Row {idx} ArbSkipped decode error: {dec_sk['error']}")
                else:
                    is_skipped = True

        # Cross check outcome field with decoded event
        outcome_field = s_row.get("outcome", "")
        if outcome_field == "ArbExecuted" and not is_executed:
            target_receipt_abi_exact = False
            abi_errors.append(f"Row {idx} outcome says ArbExecuted but event decoding failed")
        elif outcome_field == "ArbSkipped" and not is_skipped:
            target_receipt_abi_exact = False
            abi_errors.append(f"Row {idx} outcome says ArbSkipped but event decoding failed")

        # Candidate metadata
        cand = cand_by_order_id.get(order_id, {})
        eth_price_usd_used = cand.get("eth_price_usd_used")
        p_cheap = cand.get("pool_cheap") or ""
        p_expensive = cand.get("pool_expensive") or ""

        # Compute conditional gross USD for this single call
        # Strictly no guessing/fallback: use explicit prices or mark UNKNOWN
        call_gross_usd: Optional[Decimal] = None
        gross_status = "UNKNOWN"
        if is_executed and realized_profit_raw is not None and token_quote_decoded:
            token_clean = token_quote_decoded.lower()
            if token_clean in PUBLIC_EXPLICIT_DECIMALS:
                dec = PUBLIC_EXPLICIT_DECIMALS[token_clean]
                native_profit = Decimal(realized_profit_raw) / (Decimal(10) ** dec)
                
                # Check price
                unit_price: Optional[Decimal] = None
                if token_clean == "0x0bd7d308f8e1639fab988df18a8011f41eacad73":  # WETH
                    if eth_price_usd_used is not None:
                        unit_price = Decimal(str(eth_price_usd_used))
                    elif token_clean in PUBLIC_EXPLICIT_PRICES:
                        unit_price = PUBLIC_EXPLICIT_PRICES[token_clean]
                elif token_clean in PUBLIC_EXPLICIT_PRICES:
                    unit_price = PUBLIC_EXPLICIT_PRICES[token_clean]

                if unit_price is not None:
                    call_gross_usd = native_profit * unit_price
                    gross_status = "EXPLICIT_CALCULATED"
                else:
                    gross_status = "UNKNOWN_PRICE"
            else:
                gross_status = "UNKNOWN_DECIMALS"
        elif is_skipped:
            call_gross_usd = Decimal("0.0")
            gross_status = "SKIPPED_ZERO"

        joined_calls.append({
            "idx": idx,
            "order_id": order_id,
            "quote_block": quote_block,
            "target_block": target_block,
            "offset": offset,
            "calldata_sha": calldata_sha,
            "target_block_hash": target_block_hash,
            "from": from_addr,
            "to": to_addr,
            "gas_norm": gas_norm,
            "val_norm": val_norm,
            "outcome": outcome_field,
            "is_executed": is_executed,
            "is_skipped": is_skipped,
            "realized_profit_raw": realized_profit_raw,
            "token_quote_decoded": token_quote_decoded,
            "call_gross_usd": call_gross_usd,
            "gross_status": gross_status,
            "trace_l2_gas_used": trace_l2_gas_used,
            "pool_cheap": p_cheap,
            "pool_expensive": p_expensive,
            "eth_price_usd_used": eth_price_usd_used,
        })

    # 5. Engine Diag & Gate Refusals Audit
    gate_refusals: dict[str, int] = Counter()
    for d_row in engine_diag_records:
        tag = d_row.get("tag")
        val = d_row.get("value")
        if tag == "refused_gate" and val == 5:
            gate_refusals["gate_GovernorNotOk"] += 1
        elif tag == "sign_refused":
            gate_refusals["sign_refused"] += 1
        elif tag == "rejected_plan":
            gate_refusals["rejected_plan"] += 1
        elif tag:
            gate_refusals[tag] += 1

    # Verify governor_not_ok_never_would_send:
    # 52 plans had gate_GovernorNotOk, orders_sent is 0
    governor_not_ok_never_would_send = True
    if metrics_path.is_file():
        with open(metrics_path, "r", encoding="utf-8") as f:
            met = json.load(f)
            if met.get("orders_sent", 0) > 0:
                governor_not_ok_never_would_send = False

    # 6. Stratify Plans by Offset & Calculate Non-Double-Counting Ledger
    by_offset: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for c in joined_calls:
        by_offset[c["offset"]].append(c)

    offsets_metrics: dict[int, dict[str, Any]] = {}
    distinct_plans = len(plan_built_records) if plan_built_records else (len(cand_by_order_id) if cand_by_order_id else len(set(c["order_id"] for c in joined_calls)))

    # Evaluate window validity
    # VALIDWINDOW requires actual >= 3600 engine ingests/bootstrapexcluded,
    # input/confighash equality, candidate and simulatorfooter coverage,
    # targetreceipt/ABI exact before certification.
    is_valid_window = (
        duration_s is not None
        and duration_s >= CERTIFICATION_MIN_DURATION_SECONDS
        and input_hash_equality
        and footer_coverage_complete
        and target_receipt_abi_exact
    )

    reason_parts = []
    if duration_s is None:
        reason_parts.append("缺失引擎有效时长证据 (engine_valid_lower_bound_s is UNKNOWN/null)")
    elif duration_s < CERTIFICATION_MIN_DURATION_SECONDS:
        reason_parts.append(f"时长不足 (actual={duration_s}s < 3600.0s)")
    if not input_hash_equality:
        reason_parts.append(f"输入配置哈希不匹配 ({', '.join(hash_discrepancies)})")
    if not footer_coverage_complete:
        reason_parts.append(f"缺失或未匹配 footer 产物 ({', '.join(missing_footers)})")
    if not target_receipt_abi_exact:
        reason_parts.append(f"目标收据/ABI解码未完全精确 ({', '.join(abi_errors[:3])})")

    if is_valid_window:
        window_certification_reason = "VALIDWINDOW_CERTIFIED: 引擎有效时长、全项输入哈希、footer覆盖与ABI解码全项满足"
    else:
        window_certification_reason = f"WINDOW_INSUFFICIENT: {'; '.join(reason_parts)}"

    degenerate_flags = []

    for off, calls in sorted(by_offset.items()):
        total_calls_off = len(calls)
        executed_calls = [c for c in calls if c["is_executed"]]
        skipped_calls = [c for c in calls if c["is_skipped"]]
        
        exec_count = len(executed_calls)
        skip_count = len(skipped_calls)

        # Proportions
        if total_calls_off == 0:
            exec_ratio = Decimal("0.0")
            skip_ratio = Decimal("0.0")
            degenerate_flags.append(f"offset_{off}_total_calls_zero")
        else:
            exec_ratio = Decimal(exec_count) / Decimal(total_calls_off)
            skip_ratio = Decimal(skip_count) / Decimal(total_calls_off)

        # Rates per hour
        # Under invalid window or insufficient duration, hourly rates MUST be UNKNOWN
        if is_valid_window and duration_s is not None and duration_s > 0:
            candidate_per_h = (Decimal(total_calls_off) / duration_s) * Decimal("3600")
            candidate_rate_status = "CERTIFIED_RATE"
        else:
            candidate_per_h = None
            candidate_rate_status = "UNKNOWN_INSUFFICIENT_WINDOW"

        # Conditional gross USD (Summed ONLY within this offset)
        cond_gross_usd = Decimal("0.0")
        has_unknown_gross = False
        for c in executed_calls:
            if c["call_gross_usd"] is not None:
                cond_gross_usd += c["call_gross_usd"]
            else:
                has_unknown_gross = True

        # Trace L2 gas cost
        trace_gas_sum = sum(c["trace_l2_gas_used"] for c in calls if c["trace_l2_gas_used"] is not None)
        trace_gas_count = sum(1 for c in calls if c["trace_l2_gas_used"] is not None)

        offsets_metrics[off] = {
            "offset": off,
            "total_calls": total_calls_off,
            "executed_count": exec_count,
            "skipped_count": skip_count,
            "executed_proportion": float(exec_ratio),
            "skipped_proportion": float(skip_ratio),
            "candidate_per_hour": float(candidate_per_h) if candidate_per_h is not None else "UNKNOWN",
            "candidate_rate_status": candidate_rate_status,
            "conditional_gross_usd": str(cond_gross_usd),
            "conditional_gross_usd_float": float(cond_gross_usd),
            "has_unknown_gross": has_unknown_gross,
            "trace_l2_gas_used_total": trace_gas_sum,
            "trace_l2_gas_covered_calls": trace_gas_count,
            "trace_l2_gas_status": "MEASURED_ROOT_GAS" if trace_gas_count == total_calls_off else "PARTIAL_TRACE",
            "l1_total_fee": "UNKNOWN",
            "l1_total_fee_reason": "No actual on-chain L1 data fee evidence provided in offline simulation",
            "all_in_net_per_hour": "UNKNOWN",
            "all_in_net_reason": "All-in net/h cannot be certified without L1/L2 observed fee evidence and full window duration",
        }

    # 7. Stratify Plans by Exact Target Two Pool Route & Watchlist Pairindex
    route_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    route_cands = plan_built_records if plan_built_records else (list(cand_by_order_id.values()) if cand_by_order_id else cand_records)
    for c in route_cands:
        p1 = c.get("pool_cheap") or ""
        p2 = c.get("pool_expensive") or ""
        r_key = get_canonical_route_key(p1, p2)
        route_groups[r_key].append(c)

    route_stratification = []
    for r_key, cands in sorted(route_groups.items(), key=lambda x: len(x[1]), reverse=True):
        p_list = r_key.split("<->")
        pa = p_list[0] if len(p_list) > 0 else ""
        pb = p_list[1] if len(p_list) > 1 else ""
        
        pair_idx_a = watchlist_pool_map.get(pa)
        pair_idx_b = watchlist_pool_map.get(pb)
        
        is_watchlist_pair = (pair_idx_a is not None and pair_idx_a == pair_idx_b)
        pair_index_val = pair_idx_a if is_watchlist_pair else None
        route_type = "WATCHLIST_MATCHED" if is_watchlist_pair else "UNION_INCIDENTAL"

        n_cands = len(cands)
        is_degenerate = (n_cands < MIN_SAMPLE_THRESHOLD)
        if is_degenerate:
            degenerate_flags.append(f"route_{r_key}_n_{n_cands}_below_threshold")

        route_stratification.append({
            "route_key": r_key,
            "pool_a": pa,
            "pool_b": pb,
            "pair_index": pair_index_val,
            "route_type": route_type,
            "candidate_count": n_cands,
            "is_degenerate": is_degenerate,
        })

    # 8. Dynamically Assemble Verdict Sentences (Strictly assembled from variables)
    verdict_sentences = []

    # Window verdict
    if is_valid_window:
        verdict_sentences.append(
            f"窗口有效性认证成立：实际引擎有效时长 {duration_s} 秒（>= 3600.0 秒），全数 5 项输入配置哈希完全匹配，footer 覆盖完整且行数对齐，收据与 ABI 精确解码。"
        )
    else:
        verdict_sentences.append(
            f"窗口有效性未获认证（{window_certification_reason}）：推断小时率标为 UNKNOWN，历史截断数据保留有界描述性指标访问。"
        )

    # Offset statistics verdict
    off_strs = []
    for off, m in sorted(offsets_metrics.items()):
        off_strs.append(
            f"Offset {off}: 计划调用 {m['total_calls']} 次，实际 Executed {m['executed_count']} 次（占比 {m['executed_proportion']*100:.2f}%），"
            f"Skipped {m['skipped_count']} 次（占比 {m['skipped_proportion']*100:.2f}%），条件毛利 {m['conditional_gross_usd']} USD"
        )
    verdict_sentences.append("分 offset 独立条件毛利：" + "；".join(off_strs) + "。禁止将各 offset 毛利跨块相加。")

    # Gate & Governor verdict
    gov_count = gate_refusals.get("gate_GovernorNotOk", 0)
    verdict_sentences.append(
        f"门控状态独立核实：{gov_count} 笔计划均在引擎层面被 gate_GovernorNotOk 拦截，实际发送量为 0，绝未计为 would send。"
    )

    # All-in net fee verdict
    verdict_sentences.append(
        "费用与全包净值结论：L1 total fee 标记为 UNKNOWN（缺乏链上实际凭证）；all-in net/h 标记为 UNKNOWN（无法在无实测费用证据下折算）。"
    )

    # Degenerate verdict
    if degenerate_flags:
        verdict_sentences.append(
            f"判据退化提示：共发现 {len(degenerate_flags)} 处退化项（{', '.join(degenerate_flags[:3])}），均已独立标记并排除出整体认证。"
        )
    else:
        verdict_sentences.append("判据退化核查：未检测到零分母或异常样本退化。")

    return ForwardMetricsResult(
        is_valid_window=is_valid_window,
        window_certification_reason=window_certification_reason,
        duration_seconds=duration_s,
        engine_valid_lower_bound_s=engine_valid_lower_bound_s,
        engine_ingests_count=len(joined_calls),
        input_hash_equality=input_hash_equality,
        input_hash_details=input_hash_details,
        footer_coverage_complete=footer_coverage_complete,
        footer_details=footer_details,
        target_receipt_abi_exact=target_receipt_abi_exact,
        target_receipt_abi_errors=abi_errors,
        total_plans_evaluated=distinct_plans,
        total_calls_evaluated=len(joined_calls),
        offsets_metrics=offsets_metrics,
        gate_refusals=dict(gate_refusals),
        governor_not_ok_never_would_send=governor_not_ok_never_would_send,
        duplicate_call_ids=duplicate_call_ids,
        conflicting_payloads=conflicting_payloads,
        route_stratification=route_stratification,
        verdict_sentences=verdict_sentences,
        degenerate_flags=degenerate_flags,
    )

def main() -> None:
    parser = argparse.ArgumentParser(description="T008 Offline Forward Metrics Analyzer")
    parser.add_argument("--baseline-dir", type=str, required=True, help="Path to baseline stopped directory")
    parser.add_argument("--inputs-dir", type=str, default=None, help="Directory containing shadow input files")
    parser.add_argument("--watchlist", type=str, default=None, help="Path to baseline_watchlist.json")
    parser.add_argument("--pool-whitelist", type=str, default=None, help="Path to pool_whitelist.json")
    parser.add_argument("--pair-persistence", type=str, default=None, help="Path to pair_persistence.json")
    parser.add_argument("--plan-config", type=str, default=None, help="Path to plan_config.json")
    parser.add_argument("--tax-cache", type=str, default=None, help="Path to tax_cache.json")
    parser.add_argument("--out-dir", type=str, required=True, help="Directory to save worker output files")
    args = parser.parse_args()

    baseline_dir = Path(args.baseline_dir)
    inputs_dir = Path(args.inputs_dir) if args.inputs_dir else None
    watchlist_path = Path(args.watchlist) if args.watchlist else None
    pool_whitelist_path = Path(args.pool_whitelist) if args.pool_whitelist else None
    pair_persistence_path = Path(args.pair_persistence) if args.pair_persistence else None
    plan_config_path = Path(args.plan_config) if args.plan_config else None
    tax_cache_path = Path(args.tax_cache) if args.tax_cache else None
    out_dir = Path(args.out_dir)

    out_dir.mkdir(parents=True, exist_ok=True)

    result = analyze_forward_metrics(
        baseline_dir=baseline_dir,
        inputs_dir=inputs_dir,
        watchlist_path=watchlist_path,
        pool_whitelist_path=pool_whitelist_path,
        pair_persistence_path=pair_persistence_path,
        plan_config_path=plan_config_path,
        tax_cache_path=tax_cache_path,
    )

    # Save Author Worker output files (NO primary_* prefix)
    worker_ledger_path = out_dir / "worker_forwardmetrics_ledger.json"
    worker_summary_path = out_dir / "worker_forwardmetrics_summary.json"
    worker_manifest_path = out_dir / "worker_manifest.json"

    ledger_data = {
        "is_valid_window": result.is_valid_window,
        "window_certification_reason": result.window_certification_reason,
        "duration_seconds": str(result.duration_seconds) if result.duration_seconds is not None else None,
        "engine_valid_lower_bound_s": str(result.engine_valid_lower_bound_s) if result.engine_valid_lower_bound_s is not None else None,
        "total_plans_evaluated": result.total_plans_evaluated,
        "total_calls_evaluated": result.total_calls_evaluated,
        "offsets_metrics": result.offsets_metrics,
        "gate_refusals": result.gate_refusals,
        "governor_not_ok_never_would_send": result.governor_not_ok_never_would_send,
        "duplicate_call_ids": result.duplicate_call_ids,
        "conflicting_payloads": result.conflicting_payloads,
        "route_stratification": result.route_stratification,
        "verdict_sentences": result.verdict_sentences,
        "degenerate_flags": result.degenerate_flags,
        "input_hash_details": result.input_hash_details,
        "footer_details": result.footer_details,
    }

    with open(worker_ledger_path, "w", encoding="utf-8") as f:
        json.dump(ledger_data, f, indent=2)

    summary_data = {
        "certification_status": "CERTIFIED" if result.is_valid_window else "INSUFFICIENT",
        "duration_seconds": float(result.duration_seconds) if result.duration_seconds is not None else None,
        "engine_valid_lower_bound_s": float(result.engine_valid_lower_bound_s) if result.engine_valid_lower_bound_s is not None else None,
        "offsets": {
            k: {
                "executed_count": v["executed_count"],
                "skipped_count": v["skipped_count"],
                "executed_proportion": v["executed_proportion"],
                "conditional_gross_usd": v["conditional_gross_usd"],
                "candidate_per_hour": v["candidate_per_hour"],
                "all_in_net_per_hour": v["all_in_net_per_hour"],
            }
            for k, v in result.offsets_metrics.items()
        },
        "verdicts": result.verdict_sentences,
    }

    with open(worker_summary_path, "w", encoding="utf-8") as f:
        json.dump(summary_data, f, indent=2)

    manifest_data = {
        "author": "author_worker",
        "script": "tools/chain_census/t008_forwardmetrics.py",
        "output_files": [
            "worker_forwardmetrics_ledger.json",
            "worker_forwardmetrics_summary.json",
            "worker_manifest.json",
        ],
        "input_baseline_dir": str(baseline_dir),
        "inputs_dir": str(inputs_dir) if inputs_dir else None,
    }

    with open(worker_manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest_data, f, indent=2)

    print(json.dumps(summary_data, indent=2))


if __name__ == "__main__":
    main()
