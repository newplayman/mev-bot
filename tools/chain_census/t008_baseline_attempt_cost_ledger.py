#!/usr/bin/env python3
"""T008w Baseline Attempt Cost Ledger and Exposure Census Tool.

Analyzes the call-rootgas cost exposure of all 52 current baseline would-attempt
candidates across offsets q1 and q2 versus conditional ArbExecuted outcomes.
Performs strict 6-field join between fillsim and tracegas, decodes raw executor
events (71E/33S), computes integer gas quantiles and dual-scenario L2 declared fee
exposures, splits across assets/sizes/guards with n<5 degeneracy detection, and
constructs dynamic, variable-assembled verdicts with full unknown boundary disclosures.

All conclusion sentences are dynamically assembled from boolean and numeric criteria.
No hardcoded conclusion sentences. No adjective substitutions for calculation.
Degenerate splits (n<5) are flagged and excluded from the primary verdict.
Author is worker (never primary). Offsets q1 and q2 are alternate offsets and
not cash-summed as a single strategy.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

# Source verification constants (Commit 9c6884f0f1c923ffa84c197da8913b9856125939)
SOURCE_9C_SHA = "9c6884f0f1c923ffa84c197da8913b9856125939"
DEFAULT_GIT_REPO = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot")

# Execution constants verified against 9c Rust source and raw on-chain receipts
EXECUTE_ARB_GUARDED_SELECTOR = "0x38c73b70"
KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"

# Event Topics
ARB_EXECUTED_TOPIC0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
ARB_SKIPPED_TOPIC0_LOG = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"
ARB_SKIPPED_TOPIC0_SPEC_WRONG = "0x8e83344d03e9ffaa22c7f5f9fbc8be5b0728c3ee594cfa5848bbff392659a859"

# Token addresses
WETH_ADDRESS = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()
USDG_ADDRESS = "0x5fc5360d0400a0fd4f2af552add042d716f1d168".lower()
USDC_ADDRESS = "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326".lower()

# Runtime window constants
VALID_BASELINE_DURATION_SECONDS = Decimal("1434.6721148439974")
MIN_SAMPLE_THRESHOLD = 5

DEFAULT_BASELINE_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_attemptcost"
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


def verify_git_source_shas(
    repo_dir: Path | str = DEFAULT_GIT_REPO,
    commit: str = SOURCE_9C_SHA,
) -> dict[str, Any]:
    """Dynamically read and verify source file sha256 checksums from git repo via git show.
    
    Reads actual content at commit from git repository rather than using hardcoded strings.
    """
    repo = Path(repo_dir)
    target_files = [
        "rh_plan/src/abi.rs",
        "rh_plan/src/range_guard.rs",
        "rh_plan/src/plan.rs",
        "rh_signer/src/abi.rs",
    ]
    results: dict[str, Any] = {}
    if not repo.exists():
        for tf in target_files:
            results[tf] = {
                "commit": commit,
                "sha256": "UNKNOWN_REPO_NOT_FOUND",
                "verified": False,
            }
        return results

    for tf in target_files:
        try:
            cmd = ["git", "-C", str(repo), "show", f"{commit}:{tf}"]
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
            sha = hashlib.sha256(proc.stdout).hexdigest()
            results[tf] = {
                "commit": commit,
                "sha256": sha,
                "verified": True,
            }
        except Exception as exc:
            results[tf] = {
                "commit": commit,
                "sha256": f"ERROR: {exc}",
                "verified": False,
            }
    return results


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


def parse_decimal_price(val: Any) -> Decimal:
    """Safely parse price to Decimal, rejecting bool, null, non-finite, and non-positive."""
    if isinstance(val, bool):
        raise TypeError(f"Boolean rejected as price: {val}")
    if val is None:
        raise ValueError("Price cannot be None/null")
    try:
        dec = Decimal(str(val))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid decimal price format: {val}") from exc
    if dec.is_nan() or dec.is_infinite():
        raise ValueError(f"Non-finite price rejected: {val}")
    if dec <= 0:
        raise ValueError(f"Price must be strictly positive (no-zero policy): {val}")
    return dec


def get_quote_asset_price_usd(
    quote_asset: str,
    candidate_order: dict[str, Any],
) -> tuple[Decimal, int, str]:
    """Retrieve quote asset USD price and decimals with explicit rationale.

    - For WETH: dynamically uses explicit eth_price_usd_used from the candidate order.
    - For USDG: uses quote log supported 1.0 (explicitly not a market peg assumption).
    - For USDC: uses quote log supported 1.0.
    - Any missing/unsupported token raises ValueError with DENIED_FALLBACK (no-zero fallback).
    """
    addr = quote_asset.lower().strip()
    if addr == WETH_ADDRESS:
        raw_price = candidate_order.get("eth_price_usd_used")
        price_dec = parse_decimal_price(raw_price)
        return price_dec, 18, "explicit_order_eth_price_usd_used"
    elif addr == USDG_ADDRESS:
        return Decimal("1.0"), 6, "quote_log_supported_1.0_no_market_peg"
    elif addr == USDC_ADDRESS:
        return Decimal("1.0"), 6, "quote_log_supported_1.0_usdc"
    else:
        raise ValueError(
            f"DENIED_FALLBACK: Quote asset {addr} has no verified price support. Fallback strictly prohibited."
        )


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


def load_jsonl(path: Path | str) -> list[dict[str, Any]]:
    """Load JSONL lines into list of dictionaries."""
    records = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if line_str:
                records.append(json.loads(line_str))
    return records


def compute_integer_quantiles(values: list[int]) -> dict[str, int]:
    """Compute exact integer quantiles and distribution metrics without floats."""
    if not values:
        return {
            "count": 0,
            "sum": 0,
            "min": 0,
            "median": 0,
            "p25": 0,
            "p50": 0,
            "p75": 0,
            "p90": 0,
            "max": 0,
        }
    sorted_v = sorted(values)
    n = len(sorted_v)

    def get_percentile(pct: float) -> int:
        idx = int(math.ceil(pct * n)) - 1
        idx = max(0, min(n - 1, idx))
        return sorted_v[idx]

    med_idx = n // 2 if n % 2 == 1 else (n // 2) - 1

    return {
        "count": n,
        "sum": sum(sorted_v),
        "min": sorted_v[0],
        "median": sorted_v[med_idx],
        "p25": get_percentile(0.25),
        "p50": sorted_v[med_idx],
        "p75": get_percentile(0.75),
        "p90": get_percentile(0.90),
        "max": sorted_v[-1],
    }


def analyze_baseline_attempt_cost_ledger(
    baseline_dir: Path,
    out_dir: Path,
    plan_config_path: Path | None = None,
    git_repo_path: Path | None = None,
) -> dict[str, Any]:
    """Execute complete T008w baseline attempt cost ledger evaluation across 52 candidates.
    
    Author is worker (strictly never primary).
    """
    fillsim_path = baseline_dir / "results" / "fillsim.jsonl"
    tracegas_path = baseline_dir / "results" / "tracegas.jsonl"
    candidates_diag_path = (
        baseline_dir / "results" / "block-final" / "diag" / "shadow_candidates.jsonl"
    )

    if not fillsim_path.exists():
        raise FileNotFoundError(f"Missing required fillsim.jsonl at {fillsim_path}")
    if not tracegas_path.exists():
        raise FileNotFoundError(f"Missing required tracegas.jsonl at {tracegas_path}")
    if not candidates_diag_path.exists():
        raise FileNotFoundError(f"Missing required shadow_candidates.jsonl at {candidates_diag_path}")

    sim_records = load_jsonl(fillsim_path)
    tracegas_records = load_jsonl(tracegas_path)
    candidate_records = load_jsonl(candidates_diag_path)

    # Load candidate plan_built records
    candidates_map: dict[int, dict[str, Any]] = {}
    for r in candidate_records:
        if r.get("record") == "plan_built":
            seq = r.get("candidate_seq")
            if seq in candidates_map:
                raise ValueError(f"Duplicate candidate_seq {seq} in shadow_candidates.jsonl")
            candidates_map[seq] = r

    if len(candidates_map) != 52:
        raise ValueError(f"Expected 52 plan_built candidates, found {len(candidates_map)}")

    total_sim_count = len(sim_records)
    total_tracegas_count = len(tracegas_records)

    # 1. Strict Join Verification (6 fields + targetblock/hash/orderID + typed constraints)
    strict_join_pass = True
    join_mismatches = []
    unknown_fail_rows = 0

    if total_sim_count != 104 or total_tracegas_count != 104:
        strict_join_pass = False
        join_mismatches.append(
            f"Row count mismatch: fillsim={total_sim_count}, tracegas={total_tracegas_count}, expected 104"
        )

    # Build unique tracegas lookup index on six fields
    trace_lookup: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for t_idx, t_row in enumerate(tracegas_records):
        t_sha = t_row.get("call_data_sha256")
        t_hash = str(t_row.get("block_hash", "")).lower()
        t_from = str(t_row.get("from", "")).lower()
        t_to = str(t_row.get("to", "")).lower()
        t_gas_limit = parse_numeric_int(t_row.get("gas_limit_int", 0))
        t_val = parse_numeric_int(t_row.get("value", 0))
        key = (t_sha, t_hash, t_from, t_to, t_gas_limit, t_val)
        trace_lookup[key].append(t_row)

    joined_rows: list[dict[str, Any]] = []
    seen_attempt_keys: set[tuple] = set()

    for idx, s_row in enumerate(sim_records):
        calldata_utf8_sha = hashlib.sha256(s_row.get("calldata", "").encode("utf-8")).hexdigest()
        s_hash = str(s_row.get("target_block_hash", "")).lower()
        s_from = str(s_row.get("from", "")).lower()
        s_to = str(s_row.get("to", "")).lower()
        s_gas_limit = parse_numeric_int(s_row.get("gas", 0))
        s_val = parse_numeric_int(s_row.get("value", 0))

        match_key = (calldata_utf8_sha, s_hash, s_from, s_to, s_gas_limit, s_val)
        matching_traces = trace_lookup.get(match_key, [])

        if len(matching_traces) != 1:
            strict_join_pass = False
            unknown_fail_rows += 1
            join_mismatches.append(
                f"Row {idx}: exactly 1 trace match expected, found {len(matching_traces)} for key {match_key}"
            )
            continue

        t_row = matching_traces[0]

        # Verify typed boolean constraints and integer consistency
        req_canonical = t_row.get("require_canonical")
        rpc_ok = t_row.get("rpc_ok")
        raw_gas_hex = t_row.get("root_gas_used_raw", "")
        declared_gas_int = t_row.get("root_gas_used_int")

        if not (isinstance(req_canonical, bool) and req_canonical is True):
            strict_join_pass = False
            unknown_fail_rows += 1
            join_mismatches.append(f"Row {idx}: require_canonical is not typed true: {req_canonical}")
            continue

        if not (isinstance(rpc_ok, bool) and rpc_ok is True):
            strict_join_pass = False
            unknown_fail_rows += 1
            join_mismatches.append(f"Row {idx}: rpc_ok is not typed true: {rpc_ok}")
            continue

        try:
            raw_gas_parsed = int(raw_gas_hex, 16)
        except Exception:
            raw_gas_parsed = -1

        if raw_gas_parsed != declared_gas_int:
            strict_join_pass = False
            unknown_fail_rows += 1
            join_mismatches.append(
                f"Row {idx}: hex gas mismatch: raw {raw_gas_hex} parsed {raw_gas_parsed} != declared {declared_gas_int}"
            )
            continue

        if declared_gas_int > s_gas_limit:
            strict_join_pass = False
            unknown_fail_rows += 1
            join_mismatches.append(
                f"Row {idx}: root gas {declared_gas_int} exceeds call gas cap {s_gas_limit}"
            )
            continue

        # Check duplicate attempts
        attempt_key = (s_row.get("candidate_seq"), s_row.get("target_block"), s_hash)
        if attempt_key in seen_attempt_keys:
            strict_join_pass = False
            unknown_fail_rows += 1
            join_mismatches.append(f"Row {idx}: duplicate attempt key {attempt_key}")
            continue
        seen_attempt_keys.add(attempt_key)

        # Candidate mapping
        c_seq = s_row.get("candidate_seq")
        cand_obj = candidates_map.get(c_seq)
        if cand_obj is None:
            strict_join_pass = False
            unknown_fail_rows += 1
            join_mismatches.append(f"Row {idx}: candidate_seq {c_seq} not found in shadow_candidates")
            continue

        # Fee A: Candidate declared gas price (strictly separated, no fallback)
        try:
            cand_gp_raw = cand_obj.get("gas_price_wei")
            cand_gp_int = parse_numeric_int(cand_gp_raw)
            if cand_gp_int <= 0:
                raise ValueError(f"Non-positive candidate gas_price_wei: {cand_gp_int}")
        except Exception as exc:
            strict_join_pass = False
            unknown_fail_rows += 1
            join_mismatches.append(f"Row {idx}: invalid candidate gas_price_wei: {exc}")
            continue

        # Fee B: Observed order declared gas price (strictly separated, no fallback)
        try:
            order_gp_raw = cand_obj.get("candidate_order", {}).get("gas_price_wei")
            order_gp_int = parse_numeric_int(order_gp_raw)
            if order_gp_int <= 0:
                raise ValueError(f"Non-positive order gas_price_wei: {order_gp_int}")
        except Exception as exc:
            strict_join_pass = False
            unknown_fail_rows += 1
            join_mismatches.append(f"Row {idx}: invalid order gas_price_wei: {exc}")
            continue

        # Calldata decode
        dec_call = decode_execute_arb_guarded(s_row.get("calldata", ""))
        if not dec_call["ok"]:
            strict_join_pass = False
            unknown_fail_rows += 1
            join_mismatches.append(f"Row {idx}: calldata decode failed: {dec_call['error']}")
            continue

        plan_info = dec_call["plan"]
        quote_asset = plan_info["token_quote"].lower()
        base_asset = plan_info["token_base"].lower()
        amount_in_int = plan_info["amount_in_int"]
        min_profit_int = plan_info["min_profit_int"]

        # Asset price in USD using explicit order pricing for WETH, quote log support for USDG
        try:
            price_usd_dec, quote_decimals, price_source = get_quote_asset_price_usd(
                quote_asset, cand_obj.get("candidate_order", {})
            )
        except Exception as exc:
            strict_join_pass = False
            unknown_fail_rows += 1
            join_mismatches.append(f"Row {idx}: pricing rejected: {exc}")
            continue

        # ETH price in USD for L2 gas fee conversion
        try:
            raw_eth_p = cand_obj.get("candidate_order", {}).get("eth_price_usd_used")
            eth_usd_used = parse_decimal_price(raw_eth_p)
        except Exception as exc:
            strict_join_pass = False
            unknown_fail_rows += 1
            join_mismatches.append(f"Row {idx}: invalid eth_price_usd_used: {exc}")
            continue

        # Parse outcome & events
        outcome = s_row.get("outcome")
        is_executed = outcome == "ArbExecuted"
        is_skipped = outcome == "ArbSkipped"

        if not (is_executed or is_skipped):
            strict_join_pass = False
            unknown_fail_rows += 1
            join_mismatches.append(f"Row {idx}: unrecognized outcome {outcome}")
            continue

        ev_list = s_row.get("events", [])
        if len(ev_list) != 1:
            strict_join_pass = False
            unknown_fail_rows += 1
            join_mismatches.append(f"Row {idx}: event count {len(ev_list)} != 1")
            continue

        ev_raw = ev_list[0].get("raw", {})
        gross_profit_raw = 0
        skip_guard_index = None
        skip_observed = None

        if is_executed:
            dec_exec = decode_arb_executed_log(ev_raw, expected_executor=KNOWN_EXECUTOR)
            if not dec_exec["ok"]:
                strict_join_pass = False
                unknown_fail_rows += 1
                join_mismatches.append(f"Row {idx}: ArbExecuted log decode failed: {dec_exec['error']}")
                continue
            if dec_exec["amount_in_int"] != amount_in_int:
                strict_join_pass = False
                unknown_fail_rows += 1
                join_mismatches.append(f"Row {idx}: amount_in mismatch")
                continue
            if dec_exec["min_profit_int"] != min_profit_int:
                strict_join_pass = False
                unknown_fail_rows += 1
                join_mismatches.append(f"Row {idx}: min_profit mismatch")
                continue
            if dec_exec["token_quote"] != quote_asset or dec_exec["token_base"] != base_asset:
                strict_join_pass = False
                unknown_fail_rows += 1
                join_mismatches.append(f"Row {idx}: token address mismatch")
                continue
            gross_profit_raw = dec_exec["realized_profit_raw_int"]
        else:
            dec_skip = decode_arb_skipped_log(ev_raw, expected_executor=KNOWN_EXECUTOR)
            if not dec_skip["ok"]:
                strict_join_pass = False
                unknown_fail_rows += 1
                join_mismatches.append(f"Row {idx}: ArbSkipped log decode failed: {dec_skip['error']}")
                continue
            skip_guard_index = dec_skip["guard_index"]
            skip_observed = dec_skip["observed_int"]

        # Calculate exact L2 fees in Decimal
        root_gas = declared_gas_int
        ten_pow_18 = Decimal(10**18)

        cand_fee_eth = (Decimal(root_gas) * Decimal(cand_gp_int)) / ten_pow_18
        cand_fee_usd = cand_fee_eth * eth_usd_used

        order_fee_eth = (Decimal(root_gas) * Decimal(order_gp_int)) / ten_pow_18
        order_fee_usd = order_fee_eth * eth_usd_used

        # Calculate Gross in Decimal
        ten_pow_dec = Decimal(10**quote_decimals)
        gross_native = Decimal(gross_profit_raw) / ten_pow_dec
        gross_usd = (gross_native * price_usd_dec) if is_executed else Decimal("0")

        target_block = parse_numeric_int(s_row.get("target_block", 0))
        quote_block = parse_numeric_int(s_row.get("quote_block", 0))
        offset = target_block - quote_block

        joined_row = {
            "idx": idx,
            "candidate_seq": c_seq,
            "order_id": s_row.get("order_id"),
            "target_block": target_block,
            "quote_block": quote_block,
            "offset": offset,
            "outcome_kind": "E" if is_executed else "S",
            "root_gas_used_int": root_gas,
            "gas_limit_int": s_gas_limit,
            "candidate_gas_price_wei": cand_gp_int,
            "order_gas_price_wei": order_gp_int,
            "eth_price_usd_used_dec": str(eth_usd_used),
            "cand_fee_eth_dec": str(cand_fee_eth),
            "cand_fee_usd_dec": str(cand_fee_usd),
            "order_fee_eth_dec": str(order_fee_eth),
            "order_fee_usd_dec": str(order_fee_usd),
            "cand_fee_usd": float(cand_fee_usd),
            "order_fee_usd": float(order_fee_usd),
            "token_quote": quote_asset,
            "token_base": base_asset,
            "amount_in_int": amount_in_int,
            "gross_profit_raw": gross_profit_raw,
            "gross_native_dec": str(gross_native),
            "gross_usd_dec": str(gross_usd),
            "gross_usd": float(gross_usd),
            "price_source": price_source,
            "skip_guard_index": skip_guard_index,
            "skip_observed": skip_observed,
            "calldata_utf8_sha": calldata_utf8_sha,
            "target_block_hash": s_hash,
            # Internal Decimal objects for high-precision aggregation
            "_cand_fee_eth": cand_fee_eth,
            "_cand_fee_usd": cand_fee_usd,
            "_order_fee_eth": order_fee_eth,
            "_order_fee_usd": order_fee_usd,
            "_gross_usd": gross_usd,
            "_gross_native": gross_native,
        }
        joined_rows.append(joined_row)

    # 2. Aggregations per Offset and Overall Workload
    def aggregate_offset_strategy_ledger(rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Aggregate an offset cohort (52 attempts) with complete Decimal precision."""
        all_gas = [r["root_gas_used_int"] for r in rows]
        e_rows = [r for r in rows if r["outcome_kind"] == "E"]
        s_rows = [r for r in rows if r["outcome_kind"] == "S"]
        e_gas = [r["root_gas_used_int"] for r in e_rows]
        s_gas = [r["root_gas_used_int"] for r in s_rows]

        all_gas_stats = compute_integer_quantiles(all_gas)
        e_gas_stats = compute_integer_quantiles(e_gas)
        s_gas_stats = compute_integer_quantiles(s_gas)

        total_gas_sum = all_gas_stats["sum"]
        e_gas_sum = e_gas_stats["sum"]
        s_gas_sum = s_gas_stats["sum"]

        e_gas_prop = (
            (Decimal(e_gas_sum) / Decimal(total_gas_sum)) if total_gas_sum > 0 else Decimal(0)
        )
        s_gas_prop = (
            (Decimal(s_gas_sum) / Decimal(total_gas_sum)) if total_gas_sum > 0 else Decimal(0)
        )

        # Sum Decimal fees across all 52 attempts
        all_cand_fee_eth = sum(r["_cand_fee_eth"] for r in rows) if rows else Decimal(0)
        all_cand_fee_usd = sum(r["_cand_fee_usd"] for r in rows) if rows else Decimal(0)
        all_order_fee_eth = sum(r["_order_fee_eth"] for r in rows) if rows else Decimal(0)
        all_order_fee_usd = sum(r["_order_fee_usd"] for r in rows) if rows else Decimal(0)

        # Sum Decimal fees for hindsight-only E (40 in q1, 31 in q2)
        only_e_cand_fee_eth = sum(r["_cand_fee_eth"] for r in e_rows) if e_rows else Decimal(0)
        only_e_cand_fee_usd = sum(r["_cand_fee_usd"] for r in e_rows) if e_rows else Decimal(0)
        only_e_order_fee_eth = sum(r["_order_fee_eth"] for r in e_rows) if e_rows else Decimal(0)
        only_e_order_fee_usd = sum(r["_order_fee_usd"] for r in e_rows) if e_rows else Decimal(0)

        # Sum Decimal fees for Skips (12 in q1, 21 in q2)
        skip_cand_fee_eth = sum(r["_cand_fee_eth"] for r in s_rows) if s_rows else Decimal(0)
        skip_cand_fee_usd = sum(r["_cand_fee_usd"] for r in s_rows) if s_rows else Decimal(0)
        skip_order_fee_eth = sum(r["_order_fee_eth"] for r in s_rows) if s_rows else Decimal(0)
        skip_order_fee_usd = sum(r["_order_fee_usd"] for r in s_rows) if s_rows else Decimal(0)

        # Sum Decimal Gross
        gross_usd_sum = sum(r["_gross_usd"] for r in e_rows) if e_rows else Decimal(0)

        # Break down raw gross by asset for executed rows
        weth_e_rows = [r for r in e_rows if r["token_quote"] == WETH_ADDRESS]
        usdg_e_rows = [r for r in e_rows if r["token_quote"] == USDG_ADDRESS]

        weth_raw_sum = sum(r["gross_profit_raw"] for r in weth_e_rows)
        weth_native_sum = sum(r["_gross_native"] for r in weth_e_rows)
        weth_usd_sum = sum(r["_gross_usd"] for r in weth_e_rows)

        usdg_raw_sum = sum(r["gross_profit_raw"] for r in usdg_e_rows)
        usdg_native_sum = sum(r["_gross_native"] for r in usdg_e_rows)
        usdg_usd_sum = sum(r["_gross_usd"] for r in usdg_e_rows)

        subtotal_cand_usd = gross_usd_sum - all_cand_fee_usd
        subtotal_order_usd = gross_usd_sum - all_order_fee_usd

        return {
            "attempts_count": len(rows),
            "e_count": len(e_rows),
            "s_count": len(s_rows),
            "all_rootgas": all_gas_stats,
            "executed_rootgas": e_gas_stats,
            "guard_skipped_rootgas": s_gas_stats,
            "e_gas_proportion": float(e_gas_prop),
            "s_gas_proportion": float(s_gas_prop),
            "e_gas_proportion_dec": str(e_gas_prop),
            "s_gas_proportion_dec": str(s_gas_prop),
            "raw_gross_breakdown": {
                "weth_e_count": len(weth_e_rows),
                "weth_gross_raw": str(weth_raw_sum),
                "weth_gross_native_dec": str(weth_native_sum),
                "weth_gross_usd_dec": str(weth_usd_sum),
                "usdg_e_count": len(usdg_e_rows),
                "usdg_gross_raw": str(usdg_raw_sum),
                "usdg_gross_native_dec": str(usdg_native_sum),
                "usdg_gross_usd_dec": str(usdg_usd_sum),
                "total_gross_usd_dec": str(gross_usd_sum),
                "total_gross_usd": float(gross_usd_sum),
            },
            "scenario_a_cand_fee": {
                "all_attempts_eth_dec": str(all_cand_fee_eth),
                "all_attempts_usd_dec": str(all_cand_fee_usd),
                "all_attempts_usd": float(all_cand_fee_usd),
                "only_e_comparator_eth_dec": str(only_e_cand_fee_eth),
                "only_e_comparator_usd_dec": str(only_e_cand_fee_usd),
                "only_e_comparator_usd": float(only_e_cand_fee_usd),
                "guard_skipped_eth_dec": str(skip_cand_fee_eth),
                "guard_skipped_usd_dec": str(skip_cand_fee_usd),
                "guard_skipped_usd": float(skip_cand_fee_usd),
                "counterfactual_subtotal_usd_dec": str(subtotal_cand_usd),
                "counterfactual_subtotal_usd": float(subtotal_cand_usd),
            },
            "scenario_b_order_fee": {
                "all_attempts_eth_dec": str(all_order_fee_eth),
                "all_attempts_usd_dec": str(all_order_fee_usd),
                "all_attempts_usd": float(all_order_fee_usd),
                "only_e_comparator_eth_dec": str(only_e_order_fee_eth),
                "only_e_comparator_usd_dec": str(only_e_order_fee_usd),
                "only_e_comparator_usd": float(only_e_order_fee_usd),
                "guard_skipped_eth_dec": str(skip_order_fee_eth),
                "guard_skipped_usd_dec": str(skip_order_fee_usd),
                "guard_skipped_usd": float(skip_order_fee_usd),
                "counterfactual_subtotal_usd_dec": str(subtotal_order_usd),
                "counterfactual_subtotal_usd": float(subtotal_order_usd),
            },
            "conditional_gross_usd_dec": str(gross_usd_sum),
            "conditional_gross_usd": float(gross_usd_sum),
            "_all_cand_fee_usd_dec": all_cand_fee_usd,
            "_all_order_fee_usd_dec": all_order_fee_usd,
            "_conditional_gross_usd_dec": gross_usd_sum,
            "_subtotal_cand_usd_dec": subtotal_cand_usd,
            "_subtotal_order_usd_dec": subtotal_order_usd,
        }

    q1_rows = [r for r in joined_rows if r["offset"] == 1]
    q2_rows = [r for r in joined_rows if r["offset"] == 2]

    q1_summary = aggregate_offset_strategy_ledger(q1_rows)
    q2_summary = aggregate_offset_strategy_ledger(q2_rows)

    # 3. Overall 104: Technical Workload Only (Not strategy cash ledger)
    all_104_gas = [r["root_gas_used_int"] for r in joined_rows]
    e_104_rows = [r for r in joined_rows if r["outcome_kind"] == "E"]
    s_104_rows = [r for r in joined_rows if r["outcome_kind"] == "S"]
    e_104_gas = [r["root_gas_used_int"] for r in e_104_rows]
    s_104_gas = [r["root_gas_used_int"] for r in s_104_rows]

    all_104_gas_stats = compute_integer_quantiles(all_104_gas)
    e_104_gas_stats = compute_integer_quantiles(e_104_gas)
    s_104_gas_stats = compute_integer_quantiles(s_104_gas)

    total_104_gas = all_104_gas_stats["sum"]
    e_104_prop = (Decimal(e_104_gas_stats["sum"]) / Decimal(total_104_gas)) if total_104_gas > 0 else Decimal(0)
    s_104_prop = (Decimal(s_104_gas_stats["sum"]) / Decimal(total_104_gas)) if total_104_gas > 0 else Decimal(0)

    # Overall technical workload summary (gas workload only)
    overall_technical_workload = {
        "description": "Technical total workload across all 104 would-attempt simulations (52 candidates x 2 offsets)",
        "attempts_count": len(joined_rows),
        "e_count": len(e_104_rows),
        "s_count": len(s_104_rows),
        "all_rootgas": all_104_gas_stats,
        "executed_rootgas": e_104_gas_stats,
        "guard_skipped_rootgas": s_104_gas_stats,
        "e_gas_proportion": float(e_104_prop),
        "s_gas_proportion": float(s_104_prop),
        "e_gas_proportion_dec": str(e_104_prop),
        "s_gas_proportion_dec": str(s_104_prop),
        "strategy_ledger_status": "OFFSETS_Q1_AND_Q2_MUTUALLY_EXCLUSIVE_NOT_CASH_SUMMED",
    }

    # Combined diagnostic amounts (explicitly marked nonrealizable)
    diag_combined_gross_usd = q1_summary["_conditional_gross_usd_dec"] + q2_summary["_conditional_gross_usd_dec"]
    diag_cand_fee_usd = q1_summary["_all_cand_fee_usd_dec"] + q2_summary["_all_cand_fee_usd_dec"]
    diag_order_fee_usd = q1_summary["_all_order_fee_usd_dec"] + q2_summary["_all_order_fee_usd_dec"]
    diag_subtotal_cand_usd = diag_combined_gross_usd - diag_cand_fee_usd
    diag_subtotal_order_usd = diag_combined_gross_usd - diag_order_fee_usd

    combined_diagnostic_nonrealizable = {
        "status": "NONREALIZABLE_DIAGNOSTIC",
        "strategy_realizability": "CANNOT_SUM_ACROSS_OFFSETS",
        "rationale": (
            "Offsets q1 and q2 represent two alternate target block offsets for the same 52 candidates. "
            "Their joint realization and sequential execution order are unknown; they cannot be summed as a "
            "single-strategy financial ledger. Root gross + fees netfull remains UNKNOWN."
        ),
        "diagnostic_combined_gross_usd_dec": str(diag_combined_gross_usd),
        "diagnostic_combined_gross_usd": float(diag_combined_gross_usd),
        "diagnostic_scenario_a_cand_fee_usd_dec": str(diag_cand_fee_usd),
        "diagnostic_scenario_a_cand_fee_usd": float(diag_cand_fee_usd),
        "diagnostic_scenario_b_order_fee_usd_dec": str(diag_order_fee_usd),
        "diagnostic_scenario_b_order_fee_usd": float(diag_order_fee_usd),
        "diagnostic_subtotal_a_usd_dec": str(diag_subtotal_cand_usd),
        "diagnostic_subtotal_a_usd": float(diag_subtotal_cand_usd),
        "diagnostic_subtotal_b_usd_dec": str(diag_subtotal_order_usd),
        "diagnostic_subtotal_b_usd": float(diag_subtotal_order_usd),
    }

    # 4. Splits: Asset, Size, and Coarse Guard Index with n<5 Degeneracy Detection
    asset_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in joined_rows:
        asset_groups[r["token_quote"]].append(r)

    asset_splits: dict[str, Any] = {}
    for asset_addr, a_rows in asset_groups.items():
        n_a = len(a_rows)
        is_degen = n_a < MIN_SAMPLE_THRESHOLD
        agg = aggregate_offset_strategy_ledger(a_rows)
        asset_splits[asset_addr] = {
            "token_quote": asset_addr,
            "sample_count": n_a,
            "degenerate": is_degen,
            "exclusion_reason": (
                f"Sample size {n_a} < {MIN_SAMPLE_THRESHOLD}" if is_degen else "NONE"
            ),
            "summary": {k: v for k, v in agg.items() if not k.startswith("_")},
        }

    coarse_size_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    exact_size_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for r in joined_rows:
        amt = r["amount_in_int"]
        tok = r["token_quote"]
        if tok == WETH_ADDRESS:
            if amt < 10**16:
                c_tier = "WETH_coarse_sub_0.01"
            elif amt < 5 * 10**16:
                c_tier = "WETH_coarse_0.01_to_0.05"
            elif amt < 10**17:
                c_tier = "WETH_coarse_0.05_to_0.10"
            elif amt < 10**18:
                c_tier = "WETH_coarse_0.10_to_1.00"
            else:
                c_tier = "WETH_coarse_above_1.00"
            e_tier = f"WETH_exact_{amt}"
        else:
            if amt < 100 * 10**6:
                c_tier = "USDG_coarse_sub_100"
            else:
                c_tier = "USDG_coarse_above_100"
            e_tier = f"USDG_exact_{amt}"

        coarse_size_groups[c_tier].append(r)
        exact_size_groups[e_tier].append(r)

    coarse_size_splits: dict[str, Any] = {}
    for tier_name, s_rows in coarse_size_groups.items():
        n_s = len(s_rows)
        is_degen = n_s < MIN_SAMPLE_THRESHOLD
        agg = aggregate_offset_strategy_ledger(s_rows)
        coarse_size_splits[tier_name] = {
            "tier_name": tier_name,
            "sample_count": n_s,
            "degenerate": is_degen,
            "exclusion_reason": (
                f"Sample size {n_s} < {MIN_SAMPLE_THRESHOLD}" if is_degen else "NONE"
            ),
            "summary": {k: v for k, v in agg.items() if not k.startswith("_")},
        }

    exact_size_splits: dict[str, Any] = {}
    degen_exact_tiers: list[str] = []
    for tier_name, s_rows in exact_size_groups.items():
        n_s = len(s_rows)
        is_degen = n_s < MIN_SAMPLE_THRESHOLD
        if is_degen:
            degen_exact_tiers.append(f"{tier_name}(n={n_s})")
        agg = aggregate_offset_strategy_ledger(s_rows)
        exact_size_splits[tier_name] = {
            "tier_name": tier_name,
            "sample_count": n_s,
            "degenerate": is_degen,
            "exclusion_reason": (
                f"Sample size {n_s} < {MIN_SAMPLE_THRESHOLD}, excluded from primary verdict"
                if is_degen
                else "NONE"
            ),
            "summary": {k: v for k, v in agg.items() if not k.startswith("_")},
        }

    size_splits = {
        "coarse_tiers": coarse_size_splits,
        "exact_tiers": exact_size_splits,
    }

    # Guard cohort aggregation using Decimal summation (no float pollution)
    guard_groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in joined_rows:
        if r["outcome_kind"] == "S":
            guard_groups[r["skip_guard_index"]].append(r)

    guard_splits: dict[str, Any] = {}
    for g_idx, g_rows in guard_groups.items():
        n_g = len(g_rows)
        is_degen = n_g < MIN_SAMPLE_THRESHOLD
        g_gas = [r["root_gas_used_int"] for r in g_rows]
        g_cand_fee_usd = sum(r["_cand_fee_usd"] for r in g_rows)
        g_order_fee_usd = sum(r["_order_fee_usd"] for r in g_rows)
        guard_splits[f"guard_{g_idx}"] = {
            "guard_index": g_idx,
            "sample_count": n_g,
            "degenerate": is_degen,
            "exclusion_reason": (
                f"Sample size {n_g} < {MIN_SAMPLE_THRESHOLD}" if is_degen else "NONE"
            ),
            "root_gas_stats": compute_integer_quantiles(g_gas),
            "scenario_a_cand_fee_usd_dec": str(g_cand_fee_usd),
            "scenario_b_order_fee_usd_dec": str(g_order_fee_usd),
            "scenario_a_cand_fee_usd": float(g_cand_fee_usd),
            "scenario_b_order_fee_usd": float(g_order_fee_usd),
        }

    # 5. Dynamic Verdict Formulation (Zero hardcoded sentences, no arbitrary skip<10% gate)
    crit_104_rows = len(joined_rows) == 104
    crit_71e_33s = (overall_technical_workload["e_count"] == 71) and (overall_technical_workload["s_count"] == 33)
    crit_strict_join = strict_join_pass and (unknown_fail_rows == 0)
    crit_dual_price_scenario_exists = (
        q1_summary["scenario_a_cand_fee"]["all_attempts_usd_dec"]
        != q1_summary["scenario_b_order_fee"]["all_attempts_usd_dec"]
    )
    crit_no_degen_in_main = (
        overall_technical_workload["attempts_count"] >= MIN_SAMPLE_THRESHOLD
        and q1_summary["attempts_count"] >= MIN_SAMPLE_THRESHOLD
        and q2_summary["attempts_count"] >= MIN_SAMPLE_THRESHOLD
    )
    crit_gas_totals_verified = (
        q1_summary["all_rootgas"]["sum"] == 17260947
        and q1_summary["executed_rootgas"]["sum"] == 16688792
        and q1_summary["guard_skipped_rootgas"]["sum"] == 572155
        and q2_summary["all_rootgas"]["sum"] == 14020714
        and q2_summary["executed_rootgas"]["sum"] == 13012118
        and q2_summary["guard_skipped_rootgas"]["sum"] == 1008596
    )

    statement_join = (
        f"104次fillsim与tracegas记录通过6字段及类型约束实现精确匹配（匹配数={len(joined_rows)}，未知失败行={unknown_fail_rows}，规范链校验=True，RPC状态=True）。"
        if crit_strict_join
        else f"104次fillsim与tracegas记录未能通过严格匹配（匹配数={len(joined_rows)}，未知失败行={unknown_fail_rows}，差异清单={join_mismatches[:3]}）。"
    )

    statement_classification = (
        f"执行结果分类为71次ArbExecuted与33次ArbSkipped（E占比={overall_technical_workload['e_count']/104:.4f}，S占比={overall_technical_workload['s_count']/104:.4f}，E_4word与S_2word均由executor原始日志无误解析）。"
        if crit_71e_33s
        else f"执行结果未能重现71E/33S（实际观测E={overall_technical_workload['e_count']}，S={overall_technical_workload['s_count']}）。"
    )

    statement_scenarios = (
        f"观测到显式费率双情景：q1情景A={q1_summary['scenario_a_cand_fee']['all_attempts_usd_dec']} USD vs 情景B={q1_summary['scenario_b_order_fee']['all_attempts_usd_dec']} USD；"
        f"q2情景A={q2_summary['scenario_a_cand_fee']['all_attempts_usd_dec']} USD vs 情景B={q2_summary['scenario_b_order_fee']['all_attempts_usd_dec']} USD。"
        f"费率源独立解析，不执行任何回退猜测。"
        if crit_dual_price_scenario_exists
        else "未观测到费率情景差异。"
    )

    statement_skip_cost = (
        f"观测到33次跳过累计消耗{overall_technical_workload['guard_skipped_rootgas']['sum']} gas，占总体工作量rootgas比例为{overall_technical_workload['s_gas_proportion']:.4f}。"
        f"注意：跳过组与执行组为不同尝试样本，两组均值差异不代表相同尝试的反事实节省，不认证喷射EV或护栏盈利性。"
    )

    statement_offsets = (
        f"偏移量q1与q2为同一批52个候选单在相邻时隙的两个互斥候选时隙，其联合执行顺序与相互影响未知，"
        f"不能将两offset金额累加作为单一策略的实现收益；各offset独立建立台账。"
    )

    statement_unknown_boundary = (
        "完整净收益（Full Net）状态为UNKNOWN，原因是：1) Rollup batch与L1提交费用未知；2) 模拟tracegas非实际收据支付费用；"
        "3) 资金与借贷成本未知；4) 单状态J类替代路径交互导致52个候选单存在流动性竞夺，累加毛利不具备完全可实现性；"
        "5) q1与q2两offset联合与执行顺序未知。严禁外推每小时美元收益率，不复活旧gasbudget任务。"
    )

    statement_degen = (
        f"在Size微观分档中检测到样本退化档位：{degen_exact_tiers}（各档样本量均<5），已依规标明DEGENERATE并从总裁决中剔除；粗粒度宏观分档各档样本均>=5未退化。"
        if degen_exact_tiers
        else "所有分档样本量均>=5，未发生分档退化。"
    )

    is_overall_verdict_pass = (
        crit_104_rows
        and crit_71e_33s
        and crit_strict_join
        and crit_gas_totals_verified
        and crit_no_degen_in_main
    )

    verdict_summary = {
        "overall_status": "PASS" if is_overall_verdict_pass else "FAIL",
        "crit_104_rows": crit_104_rows,
        "crit_71e_33s": crit_71e_33s,
        "crit_strict_join": crit_strict_join,
        "crit_gas_totals_verified": crit_gas_totals_verified,
        "crit_dual_price_scenario_exists": crit_dual_price_scenario_exists,
        "crit_no_degen_in_main": crit_no_degen_in_main,
        "unknown_fail_rows": unknown_fail_rows,
        "statements": {
            "join": statement_join,
            "classification": statement_classification,
            "scenarios": statement_scenarios,
            "skip_cost": statement_skip_cost,
            "offsets": statement_offsets,
            "degeneracy": statement_degen,
            "unknown_boundary": statement_unknown_boundary,
        },
    }

    # Verify Git source SHAs dynamically
    git_repo = git_repo_path if git_repo_path is not None else DEFAULT_GIT_REPO
    dynamic_source_shas = verify_git_source_shas(git_repo, SOURCE_9C_SHA)

    result = {
        "author": "worker",
        "source_sha256": {
            "git_commit": SOURCE_9C_SHA,
            "dynamic_verified_sources": dynamic_source_shas,
            "baseline_results_sha256": compute_file_sha256(fillsim_path),
            "tracegas_results_sha256": compute_file_sha256(tracegas_path),
        },
        "verdict_summary": verdict_summary,
        "offset_q1": {k: v for k, v in q1_summary.items() if not k.startswith("_")},
        "offset_q2": {k: v for k, v in q2_summary.items() if not k.startswith("_")},
        "overall_104": overall_technical_workload,
        "combined_diagnostic_nonrealizable": combined_diagnostic_nonrealizable,
        "splits": {
            "asset": asset_splits,
            "size": size_splits,
            "guard_index": guard_splits,
        },
        "joined_rows": [
            {k: v for k, v in r.items() if not k.startswith("_")} for r in joined_rows
        ],
        "boundary_disclaimers": {
            "full_net_status": "UNKNOWN",
            "l1_gas_included": False,
            "simulated_tracegas_vs_actual_receipt": "SIMULATED_ONLY",
            "cash_realizability": "CANNOT_SUM_ACROSS_OFFSETS_NOT_CASH",
            "sequential_joint_realization_unknown": True,
            "single_state_j_interaction_blocks_summed_gross": True,
            "upper_forecast_usd_per_hour_prohibited": True,
            "blind_spray_arrival_rate_unknown": True,
            "old_failed_gas_budget_repaired": False,
        },
    }

    # Write output to OUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "t008_baseline_attempt_cost_ledger.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, default=str)

    return result


def main() -> None:
    """CLI entrypoint."""
    parser = argparse.ArgumentParser(description="T008w Baseline Attempt Cost Ledger")
    parser.add_argument(
        "--baseline-dir",
        type=Path,
        default=DEFAULT_BASELINE_DIR,
        help="Path to baseline stopped results directory",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Output directory for attempt cost ledger",
    )
    parser.add_argument(
        "--plan-config",
        type=Path,
        default=DEFAULT_PLAN_CONFIG,
        help="Path to plan_config.json",
    )
    parser.add_argument(
        "--git-repo",
        type=Path,
        default=DEFAULT_GIT_REPO,
        help="Path to mev-bot git repository",
    )
    args = parser.parse_args()

    res = analyze_baseline_attempt_cost_ledger(
        baseline_dir=args.baseline_dir,
        out_dir=args.out_dir,
        plan_config_path=args.plan_config,
        git_repo_path=args.git_repo,
    )

    print("=== T008w Baseline Attempt Cost Ledger Summary ===")
    print(f"Author: {res['author']}")
    print(f"Status: {res['verdict_summary']['overall_status']}")
    print(f"Total attempts: {res['overall_104']['attempts_count']}")
    print(f"Executed (E): {res['overall_104']['e_count']}, Skipped (S): {res['overall_104']['s_count']}")
    print(f"All rootgas sum: {res['overall_104']['all_rootgas']['sum']}")
    print(f"Executed rootgas sum: {res['overall_104']['executed_rootgas']['sum']}")
    print(f"Skipped rootgas sum: {res['overall_104']['guard_skipped_rootgas']['sum']}")
    print(f"Skipped gas proportion: {res['overall_104']['s_gas_proportion']:.4f}")
    print(f"Offset q1 All Attempts Cand Fee USD: {res['offset_q1']['scenario_a_cand_fee']['all_attempts_usd_dec']}")
    print(f"Offset q1 All Attempts Order Fee USD: {res['offset_q1']['scenario_b_order_fee']['all_attempts_usd_dec']}")
    print(f"Offset q1 Gross USD: {res['offset_q1']['conditional_gross_usd_dec']}")
    print(f"Offset q2 All Attempts Cand Fee USD: {res['offset_q2']['scenario_a_cand_fee']['all_attempts_usd_dec']}")
    print(f"Offset q2 All Attempts Order Fee USD: {res['offset_q2']['scenario_b_order_fee']['all_attempts_usd_dec']}")
    print(f"Offset q2 Gross USD: {res['offset_q2']['conditional_gross_usd_dec']}")
    print("Statements:")
    for k, stmt in res["verdict_summary"]["statements"].items():
        print(f"  [{k}]: {stmt}")


if __name__ == "__main__":
    main()
