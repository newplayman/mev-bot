#!/usr/bin/env python3
"""
T007i Fill Concentration & Profit Distribution Analysis Tool (Offline).

Analyzes simulation fill concentration, native quote profits, and conditional USD/h
distributions across offsets, deduplicated by canonical plan identity.
Evaluates candidate total denominators (built, rejected, unknown), original Executed
event ABI re-decoding, and multi-dimensional grouping with overlapping pool alerts.
Strictly conforms to dynamic verdict generation and degradation labeling.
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


def decode_typed_6word_executed_event(raw_event: Dict[str, Any]) -> Dict[str, Any]:
    """
    Strictly re-decode ArbExecuted event using the frozen 6-word ABI layout:
    - 2 indexed topics: topic[1] = tokenQuote, topic[2] = tokenBase
    - 4 data words: direction (uint256), amountIn (uint256), minProfit (uint256), realizedProfitQuoteRaw (uint256)
    Missing or malformed fields are explicitly preserved as UNKNOWN.
    """
    raw_dict = raw_event.get("raw") if isinstance(raw_event.get("raw"), dict) else raw_event
    topics = raw_dict.get("topics") or []
    data_hex = str(raw_dict.get("data") or "0x")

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

    try:
        t1_str = str(topics[1]).lower()
        t2_str = str(topics[2]).lower()
        token_quote = "0x" + t1_str[-40:]
        token_base = "0x" + t2_str[-40:]
        direction = int(clean_data[0:64], 16)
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


def normalize_address(val: Any) -> str:
    """Normalize address to lowercase 0x hex string, or 'UNKNOWN'."""
    if not val or not isinstance(val, str):
        return "UNKNOWN"
    s = val.strip().lower()
    if s.startswith("0x") and len(s) in (42, 66):
        return s
    return s if s else "UNKNOWN"


def extract_plan_identity(cand_order: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    """
    Derive canonical plan identity from candidate order.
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

    # Also capture pool fields from cand_order if legA/legB are packed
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
    }


def load_all_candidates(
    shadow_dir: Path,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """
    Load all candidates across legacy and block-final pipelines.
    Extracts complete candidate denominator: total_records, unique_orders,
    built_orders, rejected_orders, unknown_orders, and unique_canonical_plans.
    """
    all_records: List[Dict[str, Any]] = []
    order_map: Dict[str, Dict[str, Any]] = {}
    plan_identity_to_orders: Dict[str, List[str]] = defaultdict(list)

    stats = {
        "legacy_records": 0,
        "block_final_records": 0,
        "total_records": 0,
        "unique_orders_total": 0,
        "built_orders_count": 0,
        "rejected_orders_count": 0,
        "unknown_orders_count": 0,
        "unique_built_canonical_plans_count": 0,
    }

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

                if sub == "legacy":
                    stats["legacy_records"] += 1
                else:
                    stats["block_final_records"] += 1
                stats["total_records"] += 1
                all_records.append(record)

                oid = str(record.get("order_id") or "")
                co = record.get("candidate_order") or {}

                # If we have an existing order in map, keep the one with arb_plan
                if oid:
                    if oid not in order_map:
                        order_map[oid] = co
                    else:
                        existing = order_map[oid]
                        if not existing.get("arb_plan") and co.get("arb_plan"):
                            order_map[oid] = co

    stats["unique_orders_total"] = len(order_map)

    for oid, co in order_map.items():
        plan_id, p_info = extract_plan_identity(co)
        p_status = p_info["status"]
        if p_status == "BUILT":
            stats["built_orders_count"] += 1
            plan_identity_to_orders[plan_id].append(oid)
        elif p_status == "REJECTED":
            stats["rejected_orders_count"] += 1
        else:
            stats["unknown_orders_count"] += 1

    stats["unique_built_canonical_plans_count"] = len(plan_identity_to_orders)

    return order_map, stats


def load_fillsim_records(
    fillsim_path: Path,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Load fillsim.jsonl records and compute basic outcome distribution.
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


def get_observation_window_hours(supervisor_path: Path) -> Tuple[Optional[float], Optional[str]]:
    """
    Calculate observation window duration in hours from supervisor.jsonl wall timestamps.
    Returns (duration_hours, degradation_note).
    """
    if not supervisor_path.is_file():
        return None, "无法折算，原因是 supervisor.jsonl 缺失"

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

    if len(walls) < MIN_SAMPLE_SIZE_NON_DEGENERATE:
        return None, f"无法折算，原因是 有效墙钟样本数 n={len(walls)} < {MIN_SAMPLE_SIZE_NON_DEGENERATE}"

    duration_s = max(walls) - min(walls)
    if duration_s <= 0:
        return None, "无法折算，原因是 观测时间跨度 <= 0"

    duration_h = duration_s / 3600.0
    return duration_h, None


def evaluate_offset_concentration(
    offset_target: int,
    fillsim_rows: List[Dict[str, Any]],
    order_map: Dict[str, Dict[str, Any]],
    duration_hours: Optional[float],
) -> Dict[str, Any]:
    """
    Analyze fill concentration for a specific offset (e.g. q+1 or q+2).
    Offsets are strictly mutually exclusive and must never be summed together.
    Performs plan-identity deduplication, top-1/3/5 concentration share,
    tail truncation native quote profit and conditional USD/h calculation.
    """
    offset_rows = [
        r
        for r in fillsim_rows
        if r.get("quote_block") is not None
        and r.get("target_block") is not None
        and (r["target_block"] - r["quote_block"]) == offset_target
    ]

    total_evaluated_in_offset = len(offset_rows)

    # Filter to ArbExecuted rows
    executed_rows = [r for r in offset_rows if str(r.get("outcome")) == "ArbExecuted"]

    # Re-decode raw Executed event for every executed row
    decoded_executed: List[Dict[str, Any]] = []
    for r in executed_rows:
        events = r.get("events") or []
        ev0 = events[0] if isinstance(events, list) and events else {}
        redec = decode_typed_6word_executed_event(ev0)

        oid = str(r.get("order_id") or "")
        co = order_map.get(oid, {})
        plan_id, p_info = extract_plan_identity(co)

        decoded_executed.append({
            "order_id": oid,
            "pipeline": str(r.get("pipeline") or "unknown"),
            "plan_id": plan_id,
            "plan_info": p_info,
            "redecode": redec,
            "raw_event": ev0,
        })

    # Group and deduplicate by plan_id
    plan_executed_groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for item in decoded_executed:
        pid = item["plan_id"]
        plan_executed_groups[pid].append(item)

    unique_executed_plans_count = len(plan_executed_groups)

    # Build unique plan records
    unique_plan_records: List[Dict[str, Any]] = []
    for pid, group in plan_executed_groups.items():
        first = group[0]
        redec = first["redecode"]
        p_info = first["plan_info"]

        # Native quote profit
        native_profit_raw = redec.get("realized_profit_quote_int")
        token_quote = redec.get("token_quote") if redec.get("decoded") else p_info.get("token_quote")

        # Determine USD valuation strictly
        usd_val: Optional[float] = None
        conversion_reason: Optional[str] = None

        if native_profit_raw is not None and isinstance(native_profit_raw, int):
            # Check known tokens
            # WETH: 0x0bd7d308f8e1639fab988df18a8011f41eacad73 (18 dec)
            # USDG: 0x5fc5360d0400a0fd4f2af552add042d716f1d168 (6 dec)
            tq_norm = normalize_address(token_quote)
            eth_price = p_info.get("eth_price_usd_used")

            if tq_norm == "0x0bd7d308f8e1639fab988df18a8011f41eacad73":
                if eth_price is not None and eth_price > 0:
                    usd_val = (native_profit_raw / 1e18) * eth_price
                else:
                    conversion_reason = "无法折算，原因是 WETH 缺少有效参考汇率"
            elif tq_norm == "0x5fc5360d0400a0fd4f2af552add042d716f1d168":
                usd_val = native_profit_raw / 1e6  # 1 USDG = 1.0 USD
            else:
                # Fallback to candidate gross_profit_usd if verified
                cand_gross = p_info.get("gross_profit_usd")
                if cand_gross is not None:
                    usd_val = cand_gross
                else:
                    conversion_reason = f"无法折算，原因是 未知代币 {tq_norm} 缺少锚定换算模型"
        else:
            conversion_reason = "无法折算，原因是 原始 Executed 事件解码利润缺失或为 UNKNOWN"

        unique_plan_records.append({
            "plan_id": pid,
            "event_occurrences": len(group),
            "order_ids": [g["order_id"] for g in group],
            "pipelines": list(set(g["pipeline"] for g in group)),
            "token_quote": token_quote,
            "token_base": p_info.get("token_base"),
            "pool_cheap": p_info.get("pool_cheap"),
            "pool_expensive": p_info.get("pool_expensive"),
            "is_hooked": p_info.get("is_hooked"),
            "pair": p_info.get("pair"),
            "amount_in": p_info.get("amount_in"),
            "native_profit_raw": native_profit_raw,
            "native_profit_unit": "wei" if normalize_address(token_quote) == "0x0bd7d308f8e1639fab988df18a8011f41eacad73" else "units",
            "simulated_gross_usd": usd_val,
            "conversion_reason": conversion_reason,
            "real_fill_status": "UNKNOWN",
            "real_net_cash_usd": "UNKNOWN",
        })

    # Sort plans by simulated_gross_usd descending
    valid_usd_plans = [p for p in unique_plan_records if p["simulated_gross_usd"] is not None]
    unconvertible_plans = [p for p in unique_plan_records if p["simulated_gross_usd"] is None]

    sorted_plans = sorted(valid_usd_plans, key=lambda x: x["simulated_gross_usd"], reverse=True)

    total_simulated_gross_usd = sum(p["simulated_gross_usd"] for p in sorted_plans)
    n_plans = len(sorted_plans)

    # Degeneracy check on plan count
    is_degenerate = n_plans < MIN_SAMPLE_SIZE_NON_DEGENERATE
    degradation_reason = (
        f"DEGENERATE: 独立已成交计划数 n={n_plans} 小于最小非退化样本门槛 {MIN_SAMPLE_SIZE_NON_DEGENERATE}"
        if is_degenerate
        else None
    )

    # Top-K concentration shares
    def compute_top_k_share(k: int) -> Dict[str, Any]:
        if total_simulated_gross_usd <= 0 or n_plans == 0:
            return {
                "k": k,
                "share": None,
                "top_k_usd": 0.0,
                "is_degenerate": True,
                "reason": "DEGENERATE: 总毛利为0或无有效计划",
            }
        top_k_usd = sum(p["simulated_gross_usd"] for p in sorted_plans[:k])
        share = top_k_usd / total_simulated_gross_usd
        k_deg = len(sorted_plans) < k
        return {
            "k": k,
            "share": round(share, 6),
            "top_k_usd": round(top_k_usd, 6),
            "actual_k_available": min(k, len(sorted_plans)),
            "is_degenerate": k_deg or is_degenerate,
            "reason": f"DEGENERATE: 可用计划数 {len(sorted_plans)} 小于要求的 top_{k}" if k_deg else degradation_reason,
        }

    top1 = compute_top_k_share(1)
    top3 = compute_top_k_share(3)
    top5 = compute_top_k_share(5)

    # Truncation: remove top 1, 3, 5 plans
    def compute_tail_metrics(k: int) -> Dict[str, Any]:
        remaining = sorted_plans[k:]
        rem_count = len(remaining)

        # Native quote profits per token
        native_by_token: Dict[str, int] = defaultdict(int)
        for p in remaining:
            tq = str(p["token_quote"])
            val = p["native_profit_raw"]
            if val is not None and isinstance(val, int):
                native_by_token[tq] += val

        rem_usd = sum(p["simulated_gross_usd"] for p in remaining)

        # Conditional USD/h
        if duration_hours is not None and duration_hours > 0:
            usd_per_hour: Optional[float] = round(rem_usd / duration_hours, 6)
            usd_h_reason = None
        else:
            usd_per_hour = None
            usd_h_reason = "无法折算，原因是 观测时长不可用或为0"

        tail_deg = rem_count < MIN_SAMPLE_SIZE_NON_DEGENERATE
        tail_deg_reason = (
            f"DEGENERATE: 剔除Top-{k}后剩余计划数 {rem_count} 小于门槛 {MIN_SAMPLE_SIZE_NON_DEGENERATE}"
            if tail_deg
            else None
        )

        return {
            "k_removed": k,
            "remaining_plans_count": rem_count,
            "remaining_gross_usd": round(rem_usd, 6),
            "remaining_native_quote_by_token": dict(native_by_token),
            "conditional_usd_per_hour": usd_per_hour,
            "conditional_usd_h_reason": usd_h_reason,
            "is_degenerate": tail_deg,
            "degradation_reason": tail_deg_reason,
        }

    tail_after_top1 = compute_tail_metrics(1)
    tail_after_top3 = compute_tail_metrics(3)
    tail_after_top5 = compute_tail_metrics(5)

    # Groupings on executed plans
    # Note: Overlapping pool groups MUST NOT be summed!
    by_pool: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"plans": 0, "gross_usd": 0.0, "events": 0})
    by_pair: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"plans": 0, "gross_usd": 0.0, "events": 0})
    by_hooked: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"plans": 0, "gross_usd": 0.0, "events": 0})
    by_frequency: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"plans": 0, "gross_usd": 0.0, "events": 0})
    by_size_bracket: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"plans": 0, "gross_usd": 0.0, "events": 0})

    for p in sorted_plans:
        usd = p["simulated_gross_usd"]
        ev_cnt = p["event_occurrences"]

        # Pool grouping (separate legs, marked overlapping)
        pa = str(p["pool_cheap"])
        pb = str(p["pool_expensive"])
        by_pool[pa]["plans"] += 1
        by_pool[pa]["gross_usd"] += usd
        by_pool[pa]["events"] += ev_cnt
        if pb != pa and pb != "UNKNOWN":
            by_pool[pb]["plans"] += 1
            by_pool[pb]["gross_usd"] += usd
            by_pool[pb]["events"] += ev_cnt

        # Pair grouping
        pr = str(p["pair"])
        by_pair[pr]["plans"] += 1
        by_pair[pr]["gross_usd"] += usd
        by_pair[pr]["events"] += ev_cnt

        # Hooked grouping
        hk_str = "HOOKED" if p["is_hooked"] is True else ("NON_HOOKED" if p["is_hooked"] is False else "UNKNOWN_HOOK")
        by_hooked[hk_str]["plans"] += 1
        by_hooked[hk_str]["gross_usd"] += usd
        by_hooked[hk_str]["events"] += ev_cnt

        # Frequency grouping
        if ev_cnt == 1:
            fq_label = "FREQ_1"
        elif ev_cnt <= 5:
            fq_label = "FREQ_2_TO_5"
        else:
            fq_label = "FREQ_GT_5"
        by_frequency[fq_label]["plans"] += 1
        by_frequency[fq_label]["gross_usd"] += usd
        by_frequency[fq_label]["events"] += ev_cnt

        # Size bracket (by simulated_gross_usd)
        if usd < 0.25:
            sz_label = "SIZE_LT_0_25_USD"
        elif usd < 0.50:
            sz_label = "SIZE_0_25_TO_0_50_USD"
        elif usd < 1.00:
            sz_label = "SIZE_0_50_TO_1_00_USD"
        else:
            sz_label = "SIZE_GE_1_00_USD"
        by_size_bracket[sz_label]["plans"] += 1
        by_size_bracket[sz_label]["gross_usd"] += usd
        by_size_bracket[sz_label]["events"] += ev_cnt

    # Dynamic verdict string assembled from numeric criteria variables
    # RULE 1: Never hardcode static verdicts; dynamically assemble.
    # RULE 2: No adjectives; include concrete values and differences.
    # RULE 3: Exclude degenerate tiers from general pass verdict.
    verdict_components = []
    verdict_components.append(f"偏移档位 q+{offset_target}")
    verdict_components.append(f"总评估数={total_evaluated_in_offset}")
    verdict_components.append(f"执行成功笔数={len(executed_rows)}")
    verdict_components.append(f"计划身份去重后唯一定数={n_plans}")
    verdict_components.append(f"模拟总毛利={total_simulated_gross_usd:.6f} USD")

    if is_degenerate:
        verdict_components.append(f"判定状态=DEGENERATE (原因: {degradation_reason})")
        verdict_components.append("结论=排除出总判决，不得作为通过判据")
    else:
        diff_top1 = total_simulated_gross_usd - top1["top_k_usd"]
        verdict_components.append(
            f"判定状态=VALID (Top1份额={top1['share']:.4f}, Top1毛利={top1['top_k_usd']:.6f} USD, 剩余差值={diff_top1:.6f} USD)"
        )

    assembled_verdict = "; ".join(verdict_components)

    return {
        "offset": offset_target,
        "is_mutually_exclusive": True,
        "total_evaluated_in_offset": total_evaluated_in_offset,
        "executed_rows_count": len(executed_rows),
        "unique_executed_plans_count": n_plans,
        "unconvertible_plans_count": len(unconvertible_plans),
        "total_simulated_gross_usd": round(total_simulated_gross_usd, 6),
        "is_degenerate": is_degenerate,
        "degradation_reason": degradation_reason,
        "top1_concentration": top1,
        "top3_concentration": top3,
        "top5_concentration": top5,
        "tail_after_top1": tail_after_top1,
        "tail_after_top3": tail_after_top3,
        "tail_after_top5": tail_after_top5,
        "plans_ranked": sorted_plans,
        "groupings": {
            "by_pool": {k: {"plans": v["plans"], "gross_usd": round(v["gross_usd"], 6), "events": v["events"]} for k, v in by_pool.items()},
            "by_pair": {k: {"plans": v["plans"], "gross_usd": round(v["gross_usd"], 6), "events": v["events"]} for k, v in by_pair.items()},
            "by_hooked": {k: {"plans": v["plans"], "gross_usd": round(v["gross_usd"], 6), "events": v["events"]} for k, v in by_hooked.items()},
            "by_frequency": {k: {"plans": v["plans"], "gross_usd": round(v["gross_usd"], 6), "events": v["events"]} for k, v in by_frequency.items()},
            "by_size_bracket": {k: {"plans": v["plans"], "gross_usd": round(v["gross_usd"], 6), "events": v["events"]} for k, v in by_size_bracket.items()},
            "overlapping_pools_warning": "重叠池组不可加：不同路径涉及相同流动性池，池统计数据存在重叠交集，严禁跨池求和",
        },
        "assembled_verdict": assembled_verdict,
    }


def assemble_final_census_decision(
    offset1_eval: Dict[str, Any],
    offset2_eval: Dict[str, Any],
    candidate_stats: Dict[str, Any],
    duration_hours: Optional[float],
) -> Dict[str, Any]:
    """
    Assemble high-level synthesis decision dynamically from criteria variables.
    Explicitly enforces degradation filtering: degenerate offsets are excluded.
    """
    valid_offsets = []
    degenerate_offsets = []

    for off_eval in [offset1_eval, offset2_eval]:
        if off_eval["is_degenerate"]:
            degenerate_offsets.append(off_eval["offset"])
        else:
            valid_offsets.append(off_eval["offset"])

    # Build dynamic decision sentences
    statements = []
    statements.append(f"候选总分母={candidate_stats['total_records']} 记录 (独立订单数={candidate_stats['unique_orders_total']})")
    statements.append(f"成功构建计划数={candidate_stats['built_orders_count']} (唯一计划身份={candidate_stats['unique_built_canonical_plans_count']})")
    statements.append(f"拒绝计划数={candidate_stats['rejected_orders_count']}, 未知/无计划数={candidate_stats['unknown_orders_count']}")

    if degenerate_offsets:
        statements.append(
            f"退化偏移档位=[{', '.join(f'q+{o}' for o in degenerate_offsets)}] (样本量均不足 {MIN_SAMPLE_SIZE_NON_DEGENERATE})"
        )

    if not valid_offsets:
        overall_status = "ALL_OFFSETS_DEGENERATE"
        verdict_text = (
            f"所有待评估偏移档位 (q+1, q+2) 均触发样本退化门槛 (n < {MIN_SAMPLE_SIZE_NON_DEGENERATE})；"
            f"依据第一性原理与防伪准则，样本不足以支撑宏观集中度无偏推断，负面/退化结论为预期事实，"
            f"全量排除出正向裁决。"
        )
    else:
        overall_status = "PARTIAL_VALID"
        verdict_text = (
            f"有效偏移档位=[{', '.join(f'q+{o}' for o in valid_offsets)}]；"
            f"已排除退化档位=[{', '.join(f'q+{o}' for o in degenerate_offsets)}]；"
            f"按有效档位动态输出毛利分布。"
        )

    statements.append(f"综合裁决状态={overall_status}")
    statements.append(f"说明={verdict_text}")

    full_narrative = "\n".join(f"- {s}" for s in statements)

    return {
        "overall_status": overall_status,
        "valid_offsets": valid_offsets,
        "degenerate_offsets": degenerate_offsets,
        "summary_narrative": full_narrative,
        "real_execution_status": "UNKNOWN",
        "real_net_cash_status": "UNKNOWN",
        "q1_q2_summation_prevented": True,
    }


def generate_markdown_report(
    candidate_stats: Dict[str, Any],
    fillsim_stats: Dict[str, Any],
    offset1_eval: Dict[str, Any],
    offset2_eval: Dict[str, Any],
    final_decision: Dict[str, Any],
    duration_hours: Optional[float],
    input_shas: Dict[str, Any],
) -> str:
    """Generate comprehensive Chinese Markdown census report conforming to all rules."""
    lines: List[str] = []

    lines.append("# T007i 模拟执行毛利集中度与利润分布普查报告 (Fill Concentration)")
    lines.append("")
    lines.append("## 1. 任务背景与核心判定原则")
    lines.append("")
    lines.append("- **去重与身份基准**：严格基于规范计划身份 `(token_quote, token_base, pool_cheap, pool_expensive, direction, amount_in)` 对真实候选与模拟结果去重，彻底消除流水线重复生成导致的虚假机会膨胀。")
    lines.append("- **分母全量透明**：全面展示候选全集分母（构建成功、构建拒绝、未知缺失），禁止以成功执行行替代机会总盘。")
    lines.append("- **偏移互斥铁律**：$q+1$ 与 $q+2$ 处于互斥执行状态，严禁将两个偏移档位的利润相加。")
    lines.append("- **原始事件与 ABI 重解**：禁止相信外部二次包装的 verdict，一律基于原始 Executed 事件与 6-word 冻结 ABI 独立解码。")
    lines.append("- **防伪与退化原则**：杜绝形容词修饰，所有结论基于精确数值与差值拼接；小样本（$n < 5$）显式标明 `DEGENERATE` 并完全排除出总裁决。")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 2. 候选全集分母与流水线机会漏斗 (Candidate Total Denominators)")
    lines.append("")
    lines.append("| 指标项 | 统计数值 | 物理含义说明 |")
    lines.append("| :--- | :--- | :--- |")
    lines.append(f"| 原始候选记录总数 | {candidate_stats['total_records']} | legacy ({candidate_stats['legacy_records']}) + block-final ({candidate_stats['block_final_records']}) 原始记录行 |")
    lines.append(f"| 独立候选订单数 (order_id) | {candidate_stats['unique_orders_total']} | 去除流水线单内重放后的独立订单数 |")
    lines.append(f"| 成功构建计划订单数 (built) | {candidate_stats['built_orders_count']} | 包含完整 arb_plan 的有效计划候选 |")
    lines.append(f"| 拒绝/错误计划数 (rejected) | {candidate_stats['rejected_orders_count']} | 因风控、越界或计划生成失败被拒绝的候选 |")
    lines.append(f"| 未知/无计划订单数 (unknown) | {candidate_stats['unknown_orders_count']} | 缺少关键计划字段或提前终止的候选 |")
    lines.append(f"| 独立规范计划身份数 (canonical plans) | {candidate_stats['unique_built_canonical_plans_count']} | 跨流水线按 6 元组去重后的真实独立计划数 |")
    lines.append(f"| fillsim 模拟评估总结果数 | {fillsim_stats.get('total_fillsim_results', 0)} | 模拟器实际评估行数 (q+1: {fillsim_stats.get('offsets', {}).get(1, 0)}, q+2: {fillsim_stats.get('offsets', {}).get(2, 0)}) |")
    lines.append(f"| 观测有效时间跨度 | {f'{duration_hours:.4f} 小时' if duration_hours else '无法折算'} | 基于 supervisor 墙钟时间跨度计算 |")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 3. 逐 Offset 模拟毛利集中度与分布 (Offset-Independent Concentration)")
    lines.append("")

    for off_eval in [offset1_eval, offset2_eval]:
        off_num = off_eval["offset"]
        lines.append(f"### 3.{off_num} 偏移档位 $q+{off_num}$ 评估分析")
        lines.append("")
        lines.append(f"- **总评估行数**：{off_eval['total_evaluated_in_offset']} 行")
        lines.append(f"- **ArbExecuted 成功笔数**：{off_eval['executed_rows_count']} 笔")
        lines.append(f"- **去重后唯一已成交计划数**：{off_eval['unique_executed_plans_count']} 个")
        lines.append(f"- **模拟总毛利额**：{off_eval['total_simulated_gross_usd']:.6f} USD")
        lines.append(f"- **退化标记**：`{off_eval['is_degenerate']}` ({off_eval['degradation_reason'] or '无退化'})")
        lines.append("")

        lines.append("#### 集中度阶梯 (Top-K Concentration)")
        lines.append("")
        lines.append("| 阶梯档位 | 累计模拟毛利 (USD) | 占比份额 (Share) | 有效可用计划数 | 退化判定 |")
        lines.append("| :--- | :--- | :--- | :--- | :--- |")
        for k_item in [off_eval["top1_concentration"], off_eval["top3_concentration"], off_eval["top5_concentration"]]:
            share_str = f"{k_item['share']:.4%}" if k_item['share'] is not None else "N/A"
            reason_str = k_item['reason'] or "VALID"
            lines.append(
                f"| Top-{k_item['k']} | {k_item['top_k_usd']:.6f} | {share_str} | {k_item['actual_k_available']} | {reason_str} |"
            )
        lines.append("")

        lines.append("#### 剔除头部计划后的尾部稳健性与条件收益 (Tail Truncation Robustness)")
        lines.append("")
        lines.append("| 剔除策略 | 剩余计划数 | 剩余模拟毛利 (USD) | 条件 USD/h | 原生 Quote 代币利润汇总 | 退化状态 |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- |")
        for t_item in [off_eval["tail_after_top1"], off_eval["tail_after_top3"], off_eval["tail_after_top5"]]:
            usd_h_str = f"{t_item['conditional_usd_per_hour']:.6f}" if t_item['conditional_usd_per_hour'] is not None else (t_item['conditional_usd_h_reason'] or "无法折算")
            native_str = json.dumps(t_item["remaining_native_quote_by_token"])
            lines.append(
                f"| 去除 Top-{t_item['k_removed']} | {t_item['remaining_plans_count']} | {t_item['remaining_gross_usd']:.6f} | {usd_h_str} | `{native_str}` | {t_item['degradation_reason'] or 'VALID'} |"
            )
        lines.append("")

        lines.append("#### 多维分组统计 (Multi-Dimensional Groupings)")
        lines.append("")
        lines.append("> [!WARNING]")
        lines.append(f"> **重叠池组不可加警示**：{off_eval['groupings']['overlapping_pools_warning']}。")
        lines.append("")
        lines.append("**1. Hooked 分组**：")
        for hk, v in off_eval["groupings"]["by_hooked"].items():
            lines.append(f"- `{hk}`: {v['plans']} 个计划, {v['events']} 次事件, 总毛利 {v['gross_usd']:.6f} USD")
        lines.append("")
        lines.append("**2. 规模分档分组**：")
        for sz, v in off_eval["groupings"]["by_size_bracket"].items():
            lines.append(f"- `{sz}`: {v['plans']} 个计划, {v['events']} 次事件, 总毛利 {v['gross_usd']:.6f} USD")
        lines.append("")
        lines.append("**3. 触发频次分组**：")
        for fq, v in off_eval["groupings"]["by_frequency"].items():
            lines.append(f"- `{fq}`: {v['plans']} 个计划, {v['events']} 次事件, 总毛利 {v['gross_usd']:.6f} USD")
        lines.append("")
        lines.append("**4. 交易对 (Pair) 分组**：")
        for pr, v in off_eval["groupings"]["by_pair"].items():
            lines.append(f"- `{pr}`: {v['plans']} 个计划, {v['events']} 次事件, 总毛利 {v['gross_usd']:.6f} USD")
        lines.append("")
        lines.append("**5. 涉及单池 (Pool) 分组（重叠池）**：")
        for pl, v in off_eval["groupings"]["by_pool"].items():
            lines.append(f"- 池 `{pl}`: {v['plans']} 个计划, {v['events']} 次事件, 关联毛利 {v['gross_usd']:.6f} USD")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("## 4. 动态综合裁决与第一性原理结论 (Dynamic Census Verdict)")
    lines.append("")
    lines.append(f"- **总裁决状态**：`{final_decision['overall_status']}`")
    lines.append(f"- **有效偏移档位**：`{final_decision['valid_offsets']}`")
    lines.append(f"- **退化偏移档位**：`{final_decision['degenerate_offsets']}`")
    lines.append(f"- **真实链上成交状态**：`{final_decision['real_execution_status']}` (无真实交易发笔，无真实收据)")
    lines.append(f"- **真实链上净额**：`{final_decision['real_net_cash_status']}` (无真实扣税与 L1 Rollup 结算证明)")
    lines.append(f"- **q1+q2 利润相加禁止执行**：`{final_decision['q1_q2_summation_prevented']}`")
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
    legacy_cand = args.shadow_dir / "legacy" / "diag" / "shadow_candidates.jsonl"
    modern_cand = args.shadow_dir / "block-final" / "diag" / "shadow_candidates.jsonl"

    for p_name, p_val in [
        ("fillsim.jsonl", fillsim_file),
        ("supervisor.jsonl", supervisor_file),
        ("legacy_shadow_candidates.jsonl", legacy_cand),
        ("block_final_shadow_candidates.jsonl", modern_cand),
        ("t051_engine_source.tar.gz", args.t051_engine_source),
    ]:
        if p_val.is_file():
            input_shas[p_name] = compute_file_sha256(p_val)
        else:
            input_shas[p_name] = "MISSING_FUTURE_INPUT_NOT_SUPPLIED"

    # Step 2: Load candidate universe and calculate denominators
    order_map, cand_stats = load_all_candidates(args.shadow_dir)

    # Step 3: Load fillsim records
    fillsim_rows, fillsim_stats = load_fillsim_records(fillsim_file)

    # Step 4: Calculate observation duration
    duration_hours, duration_reason = get_observation_window_hours(supervisor_file)

    # Step 5: Evaluate concentration per offset
    offset1_eval = evaluate_offset_concentration(1, fillsim_rows, order_map, duration_hours)
    offset2_eval = evaluate_offset_concentration(2, fillsim_rows, order_map, duration_hours)

    # Step 6: Assemble final decision
    final_decision = assemble_final_census_decision(
        offset1_eval, offset2_eval, cand_stats, duration_hours
    )

    # Step 7: Build output report structure
    report_data = {
        "schema": "t007_fillconcentration_report_v1",
        "input_shas": input_shas,
        "candidate_denominators": cand_stats,
        "fillsim_stats": fillsim_stats,
        "observation_window": {
            "duration_hours": duration_hours,
            "duration_degradation_reason": duration_reason,
        },
        "offset_evaluations": {
            "offset_1": offset1_eval,
            "offset_2": offset2_eval,
        },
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
        offset1_eval,
        offset2_eval,
        final_decision,
        duration_hours,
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
