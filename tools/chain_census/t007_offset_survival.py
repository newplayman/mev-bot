#!/usr/bin/env python3
"""
T007 Fillsim Offset Survival and Payout Preservation Tool (Offline).

Analyzes q+1 and q+2 block state execution survival, payout preservation,
and state transition dynamics for the same unsigned plan within the same pipeline.
Strict offline read-only execution under declared ABI and frozen evidence.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import re
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Set, Tuple, Union

DEFAULT_FILLSIM_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/final-shadow-results/fillsim.jsonl"
)
DEFAULT_BF_DIAG_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/final-shadow-results/block-final/diag/shadow_candidates.jsonl"
)
DEFAULT_LEGACY_DIAG_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/final-shadow-results/legacy/diag/shadow_candidates.jsonl"
)
DEFAULT_MANIFEST_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/final-shadow-results/download-manifest.json"
)
DEFAULT_FROZEN_SOURCE_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/shadow_candidate_fillsim.py"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007h_offsetsurvival"
)

ARB_EXECUTED_TOPIC0 = "0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1"
ARB_SKIPPED_TOPIC0 = "0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad"
KNOWN_EXECUTOR = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"

MIN_SAMPLE_SIZE_NON_DEGENERATE = 5


def compute_sha256(data: bytes) -> str:
    """Compute sha256 hex digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def compute_file_sha256(path: Union[str, Path]) -> Optional[str]:
    """Compute sha256 hex digest of a file if it exists."""
    p = Path(path)
    if not p.is_file():
        return None
    hasher = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def parse_strict_int(val: Any) -> Optional[int]:
    """
    Parse a strictly non-boolean integer.
    Rejects bool, None, floats with non-integer values, and invalid strings.
    """
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        try:
            if val.startswith("0x") or val.startswith("0X"):
                return int(val, 16)
            return int(val, 10)
        except (ValueError, TypeError):
            return None
    return None


def decode_abi_word(data_hex: str, word_idx: int) -> Optional[int]:
    """Extract and decode a 32-byte (64 hex characters) word from clean hex string."""
    clean = data_hex.removeprefix("0x").removeprefix("0X")
    start = word_idx * 64
    if len(clean) < start + 64:
        return None
    chunk = clean[start : start + 64]
    try:
        return int(chunk, 16)
    except ValueError:
        return None


def extract_calldata_amount_in(calldata: str) -> Optional[int]:
    """
    Extract amountIn from known calldata selector formats if recognized.
    0x38c73b70: word 7 is amountIn
    0x5e24f239: word 6 is amountIn (one top-level offset + plan field 5)
    Returns None if unknown format or too short.
    """
    if not isinstance(calldata, str) or not calldata.startswith("0x"):
        return None
    selector = calldata[:10].lower()
    clean = calldata[10:]
    if selector == "0x38c73b70":
        return decode_abi_word(clean, 7)
    elif selector == "0x5e24f239":
        return decode_abi_word(clean, 6)
    return None


def decode_executed_event_strict(
    raw_log: Dict[str, Any], known_executor: str = KNOWN_EXECUTOR
) -> Tuple[bool, Optional[Dict[str, Any]], Optional[str]]:
    """
    Strictly decode ArbExecuted event under declared ABI.
    Requires:
      - address == known_executor (case-insensitive)
      - topics length == 3
      - topic0 == ARB_EXECUTED_TOPIC0
      - topic1 == token_quote (padded 32-byte address)
      - topic2 == token_base (padded 32-byte address)
      - data length == 256 hex chars (4 32-byte words)
      - decodes: direction, amount_in, min_profit, realized_profit_quote_raw
    """
    if not isinstance(raw_log, dict):
        return False, None, "LOG_NOT_DICT"

    addr = str(raw_log.get("address", "")).lower()
    if addr != known_executor.lower():
        return False, None, f"ADDRESS_MISMATCH: expected {known_executor.lower()}, got {addr}"

    topics = raw_log.get("topics")
    if not isinstance(topics, list) or len(topics) != 3:
        return False, None, f"TOPICS_COUNT_MISMATCH: expected 3, got {len(topics) if isinstance(topics, list) else 0}"

    topic0 = str(topics[0]).lower()
    if topic0 != ARB_EXECUTED_TOPIC0.lower():
        return False, None, f"TOPIC0_MISMATCH: expected {ARB_EXECUTED_TOPIC0}, got {topic0}"

    t1 = str(topics[1]).lower()
    t2 = str(topics[2]).lower()
    # Primary regression: indexed addresses are exact padded ABI words.
    if any(re.fullmatch(r"0x0{24}[0-9a-f]{40}", t) is None for t in (t1, t2)):
        return False, None, "TOPIC_ADDRESS_PADDING_INVALID"

    token_quote = "0x" + t1[-40:]
    token_base = "0x" + t2[-40:]

    data_raw = str(raw_log.get("data", ""))
    clean_data = data_raw.removeprefix("0x").removeprefix("0X")
    if len(clean_data) != 256:
        return False, None, f"DATA_LENGTH_MISMATCH: expected 256 hex chars, got {len(clean_data)}"

    dir_val = decode_abi_word(clean_data, 0)
    amt_in = decode_abi_word(clean_data, 1)
    min_prof = decode_abi_word(clean_data, 2)
    profit_raw = decode_abi_word(clean_data, 3)

    if dir_val is not None and not 0 <= dir_val <= 255:
        return False, None, "DIRECTION_NOT_UINT8"

    if None in (dir_val, amt_in, min_prof, profit_raw):
        return False, None, "ABI_WORD_DECODE_FAILED"

    return True, {
        "token_quote": token_quote,
        "token_base": token_base,
        "direction": dir_val,
        "amount_in": amt_in,
        "min_profit": min_prof,
        "realized_profit_quote_raw": profit_raw,
    }, None


def decode_skipped_event_strict(
    raw_log: Dict[str, Any], known_executor: str = KNOWN_EXECUTOR
) -> Tuple[bool, Optional[Dict[str, Any]], Optional[str]]:
    """
    Strictly decode ArbSkipped event under declared ABI.
    Requires:
      - address == known_executor (case-insensitive)
      - topics length == 1
      - topic0 == ARB_SKIPPED_TOPIC0
      - data length == 128 hex chars (2 32-byte words: guard_index, observed)
    """
    if not isinstance(raw_log, dict):
        return False, None, "LOG_NOT_DICT"

    addr = str(raw_log.get("address", "")).lower()
    if addr != known_executor.lower():
        return False, None, f"ADDRESS_MISMATCH: expected {known_executor.lower()}, got {addr}"

    topics = raw_log.get("topics")
    if not isinstance(topics, list) or len(topics) != 1:
        return False, None, f"TOPICS_COUNT_MISMATCH: expected 1, got {len(topics) if isinstance(topics, list) else 0}"

    topic0 = str(topics[0]).lower()
    if topic0 != ARB_SKIPPED_TOPIC0.lower():
        return False, None, f"TOPIC0_MISMATCH: expected {ARB_SKIPPED_TOPIC0}, got {topic0}"

    data_raw = str(raw_log.get("data", ""))
    clean_data = data_raw.removeprefix("0x").removeprefix("0X")
    if len(clean_data) != 128:
        return False, None, f"DATA_LENGTH_MISMATCH: expected 128 hex chars, got {len(clean_data)}"

    guard_idx = decode_abi_word(clean_data, 0)
    observed = decode_abi_word(clean_data, 1)

    if None in (guard_idx, observed):
        return False, None, "ABI_WORD_DECODE_FAILED"

    return True, {
        "guard_index": guard_idx,
        "observed": observed,
    }, None


def parse_and_validate_row(
    row: Dict[str, Any], known_executor: str = KNOWN_EXECUTOR
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Parse a fillsim jsonl row with strict typing and schema validation.
    Rejects bool or non-integer blocks.
    Strictly decodes events with declared ABI instead of blindly trusting self outcome.
    """
    if not isinstance(row, dict):
        return None, "ROW_NOT_DICT"

    schema = row.get("schema")
    if schema == "shadow_fillsim_run_end_v1":
        return None, "METADATA_RUN_END"
    if schema != "shadow_fillsim_result_v1":
        return None, f"SCHEMA_MISMATCH: {schema}"

    pipeline = row.get("pipeline")
    if not isinstance(pipeline, str) or not pipeline:
        return None, "PIPELINE_MISSING_OR_INVALID"

    order_id = row.get("order_id")
    if not isinstance(order_id, str) or not order_id:
        return None, "ORDER_ID_MISSING_OR_INVALID"

    candidate_seq = parse_strict_int(row.get("candidate_seq"))
    if candidate_seq is None:
        return None, "CANDIDATE_SEQ_TYPE_ERROR"

    quote_block = row.get("quote_block") if type(row.get("quote_block")) is int else None
    if quote_block is None:
        return None, "QUOTE_BLOCK_TYPE_ERROR_OR_BOOL"

    target_block = row.get("target_block") if type(row.get("target_block")) is int else None
    if target_block is None:
        return None, "TARGET_BLOCK_TYPE_ERROR_OR_BOOL"

    offset = target_block - quote_block

    calldata = row.get("calldata")
    calldata_str = str(calldata) if calldata is not None else ""
    calldata_sha = compute_sha256(calldata_str.encode("utf-8")) if calldata_str else ""

    # Validate amountIn from calldata against plan or row amount if available
    calldata_amount_in = extract_calldata_amount_in(calldata_str)
    plan_obj = row.get("plan")
    calldata_amount_mismatch = False
    expected_amt: Optional[int] = None
    if isinstance(plan_obj, dict) and "amountIn" in plan_obj:
        expected_amt = parse_strict_int(plan_obj["amountIn"])
    elif "amount_in" in row:
        expected_amt = parse_strict_int(row["amount_in"])

    if calldata_amount_in is not None and expected_amt is not None:
        if calldata_amount_in != expected_amt:
            calldata_amount_mismatch = True

    from_addr = str(row.get("from", "")).lower()
    to_addr = str(row.get("to", "")).lower()
    gas_val = str(row.get("gas", ""))

    raw_outcome = row.get("outcome")
    events = row.get("events") or []

    # Strict verified outcome classification based on declared ABI and root trace logs
    verified_status = "UNKNOWN"
    verified_executed: Optional[Dict[str, Any]] = None
    verified_skipped: Optional[Dict[str, Any]] = None

    rpc_success = all(isinstance(row.get(stage), dict) and row[stage].get("ok") is True for stage in ("eth_call", "debug_trace_call"))
    if raw_outcome in ("ArbExecuted", "ArbSkipped") and not rpc_success:
        verified_status = "UNKNOWN_RPC_PROOF_MISSING"
    elif raw_outcome == "ArbExecuted":
        # Search for valid ArbExecuted event in events
        found_exec = False
        for ev in events:
            raw_log = ev.get("raw") if isinstance(ev, dict) and "raw" in ev else ev
            ok, dec_data, err = decode_executed_event_strict(raw_log, known_executor)
            if ok and dec_data is not None:
                verified_executed = dec_data
                found_exec = True
                break
        if found_exec:
            verified_status = "E"
        else:
            verified_status = "UNKNOWN_EXEC_PROOF_MISSING"
    elif raw_outcome == "ArbSkipped":
        found_skip = False
        for ev in events:
            raw_log = ev.get("raw") if isinstance(ev, dict) and "raw" in ev else ev
            ok, dec_data, err = decode_skipped_event_strict(raw_log, known_executor)
            if ok and dec_data is not None:
                verified_skipped = dec_data
                found_skip = True
                break
        if found_skip:
            verified_status = "S"
        else:
            verified_status = "UNKNOWN_SKIP_PROOF_MISSING"
    elif raw_outcome == "CHAIN_REVERT" or row.get("trace_revert_reason"):
        verified_status = "revert"
    elif raw_outcome in ("UNREACHED_TARGET_AT_STOP", "UNKNOWN_BLOCK_LOOKUP"):
        verified_status = "missingtargetstate"
    elif raw_outcome == "UNKNOWN_PREPLAN_TERMINAL":
        verified_status = "UNKNOWN_PREPLAN"
    elif "ERROR" in str(raw_outcome):
        verified_status = "errors"
    else:
        verified_status = "UNKNOWN"

    parsed = {
        "pipeline": pipeline,
        "order_id": order_id,
        "candidate_seq": candidate_seq,
        "quote_block": quote_block,
        "target_block": target_block,
        "offset": offset,
        "raw_outcome": raw_outcome,
        "verified_status": verified_status,
        "calldata": calldata_str,
        "calldata_sha256": calldata_sha,
        "from": from_addr,
        "to": to_addr,
        "gas": gas_val,
        "calldata_amount_mismatch": calldata_amount_mismatch,
        "calldata_amount_in": calldata_amount_in,
        "executed_data": verified_executed,
        "skipped_data": verified_skipped,
        "raw_row": row,
    }
    return parsed, None


def evaluate_offset_survival(
    rows: List[Dict[str, Any]],
    known_executor: str = KNOWN_EXECUTOR,
) -> Dict[str, Any]:
    """
    Main evaluation routine:
    1. Parse and validate all rows strict.
    2. Group candidates by (pipeline, order_id, candidate_seq, quote_block).
    3. Detect duplicate conflicts, missing offsets, extra offsets, immutability breaches.
    4. Compute transition matrix per pipeline (E->E, E->S, E->revert, S->S, etc.).
    5. Compare realized profit quote raw for valid E->E pairs under identical assets.
    6. Formulate dynamic verdicts without pre-baked static sentences.
    """
    rejected_rows: List[Dict[str, Any]] = []
    metadata_rows: List[Dict[str, Any]] = []
    parsed_rows: List[Dict[str, Any]] = []

    for idx, r in enumerate(rows):
        parsed, err = parse_and_validate_row(r, known_executor)
        if err == "METADATA_RUN_END":
            metadata_rows.append({"row_index": idx, "raw": r})
        elif err or parsed is None:
            rejected_rows.append({"row_index": idx, "error": err, "raw": r})
        else:
            parsed_rows.append(parsed)

    # Group by pipeline -> candidate_key -> offset -> list of rows
    candidates_by_pipeline: Dict[str, Dict[Tuple[str, int, int], Dict[int, List[Dict[str, Any]]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )

    extra_offset_records: List[Dict[str, Any]] = []

    for p in parsed_rows:
        pipe = p["pipeline"]
        cand_key = (p["order_id"], p["candidate_seq"], p["quote_block"])
        off = p["offset"]
        if off not in (1, 2):
            extra_offset_records.append(p)
        else:
            candidates_by_pipeline[pipe][cand_key][off].append(p)

    pipeline_results: Dict[str, Any] = {}

    for pipeline, cands in candidates_by_pipeline.items():
        total_cands_observed = len(cands)
        transition_counter: Counter[str] = Counter()

        # Duplicate tracking
        duplicate_conflicts: List[Dict[str, Any]] = []
        immutability_violations: List[Dict[str, Any]] = []
        missing_offset_cands: List[Dict[str, Any]] = []

        # Independent raw counts per offset
        raw_count_q1_total = 0
        raw_count_q2_total = 0
        raw_count_q1_exec = 0
        raw_count_q2_exec = 0

        q1_exec_candidates: Set[Tuple[str, int, int]] = set()
        q2_exec_candidates: Set[Tuple[str, int, int]] = set()

        payout_comparisons: List[Dict[str, Any]] = []

        for cand_key, offsets_map in cands.items():
            q1_list = offsets_map.get(1, [])
            q2_list = offsets_map.get(2, [])

            if q1_list:
                raw_count_q1_total += 1
            if q2_list:
                raw_count_q2_total += 1

            # Check duplicate conflict in q1
            q1_rec: Optional[Dict[str, Any]] = None
            if len(q1_list) > 1:
                # check if identical
                shas = {x["calldata_sha256"] for x in q1_list}
                outcomes = {x["verified_status"] for x in q1_list}
                if len(shas) > 1 or len(outcomes) > 1:
                    duplicate_conflicts.append(
                        {"candidate_key": cand_key, "offset": 1, "records": q1_list}
                    )
                q1_rec = q1_list[0]
            elif len(q1_list) == 1:
                q1_rec = q1_list[0]

            # Check duplicate conflict in q2
            q2_rec: Optional[Dict[str, Any]] = None
            if len(q2_list) > 1:
                shas = {x["calldata_sha256"] for x in q2_list}
                outcomes = {x["verified_status"] for x in q2_list}
                if len(shas) > 1 or len(outcomes) > 1:
                    duplicate_conflicts.append(
                        {"candidate_key": cand_key, "offset": 2, "records": q2_list}
                    )
                q2_rec = q2_list[0]
            elif len(q2_list) == 1:
                q2_rec = q2_list[0]

            # Missing offset detection
            if q1_rec is None and q2_rec is not None:
                missing_offset_cands.append(
                    {"candidate_key": cand_key, "missing": "offset_1", "existing_q2_status": q2_rec["verified_status"]}
                )
                transition_counter[f"MISSING->{q2_rec['verified_status']}"] += 1
                if q2_rec["verified_status"] == "E":
                    raw_count_q2_exec += 1
                    q2_exec_candidates.add(cand_key)
                continue
            elif q1_rec is not None and q2_rec is None:
                missing_offset_cands.append(
                    {"candidate_key": cand_key, "missing": "offset_2", "existing_q1_status": q1_rec["verified_status"]}
                )
                transition_counter[f"{q1_rec['verified_status']}->MISSING"] += 1
                if q1_rec["verified_status"] == "E":
                    raw_count_q1_exec += 1
                    q1_exec_candidates.add(cand_key)
                continue
            elif q1_rec is None and q2_rec is None:
                continue

            assert q1_rec is not None and q2_rec is not None

            # Track execution counts
            if q1_rec["verified_status"] == "E":
                raw_count_q1_exec += 1
                q1_exec_candidates.add(cand_key)
            if q2_rec["verified_status"] == "E":
                raw_count_q2_exec += 1
                q2_exec_candidates.add(cand_key)

            # Immutability check between q1 and q2 for built plan
            if q1_rec["calldata"] and q2_rec["calldata"]:
                diffs = []
                if q1_rec["calldata_sha256"] != q2_rec["calldata_sha256"]:
                    diffs.append("calldata_sha256")
                if q1_rec["from"] != q2_rec["from"]:
                    diffs.append("from")
                if q1_rec["to"] != q2_rec["to"]:
                    diffs.append("to")
                if q1_rec["gas"] != q2_rec["gas"]:
                    diffs.append("gas")
                if diffs:
                    immutability_violations.append(
                        {"candidate_key": cand_key, "mismatches": diffs}
                    )

            # Transition pair
            trans_key = f"{q1_rec['verified_status']}->{q2_rec['verified_status']}"
            transition_counter[trans_key] += 1

            # Payout comparison for valid E -> E
            if q1_rec["verified_status"] == "E" and q2_rec["verified_status"] == "E":
                e1 = q1_rec.get("executed_data") or {}
                e2 = q2_rec.get("executed_data") or {}

                token_quote_1 = e1.get("token_quote")
                token_quote_2 = e2.get("token_quote")
                token_base_1 = e1.get("token_base")
                token_base_2 = e2.get("token_base")

                p1_raw = e1.get("realized_profit_quote_raw")
                p2_raw = e2.get("realized_profit_quote_raw")

                same_token = (
                    token_quote_1 is not None
                    and token_quote_2 is not None
                    and token_quote_1.lower() == token_quote_2.lower()
                    and token_base_1.lower() == token_base_2.lower()
                )

                if not same_token:
                    payout_comparisons.append(
                        {
                            "candidate_key": {
                                "order_id": cand_key[0],
                                "candidate_seq": cand_key[1],
                                "quote_block": cand_key[2],
                            },
                            "same_token": False,
                            "token_quote_q1": token_quote_1,
                            "token_quote_q2": token_quote_2,
                            "integer_diff_raw": None,
                            "retained_fraction": None,
                            "is_degenerate": True,
                            "degradation_reason": "DIFFERENT_ASSETS_NO_AGGREGATE",
                        }
                    )
                else:
                    int_diff = p2_raw - p1_raw
                    is_degen = False
                    degen_reason = None
                    retained_frac: Optional[float] = None
                    retained_frac_decimal: Optional[str] = None

                    if p1_raw <= 0:
                        is_degen = True
                        degen_reason = "DENOMINATOR_ZERO_OR_NEGATIVE"
                    else:
                        d1 = Decimal(p1_raw)
                        d2 = Decimal(p2_raw)
                        frac = d2 / d1
                        retained_frac = float(frac)
                        retained_frac_decimal = str(frac)

                    payout_comparisons.append(
                        {
                            "candidate_key": {
                                "order_id": cand_key[0],
                                "candidate_seq": cand_key[1],
                                "quote_block": cand_key[2],
                            },
                            "same_token": True,
                            "token_quote": token_quote_1,
                            "token_base": token_base_1,
                            "profit_q1_raw": p1_raw,
                            "profit_q2_raw": p2_raw,
                            "integer_diff_raw": int_diff,
                            "retained_fraction": retained_frac,
                            "retained_fraction_decimal": retained_frac_decimal,
                            "is_degenerate": is_degen,
                            "degradation_reason": degen_reason,
                        }
                    )

        # Execution overlap verification: do not assume same plans!
        shared_exec_plans = q1_exec_candidates.intersection(q2_exec_candidates)
        same_plan_set_identical = (
            q1_exec_candidates == q2_exec_candidates
            and len(q1_exec_candidates) == raw_count_q1_exec
        )

        # Degeneracy check for sample size
        is_sample_degenerate = raw_count_q1_exec < MIN_SAMPLE_SIZE_NON_DEGENERATE
        degradation_reasons = []
        if is_sample_degenerate:
            degradation_reasons.append(
                f"EXECUTED_SAMPLE_SIZE_BELOW_MINIMUM_{MIN_SAMPLE_SIZE_NON_DEGENERATE}"
            )

        # Assemble dynamic verdict sentence without any pre-baked static assertions
        dynamic_verdict = assemble_dynamic_verdict(
            pipeline=pipeline,
            total_candidates=total_cands_observed,
            q1_total=raw_count_q1_total,
            q2_total=raw_count_q2_total,
            q1_exec=raw_count_q1_exec,
            q2_exec=raw_count_q2_exec,
            shared_exec=len(shared_exec_plans),
            transitions=dict(transition_counter),
            payout_comparisons=payout_comparisons,
            is_degenerate=is_sample_degenerate,
            degradation_reasons=degradation_reasons,
        )

        pipeline_results[pipeline] = {
            "total_candidates": total_cands_observed,
            "raw_count_q1_total": raw_count_q1_total,
            "raw_count_q2_total": raw_count_q2_total,
            "raw_count_q1_executed": raw_count_q1_exec,
            "raw_count_q2_executed": raw_count_q2_exec,
            "shared_executed_plans_count": len(shared_exec_plans),
            "same_plan_set_identical": same_plan_set_identical,
            "transition_table": dict(transition_counter),
            "duplicate_conflicts": duplicate_conflicts,
            "immutability_violations": immutability_violations,
            "missing_offset_candidates": missing_offset_cands,
            "payout_comparisons": payout_comparisons,
            "is_sample_degenerate": is_sample_degenerate,
            "degradation_reasons": degradation_reasons,
            "dynamic_verdict": dynamic_verdict,
        }

    return {
        "summary": {
            "total_raw_rows_parsed": len(parsed_rows),
            "metadata_rows_count": len(metadata_rows),
            "rejected_rows_count": len(rejected_rows),
            "extra_offset_records_count": len(extra_offset_records),
            "pipelines_evaluated": list(candidates_by_pipeline.keys()),
        },
        "metadata_rows": metadata_rows,
        "rejected_rows": rejected_rows,
        "extra_offset_records": extra_offset_records,
        "pipeline_results": pipeline_results,
    }


def assemble_dynamic_verdict(
    pipeline: str,
    total_candidates: int,
    q1_total: int,
    q2_total: int,
    q1_exec: int,
    q2_exec: int,
    shared_exec: int,
    transitions: Dict[str, int],
    payout_comparisons: List[Dict[str, Any]],
    is_degenerate: bool,
    degradation_reasons: List[str],
) -> Dict[str, Any]:
    """
    Assemble dynamic verdict strictly from calculated variables.
    No hardcoded conclusions. Phrases invert dynamically based on values.
    """
    e_to_e = transitions.get("E->E", 0)
    e_to_s = transitions.get("E->S", 0)
    e_to_rev = transitions.get("E->revert", 0)
    s_to_e = transitions.get("S->E", 0)
    s_to_s = transitions.get("S->S", 0)

    survival_rate_pct = (
        round((e_to_e / q1_exec) * 100, 4) if q1_exec > 0 else None
    )

    valid_payout_items = [p for p in payout_comparisons if not p["is_degenerate"] and p["retained_fraction"] is not None]
    if valid_payout_items:
        avg_retention_pct = round(
            float(sum(p["retained_fraction"] for p in valid_payout_items) / len(valid_payout_items)) * 100,
            4,
        )
        min_retention_pct = round(float(min(p["retained_fraction"] for p in valid_payout_items)) * 100, 4)
        max_retention_pct = round(float(max(p["retained_fraction"] for p in valid_payout_items)) * 100, 4)
    else:
        avg_retention_pct = None
        min_retention_pct = None
        max_retention_pct = None

    diff_by_token: Dict[str, int] = defaultdict(int)
    for p in valid_payout_items:
        tq = p.get("token_quote") or "UNKNOWN_TOKEN"
        if p["integer_diff_raw"] is not None:
            diff_by_token[tq] += p["integer_diff_raw"]

    diff_tokens_str = ", ".join([f"{tok}: {diff}" for tok, diff in sorted(diff_by_token.items())]) or "无"

    # Verdict assemble
    verdict_tokens: List[str] = []
    verdict_tokens.append(f"【{pipeline}】共评估 {total_candidates} 个候选人计划。")
    verdict_tokens.append(f"偏移槽位独立计算值：q+1 执行数={q1_exec}（总记录={q1_total}），q+2 执行数={q2_exec}（总记录={q2_total}）。")
    verdict_tokens.append(f"双槽位均执行计划数={shared_exec}，状态转移分布：E->E={e_to_e}，E->S={e_to_s}，E->revert={e_to_rev}，S->S={s_to_s}，S->E={s_to_e}。")

    if is_degenerate:
        verdict_tokens.append(
            f"判据退化提示：有效执行样本量 n={q1_exec} < 阈值 {MIN_SAMPLE_SIZE_NON_DEGENERATE}，标为 DEGENERATE 并排除出总执行判决（退化原因：{'; '.join(degradation_reasons)}）。"
        )
    else:
        verdict_tokens.append(
            f"样本量判据：有效执行样本量 n={q1_exec} >= {MIN_SAMPLE_SIZE_NON_DEGENERATE}，非退化样本。"
        )

    if survival_rate_pct is not None:
        verdict_tokens.append(f"q+1->q+2 执行存活率计算值：{survival_rate_pct}%（{e_to_e}/{q1_exec}）。")
    else:
        verdict_tokens.append("执行存活率无法计算，原因是 q+1 执行数为 0（分母为零）。")

    if valid_payout_items:
        verdict_tokens.append(
            f"收益留存度量（共 {len(valid_payout_items)} 个同币种有效对）：留存率均值={avg_retention_pct}%（极值区间 [{min_retention_pct}%, {max_retention_pct}%]），各代币原始整数差值=[{diff_tokens_str}]，严格资产隔离禁止跨资产汇总假USD。"
        )
    elif e_to_e > 0:
        verdict_tokens.append(
            f"收益留存度量：存在 {e_to_e} 个 E->E 对，但无有效同币种非零分母样本，无法计算留存率均值。"
        )
    else:
        verdict_tokens.append("收益留存度量：无 E->E 存活样本，留存率不适用。")

    assembled_statement = "".join(verdict_tokens)

    return {
        "survival_rate_pct": survival_rate_pct,
        "valid_payout_pairs_count": len(valid_payout_items),
        "avg_retention_pct": avg_retention_pct,
        "min_retention_pct": min_retention_pct,
        "max_retention_pct": max_retention_pct,
        "diff_by_token_quote_raw": dict(diff_by_token),
        "assembled_statement": assembled_statement,
    }


def run_census_analysis(
    fillsim_path: Path,
    manifest_path: Path,
    out_dir: Path,
    bf_diag_path: Optional[Path] = None,
    legacy_diag_path: Optional[Path] = None,
    frozen_source_path: Optional[Path] = None,
    future_baseline_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Execute complete offline analysis and output structured JSON and manifest."""
    evidence_manifest: Dict[str, Any] = {}

    fillsim_sha = compute_file_sha256(fillsim_path)
    manifest_sha = compute_file_sha256(manifest_path)
    bf_diag_sha = compute_file_sha256(bf_diag_path) if bf_diag_path else None
    legacy_diag_sha = compute_file_sha256(legacy_diag_path) if legacy_diag_path else None
    frozen_source_sha = compute_file_sha256(frozen_source_path) if frozen_source_path else None

    future_baseline_sha = (
        compute_file_sha256(future_baseline_path) if future_baseline_path and future_baseline_path.is_file() else None
    )

    evidence_manifest["fillsim"] = {
        "path": str(fillsim_path),
        "sha256": fillsim_sha,
        "exists": fillsim_path.is_file(),
    }
    evidence_manifest["manifest"] = {
        "path": str(manifest_path),
        "sha256": manifest_sha,
        "exists": manifest_path.is_file(),
    }
    if bf_diag_path:
        evidence_manifest["block_final_diag"] = {
            "path": str(bf_diag_path),
            "sha256": bf_diag_sha,
            "exists": bf_diag_path.is_file(),
        }
    if legacy_diag_path:
        evidence_manifest["legacy_diag"] = {
            "path": str(legacy_diag_path),
            "sha256": legacy_diag_sha,
            "exists": legacy_diag_path.is_file(),
        }
    if frozen_source_path:
        evidence_manifest["frozen_source"] = {
            "path": str(frozen_source_path),
            "sha256": frozen_source_sha,
            "exists": frozen_source_path.is_file(),
        }
    evidence_manifest["future_baseline"] = {
        "path": str(future_baseline_path) if future_baseline_path else "FUTURE_T007_BASELINE",
        "sha256": future_baseline_sha,
        "exists": future_baseline_sha is not None,
        "status": "LOADED" if future_baseline_sha else "FUTURE_BASELINE_MISSING",
    }

    if not fillsim_path.is_file():
        raise FileNotFoundError(f"Fillsim log not found at {fillsim_path}")

    raw_lines: List[Dict[str, Any]] = []
    with fillsim_path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            try:
                raw_lines.append(json.loads(line_str))
            except json.JSONDecodeError:
                continue

    eval_result = evaluate_offset_survival(raw_lines, KNOWN_EXECUTOR)

    full_output = {
        "task": "T007h_offset_survival",
        "evidence_manifest": evidence_manifest,
        "evaluation": eval_result,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "offset_survival_analysis.json"
    with out_file.open("w", encoding="utf-8") as out_f:
        json.dump(full_output, out_f, indent=2, ensure_ascii=False)

    return full_output


def main() -> None:
    parser = argparse.ArgumentParser(
        description="T007 Fillsim Offset Survival and Payout Preservation Diagnostics Tool"
    )
    parser.add_argument(
        "--fillsim",
        type=Path,
        default=DEFAULT_FILLSIM_PATH,
        help="Path to fillsim.jsonl",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST_PATH,
        help="Path to download-manifest.json",
    )
    parser.add_argument(
        "--bf-diag",
        type=Path,
        default=DEFAULT_BF_DIAG_PATH,
        help="Path to block-final shadow_candidates.jsonl",
    )
    parser.add_argument(
        "--legacy-diag",
        type=Path,
        default=DEFAULT_LEGACY_DIAG_PATH,
        help="Path to legacy shadow_candidates.jsonl",
    )
    parser.add_argument(
        "--frozen-source",
        type=Path,
        default=DEFAULT_FROZEN_SOURCE_PATH,
        help="Path to frozen shadow_candidate_fillsim.py",
    )
    parser.add_argument(
        "--future-baseline",
        type=Path,
        default=None,
        help="Path to future baseline if available",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Directory to save output json",
    )

    args = parser.parse_args()

    results = run_census_analysis(
        fillsim_path=args.fillsim,
        manifest_path=args.manifest,
        out_dir=args.out_dir,
        bf_diag_path=args.bf_diag,
        legacy_diag_path=args.legacy_diag,
        frozen_source_path=args.frozen_source,
        future_baseline_path=args.future_baseline,
    )

    # Print summary to stdout
    print("=" * 70)
    print("T007 Fillsim Offset Survival & Payout Preservation Diagnostics")
    print("=" * 70)
    manifest = results["evidence_manifest"]
    print(f"Fillsim SHA-256:       {manifest['fillsim']['sha256']}")
    print(f"Manifest SHA-256:      {manifest['manifest']['sha256']}")
    print(f"Future Baseline:       {manifest['future_baseline']['status']}")

    eval_data = results["evaluation"]
    pipe_results = eval_data["pipeline_results"]

    for pipe_name, p_data in pipe_results.items():
        print("-" * 70)
        print(f"Pipeline: {pipe_name}")
        print(f"Total Candidates:      {p_data['total_candidates']}")
        print(f"Offset 1 Executed:     {p_data['raw_count_q1_executed']} (Total: {p_data['raw_count_q1_total']})")
        print(f"Offset 2 Executed:     {p_data['raw_count_q2_executed']} (Total: {p_data['raw_count_q2_total']})")
        print(f"Shared Executed Plans: {p_data['shared_executed_plans_count']}")
        print(f"Identical Plan Set:    {p_data['same_plan_set_identical']}")
        print(f"Transition Table:      {p_data['transition_table']}")
        print(f"Duplicate Conflicts:   {len(p_data['duplicate_conflicts'])}")
        print(f"Immutability Breaches: {len(p_data['immutability_violations'])}")
        print(f"Missing Offsets:       {len(p_data['missing_offset_candidates'])}")
        print(f"Sample Degenerate:     {p_data['is_sample_degenerate']}")

        verdict = p_data["dynamic_verdict"]
        print(f"Survival Rate:         {verdict['survival_rate_pct']}%")
        print(f"Valid Payout Pairs:    {verdict['valid_payout_pairs_count']}")
        print(f"Avg Retention:         {verdict['avg_retention_pct']}%")
        print(f"Token Raw Diffs:       {verdict['diff_by_token_quote_raw']}")
        print(f"Assembled Statement:   {verdict['assembled_statement']}")

    print("=" * 70)


if __name__ == "__main__":
    main()
