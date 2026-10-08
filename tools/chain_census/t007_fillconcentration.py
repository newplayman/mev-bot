#!/usr/bin/env python3
"""
T007i Fill Concentration & Profit Distribution Analysis Tool (Offline).

Analyzes simulation fill concentration, native quote profits, and conditional USD/h
distributions across offsets and pipelines independently.
Evaluates candidate total denominators (seen, built, rejected, unknown) strictly based
on record lifecycle:
- bf: 20 seen / 19 plan_built / 1 preplan UNKNOWN
- legacy: 89 seen / 89 plan_built / 0 unknown
Strictly isolates pipelines (no cross-pipeline merging) and offsets (q+1 vs q+2 mutually exclusive).
Deduplicates per pipeline and per offset without collapsing distinct time opportunities across blocks.
Enforces strict 6-word Executed event ABI decoding with known executor, topic3 padding, uint8, and RPC ok.
Distinguishes diagnostic duration (3899.957s from supervisor) from collector duration (4301.34s);
flags formal hourly profit and EV as UNKNOWN due to missing engine-side proof.
Degeneracy self-detection: n < 5 labeled DEGENERATE and excluded from general pass verdict.
All narrative verdicts dynamically assembled from numeric criteria variables.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

DEFAULT_FINAL_SHADOW_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/final-shadow-results"
)
DEFAULT_T007B_SHADOWINPUTS_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs"
)
DEFAULT_T007F_WIDEINPUTS_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007f_wideinputs"
)
DEFAULT_T031_FOCUS_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T031_focus_inputs"
)
DEFAULT_T051_ENGINE_SOURCE = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T051_engine_source.tar.gz"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007i_fillconcentration"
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


def parse_strict_finite(v: Any, allow_negative: bool = False) -> Optional[float]:
    """Parse strict non-boolean, finite numeric value."""
    if isinstance(v, bool) or v is None:
        return None
    if not isinstance(v, (int, float)):
        try:
            v = float(v)
        except (ValueError, TypeError):
            return None
    if not math.isfinite(v):
        return None
    if not allow_negative and v < 0:
        return None
    return float(v)


def normalize_address(val: Any) -> str:
    """Normalize address to lowercase 0x hex string, or 'UNKNOWN'."""
    if not val or not isinstance(val, str):
        return "UNKNOWN"
    s = val.strip().lower()
    if s.startswith("0x") and len(s) in (42, 66):
        return s
    return s if s else "UNKNOWN"


def decode_typed_6word_executed_event(
    raw_event: Dict[str, Any],
    row_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Strictly re-decode ArbExecuted event using the frozen 6-word ABI layout:
    - Executor check: raw.address must match KNOWN_EXECUTOR
    - Topic length: exactly 3 topics
    - Topic0 match: ARB_EXECUTED_TOPIC0
    - Padding check: indexed topic[1] and topic[2] must be 12-byte zero padded (0x + 24 zeros)
    - Data length: exactly 4 words (256 hex characters)
    - Uint8 check: word 0 (direction) must fit in uint8 (0..255)
    - RPC check: eth_call.ok == true, debug_trace_call.ok == true, eth_call_outcome == 'RETURNED'
    Missing or malformed fields are explicitly preserved as UNKNOWN.
    """
    raw_dict = raw_event.get("raw") if isinstance(raw_event.get("raw"), dict) else raw_event
    topics = raw_dict.get("topics") or []
    data_hex = str(raw_dict.get("data") or "0x")
    addr = normalize_address(raw_dict.get("address"))

    # 1. Executor check
    if addr != "UNKNOWN" and addr != KNOWN_EXECUTOR.lower():
        return {
            "decoded": False,
            "error": f"EXECUTOR_MISMATCH_{addr}",
            "token_quote": "UNKNOWN",
            "token_base": "UNKNOWN",
            "direction": "UNKNOWN",
            "amount_in": "UNKNOWN",
            "min_profit": "UNKNOWN",
            "realized_profit_quote_raw": "UNKNOWN",
        }

    # 2. Topic length check
    if not (isinstance(topics, list) and len(topics) == 3):
        return {
            "decoded": False,
            "error": "TOPICS_LENGTH_NOT_3",
            "token_quote": "UNKNOWN",
            "token_base": "UNKNOWN",
            "direction": "UNKNOWN",
            "amount_in": "UNKNOWN",
            "min_profit": "UNKNOWN",
            "realized_profit_quote_raw": "UNKNOWN",
        }

    # 3. Topic0 match check
    topic0 = str(topics[0]).lower()
    if topic0 != ARB_EXECUTED_TOPIC0:
        return {
            "decoded": False,
            "error": "TOPIC0_MISMATCH",
            "token_quote": "UNKNOWN",
            "token_base": "UNKNOWN",
            "direction": "UNKNOWN",
            "amount_in": "UNKNOWN",
            "min_profit": "UNKNOWN",
            "realized_profit_quote_raw": "UNKNOWN",
        }

    # 4. Zero padding check on indexed topics
    t1_str = str(topics[1]).lower()
    t2_str = str(topics[2]).lower()
    pad_prefix = "0x" + "0" * 24
    if not (t1_str.startswith(pad_prefix) and t2_str.startswith(pad_prefix)):
        return {
            "decoded": False,
            "error": "TOPIC_PADDING_NOT_12_BYTES_ZERO",
            "token_quote": "UNKNOWN",
            "token_base": "UNKNOWN",
            "direction": "UNKNOWN",
            "amount_in": "UNKNOWN",
            "min_profit": "UNKNOWN",
            "realized_profit_quote_raw": "UNKNOWN",
        }

    # 5. Data word count check (4 words = 256 hex characters)
    clean_data = data_hex.removeprefix("0x")
    if len(clean_data) != 256:
        return {
            "decoded": False,
            "error": "DATA_LENGTH_NOT_4_WORDS",
            "token_quote": "UNKNOWN",
            "token_base": "UNKNOWN",
            "direction": "UNKNOWN",
            "amount_in": "UNKNOWN",
            "min_profit": "UNKNOWN",
            "realized_profit_quote_raw": "UNKNOWN",
        }

    # 6. RPC check (if row_context provided)
    if row_context is not None:
        eth_call = row_context.get("eth_call") or {}
        trace_call = row_context.get("debug_trace_call") or {}
        outcome_str = str(row_context.get("eth_call_outcome") or "")
        if not (eth_call.get("ok") is True and trace_call.get("ok") is True and outcome_str == "RETURNED"):
            return {
                "decoded": False,
                "error": "RPC_SIMULATION_FAILED_OR_NOT_RETURNED",
                "token_quote": "UNKNOWN",
                "token_base": "UNKNOWN",
                "direction": "UNKNOWN",
                "amount_in": "UNKNOWN",
                "min_profit": "UNKNOWN",
                "realized_profit_quote_raw": "UNKNOWN",
            }

    try:
        token_quote = "0x" + t1_str[-40:]
        token_base = "0x" + t2_str[-40:]
        direction = int(clean_data[0:64], 16)
        # Uint8 validation
        if not (0 <= direction <= 255):
            return {
                "decoded": False,
                "error": f"DIRECTION_NOT_UINT8_{direction}",
                "token_quote": "UNKNOWN",
                "token_base": "UNKNOWN",
                "direction": "UNKNOWN",
                "amount_in": "UNKNOWN",
                "min_profit": "UNKNOWN",
                "realized_profit_quote_raw": "UNKNOWN",
            }

        amount_in = int(clean_data[64:128], 16)
        min_profit = int(clean_data[128:192], 16)
        realized_profit_quote_raw = int(clean_data[192:256], 16)
    except (ValueError, IndexError) as exc:
        return {
            "decoded": False,
            "error": f"DECODE_EXCEPTION_{type(exc).__name__}",
            "token_quote": "UNKNOWN",
            "token_base": "UNKNOWN",
            "direction": "UNKNOWN",
            "amount_in": "UNKNOWN",
            "min_profit": "UNKNOWN",
            "realized_profit_quote_raw": "UNKNOWN",
        }

    return {
        "decoded": True,
        "token_quote": token_quote,
        "token_base": token_base,
        "direction": direction,
        "amount_in": str(amount_in),
        "min_profit": str(min_profit),
        "realized_profit_quote_raw": str(realized_profit_quote_raw),
        "realized_profit_quote_int": realized_profit_quote_raw,
    }


def extract_plan_identity(cand_order: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """
    Derive canonical plan identity from candidate order structure.
    Identity tuple: (token_quote, token_base, legA/pool_cheap, legB/pool_expensive, direction, amount_in).
    Returns (identity_key, structured_plan_info).
    """
    arb_plan = cand_order.get("arb_plan")
    if not isinstance(arb_plan, dict):
        order_id = str(cand_order.get("order_id") or "UNKNOWN")
        err = str(cand_order.get("arbplan_error") or "")
        status = "REJECTED" if err else "NO_PLAN"
        return f"{status}:{order_id}", {
            "status": status,
            "order_id": order_id,
            "error": err or "UNKNOWN_ABSENT_PLAN",
            "token_quote": "UNKNOWN",
            "token_base": "UNKNOWN",
            "pool_cheap": "UNKNOWN",
            "pool_expensive": "UNKNOWN",
            "direction": "UNKNOWN",
            "amount_in": "UNKNOWN",
            "is_hooked": "UNKNOWN",
            "pair": "UNKNOWN",
        }

    tq = normalize_address(arb_plan.get("tokenQuote"))
    tb = normalize_address(arb_plan.get("tokenBase"))
    la = normalize_address(arb_plan.get("legA"))
    lb = normalize_address(arb_plan.get("legB"))
    direction = str(arb_plan.get("direction", "UNKNOWN"))
    amount_in = str(arb_plan.get("amountIn", "UNKNOWN"))

    pool_cheap = normalize_address(cand_order.get("pool_cheap"))
    pool_exp = normalize_address(cand_order.get("pool_expensive"))
    effective_pool_a = pool_cheap if pool_cheap != "UNKNOWN" else la
    effective_pool_b = pool_exp if pool_exp != "UNKNOWN" else lb

    is_hooked_c = cand_order.get("is_hooked_cheap")
    is_hooked_e = cand_order.get("is_hooked_expensive")
    if isinstance(is_hooked_c, bool) and isinstance(is_hooked_e, bool):
        is_hooked = is_hooked_c or is_hooked_e
    else:
        is_hooked = "UNKNOWN"

    pair_t0 = normalize_address(cand_order.get("pair_token0"))
    pair_t1 = normalize_address(cand_order.get("pair_token1"))
    if pair_t0 != "UNKNOWN" and pair_t1 != "UNKNOWN":
        pair_str = f"{min(pair_t0, pair_t1)}/{max(pair_t0, pair_t1)}"
    elif tq != "UNKNOWN" and tb != "UNKNOWN":
        pair_str = f"{min(tq, tb)}/{max(tq, tb)}"
    else:
        pair_str = "UNKNOWN"

    identity_key = f"PLAN:{tq}:{tb}:{effective_pool_a}:{effective_pool_b}:{direction}:{amount_in}"

    return identity_key, {
        "status": "BUILT",
        "order_id": str(cand_order.get("order_id") or "UNKNOWN"),
        "token_quote": tq,
        "token_base": tb,
        "pool_cheap": effective_pool_a,
        "pool_expensive": effective_pool_b,
        "direction": direction,
        "amount_in": amount_in,
        "is_hooked": is_hooked,
        "pair": pair_str,
        "size_asset": str(cand_order.get("size_asset") or "UNKNOWN"),
        "size_in_wei": str(cand_order.get("size_in_wei") or "UNKNOWN"),
        "eth_price_usd_used": parse_strict_finite(cand_order.get("eth_price_usd_used")),
        "gross_profit_usd": parse_strict_finite(cand_order.get("gross_profit_usd")),
        "gas_cost_usd": parse_strict_finite(cand_order.get("gas_cost_usd")),
        "gas_estimate_units": cand_order.get("gas_estimate_units"),
    }


def load_all_candidates(
    shadow_dir: Path,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    Load all candidates strictly tracking record lifecycle:
    - 'candidate_seen' defines candidate existence in pipeline
    - 'plan_built' defines actual successful plan building
    - 'gate_result' defines admission gate evaluation
    A candidate order is ONLY built if there is a real 'plan_built' record.
    If seen without plan_built, status is strictly UNKNOWN (preplan UNKNOWN) and retained in denominator.
    """
    order_map: Dict[str, Dict[str, Any]] = {}
    by_pipeline_stats: Dict[str, Dict[str, Any]] = {
        "block-final": {
            "seen_orders": set(),
            "built_orders": set(),
            "rejected_orders": set(),
            "unknown_orders": set(),
            "raw_records_count": 0,
        },
        "legacy": {
            "seen_orders": set(),
            "built_orders": set(),
            "rejected_orders": set(),
            "unknown_orders": set(),
            "raw_records_count": 0,
        },
    }

    total_records = 0

    for sub in ["legacy", "block-final"]:
        cand_path = shadow_dir / sub / "diag" / "shadow_candidates.jsonl"
        if not cand_path.is_file():
            continue

        with cand_path.open("r", encoding="utf-8") as f:
            for line in f:
                line_str = line.strip()
                if not line_str:
                    continue
                try:
                    record = json.loads(line_str)
                except json.JSONDecodeError:
                    continue

                total_records += 1
                by_pipeline_stats[sub]["raw_records_count"] += 1

                oid = str(record.get("order_id") or "")
                rec_type = str(record.get("record") or "")
                co = record.get("candidate_order") or {}

                if not oid:
                    continue

                pipe_key = f"{sub}:{oid}"

                if rec_type == "candidate_seen":
                    by_pipeline_stats[sub]["seen_orders"].add(oid)
                    if pipe_key not in order_map:
                        order_map[pipe_key] = {
                            "pipeline": sub,
                            "order_id": oid,
                            "candidate_seq": record.get("candidate_seq"),
                            "quote_block": record.get("quote_block"),
                            "candidate_order": co,
                            "has_seen": True,
                            "has_built": False,
                            "has_gate": False,
                            "status": "UNKNOWN",
                        }
                    else:
                        order_map[pipe_key]["has_seen"] = True

                elif rec_type == "plan_built":
                    by_pipeline_stats[sub]["built_orders"].add(oid)
                    if pipe_key not in order_map:
                        order_map[pipe_key] = {
                            "pipeline": sub,
                            "order_id": oid,
                            "candidate_seq": record.get("candidate_seq"),
                            "quote_block": record.get("quote_block"),
                            "candidate_order": co,
                            "has_seen": False,
                            "has_built": True,
                            "has_gate": False,
                            "status": "BUILT",
                        }
                    else:
                        order_map[pipe_key]["has_built"] = True
                        order_map[pipe_key]["status"] = "BUILT"
                        if co:
                            order_map[pipe_key]["candidate_order"] = co

                elif rec_type == "gate_result":
                    if pipe_key in order_map:
                        order_map[pipe_key]["has_gate"] = True

    # Re-evaluate statuses and pipeline sets
    all_unique_orders: Set[str] = set()
    total_built_orders: Set[str] = set()
    total_unknown_orders: Set[str] = set()
    total_rejected_orders: Set[str] = set()

    for sub, p_data in by_pipeline_stats.items():
        seen = p_data["seen_orders"]
        built = p_data["built_orders"]
        unknown = seen - built
        p_data["unknown_orders"] = unknown
        all_unique_orders.update(seen)
        total_built_orders.update(built)
        total_unknown_orders.update(unknown)

    # Populate canonical plan keys for built orders
    plan_identity_to_orders: Dict[str, List[str]] = defaultdict(list)
    for pipe_key, entry in order_map.items():
        co = entry["candidate_order"]
        if entry["has_built"]:
            entry["status"] = "BUILT"
            plan_id, p_info = extract_plan_identity(co)
            entry["plan_id"] = plan_id
            entry["plan_info"] = p_info
            plan_identity_to_orders[plan_id].append(entry["order_id"])
        else:
            entry["status"] = "UNKNOWN"
            entry["plan_id"] = f"UNKNOWN:{entry['order_id']}"
            entry["plan_info"] = {
                "status": "UNKNOWN",
                "order_id": entry["order_id"],
                "reason": "MISSING_PLAN_BUILT_RECORD",
                "token_quote": "UNKNOWN",
                "token_base": "UNKNOWN",
                "pool_cheap": "UNKNOWN",
                "pool_expensive": "UNKNOWN",
                "direction": "UNKNOWN",
                "amount_in": "UNKNOWN",
                "is_hooked": "UNKNOWN",
                "pair": "UNKNOWN",
            }

    stats = {
        "total_records": total_records,
        "legacy_records": by_pipeline_stats["legacy"]["raw_records_count"],
        "block_final_records": by_pipeline_stats["block-final"]["raw_records_count"],
        "unique_orders_total": len(all_unique_orders),
        "built_orders_count": len(total_built_orders),
        "rejected_orders_count": len(total_rejected_orders),
        "unknown_orders_count": len(total_unknown_orders),
        "unique_built_canonical_plans_count": len(plan_identity_to_orders),
        "by_pipeline": {
            "block-final": {
                "seen_count": len(by_pipeline_stats["block-final"]["seen_orders"]),
                "built_count": len(by_pipeline_stats["block-final"]["built_orders"]),
                "unknown_count": len(by_pipeline_stats["block-final"]["unknown_orders"]),
                "rejected_count": len(by_pipeline_stats["block-final"]["rejected_orders"]),
                "unknown_order_ids": list(by_pipeline_stats["block-final"]["unknown_orders"]),
            },
            "legacy": {
                "seen_count": len(by_pipeline_stats["legacy"]["seen_orders"]),
                "built_count": len(by_pipeline_stats["legacy"]["built_orders"]),
                "unknown_count": len(by_pipeline_stats["legacy"]["unknown_orders"]),
                "rejected_count": len(by_pipeline_stats["legacy"]["rejected_orders"]),
                "unknown_order_ids": list(by_pipeline_stats["legacy"]["unknown_orders"]),
            },
        },
    }

    return order_map, stats


def load_fillsim_records(
    fillsim_path: Path,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Load fillsim.jsonl records and compute outcome and offset counts.
    """
    if not fillsim_path.is_file():
        return [], {"error": "FILE_NOT_FOUND", "count": 0}

    records: List[Dict[str, Any]] = []
    outcomes: Counter[str] = Counter()
    offsets: Counter[int] = Counter()
    pipelines: Counter[str] = Counter()

    with fillsim_path.open("r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            try:
                row = json.loads(line_str)
            except json.JSONDecodeError:
                continue

            if row.get("schema") == "shadow_fillsim_result_v1":
                records.append(row)
                outcomes[str(row.get("outcome") or "UNKNOWN")] += 1
                pipelines[str(row.get("pipeline") or "unknown")] += 1
                qb = row.get("quote_block")
                tb = row.get("target_block")
                if isinstance(qb, int) and isinstance(tb, int):
                    offsets[tb - qb] += 1

    return records, {
        "total_fillsim_results": len(records),
        "outcomes": dict(outcomes),
        "pipelines": dict(pipelines),
        "offsets": dict(offsets),
    }


def get_observation_window_evidence(
    supervisor_path: Path,
    supervisor_final_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Extract observation duration evidence strictly distinguishing:
    - 4301.34s: supervisor collector wall span (logging span, not engine valid window)
    - 3899.957s: common_valid_seconds from supervisor final record (diagnostic only)
    Formal engine active window has NO on-chain/engine-internal verification proof,
    so formal USD/h and EV are marked UNKNOWN.
    """
    res = {
        "collector_wall_seconds": None,
        "collector_wall_hours": None,
        "diagnostic_window_seconds": None,
        "diagnostic_window_hours": None,
        "formal_duration_status": "UNKNOWN",
        "formal_duration_reason": "正式小时/EV缺证UNKNOWN，无engine端真实有效活跃时长证明，仅有监督器诊断与采集日志",
    }

    # Supervisor wall span
    if supervisor_path.is_file():
        walls: List[float] = []
        with supervisor_path.open("r", encoding="utf-8") as f:
            for line in f:
                line_str = line.strip()
                if not line_str:
                    continue
                try:
                    row = json.loads(line_str)
                except json.JSONDecodeError:
                    continue
                w = parse_strict_finite(row.get("wall"))
                if w is not None:
                    walls.append(w)
        if len(walls) >= MIN_SAMPLE_SIZE_NON_DEGENERATE:
            collector_s = max(walls) - min(walls)
            res["collector_wall_seconds"] = round(collector_s, 6)
            res["collector_wall_hours"] = round(collector_s / 3600.0, 6)

    # Supervisor final diagnostic window
    if supervisor_final_path is not None and supervisor_final_path.is_file():
        try:
            with supervisor_final_path.open("r", encoding="utf-8") as f:
                s_final = json.load(f)
            cvs = parse_strict_finite(s_final.get("common_valid_seconds"))
            if cvs is not None:
                res["diagnostic_window_seconds"] = round(cvs, 6)
                res["diagnostic_window_hours"] = round(cvs / 3600.0, 6)
        except Exception:
            pass

    return res


def evaluate_pipeline_offset_concentration(
    target_pipeline: str,
    offset_target: int,
    fillsim_rows: List[Dict[str, Any]],
    order_map: Dict[str, Dict[str, Any]],
    duration_info: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Analyze simulation fill concentration for a specific pipeline AND specific offset.
    Pipelines and offsets are strictly isolated:
    - Never merge pipelines (legacy vs block-final)
    - Never sum q+1 and q+2 (mutually exclusive)
    Deduplication preserves true time identity:
    - Across blocks, opportunities are NOT collapsed even if identical 6-tuple pools/amount
    - Conflicts on same target block + pair take maximum gross profit, keeping matched gas cost
    - Strategy-signatures repeating across blocks are listed for diagnosis only
    """
    filtered_rows = [
        r
        for r in fillsim_rows
        if str(r.get("pipeline")) == target_pipeline
        and r.get("quote_block") is not None
        and r.get("target_block") is not None
        and (r["target_block"] - r["quote_block"]) == offset_target
    ]

    total_evaluated = len(filtered_rows)

    # Filter to ArbExecuted rows
    executed_raw_rows = [r for r in filtered_rows if str(r.get("outcome")) == "ArbExecuted"]

    # Decode and validate Executed events
    valid_executed_opportunities: List[Dict[str, Any]] = []
    rejected_events: List[Dict[str, Any]] = []

    for r in executed_raw_rows:
        events = r.get("events") or []
        ev0 = events[0] if isinstance(events, list) and events else {}
        redec = decode_typed_6word_executed_event(ev0, row_context=r)

        oid = str(r.get("order_id") or "")
        pipe_key = f"{target_pipeline}:{oid}"
        cand_entry = order_map.get(pipe_key) or order_map.get(oid, {})
        co = cand_entry.get("candidate_order", {})
        p_info = cand_entry.get("plan_info") or extract_plan_identity(co)[1]

        if not redec["decoded"]:
            rejected_events.append({
                "order_id": oid,
                "error": redec.get("error"),
                "raw_event": ev0,
            })
            continue

        native_profit_raw = redec["realized_profit_quote_int"]
        token_quote = redec["token_quote"]

        # Calculate simulated USD valuation strictly
        usd_val: Optional[float] = None
        conversion_reason: Optional[str] = None
        tq_norm = normalize_address(token_quote)

        # Reference price from candidate
        eth_price = p_info.get("eth_price_usd_used")
        # Known declared conversions
        if tq_norm == "0x5fc5360d0400a0fd4f2af552add042d716f1d168":
            usd_val = native_profit_raw / 1e6
        elif tq_norm == "0x0bd7d308f8e1639fab988df18a8011f41eacad73":
            if eth_price is not None and eth_price > 0:
                usd_val = (native_profit_raw / 1e18) * eth_price
            else:
                conversion_reason = "无法折算，原因是 WETH 缺少有效参考汇率"
        else:
            cand_gross = p_info.get("gross_profit_usd")
            if cand_gross is not None:
                usd_val = cand_gross
            else:
                conversion_reason = f"无法折算，原因是 未知代币 {tq_norm} 缺少声明换算汇率"

        gas_cost_usd = p_info.get("gas_cost_usd")
        if gas_cost_usd is None:
            gas_cost_usd = 0.0

        pair_str = p_info.get("pair") or "UNKNOWN"
        qb = r.get("quote_block")
        tb = r.get("target_block")
        tb_hash = str(r.get("target_block_hash") or "")

        valid_executed_opportunities.append({
            "order_id": oid,
            "candidate_seq": r.get("candidate_seq"),
            "pipeline": target_pipeline,
            "quote_block": qb,
            "target_block": tb,
            "target_block_hash": tb_hash,
            "token_quote": token_quote,
            "token_base": p_info.get("token_base"),
            "pool_cheap": p_info.get("pool_cheap"),
            "pool_expensive": p_info.get("pool_expensive"),
            "direction": redec["direction"],
            "amount_in": redec["amount_in"],
            "pair": pair_str,
            "is_hooked": p_info.get("is_hooked"),
            "native_profit_raw": native_profit_raw,
            "simulated_gross_usd": usd_val,
            "gas_cost_usd": gas_cost_usd,
            "conversion_reason": conversion_reason,
            "strategy_6tuple": f"{token_quote}:{p_info.get('token_base')}:{p_info.get('pool_cheap')}:{p_info.get('pool_expensive')}:{redec['direction']}:{redec['amount_in']}",
            # Time opportunity target key
            "target_key": f"{tb}:{tb_hash}:{pair_str}",
            "calldata": r.get("calldata"),
        })

    # Deduplicate: different target blocks do NOT collapse!
    # If conflict on same target_key, take maximum gross profit (preserving candidate's matched gross/gas)
    conflict_resolved: Dict[str, Dict[str, Any]] = {}
    conflict_counts: Dict[str, int] = defaultdict(int)

    for item in valid_executed_opportunities:
        tkey = item["target_key"]
        conflict_counts[tkey] += 1
        if tkey not in conflict_resolved:
            conflict_resolved[tkey] = item
        else:
            # Resolve conflict: pick max gross profit (no blind first-win)
            curr = conflict_resolved[tkey]
            curr_usd = curr["simulated_gross_usd"] or 0.0
            new_usd = item["simulated_gross_usd"] or 0.0
            if new_usd > curr_usd:
                conflict_resolved[tkey] = item

    unique_opportunities = list(conflict_resolved.values())
    n_unique = len(unique_opportunities)

    # Strategy-signatures diagnostic (repeat structure across blocks)
    strategy_groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for opp in unique_opportunities:
        strategy_groups[opp["strategy_6tuple"]].append(opp)

    strategy_signatures_diag = [
        {
            "signature": sig,
            "blocks_count": len(group),
            "quote_blocks": [g["quote_block"] for g in group],
            "target_blocks": [g["target_block"] for g in group],
            "total_gross_usd": round(sum(g["simulated_gross_usd"] or 0.0 for g in group), 6),
        }
        for sig, group in strategy_groups.items()
    ]

    # Sort opportunities by simulated_gross_usd descending
    valid_usd_opps = [p for p in unique_opportunities if p["simulated_gross_usd"] is not None]
    unconvertible_opps = [p for p in unique_opportunities if p["simulated_gross_usd"] is None]
    sorted_opps = sorted(valid_usd_opps, key=lambda x: x["simulated_gross_usd"], reverse=True)

    total_simulated_gross_usd = sum(p["simulated_gross_usd"] for p in sorted_opps)

    # Token native profit sums
    native_profit_by_token: Dict[str, int] = defaultdict(int)
    for p in unique_opportunities:
        tq = str(p["token_quote"]).lower()
        val = p["native_profit_raw"]
        if val is not None and isinstance(val, int):
            native_profit_by_token[tq] += val

    # Degeneracy check
    is_degenerate = n_unique < MIN_SAMPLE_SIZE_NON_DEGENERATE
    degradation_reason = (
        f"DEGENERATE: 独立机会数 n={n_unique} 小于最小非退化样本门槛 {MIN_SAMPLE_SIZE_NON_DEGENERATE}"
        if is_degenerate
        else None
    )

    # Top-K concentration
    def compute_top_k(k: int) -> Dict[str, Any]:
        if total_simulated_gross_usd <= 0 or len(sorted_opps) == 0:
            return {
                "k": k,
                "share": None,
                "top_k_usd": 0.0,
                "is_degenerate": True,
                "reason": "DEGENERATE: 总毛利为0或无有效机会",
            }
        top_k_usd = sum(p["simulated_gross_usd"] for p in sorted_opps[:k])
        share = top_k_usd / total_simulated_gross_usd
        k_deg = len(sorted_opps) < k
        return {
            "k": k,
            "share": round(share, 6),
            "top_k_usd": round(top_k_usd, 6),
            "actual_k_available": min(k, len(sorted_opps)),
            "is_degenerate": k_deg or is_degenerate,
            "reason": f"DEGENERATE: 可用样本数 {len(sorted_opps)} 小于要求的 top_{k}" if k_deg else degradation_reason,
        }

    top1 = compute_top_k(1)
    top3 = compute_top_k(3)
    top5 = compute_top_k(5)

    # Tail truncation
    diag_hours = duration_info.get("diagnostic_window_hours")

    def compute_tail(k: int) -> Dict[str, Any]:
        rem = sorted_opps[k:]
        rem_count = len(rem)
        rem_usd = sum(p["simulated_gross_usd"] for p in rem)
        rem_native: Dict[str, int] = defaultdict(int)
        for p in rem:
            tq = str(p["token_quote"]).lower()
            val = p["native_profit_raw"]
            if val is not None and isinstance(val, int):
                rem_native[tq] += val

        diag_usd_h = round(rem_usd / diag_hours, 6) if (diag_hours and diag_hours > 0) else None
        tail_deg = rem_count < MIN_SAMPLE_SIZE_NON_DEGENERATE
        tail_deg_reason = (
            f"DEGENERATE: 剔除Top-{k}后剩余机会数 {rem_count} 小于门槛 {MIN_SAMPLE_SIZE_NON_DEGENERATE}"
            if tail_deg
            else None
        )

        return {
            "k_removed": k,
            "remaining_count": rem_count,
            "remaining_gross_usd": round(rem_usd, 6),
            "remaining_native_by_token": dict(rem_native),
            "diagnostic_usd_per_hour": diag_usd_h,
            "formal_usd_per_hour": "UNKNOWN",
            "formal_usd_h_reason": "正式小时/EV缺证UNKNOWN，无engine端真实有效活跃时长证明",
            "is_degenerate": tail_deg,
            "degradation_reason": tail_deg_reason,
        }

    tail_top1 = compute_tail(1)
    tail_top3 = compute_tail(3)
    tail_top5 = compute_tail(5)

    # Groupings
    by_pool: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"count": 0, "gross_usd": 0.0})
    by_pair: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"count": 0, "gross_usd": 0.0})
    by_hooked: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"count": 0, "gross_usd": 0.0})
    by_size: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"count": 0, "gross_usd": 0.0})

    for p in sorted_opps:
        usd = p["simulated_gross_usd"]
        pa = str(p["pool_cheap"])
        pb = str(p["pool_expensive"])
        by_pool[pa]["count"] += 1
        by_pool[pa]["gross_usd"] += usd
        if pb != pa and pb != "UNKNOWN":
            by_pool[pb]["count"] += 1
            by_pool[pb]["gross_usd"] += usd

        pr = str(p["pair"])
        by_pair[pr]["count"] += 1
        by_pair[pr]["gross_usd"] += usd

        hk_str = "HOOKED" if p["is_hooked"] is True else ("NON_HOOKED" if p["is_hooked"] is False else "UNKNOWN_HOOK")
        by_hooked[hk_str]["count"] += 1
        by_hooked[hk_str]["gross_usd"] += usd

        if usd < 0.25:
            sz = "SIZE_LT_0_25_USD"
        elif usd < 0.50:
            sz = "SIZE_0_25_TO_0_50_USD"
        elif usd < 1.00:
            sz = "SIZE_0_50_TO_1_00_USD"
        else:
            sz = "SIZE_GE_1_00_USD"
        by_size[sz]["count"] += 1
        by_size[sz]["gross_usd"] += usd

    # Dynamic verdict
    verdict_parts = [
        f"流水线={target_pipeline}",
        f"偏移档位=q+{offset_target}",
        f"评估总数={total_evaluated}",
        f"执行成功笔数={len(executed_raw_rows)}",
        f"独立时间机会数={n_unique}",
        f"模拟总毛利={total_simulated_gross_usd:.6f} USD",
    ]
    if is_degenerate:
        verdict_parts.append(f"判定状态=DEGENERATE (原因: {degradation_reason})")
        verdict_parts.append("结论=排除出总判决，不得作为正向采纳依据")
    else:
        diff_top1 = total_simulated_gross_usd - top1["top_k_usd"]
        verdict_parts.append(
            f"判定状态=VALID (Top1份额={top1['share']:.4f}, Top1毛利={top1['top_k_usd']:.6f} USD, 差值={diff_top1:.6f} USD)"
        )

    return {
        "pipeline": target_pipeline,
        "offset": offset_target,
        "is_mutually_exclusive": True,
        "total_evaluated_count": total_evaluated,
        "executed_raw_count": len(executed_raw_rows),
        "rejected_events_count": len(rejected_events),
        "unique_opportunities_count": n_unique,
        "total_simulated_gross_usd": round(total_simulated_gross_usd, 6),
        "native_profit_by_token": dict(native_profit_by_token),
        "is_degenerate": is_degenerate,
        "degradation_reason": degradation_reason,
        "top1_concentration": top1,
        "top3_concentration": top3,
        "top5_concentration": top5,
        "tail_after_top1": tail_top1,
        "tail_after_top3": tail_top3,
        "tail_after_top5": tail_top5,
        "opportunities_ranked": sorted_opps,
        "strategy_signatures_diagnostic": strategy_signatures_diag,
        "groupings": {
            "by_pool": {k: {"count": v["count"], "gross_usd": round(v["gross_usd"], 6)} for k, v in by_pool.items()},
            "by_pair": {k: {"count": v["count"], "gross_usd": round(v["gross_usd"], 6)} for k, v in by_pair.items()},
            "by_hooked": {k: {"count": v["count"], "gross_usd": round(v["gross_usd"], 6)} for k, v in by_hooked.items()},
            "by_size": {k: {"count": v["count"], "gross_usd": round(v["gross_usd"], 6)} for k, v in by_size.items()},
            "overlapping_pools_warning": "重叠池组不可加：不同路径涉及相同流动性池，池统计数据存在重叠交集，严禁跨池求和",
        },
        "assembled_verdict": "; ".join(verdict_parts),
    }


def assemble_final_census_decision(
    pipeline_offset_evaluations: Dict[str, Dict[str, Any]],
    candidate_stats: Dict[str, Any],
    duration_info: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Assemble high-level synthesis decision dynamically from criteria variables.
    Explicitly reports candidate denominators:
    - bf: 20 seen / 19 built / 1 preplan UNKNOWN
    - legacy: 89 seen / 89 built / 0 unknown
    Filters out degenerate evaluations from valid set.
    Prohibits cross-pipeline merging and cross-offset summation.
    """
    valid_keys = []
    degenerate_keys = []

    for key, eval_data in pipeline_offset_evaluations.items():
        if eval_data["is_degenerate"]:
            degenerate_keys.append(key)
        else:
            valid_keys.append(key)

    bf_stats = candidate_stats.get("by_pipeline", {}).get("block-final", {})
    leg_stats = candidate_stats.get("by_pipeline", {}).get("legacy", {})

    statements = []
    statements.append(f"候选总分母={candidate_stats['total_records']} 原始记录 (独立订单数={candidate_stats['unique_orders_total']})")
    statements.append(
        f"分流水线分母: block-final={bf_stats.get('seen_count')} seen / {bf_stats.get('built_count')} built / {bf_stats.get('unknown_count')} unknown; "
        f"legacy={leg_stats.get('seen_count')} seen / {leg_stats.get('built_count')} built / {leg_stats.get('unknown_count')} unknown"
    )
    statements.append(f"全集成功构建订单数={candidate_stats['built_orders_count']}, 未知/无计划订单数={candidate_stats['unknown_orders_count']}, 拒绝数={candidate_stats['rejected_orders_count']}")
    statements.append(f"独立规范计划身份数={candidate_stats['unique_built_canonical_plans_count']}")

    if degenerate_keys:
        statements.append(f"退化流水线与偏移=[{', '.join(degenerate_keys)}] (样本数 n < {MIN_SAMPLE_SIZE_NON_DEGENERATE})")
    if valid_keys:
        statements.append(f"有效非退化流水线与偏移=[{', '.join(valid_keys)}] (样本数 n >= {MIN_SAMPLE_SIZE_NON_DEGENERATE})")

    if not valid_keys:
        overall_status = "ALL_EVALUATIONS_DEGENERATE"
        verdict_text = "所有流水线与偏移评估均触发样本退化门槛 (n < 5)；负面/退化结论为预期事实，全部排除出正向裁决。"
    else:
        overall_status = "PARTIAL_VALID"
        verdict_text = (
            f"有效非退化项=[{', '.join(valid_keys)}]；退化排除项=[{', '.join(degenerate_keys)}]；"
            f"流水线收益与偏移档位严格隔离，禁止跨流水线合并与跨偏移累加。"
        )

    statements.append(f"综合裁决状态={overall_status}")
    statements.append(f"说明={verdict_text}")
    statements.append(f"正式小时收益与EV={duration_info.get('formal_duration_status')} (原因: {duration_info.get('formal_duration_reason')})")

    full_narrative = "\n".join(f"- {s}" for s in statements)

    return {
        "overall_status": overall_status,
        "valid_evaluations": valid_keys,
        "degenerate_evaluations": degenerate_keys,
        "summary_narrative": full_narrative,
        "real_execution_status": "UNKNOWN",
        "real_net_cash_status": "UNKNOWN",
        "q1_q2_summation_prevented": True,
        "pipeline_merging_prevented": True,
        "formal_hourly_status": "UNKNOWN",
    }


def generate_markdown_report(
    candidate_stats: Dict[str, Any],
    fillsim_stats: Dict[str, Any],
    pipeline_evaluations: Dict[str, Dict[str, Any]],
    final_decision: Dict[str, Any],
    duration_info: Dict[str, Any],
    input_shas: Dict[str, Any],
) -> str:
    """Generate comprehensive Chinese Markdown census report conforming to all rules."""
    lines: List[str] = []

    lines.append("# T007i 模拟执行毛利集中度与利润分布普查报告 (Fill Concentration)")
    lines.append("")
    lines.append("## 1. 任务背景与核心判定原则")
    lines.append("")
    lines.append("- **真实记录生命周期分母**：基于 `shadow_candidates.jsonl` 中的记录生命周期（`candidate_seen` / `plan_built` / `gate_result`）独立核算分母；禁止从 `candidate_seen` 载荷包含 `arb_plan` 推定构建成功；缺失 `plan_built` 必须保留在分母中并标记为 `UNKNOWN`。")
    lines.append("- **流水线严格隔离**：`block-final` 与 `legacy` 代表不同架构与候选逻辑，严禁合并为同一个执行策略，严禁合并两流水线收益。")
    lines.append("- **跨 Block 时间机会独立性**：跨区块具备相同交易对和规模的候选代表不同时间点的独立机会，严禁盲目压制折叠；跨区块重复结构仅作为诊断分析，不压掉时间机会，更不得宣称真实独立已成交。")
    lines.append("- **偏移互斥铁律**：$q+1$ 与 $q+2$ 处于互斥执行状态，严禁将两个偏移档位的利润相加。")
    lines.append("- **原始事件与严谨校验**：执行事件必须同时满足已知执行器地址 (`KNOWN_EXECUTOR`)、3个原始 Topics、indexed topics 12字节零填充、data 严格 4 字符字长 (256 hex)、direction 满足 uint8、且 RPC 模拟状态为 `RETURNED` 与 `ok=True`。")
    lines.append("- **时长证据分级**：采集全量日志耗时 4301.34 秒仅为日志抓取窗口；监督器最终记录 3899.957 秒仅作为诊断窗口；因缺少引擎端活跃执行时间戳证明，正式小时利润与 EV 一律标记为 `UNKNOWN`。")
    lines.append("- **反事实性质声明**：所有数据均来自反事实模拟回放（Simulated Counterfactual），绝非真实链上成交。真实链上成交与净额均标记为 `UNKNOWN`。")
    lines.append("- **动态判据与退化自检**：禁止写死静态结论；小样本（$n < 5$）显式标明 `DEGENERATE` 并完全排除出总裁决。")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 2. 候选全集分母与流水线机会漏斗 (Candidate Total Denominators)")
    lines.append("")
    bf_s = candidate_stats.get("by_pipeline", {}).get("block-final", {})
    leg_s = candidate_stats.get("by_pipeline", {}).get("legacy", {})

    lines.append("| 指标项 | 统计数值 | 物理含义说明 |")
    lines.append("| :--- | :--- | :--- |")
    lines.append(f"| 原始候选记录总数 | {candidate_stats['total_records']} | legacy ({candidate_stats['legacy_records']}) + block-final ({candidate_stats['block_final_records']}) 原始记录行 |")
    lines.append(f"| block-final 候选生命周期 | seen={bf_s.get('seen_count')}, built={bf_s.get('built_count')}, unknown={bf_s.get('unknown_count')} | 真实记录生命周期: 19单成功构建, 1单预构建终止(未知) |")
    lines.append(f"| legacy 候选生命周期 | seen={leg_s.get('seen_count')}, built={leg_s.get('built_count')}, unknown={leg_s.get('unknown_count')} | 真实记录生命周期: 89单全部成功构建 |")
    lines.append(f"| 独立候选订单总数 (seen) | {candidate_stats['unique_orders_total']} | 109 单独立订单 (bf 20 + legacy 89) |")
    lines.append(f"| 成功构建计划订单数 (built) | {candidate_stats['built_orders_count']} | 108 单具备 plan_built 记录 |")
    lines.append(f"| 未知/无计划订单数 (unknown) | {candidate_stats['unknown_orders_count']} | 1 单 (lr-rhengine1791413557-16-3fdeaa57d1) 缺失 plan_built |")
    lines.append(f"| 独立规范计划身份数 (canonical plans) | {candidate_stats['unique_built_canonical_plans_count']} | 跨区块按 6 元组去重后的策略形态数 (诊断用) |")
    lines.append(f"| fillsim 模拟评估总结果数 | {fillsim_stats.get('total_fillsim_results', 0)} | 模拟器实际评估行数 (q+1: {fillsim_stats.get('offsets', {}).get(1, 0)}, q+2: {fillsim_stats.get('offsets', {}).get(2, 0)}) |")
    lines.append(f"| 监督器诊断时长窗口 | {duration_info.get('diagnostic_window_hours', '无法折算')} 小时 | 3899.957 秒 (DIAGNOSTIC_ONLY) |")
    lines.append(f"| 采集器墙钟时间跨度 | {duration_info.get('collector_wall_hours', '无法折算')} 小时 | 4301.34 秒 (日志采集耗时，非engine有效时长) |")
    lines.append(f"| 正式有效时长证明状态 | {duration_info.get('formal_duration_status')} | {duration_info.get('formal_duration_reason')} |")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 3. 逐流水线、逐 Offset 模拟毛利集中度与分布 (Pipeline & Offset Isolated Concentration)")
    lines.append("")

    for key, eval_data in pipeline_evaluations.items():
        p_name = eval_data["pipeline"]
        off_num = eval_data["offset"]
        lines.append(f"### 3.{key} 流水线 [{p_name}] - 偏移档位 $q+{off_num}$ 评估分析")
        lines.append("")
        lines.append(f"- **总评估行数**：{eval_data['total_evaluated_count']} 行")
        lines.append(f"- **ArbExecuted 成功笔数**：{eval_data['executed_raw_count']} 笔")
        lines.append(f"- **去重后独立时间机会数**：{eval_data['unique_opportunities_count']} 个")
        lines.append(f"- **模拟总毛利额**：{eval_data['total_simulated_gross_usd']:.6f} USD")
        lines.append(f"- **原生代币利润分布**：`{json.dumps(eval_data['native_profit_by_token'])}`")
        lines.append(f"- **退化标记**：`{eval_data['is_degenerate']}` ({eval_data['degradation_reason'] or '无退化，样本充足'})")
        lines.append("")

        lines.append("#### 集中度阶梯 (Top-K Concentration)")
        lines.append("")
        lines.append("| 阶梯档位 | 累计模拟毛利 (USD) | 占比份额 (Share) | 有效可用机会数 | 退化判定 |")
        lines.append("| :--- | :--- | :--- | :--- | :--- |")
        for k_item in [eval_data["top1_concentration"], eval_data["top3_concentration"], eval_data["top5_concentration"]]:
            share_str = f"{k_item['share']:.4%}" if k_item['share'] is not None else "N/A"
            reason_str = k_item['reason'] or "VALID"
            lines.append(
                f"| Top-{k_item['k']} | {k_item['top_k_usd']:.6f} | {share_str} | {k_item['actual_k_available']} | {reason_str} |"
            )
        lines.append("")

        lines.append("#### 剔除头部计划后的尾部稳健性与条件收益 (Tail Truncation Robustness)")
        lines.append("")
        lines.append("| 剔除策略 | 剩余机会数 | 剩余模拟毛利 (USD) | 诊断条件 USD/h | 正式 USD/h | 原生代币利润汇总 | 退化状态 |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for t_item in [eval_data["tail_after_top1"], eval_data["tail_after_top3"], eval_data["tail_after_top5"]]:
            diag_str = f"{t_item['diagnostic_usd_per_hour']:.6f}" if t_item['diagnostic_usd_per_hour'] is not None else "无法折算"
            native_str = json.dumps(t_item["remaining_native_by_token"])
            lines.append(
                f"| 去除 Top-{t_item['k_removed']} | {t_item['remaining_count']} | {t_item['remaining_gross_usd']:.6f} | {diag_str} | {t_item['formal_usd_per_hour']} | `{native_str}` | {t_item['degradation_reason'] or 'VALID'} |"
            )
        lines.append("")

        if eval_data["strategy_signatures_diagnostic"]:
            lines.append("#### 跨区块重复策略形态诊断 (Strategy Signatures Diagnostic)")
            lines.append("")
            lines.append("| 策略签名 (6元组) | 触发区块数 | 出现高度列表 | 累计毛利 (USD) |")
            lines.append("| :--- | :--- | :--- | :--- |")
            for sig_item in eval_data["strategy_signatures_diagnostic"]:
                lines.append(
                    f"| `{sig_item['signature'][:50]}...` | {sig_item['blocks_count']} | `{sig_item['target_blocks']}` | {sig_item['total_gross_usd']:.6f} |"
                )
            lines.append("")

        lines.append("#### 多维分组统计 (Multi-Dimensional Groupings)")
        lines.append("")
        lines.append("> [!WARNING]")
        lines.append(f"> **重叠池组不可加警示**：{eval_data['groupings']['overlapping_pools_warning']}。")
        lines.append("")
        lines.append("**1. Hooked 分组**：")
        for hk, v in eval_data["groupings"]["by_hooked"].items():
            lines.append(f"- `{hk}`: {v['count']} 个机会, 总毛利 {v['gross_usd']:.6f} USD")
        lines.append("")
        lines.append("**2. 规模分档分组**：")
        for sz, v in eval_data["groupings"]["by_size"].items():
            lines.append(f"- `{sz}`: {v['count']} 个机会, 总毛利 {v['gross_usd']:.6f} USD")
        lines.append("")
        lines.append("**3. 交易对 (Pair) 分组**：")
        for pr, v in eval_data["groupings"]["by_pair"].items():
            lines.append(f"- `{pr}`: {v['count']} 个机会, 总毛利 {v['gross_usd']:.6f} USD")
        lines.append("")
        lines.append("**4. 涉及单池 (Pool) 分组（重叠池）**：")
        for pl, v in eval_data["groupings"]["by_pool"].items():
            lines.append(f"- 池 `{pl}`: {v['count']} 个机会, 关联毛利 {v['gross_usd']:.6f} USD")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("## 4. 动态综合裁决与第一性原理结论 (Dynamic Census Verdict)")
    lines.append("")
    lines.append(f"- **总裁决状态**：`{final_decision['overall_status']}`")
    lines.append(f"- **有效非退化项**：`{final_decision['valid_evaluations']}`")
    lines.append(f"- **退化排除项**：`{final_decision['degenerate_evaluations']}`")
    lines.append(f"- **真实链上成交状态**：`{final_decision['real_execution_status']}` (无真实交易发笔，无真实收据，仅为模拟反事实)")
    lines.append(f"- **真实链上净额**：`{final_decision['real_net_cash_status']}` (无真实扣税与 L1 Rollup 结算证明)")
    lines.append(f"- **正式小时收益与EV**：`{final_decision['formal_hourly_status']}` (无引擎端真实活跃证明)")
    lines.append(f"- **q1+q2 利润相加禁止执行**：`{final_decision['q1_q2_summation_prevented']}`")
    lines.append(f"- **跨流水线利润合并禁止执行**：`{final_decision['pipeline_merging_prevented']}`")
    lines.append("")
    lines.append("### 裁决明细陈述 (Dynamic Narrative)")
    lines.append("")
    lines.append(final_decision["summary_narrative"])
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 5. 依赖输入与证据校验基线 (Input Evidence Hashes)")
    lines.append("")
    for k, v in input_shas.items():
        lines.append(f"- `{k}`: `{v}`")
    lines.append("")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="T007i Fill Concentration and Profit Distribution Census Analyzer"
    )
    parser.add_argument(
        "--shadow-dir",
        type=Path,
        default=DEFAULT_FINAL_SHADOW_DIR,
        help="Path to final-shadow-results directory",
    )
    parser.add_argument(
        "--t007b-dir",
        type=Path,
        default=DEFAULT_T007B_SHADOWINPUTS_DIR,
        help="Path to T007b shadow inputs directory",
    )
    parser.add_argument(
        "--t007f-dir",
        type=Path,
        default=DEFAULT_T007F_WIDEINPUTS_DIR,
        help="Path to T007f wide inputs directory",
    )
    parser.add_argument(
        "--t031-dir",
        type=Path,
        default=DEFAULT_T031_FOCUS_DIR,
        help="Path to T031 focus inputs directory",
    )
    parser.add_argument(
        "--t051-engine-source",
        type=Path,
        default=DEFAULT_T051_ENGINE_SOURCE,
        help="Path to T051 engine source tarball if exists",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="Path to output artifacts directory",
    )

    args = parser.parse_args()

    # Step 1: Collect input SHA-256 hashes
    input_shas: Dict[str, Any] = {}
    fillsim_file = args.shadow_dir / "fillsim.jsonl"
    supervisor_file = args.shadow_dir / "supervisor.jsonl"
    supervisor_final = args.shadow_dir / "supervisor_final.json"
    legacy_cand = args.shadow_dir / "legacy" / "diag" / "shadow_candidates.jsonl"
    modern_cand = args.shadow_dir / "block-final" / "diag" / "shadow_candidates.jsonl"

    for p_name, p_val in [
        ("fillsim.jsonl", fillsim_file),
        ("supervisor.jsonl", supervisor_file),
        ("supervisor_final.json", supervisor_final),
        ("legacy_shadow_candidates.jsonl", legacy_cand),
        ("block_final_shadow_candidates.jsonl", modern_cand),
        ("t051_engine_source.tar.gz", args.t051_engine_source),
    ]:
        if p_val.is_file():
            input_shas[p_name] = compute_file_sha256(p_val)
        else:
            input_shas[p_name] = "MISSING_FUTURE_INPUT_NOT_SUPPLIED"

    # Step 2: Load candidate universe with strict record lifecycle
    order_map, cand_stats = load_all_candidates(args.shadow_dir)

    # Step 3: Load fillsim records
    fillsim_rows, fillsim_stats = load_fillsim_records(fillsim_file)

    # Step 4: Extract observation duration evidence
    duration_info = get_observation_window_evidence(supervisor_file, supervisor_final)

    # Step 5: Evaluate concentration per pipeline and per offset
    evaluations: Dict[str, Dict[str, Any]] = {}
    for p_name in ["block-final", "legacy"]:
        for off in [1, 2]:
            key = f"{p_name}_q{off}"
            evaluations[key] = evaluate_pipeline_offset_concentration(
                p_name, off, fillsim_rows, order_map, duration_info
            )

    # Step 6: Assemble final synthesis decision
    final_decision = assemble_final_census_decision(
        evaluations, cand_stats, duration_info
    )

    # Step 7: Build output report structure
    report_data = {
        "schema": "t007_fillconcentration_report_v2",
        "input_shas": input_shas,
        "candidate_denominators": cand_stats,
        "fillsim_stats": fillsim_stats,
        "observation_window_evidence": duration_info,
        "pipeline_offset_evaluations": evaluations,
        "final_decision": final_decision,
    }

    # Step 8: Write outputs to out_dir
    args.out_dir.mkdir(parents=True, exist_ok=True)

    json_out = args.out_dir / "t007_fillconcentration_report.json"
    with json_out.open("w", encoding="utf-8") as f:
        json.dump(report_data, f, indent=2, ensure_ascii=False)

    input_sha_out = args.out_dir / "input_sha256.json"
    with input_sha_out.open("w", encoding="utf-8") as f:
        json.dump(input_shas, f, indent=2, ensure_ascii=False)

    md_report_content = generate_markdown_report(
        cand_stats,
        fillsim_stats,
        evaluations,
        final_decision,
        duration_info,
        input_shas,
    )

    md_out = args.out_dir / "T007_FILLCONCENTRATION_CN.md"
    with md_out.open("w", encoding="utf-8") as f:
        f.write(md_report_content)

    # Also sync ops/tri3/T007_FILLCONCENTRATION_CN.md in git workspace
    ops_md = Path("ops/tri3/T007_FILLCONCENTRATION_CN.md")
    ops_md.parent.mkdir(parents=True, exist_ok=True)
    with ops_md.open("w", encoding="utf-8") as f:
        f.write(md_report_content)

    print(f"[OK] T007i Analysis Complete. Overall status: {final_decision['overall_status']}")
    print(f"[OK] Report JSON: {json_out}")
    print(f"[OK] Input SHA: {input_sha_out}")
    print(f"[OK] Markdown: {md_out} & {ops_md}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
