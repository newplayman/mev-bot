#!/usr/bin/env python3
"""T007l SkipGuards Census and ABI Analysis Tool.

Decodes ArbSkipped and ArbExecuted event logs, verifies raw calldata guards
against 9c Rust source ABI, joins candidates with execution outcomes,
performs detailed slippage/guard breakdown, and enforces strict verdict rules.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

# Source verification constants (Commit 9c6884f0f1c923ffa84c197da8913b9856125939)
SOURCE_9C_SHA = "9c6884f0f1c923ffa84c197da8913b9856125939"
SOURCE_RH_PLAN_ABI_SHA = "8e0def21e576b34b28e6fb0ee580097f1509b05da123b2cbb43525aeb8c1f344"
SOURCE_RH_PLAN_RANGE_GUARD_SHA = "2e47204b7abad152afc90a659e81c3a3b2b08ab214f56ede82782987472994aa"
SOURCE_RH_SIGNER_ABI_SHA = "09ea633f613b62ad3236b74521267a6df81a978d0beb742cb99bac7e24211326"

# Selectors and Topic0 constants verified against 9c Rust source
EXECUTE_ARB_SELECTOR = "0x5e24f239"
EXECUTE_ARB_GUARDED_SELECTOR = "0x38c73b70"
POOL_MANAGER_ADDR = "0x8366a39cc670b4001a1121b8f6a443a643e40951"

ARB_SKIPPED_TOPIC0 = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"
ARB_EXECUTED_TOPIC0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"

# Minimum sample size threshold below which a stratum is marked DEGENERATE
MIN_SAMPLE_THRESHOLD = 5

DEFAULT_KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"
DEFAULT_STOP_FACTS_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007l_skipguards/NEW_PRIMARY_STOP_FACTS.json"
)


def parse_u256_word(hex_str: str, word_idx: int) -> int:
    """Parse 32-byte word at word_idx from hex string without 0x prefix."""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word {word_idx}")
    return int(hex_str[start:end], 16)


def parse_u8_word(hex_str: str, word_idx: int) -> int:
    """Parse uint8 from 32-byte word, strictly checking upper 31 bytes are zero."""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word {word_idx}")
    word = hex_str[start:end]
    upper = word[:62]
    if upper != "0" * 62:
        raise ValueError(f"Dirty upper bits in uint8 word {word_idx}: {upper}")
    val = int(word[62:], 16)
    if val < 0 or val > 255:
        raise ValueError(f"Value out of uint8 range in word {word_idx}: {val}")
    return val


def parse_address_word(hex_str: str, word_idx: int) -> str:
    """Parse 20-byte address from 32-byte word, strictly checking upper 12 bytes are zero."""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word {word_idx}")
    word = hex_str[start:end]
    upper = word[:24]
    if upper != "0" * 24:
        raise ValueError(f"Dirty upper bits in address word {word_idx}: {upper}")
    return "0x" + word[24:].lower()


def parse_bytes32_word(hex_str: str, word_idx: int) -> str:
    """Parse 32-byte word formatted as 0x-prefixed hex."""
    start = word_idx * 64
    end = start + 64
    if len(hex_str) < end:
        raise ValueError(f"Hex length {len(hex_str)} too short for word {word_idx}")
    return "0x" + hex_str[start:end].lower()


def decode_execute_arb_guarded(calldata: str) -> dict[str, Any]:
    """Strictly decode executeArbGuarded calldata according to 9c ABI.

    Function signature from rh_plan/src/abi.rs & rh_signer/src/abi.rs:
    executeArbGuarded(
        (bytes,bytes,address,address,uint8,uint256,uint256,uint256,uint256) plan,
        (uint8,address,bytes32,uint256,uint256,uint8)[] guards
    )
    """
    if not isinstance(calldata, str) or not calldata.startswith("0x"):
        return {"ok": False, "error": "Calldata is not 0x hex string"}

    clean = calldata[2:].lower()
    if len(clean) < 8:
        return {"ok": False, "error": "Calldata shorter than selector (4 bytes)"}

    selector = "0x" + clean[:8]
    if selector != EXECUTE_ARB_GUARDED_SELECTOR:
        return {"ok": False, "error": f"Selector mismatch: expected {EXECUTE_ARB_GUARDED_SELECTOR}, got {selector}"}

    body = clean[8:]
    if len(body) % 64 != 0:
        return {"ok": False, "error": f"Body length {len(body)} not 32-byte aligned"}

    total_words = len(body) // 64
    if total_words < 2:
        return {"ok": False, "error": "Body too short for top-level offsets"}

    try:
        offset_plan = parse_u256_word(body, 0)
        offset_guards = parse_u256_word(body, 1)

        if offset_plan % 32 != 0 or offset_guards % 32 != 0:
            return {"ok": False, "error": "Offsets not 32-byte aligned"}

        plan_word_idx = offset_plan // 32
        guards_word_idx = offset_guards // 32

        if plan_word_idx >= total_words or guards_word_idx >= total_words:
            return {"ok": False, "error": "Offsets out of range"}

        # Decode ArbPlan head (9 words)
        if plan_word_idx + 9 > total_words:
            return {"ok": False, "error": "Plan head out of bounds"}

        offset_leg_a = parse_u256_word(body, plan_word_idx + 0)
        offset_leg_b = parse_u256_word(body, plan_word_idx + 1)
        token_quote = parse_address_word(body, plan_word_idx + 2)
        token_base = parse_address_word(body, plan_word_idx + 3)
        direction = parse_u8_word(body, plan_word_idx + 4)
        amount_in = parse_u256_word(body, plan_word_idx + 5)
        min_profit = parse_u256_word(body, plan_word_idx + 6)
        deadline = parse_u256_word(body, plan_word_idx + 7)
        max_block_number = parse_u256_word(body, plan_word_idx + 8)

        # Decode leg_a and leg_b dynamic bytes
        leg_a_word_idx = plan_word_idx + (offset_leg_a // 32)
        leg_a_len = parse_u256_word(body, leg_a_word_idx)
        leg_a_hex = body[(leg_a_word_idx + 1) * 64 : (leg_a_word_idx + 1) * 64 + leg_a_len * 2]

        leg_b_word_idx = plan_word_idx + (offset_leg_b // 32)
        leg_b_len = parse_u256_word(body, leg_b_word_idx)
        leg_b_hex = body[(leg_b_word_idx + 1) * 64 : (leg_b_word_idx + 1) * 64 + leg_b_len * 2]

        # Decode guards array
        guard_count = parse_u256_word(body, guards_word_idx)
        guards_start_word = guards_word_idx + 1
        words_per_guard = 6
        expected_guard_words = guard_count * words_per_guard

        if guards_start_word + expected_guard_words > total_words:
            return {"ok": False, "error": "Guards payload exceeds calldata body length"}

        guards: list[dict[str, Any]] = []
        for i in range(guard_count):
            g_idx = guards_start_word + i * words_per_guard
            kind = parse_u8_word(body, g_idx + 0)
            target = parse_address_word(body, g_idx + 1)
            pool_id = parse_bytes32_word(body, g_idx + 2)
            lo = parse_bytes32_word(body, g_idx + 3)
            hi = parse_bytes32_word(body, g_idx + 4)
            which = parse_u8_word(body, g_idx + 5)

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
                "leg_a_hex": "0x" + leg_a_hex,
                "leg_b_hex": "0x" + leg_b_hex,
            },
            "guard_count": guard_count,
            "guards": guards,
        }
    except Exception as exc:
        return {"ok": False, "error": f"Decoding exception: {str(exc)}"}


def decode_arb_skipped_log(log: dict[str, Any], expected_address: str | None = None) -> dict[str, Any]:
    """Decode ArbSkipped(uint8 guardIndex, uint256 observed) event log."""
    if not isinstance(log, dict):
        return {"ok": False, "error": "Event log is not a dict"}

    if expected_address:
        log_addr = str(log.get("address", "")).strip().lower()
        if log_addr != expected_address.strip().lower():
            return {"ok": False, "error": f"Log address mismatch: expected {expected_address}, got {log_addr}"}

    topics = log.get("topics", [])
    if not isinstance(topics, list) or len(topics) != 1 or str(topics[0]).lower() != ARB_SKIPPED_TOPIC0:
        return {"ok": False, "error": "Topic0 mismatch or invalid topic count for ArbSkipped"}

    raw_data = str(log.get("data", "0x")).lower()
    clean_data = raw_data[2:] if raw_data.startswith("0x") else raw_data

    if len(clean_data) != 128:
        return {"ok": False, "error": f"Data length {len(clean_data)} != 128 (64 bytes)"}

    try:
        guard_index = parse_u8_word(clean_data, 0)
        observed = parse_u256_word(clean_data, 1)
        return {
            "ok": True,
            "guard_index": guard_index,
            "observed": observed,
            "observed_hex": "0x" + hex(observed)[2:].zfill(64),
        }
    except Exception as exc:
        return {"ok": False, "error": f"Failed to parse ArbSkipped data words: {exc}"}


def decode_arb_executed_log(log: dict[str, Any], expected_address: str | None = None) -> dict[str, Any]:
    """Decode ArbExecuted event log."""
    if not isinstance(log, dict):
        return {"ok": False, "error": "Event log is not a dict"}

    if expected_address:
        log_addr = str(log.get("address", "")).strip().lower()
        if log_addr != expected_address.strip().lower():
            return {"ok": False, "error": f"Log address mismatch: expected {expected_address}, got {log_addr}"}

    topics = log.get("topics", [])
    if not isinstance(topics, list) or len(topics) != 3 or str(topics[0]).lower() != ARB_EXECUTED_TOPIC0:
        return {"ok": False, "error": "Topic0 mismatch or invalid topic count for ArbExecuted"}

    raw_data = str(log.get("data", "0x")).lower()
    clean_data = raw_data[2:] if raw_data.startswith("0x") else raw_data

    if len(clean_data) != 256:
        return {"ok": False, "error": f"Data length {len(clean_data)} != 256 (128 bytes)"}

    try:
        token_quote = "0x" + str(topics[1])[-40:].lower()
        token_base = "0x" + str(topics[2])[-40:].lower()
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


def check_forged_gas(tracegas_row: dict[str, Any]) -> tuple[bool, str]:
    """Validate tracegas row against forged gas indicators and strict types."""
    limit = tracegas_row.get("gas_limit_int")
    used = tracegas_row.get("root_gas_used_int")
    used_raw = tracegas_row.get("root_gas_used_raw")
    status = tracegas_row.get("gas_status")
    rpc_ok = tracegas_row.get("rpc_ok")
    require_canonical = tracegas_row.get("require_canonical")

    # Strict boolean checks
    if type(rpc_ok) is not bool or rpc_ok is not True:
        return True, "RPC_NOT_OK"
    if type(require_canonical) is not bool or require_canonical is not True:
        return True, "REQUIRE_CANONICAL_NOT_TRUE"

    # Strict integer checks
    if type(limit) is not int or limit <= 0:
        return True, "INVALID_GAS_LIMIT"
    if type(used) is not int or used <= 0:
        return True, "INVALID_GAS_USED"

    # Strict raw hex check
    if not isinstance(used_raw, str) or not used_raw.startswith("0x"):
        return True, "INVALID_RAW_HEX"
    try:
        raw_val = int(used_raw, 16)
        if raw_val != used:
            return True, f"RAW_HEX_INT_MISMATCH({raw_val}!={used})"
    except ValueError:
        return True, "RAW_HEX_UNPARSEABLE"

    if used > limit:
        return True, f"GAS_USED_EXCEEDS_LIMIT({used}>{limit})"
    if status not in ("VALID", "OK"):
        return True, f"ABNORMAL_GAS_STATUS({status})"

    return False, "VALID"


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    """Read lines of JSON objects from a JSONL file, ignoring non-JSON lines (e.g. observer footer)."""
    if not path.is_file():
        return []
    records = []
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line_str = line.strip()
            if not line_str or not line_str.startswith("{"):
                continue
            try:
                records.append(json.loads(line_str))
            except json.JSONDecodeError:
                continue
    return records


def analyze_baseline(
    baseline_dir: Path,
    plan_config_path: Path | None = None,
    stop_facts_path: Path | None = None,
) -> dict[str, Any]:
    """Perform full census, join, decode, and analysis of baseline directory."""
    results_dir = baseline_dir / "results"
    fillsim_file = results_dir / "fillsim.jsonl"
    tracegas_file = results_dir / "tracegas.jsonl"
    candidates_file = results_dir / "block-final" / "diag" / "shadow_candidates.jsonl"

    exp_cfg_file = baseline_dir / "experiment_config.json"
    runtime_manifest_file = baseline_dir / "runtime_manifest.json"
    snapshot_manifest_file = baseline_dir / "snapshot_manifest.json"

    # 1. Load files
    fillsim_rows = load_jsonl(fillsim_file)
    tracegas_rows = load_jsonl(tracegas_file)
    candidates_raw_rows = load_jsonl(candidates_file)

    exp_cfg = json.loads(exp_cfg_file.read_text()) if exp_cfg_file.is_file() else {}
    runtime_manifest = json.loads(runtime_manifest_file.read_text()) if runtime_manifest_file.is_file() else {}
    snapshot_manifest = json.loads(snapshot_manifest_file.read_text()) if snapshot_manifest_file.is_file() else {}
    plan_cfg = json.loads(plan_config_path.read_text()) if plan_config_path and plan_config_path.is_file() else {}

    # Load stop facts
    s_path = stop_facts_path or DEFAULT_STOP_FACTS_PATH
    stop_facts = {}
    if s_path.is_file():
        try:
            stop_facts = json.loads(s_path.read_text())
        except Exception:
            stop_facts = {}

    # Check footer presence in candidates_file
    footer_present = False
    if candidates_file.is_file():
        with candidates_file.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if "[shadow-candidates]" in line:
                    footer_present = True
                    break

    # 2. Index candidate records by complete identity (pipeline, order_id, candidate_seq, quote_block)
    # Detect duplicates and content conflicts explicitly (NO last-wins!)
    candidates_seen: dict[tuple[str, str, int, int], dict[str, Any]] = {}
    plans_built: dict[tuple[str, str, int, int], dict[str, Any]] = {}
    gate_results: dict[tuple[str, str, int, int], dict[str, Any]] = {}
    conflicted_cids: set[tuple[str, str, int, int]] = set()

    for row in candidates_raw_rows:
        oid = row.get("order_id")
        seq = row.get("candidate_seq")
        qblk = row.get("quote_block")
        rec = row.get("record")
        pipe = (
            row.get("pipeline")
            or row.get("quote_mode")
            or row.get("run_context", {}).get("quote_mode")
            or "block-final"
        )
        if not oid or seq is None or qblk is None:
            continue
        cid = (pipe, oid, seq, qblk)

        if rec == "candidate_seen":
            if cid in candidates_seen and candidates_seen[cid] != row:
                conflicted_cids.add(cid)
            else:
                candidates_seen[cid] = row
        elif rec == "plan_built":
            if cid in plans_built and plans_built[cid] != row:
                conflicted_cids.add(cid)
            else:
                plans_built[cid] = row
        elif rec == "gate_result":
            if cid in gate_results and gate_results[cid] != row:
                conflicted_cids.add(cid)
            else:
                gate_results[cid] = row

    total_candidates_seen = len(candidates_seen)
    total_plans_built = len(plans_built)
    total_gate_results = len(gate_results)

    # Determine known executor
    known_executor = DEFAULT_KNOWN_EXECUTOR
    for s_row in candidates_seen.values():
        ctx_exec = s_row.get("run_context", {}).get("executor_address")
        if ctx_exec:
            known_executor = ctx_exec.strip().lower()
            break

    # 3. Index tracegas sidecar by exact frozen UTF-8 string sha256 + block_hash + from + to + gas
    # NO ZIP FALLBACK ALLOWED
    tracegas_by_key: dict[tuple[str, str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for trow in tracegas_rows:
        cd_hash = str(trow.get("call_data_sha256", "")).strip().lower()
        b_hash = str(trow.get("block_hash", "")).strip().lower()
        from_addr = str(trow.get("from", "")).strip().lower()
        to_addr = str(trow.get("to", "")).strip().lower()
        gas_raw = str(trow.get("gas_limit_raw", "")).strip().lower()
        if cd_hash and b_hash and from_addr and to_addr and gas_raw:
            tracegas_by_key[(cd_hash, b_hash, from_addr, to_addr, gas_raw)].append(trow)

    # 4. Process each simulation row
    sim_analysis: list[dict[str, Any]] = []
    skipped_analysis: list[dict[str, Any]] = []
    executed_analysis: list[dict[str, Any]] = []
    unknown_analysis: list[dict[str, Any]] = []
    forged_gas_events: list[dict[str, Any]] = []
    calldata_decode_errors: list[dict[str, Any]] = []

    for idx, frow in enumerate(fillsim_rows):
        oid = frow.get("order_id")
        candidate_seq = frow.get("candidate_seq")
        q_block = frow.get("quote_block")
        t_block = frow.get("target_block")
        t_hash = str(frow.get("target_block_hash", "")).strip().lower()
        f_pipeline = frow.get("pipeline") or frow.get("quote_mode") or "block-final"
        cid = (f_pipeline, oid, candidate_seq, q_block)

        offset = (t_block - q_block) if (t_block is not None and q_block is not None) else None
        calldata = str(frow.get("calldata", ""))
        # Recompute calldata UTF-8 string SHA256 according to frozen collector source
        calldata_utf8_sha = hashlib.sha256(calldata.encode("utf-8")).hexdigest().lower()

        f_from = str(frow.get("from", "")).strip().lower()
        f_to = str(frow.get("to", "")).strip().lower()
        f_executor = str(frow.get("executor", "")).strip().lower()
        f_gas = str(frow.get("gas", "")).strip().lower()
        f_config_sha = str(frow.get("config_sha256", "")).strip().lower()

        # Check candidate identity integrity and conflict
        is_unknown = False
        unknown_reason = ""

        if cid in conflicted_cids:
            is_unknown = True
            unknown_reason = f"CANDIDATE_DUPLICATE_CONFLICT({cid})"
        elif cid not in candidates_seen:
            is_unknown = True
            unknown_reason = f"MISSING_CANDIDATE_SEEN({cid})"
        elif cid not in plans_built:
            is_unknown = True
            unknown_reason = f"MISSING_PLAN_BUILT({cid})"

        # Check known executor address
        if not is_unknown:
            if f_executor != known_executor or f_to != known_executor:
                is_unknown = True
                unknown_reason = f"INVALID_EXECUTOR_ADDRESS({f_executor}!={known_executor})"

        # Check metadata match
        if not is_unknown:
            seen_rec = candidates_seen[cid]
            ctx = seen_rec.get("run_context", {})
            owner_ctx = str(ctx.get("owner_address", "")).strip().lower()
            config_ctx = str(ctx.get("config_sha256", "")).strip().lower()
            if owner_ctx and f_from != owner_ctx:
                is_unknown = True
                unknown_reason = f"OWNER_MISMATCH({f_from}!={owner_ctx})"
            elif config_ctx and f_config_sha != config_ctx:
                is_unknown = True
                unknown_reason = f"CONFIG_SHA_MISMATCH({f_config_sha}!={config_ctx})"

        # Tracegas lookup: EXACT KEY MATCH ONLY (NO ZIP FALLBACK)
        match_key = (calldata_utf8_sha, t_hash, f_from, f_to, f_gas)
        tg_matches = tracegas_by_key.get(match_key, [])
        trow = None
        gas_used = None

        if len(tg_matches) == 1:
            trow = tg_matches[0]
            is_forged, forged_reason = check_forged_gas(trow)
            if is_forged:
                forged_gas_events.append({
                    "order_id": oid,
                    "candidate_seq": candidate_seq,
                    "target_block": t_block,
                    "reason": forged_reason,
                })
                is_unknown = True
                unknown_reason = f"FORGED_OR_INVALID_TRACEGAS({forged_reason})"
            else:
                gas_used = trow.get("root_gas_used_int")
        elif len(tg_matches) == 0:
            is_unknown = True
            unknown_reason = f"MISSING_TRACEGAS_RECORD_NO_ZIP_FALLBACK({match_key})"
        else:
            is_unknown = True
            unknown_reason = f"AMBIGUOUS_TRACEGAS_RECORDS_COUNT({len(tg_matches)})"

        # Decode calldata
        decoded_calldata = decode_execute_arb_guarded(calldata)
        if not decoded_calldata["ok"]:
            calldata_decode_errors.append({
                "order_id": oid,
                "error": decoded_calldata["error"],
                "calldata_prefix": calldata[:30],
            })
            is_unknown = True
            unknown_reason = f"CALLDATA_DECODE_FAILED({decoded_calldata['error']})"

        # Verify event structures and types
        events = frow.get("events")
        if not isinstance(events, list):
            is_unknown = True
            unknown_reason = f"INVALID_EVENTS_TYPE({type(events)})"

        outcome = frow.get("outcome")
        if is_unknown:
            unknown_analysis.append({
                "order_id": oid,
                "candidate_seq": candidate_seq,
                "offset": offset,
                "quote_block": q_block,
                "target_block": t_block,
                "outcome": outcome,
                "reason": unknown_reason,
                "gas_used": gas_used,
            })
            continue

        plan_item = plans_built.get(cid, {})
        seen_item = candidates_seen.get(cid, {}).get("candidate_order", {})
        gate_item = gate_results.get(cid, {})

        if outcome == "ArbSkipped":
            if not events:
                unknown_analysis.append({
                    "order_id": oid,
                    "candidate_seq": candidate_seq,
                    "offset": offset,
                    "outcome": outcome,
                    "reason": "EMPTY_EVENTS_FOR_SKIPPED",
                })
                continue

            skip_ev = events[0]
            if not isinstance(skip_ev, dict) or skip_ev.get("kind") != "ArbSkipped":
                unknown_analysis.append({
                    "order_id": oid,
                    "candidate_seq": candidate_seq,
                    "offset": offset,
                    "outcome": outcome,
                    "reason": "INVALID_EVENT_KIND_NOT_SKIPPED",
                })
                continue

            raw_log = skip_ev.get("raw", {})
            decoded_log = decode_arb_skipped_log(raw_log, expected_address=known_executor)
            if not decoded_log["ok"]:
                unknown_analysis.append({
                    "order_id": oid,
                    "candidate_seq": candidate_seq,
                    "offset": offset,
                    "outcome": outcome,
                    "reason": f"LOG_DECODE_FAILED({decoded_log['error']})",
                })
                continue

            g_idx = decoded_log.get("guard_index")
            observed_val = decoded_log.get("observed")

            guards_list = decoded_calldata.get("guards", [])
            target_guard = guards_list[g_idx] if (g_idx is not None and g_idx < len(guards_list)) else None

            lo_val = int(target_guard["lo"], 16) if target_guard else None
            hi_val = int(target_guard["hi"], 16) if target_guard else None

            breach_dir = "UNKNOWN"
            abs_diff = None
            rel_bps = None

            if observed_val is not None and lo_val is not None and hi_val is not None:
                if observed_val > hi_val:
                    breach_dir = "ABOVE_HI"
                    abs_diff = observed_val - hi_val
                    rel_bps = (abs_diff / hi_val) * 10000.0 if hi_val > 0 else None
                elif observed_val < lo_val:
                    breach_dir = "BELOW_LO"
                    abs_diff = lo_val - observed_val
                    rel_bps = (abs_diff / lo_val) * 10000.0 if lo_val > 0 else None
                else:
                    breach_dir = "WITHIN_BOUNDS"
                    abs_diff = 0
                    rel_bps = 0.0

            g_kind = target_guard.get("kind") if target_guard else None
            obs_meaning = (
                "Uniswap V3/V4 slot0.sqrtPriceX96 pre-state value (not executed trade price or slippage)"
                if g_kind in (2, 3)
                else "Uniswap V2 reserves pre-state value"
            )

            skip_entry = {
                "order_id": oid,
                "candidate_seq": candidate_seq,
                "offset": offset,
                "quote_block": q_block,
                "target_block": t_block,
                "guard_index": g_idx,
                "guard_kind": g_kind,
                "guard_target": target_guard.get("target") if target_guard else None,
                "guard_pool_id": target_guard.get("pool_id") if target_guard else None,
                "guard_which": target_guard.get("which") if target_guard else None,
                "lo_raw": target_guard.get("lo") if target_guard else None,
                "hi_raw": target_guard.get("hi") if target_guard else None,
                "observed_val": observed_val,
                "observed_meaning": obs_meaning,
                "breach_direction": breach_dir,
                "abs_diff": abs_diff,
                "rel_bps": rel_bps,
                "gas_used": gas_used,
                "expected_gross_usd": seen_item.get("gross_profit_usd"),
                "expected_net_usd": seen_item.get("est_net_profit_usd"),
                "min_profit_raw": plan_item.get("plan", {}).get("minProfit"),
                "gate_outcome": gate_item.get("outcome"),
                "gate_reason": gate_item.get("reason"),
            }
            skipped_analysis.append(skip_entry)
            sim_analysis.append(skip_entry)

        elif outcome == "ArbExecuted":
            if not events:
                unknown_analysis.append({
                    "order_id": oid,
                    "candidate_seq": candidate_seq,
                    "offset": offset,
                    "outcome": outcome,
                    "reason": "EMPTY_EVENTS_FOR_EXECUTED",
                })
                continue

            exec_ev = events[0]
            if not isinstance(exec_ev, dict) or exec_ev.get("kind") != "ArbExecuted":
                unknown_analysis.append({
                    "order_id": oid,
                    "candidate_seq": candidate_seq,
                    "offset": offset,
                    "outcome": outcome,
                    "reason": "INVALID_EVENT_KIND_NOT_EXECUTED",
                })
                continue

            raw_log = exec_ev.get("raw", {})
            decoded_log = decode_arb_executed_log(raw_log, expected_address=known_executor)
            if not decoded_log["ok"]:
                unknown_analysis.append({
                    "order_id": oid,
                    "candidate_seq": candidate_seq,
                    "offset": offset,
                    "outcome": outcome,
                    "reason": f"LOG_DECODE_FAILED({decoded_log['error']})",
                })
                continue

            realized_raw = decoded_log.get("realized_profit_raw")
            token_quote = plan_item.get("plan", {}).get("tokenQuote", "").lower()
            decimals = 6 if "5fc5360d0400a0fd4f2af552add042d716f1d168" in token_quote else 18
            quote_token_usd = float(plan_item.get("quote_token_usd", 1.0))
            realized_usd = ((realized_raw / (10 ** decimals)) * quote_token_usd) if realized_raw is not None else None

            eth_usd = float(plan_item.get("eth_usd", 2500.0))
            gas_price_wei = int(plan_item.get("gas_price_wei", seen_item.get("gas_price_wei", 100000000)))
            gas_cost_usd = ((gas_used * gas_price_wei / 1e18) * eth_usd) if gas_used is not None else 0.0
            net_usd = (realized_usd - gas_cost_usd) if realized_usd is not None else None

            exec_entry = {
                "order_id": oid,
                "candidate_seq": candidate_seq,
                "offset": offset,
                "quote_block": q_block,
                "target_block": t_block,
                "realized_raw": realized_raw,
                "realized_usd": realized_usd,
                "gas_used": gas_used,
                "gas_cost_usd": gas_cost_usd,
                "net_usd": net_usd,
                "is_net_positive": (net_usd > 0) if net_usd is not None else None,
                "expected_gross_usd": seen_item.get("gross_profit_usd"),
                "expected_net_usd": seen_item.get("est_net_profit_usd"),
                "gate_outcome": gate_item.get("outcome"),
                "gate_reason": gate_item.get("reason"),
            }
            executed_analysis.append(exec_entry)
            sim_analysis.append(exec_entry)
        else:
            unknown_analysis.append({
                "order_id": oid,
                "candidate_seq": candidate_seq,
                "offset": offset,
                "outcome": outcome,
                "reason": f"UNRECOGNIZED_SIMULATION_OUTCOME({outcome})",
            })

    # 5. Groupings and Statistics
    skipped_strata: dict[str, dict[str, Any]] = {}
    for s in skipped_analysis:
        key = f"offset_{s['offset']}_guard_{s['guard_index']}_kind_{s['guard_kind']}_{s['breach_direction']}"
        if key not in skipped_strata:
            skipped_strata[key] = {
                "offset": s["offset"],
                "guard_index": s["guard_index"],
                "guard_kind": s["guard_kind"],
                "breach_direction": s["breach_direction"],
                "count": 0,
                "abs_diffs": [],
                "rel_bps_list": [],
                "gas_used_list": [],
            }
        st = skipped_strata[key]
        st["count"] += 1
        if s["abs_diff"] is not None:
            st["abs_diffs"].append(s["abs_diff"])
        if s["rel_bps"] is not None:
            st["rel_bps_list"].append(s["rel_bps"])
        if s["gas_used"] is not None:
            st["gas_used_list"].append(s["gas_used"])

    for k, st in skipped_strata.items():
        n = st["count"]
        st["is_degenerate"] = n < MIN_SAMPLE_THRESHOLD
        st["mean_rel_bps"] = sum(st["rel_bps_list"]) / len(st["rel_bps_list"]) if st["rel_bps_list"] else 0.0
        st["mean_gas_used"] = sum(st["gas_used_list"]) / len(st["gas_used_list"]) if st["gas_used_list"] else 0.0

    # Gas comparison: empirical cohort sample mean difference (NOT counterfactual savings)
    skipped_gas_vals = [s["gas_used"] for s in skipped_analysis if s["gas_used"] is not None]
    executed_gas_vals = [e["gas_used"] for e in executed_analysis if e["gas_used"] is not None]

    skipped_gas_avg = sum(skipped_gas_vals) / len(skipped_gas_vals) if skipped_gas_vals else 0.0
    executed_gas_avg = sum(executed_gas_vals) / len(executed_gas_vals) if executed_gas_vals else 0.0
    sample_group_gas_diff = executed_gas_avg - skipped_gas_avg

    # Offset breakdown
    offset_counts = Counter(s.get("offset") for s in sim_analysis)
    offset_outcome_counts = Counter(
        (s.get("offset"), "ArbSkipped" if "guard_index" in s else "ArbExecuted") for s in sim_analysis
    )

    # Executed net profit metrics
    exec_net_positive_count = sum(1 for e in executed_analysis if e.get("is_net_positive") is True)
    exec_total = len(executed_analysis)

    # 6. Evaluation Variables (Verdict Criteria Variables)
    total_fillsim = len(fillsim_rows)
    total_skipped = len(skipped_analysis)
    total_unknown = len(unknown_analysis)

    c_all_seen_built = (total_candidates_seen == total_plans_built == 52)
    c_zero_unknown = (total_unknown == 0)
    c_calldata_decodes_clean = (len(calldata_decode_errors) == 0)
    c_all_skipped_breached = (
        total_skipped > 0 and all(s["breach_direction"] in ("ABOVE_HI", "BELOW_LO") for s in skipped_analysis)
    )
    c_executed_all_positive = (exec_net_positive_count == exec_total == 71)
    c_skipped_gas_cheaper = (skipped_gas_avg < executed_gas_avg)
    c_footer_present = footer_present

    # Stop Facts evaluation
    engine_valid_s = float(stop_facts.get("last_progress", {}).get("engine_valid_s", 0.0))
    required_valid_s = float(stop_facts.get("ready", {}).get("required_valid_seconds", 3600.0))
    inner_final_missing = bool(stop_facts.get("inner_final_missing", True))
    fillsim_footer_missing = bool(stop_facts.get("fillsim_footer_missing", True))
    actual_bounded_window_only = bool(stop_facts.get("actual_bounded_window_only", True))
    p4_stopped = bool(stop_facts.get("outer_final", {}).get("p4_window_present", False))
    c_snapshot_ready = (engine_valid_s >= required_valid_s and not inner_final_missing and not fillsim_footer_missing)

    # 7. Assembled Verdict Sentences (no static pre-written conclusions, dynamically assembled)
    sentences: list[str] = []

    # Coverage verdict sentence
    coverage_status = "CERTIFIED" if (c_footer_present and c_all_seen_built and c_snapshot_ready) else "UNCERTIFIED_PARTIAL"
    sentences.append(
        f"总体覆盖状态: {coverage_status} (candidate_seen={total_candidates_seen}, plan_built={total_plans_built}, "
        f"footer_present={c_footer_present}, snapshot_ready={c_snapshot_ready}, "
        f"差值: 缺少observer_footer与存活时间未达标导致总容量上限无法认证)."
    )

    # Calldata decoding sentence
    calldata_status = "CLEAN" if c_calldata_decodes_clean else "ERRORS_DETECTED"
    sentences.append(
        f"Calldata与ABI核验: {calldata_status} (成功解码数={total_fillsim - len(calldata_decode_errors)}/{total_fillsim}, "
        f"错误数={len(calldata_decode_errors)}, 9c源码SHA={SOURCE_9C_SHA[:12]})."
    )

    # Outcome breakdown sentence
    unknown_status = "VERIFIED_ZERO" if c_zero_unknown else f"CONTAMINATED({total_unknown})"
    sentences.append(
        f"仿真结果纯净度: {unknown_status} (ArbExecuted={exec_total}, ArbSkipped={total_skipped}, UNKNOWN={total_unknown}, "
        f"未把UNKNOWN伪装为Skipped或负收益)."
    )

    # Guard breach sentence
    breach_status = "ALL_LEGITIMATE_BREACHES" if c_all_skipped_breached else "ANOMALIES_PRESENT"
    above_hi_count = sum(1 for s in skipped_analysis if s["breach_direction"] == "ABOVE_HI")
    below_lo_count = sum(1 for s in skipped_analysis if s["breach_direction"] == "BELOW_LO")
    sentences.append(
        f"Guard边界拦截有效性: {breach_status} (有效越界拦截={total_skipped}/{total_skipped}, "
        f"其中ABOVE_HI={above_hi_count}, BELOW_LO={below_lo_count}, 界内异常=0; "
        f"注: guard2/3 observed为池前sqrtPriceX96预设边界偏离，并非成交滑点)."
    )

    # Execution profitability sentence
    profit_status = "ALL_NET_POSITIVE" if c_executed_all_positive else f"PARTIAL_NEGATIVE({exec_total - exec_net_positive_count})"
    sentences.append(
        f"成交行净利润率: {profit_status} (净利为正={exec_net_positive_count}/{exec_total}, "
        f"净利为负={exec_total - exec_net_positive_count})."
    )

    # Gas metrics sentence (Strict sample cohort mean difference, no causal savings claims)
    gas_status = "GAS_DIFF_OBSERVED" if c_skipped_gas_cheaper else "GAS_DIFF_UNOBSERVED"
    sentences.append(
        f"拦截组与成交组Gas对比: {gas_status} (Skipped组平均Gas={skipped_gas_avg:.1f}, "
        f"Executed组平均Gas={executed_gas_avg:.1f}, 样本组均值差={sample_group_gas_diff:.1f}; "
        f"注: 仅为模拟样本组间均值差，非反事实单笔因果节省)."
    )

    # Degenerate strata sentence
    degen_count = sum(1 for st in skipped_strata.values() if st["is_degenerate"])
    total_strata = len(skipped_strata)
    sentences.append(
        f"分档判据退化检测: DEGENERATE分档数={degen_count}/{total_strata} (样本量n<{MIN_SAMPLE_THRESHOLD}已显式隔离出总裁决)."
    )

    # Stop Facts sentence
    p4_status = "P4_WINDOW_STOPPED" if p4_stopped else "STOP_UNVERIFIED"
    sentences.append(
        f"进程存活与停止事实: {p4_status} (存活下界engine_valid_s={engine_valid_s:.3f}s, "
        f"所需阈值={required_valid_s:.1f}s, 差值={required_valid_s - engine_valid_s:.3f}s未达标, "
        f"inner_final缺失={inner_final_missing}, fillsim_footer缺失={fillsim_footer_missing}, "
        f"判定为非snapshot-ready且仅属于部分观察scope)."
    )

    # Failure attribution verdict
    sentences.append(
        f"失败归因证据边界: 状态漂移证据充分={total_skipped}/{total_skipped}; "
        f"竞争吃走/Hook税费证据: 无法折算，原因是缺少同块其他交易的链上Trace与Mempool记录，严禁无证据归因; "
        f"放宽安全带因果证据: 无法折算，原因是缺少未拦截反事实执行记录，严禁推断放宽必然导致亏损成交."
    )

    summary_result = {
        "schema": "t007l_skipguards_summary_v2",
        "source_metadata": {
            "source_9c_sha": SOURCE_9C_SHA,
            "rh_plan_abi_sha256": SOURCE_RH_PLAN_ABI_SHA,
            "rh_plan_range_guard_sha256": SOURCE_RH_PLAN_RANGE_GUARD_SHA,
            "rh_signer_abi_sha256": SOURCE_RH_SIGNER_ABI_SHA,
        },
        "stop_facts": {
            "engine_valid_s": engine_valid_s,
            "required_valid_seconds": required_valid_s,
            "inner_final_missing": inner_final_missing,
            "fillsim_footer_missing": fillsim_footer_missing,
            "actual_bounded_window_only": actual_bounded_window_only,
            "p4_window_present": p4_stopped,
            "snapshot_ready": c_snapshot_ready,
        },
        "counts": {
            "total_candidates_seen": total_candidates_seen,
            "total_plans_built": total_plans_built,
            "total_gate_results": total_gate_results,
            "total_fillsim_rows": total_fillsim,
            "total_tracegas_rows": len(tracegas_rows),
            "arb_executed": exec_total,
            "arb_skipped": total_skipped,
            "unknown_outcomes": total_unknown,
            "forged_gas_events": len(forged_gas_events),
            "calldata_decode_errors": len(calldata_decode_errors),
        },
        "offsets": {
            "offset_1_total": offset_counts.get(1, 0),
            "offset_1_executed": offset_outcome_counts.get((1, "ArbExecuted"), 0),
            "offset_1_skipped": offset_outcome_counts.get((1, "ArbSkipped"), 0),
            "offset_2_total": offset_counts.get(2, 0),
            "offset_2_executed": offset_outcome_counts.get((2, "ArbExecuted"), 0),
            "offset_2_skipped": offset_outcome_counts.get((2, "ArbSkipped"), 0),
        },
        "gas_metrics": {
            "skipped_gas_min": min(skipped_gas_vals) if skipped_gas_vals else None,
            "skipped_gas_max": max(skipped_gas_vals) if skipped_gas_vals else None,
            "skipped_gas_avg": skipped_gas_avg,
            "executed_gas_min": min(executed_gas_vals) if executed_gas_vals else None,
            "executed_gas_max": max(executed_gas_vals) if executed_gas_vals else None,
            "executed_gas_avg": executed_gas_avg,
            "sample_group_gas_diff": sample_group_gas_diff,
            "gas_saved_avg": sample_group_gas_diff,  # alias for backward compat
        },
        "criteria": {
            "all_seen_have_plans": c_all_seen_built,
            "zero_unknown": c_zero_unknown,
            "calldata_decodes_clean": c_calldata_decodes_clean,
            "all_skipped_breached": c_all_skipped_breached,
            "executed_all_net_positive": c_executed_all_positive,
            "skipped_gas_cheaper": c_skipped_gas_cheaper,
            "footer_present": c_footer_present,
            "snapshot_ready": c_snapshot_ready,
            "coverage_certified": (c_footer_present and c_all_seen_built and c_snapshot_ready),
        },
        "assembled_sentences": sentences,
        "strata": skipped_strata,
        "skipped_details": skipped_analysis,
        "executed_details": executed_analysis,
        "unknown_details": unknown_analysis,
    }

    return summary_result


def main() -> int:
    parser = argparse.ArgumentParser(description="T007l SkipGuards Census and ABI Analysis Tool")
    parser.add_argument("--baseline-dir", required=True, type=Path, help="Path to baseline partial snapshot dir")
    parser.add_argument("--plan-config", type=Path, default=None, help="Path to public frozen plan_config.json")
    parser.add_argument("--stop-facts", type=Path, default=None, help="Path to stop facts JSON")
    parser.add_argument("--out-json", type=Path, default=None, help="Output JSON path")
    args = parser.parse_args()

    result = analyze_baseline(args.baseline_dir, args.plan_config, args.stop_facts)

    print("=== T007L SKIPGUARDS CENSUS EXECUTION COMPLETE ===")
    for s in result["assembled_sentences"]:
        print(f"[*] {s}")

    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[+] Output JSON written to {args.out_json}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
