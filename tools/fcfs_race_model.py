#!/usr/bin/env python3
"""
R14-FCFS: FCFS Race Model Offline Engine

Hermetic offline tool computing real MEV capture under First-Come-First-Served (FCFS)
ordering on Robinhood Chain L2. Evaluates whether searcher reaction latency L beats
incumbent closer reaction time R_seconds.

Conforms strictly to SPEC.md and anti-fraud rules:
1. No pre-written hardcoded conclusion sentences; dynamic variable assembly.
2. No adjectives replacing calculations; explicit numbers and differences.
3. Explicit DEGENERATE tagging on sample size gate or near-zero denominators.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

try:
    from tools.stock_token_radar_engine import et_trading_day
except Exception:
    def et_trading_day(block_timestamp: Optional[int | float]) -> Optional[str]:
        if block_timestamp is None:
            return None
        try:
            ts = float(block_timestamp)
            if ts <= 0 or math.isnan(ts) or math.isinf(ts):
                return None
            dt_et = datetime.fromtimestamp(ts, tz=ZoneInfo("America/New_York"))
            return dt_et.strftime("%Y-%m-%d")
        except (ValueError, TypeError, OverflowError, OSError):
            return None


def compute_file_sha256(file_path: Path) -> str:
    """Computes SHA-256 digest of a given file."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def load_inputs(
    radar_path: Path,
    tx_positions_path: Path,
    block_logs_path: Path,
    latency_path: Path,
    integrity_path: Path,
) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]], Dict[int, Dict[str, Any]], Dict[str, Any], Dict[str, Any], Dict[str, str]]:
    """Loads all five offline input files and calculates their sha256 digests."""
    paths = {
        "radar": radar_path,
        "tx_positions": tx_positions_path,
        "block_logs": block_logs_path,
        "latency": latency_path,
        "integrity": integrity_path,
    }
    hashes = {}
    for name, p in paths.items():
        if not p.exists():
            raise FileNotFoundError(f"Required input file missing: {p}")
        hashes[name] = compute_file_sha256(p)

    with open(radar_path, "r", encoding="utf-8") as f:
        radar_data = json.load(f)

    tx_positions: Dict[str, Dict[str, Any]] = {}
    with open(tx_positions_path, "r", encoding="utf-8") as f:
        for line in f:
            line_s = line.strip()
            if line_s:
                entry = json.loads(line_s)
                tx_h = entry.get("tx")
                if tx_h:
                    tx_positions[tx_h.lower()] = entry

    block_logs: Dict[int, Dict[str, Any]] = {}
    with open(block_logs_path, "r", encoding="utf-8") as f:
        for line in f:
            line_s = line.strip()
            if line_s:
                entry = json.loads(line_s)
                b_num = entry.get("block")
                if b_num is not None:
                    block_logs[int(b_num)] = entry.get("txs", {})

    with open(latency_path, "r", encoding="utf-8") as f:
        latency_data = json.load(f)

    with open(integrity_path, "r", encoding="utf-8") as f:
        integrity_data = json.load(f)

    return radar_data, tx_positions, block_logs, latency_data, integrity_data, hashes


def extract_parameters(latency_data: Dict[str, Any]) -> Dict[str, Any]:
    """Extracts empirical parameters and latency budgets from LATENCY_CAPTURE_CURVE.json."""
    emp_params = latency_data.get("empirical_parameters", {})
    block_interval_sec = float(emp_params.get("empirical_block_interval_sec", 0.10065232))

    budget = latency_data.get("deployment_decision_budget", {})

    cd_rpc_raw = budget.get("chengdu_public_rpc_p0", {}).get("estimated_reaction_latency_ms", {})
    cd_rpc = {
        "infrastructure": "Chengdu LAN + Public HTTP RPC",
        "min_ms": float(cd_rpc_raw.get("min_ms", 816.1)),
        "median_ms": float(cd_rpc_raw.get("median_ms", 1123.0)),
        "max_ms": float(cd_rpc_raw.get("max_ms", 2134.5)),
        "assumed_markers": cd_rpc_raw.get("assumed_markers", []),
    }

    cd_feed_raw = budget.get("chengdu_feed_p1", {}).get("estimated_reaction_latency_ms", {})
    # R15-FEEDFIX: no silent prior-based fallback. If the caller did not supply a real,
    # measured chengdu_feed_p1 latency budget (expected_ms + range_ms), this is a missing
    # empirical input, not a value we are permitted to guess. Fail loudly (UNKNOWN) instead
    # of reusing the historical 221.5ms / [210.0, 250.0] figures as a silent prior.
    if "expected_ms" not in cd_feed_raw or "range_ms" not in cd_feed_raw:
        missing = [k for k in ("expected_ms", "range_ms") if k not in cd_feed_raw]
        raise ValueError(
            "UNKNOWN: chengdu_feed_p1.estimated_reaction_latency_ms is missing required "
            f"empirically-measured field(s) {missing}. Refusing to fall back to a hardcoded "
            "prior (formerly expected_ms=221.5, range_ms=[210.0, 250.0]); supply the real "
            "measured budget in the --latency input (LATENCY_CAPTURE_CURVE.json) instead."
        )
    cd_feed_range = cd_feed_raw["range_ms"]
    cd_feed = {
        "infrastructure": "Chengdu LAN + Sequencer Feed Client",
        "min_ms": float(cd_feed_range[0]),
        "median_ms": float(cd_feed_raw["expected_ms"]),
        "max_ms": float(cd_feed_range[1]),
        "assumed_markers": cd_feed_raw.get("assumed_markers", []),
    }

    us_east_raw = budget.get("us_east_2_colocated_p2", {}).get("estimated_reaction_latency_ms", {})
    us_min_ms = float(us_east_raw.get("expected_min_ms", 12.0))
    us_max_ms = float(us_east_raw.get("expected_max_ms", 17.0))
    us_med_ms = (us_min_ms + us_max_ms) / 2.0
    us_east = {
        "infrastructure": "AWS us-east-2 Co-located Node/Executor",
        "min_ms": us_min_ms,
        "median_ms": us_med_ms,
        "max_ms": us_max_ms,
        "assumed_markers": us_east_raw.get("assumed_markers", ["FEED_INTERNAL_LATENCY", "CO_LOCATED_SUBMISSION_RTT"]),
        "status": "ASSUMED",
    }

    return {
        "empirical_block_interval_sec": block_interval_sec,
        "scenarios": {
            "chengdu_public_rpc_p0": cd_rpc,
            "chengdu_feed_p1": cd_feed,
            "us_east_2_colocated_p2": us_east,
        },
        "sample_size_gate_thresholds": {
            "min_valid_samples": 20,
            "min_valid_trading_days": 3,
        },
    }


def classify_race_samples(
    opportunities: List[Dict[str, Any]],
    gaps: List[Dict[str, Any]],
    window_end_block: Optional[int],
    block_interval_sec: float,
    tx_positions: Dict[str, Dict[str, Any]],
    block_logs: Dict[int, Dict[str, Any]],
    closing_samples_map: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Classifies verified positive opportunities into:
    1. closed_uncensored: uncensored closed opportunities entering race evaluation.
    2. censored: opportunities whose span intersects any collection gap.
    3. unclosed: uncensored opportunities unclosed at observation window end.
    """
    closed_uncensored: List[Dict[str, Any]] = []
    censored: List[Dict[str, Any]] = []
    unclosed: List[Dict[str, Any]] = []

    gap_tuples = [(int(g["start_block"]), int(g["end_block"])) for g in gaps if "start_block" in g and "end_block" in g]

    for opp in opportunities:
        ep_id = opp.get("episode_id", "unknown")
        open_b = int(opp["open_block"])
        close_b = opp.get("close_block")
        profit = float(opp.get("sim_net_profit_usdg", opp.get("net_profit_usdg", 0.0)))

        b_ts = opp.get("block_timestamp")
        t_day = et_trading_day(b_ts) or opp.get("open_date") or "UNKNOWN"

        open_tx = opp.get("open_tx")
        close_tx = opp.get("close_tx")
        closer_addr = (
            opp.get("closer")
            or opp.get("closer_address")
            or opp.get("closer_to")
            or opp.get("closer_contract")
        )
        if not closer_addr and closing_samples_map:
            cs = closing_samples_map.get(ep_id)
            if not cs and close_tx:
                cs = closing_samples_map.get(close_tx.lower())
            if cs:
                closer_addr = (
                    cs.get("closer_address")
                    or cs.get("closer_to")
                    or cs.get("closer")
                    or cs.get("closer_contract")
                )

        if not closer_addr or str(closer_addr).strip().lower() in ("", "unknown", "none"):
            closer_addr = "UNKNOWN_CLOSER"
        else:
            c_str = str(closer_addr).strip()
            closer_addr = c_str if c_str == "UNKNOWN_CLOSER" else c_str.lower()

        touched_addrs: List[str] = []
        close_tx_idx: Optional[int] = None
        open_tx_idx: Optional[int] = None

        if close_tx:
            c_pos = tx_positions.get(close_tx.lower())
            if c_pos:
                close_tx_idx = c_pos.get("tx_index")
                if close_b is not None and int(close_b) in block_logs:
                    b_txs = block_logs[int(close_b)]
                    t_info = b_txs.get(str(close_tx_idx), {})
                    touched_addrs = [a.lower() for a in t_info.get("addresses", [])]

        if open_tx:
            o_pos = tx_positions.get(open_tx.lower())
            if o_pos:
                open_tx_idx = o_pos.get("tx_index")

        if close_b is not None:
            close_b = int(close_b)
            hits_gap = any(max(open_b, g_start) <= min(close_b, g_end) for g_start, g_end in gap_tuples)
            if hits_gap:
                censored.append({
                    "episode_id": ep_id,
                    "open_block": open_b,
                    "close_block": close_b,
                    "net_profit_usdg": profit,
                    "trading_day": t_day,
                    "censored_reason": "SPAN_INTERSECTS_GAP",
                })
            else:
                r_blocks = close_b - open_b
                same_block = (r_blocks == 0)
                tx_diff = None
                if same_block and close_tx_idx is not None and open_tx_idx is not None:
                    tx_diff = close_tx_idx - open_tx_idx

                if "r_seconds_range" in opp and isinstance(opp["r_seconds_range"], (list, tuple)) and len(opp["r_seconds_range"]) == 2:
                    r_lower = float(opp["r_seconds_range"][0])
                    r_upper = float(opp["r_seconds_range"][1])
                elif same_block:
                    r_lower = 0.0
                    r_upper = round(block_interval_sec, 8)
                else:
                    r_lower = round(max(0.0, (r_blocks - 1) * block_interval_sec), 8)
                    r_upper = round((r_blocks + 1) * block_interval_sec, 8)

                closed_uncensored.append({
                    "episode_id": ep_id,
                    "open_block": open_b,
                    "close_block": close_b,
                    "r_blocks": r_blocks,
                    "same_block_close": same_block,
                    "tx_index_diff": tx_diff,
                    "r_seconds_lower": r_lower,
                    "r_seconds_upper": r_upper,
                    "net_profit_usdg": profit,
                    "trading_day": t_day,
                    "close_tx": close_tx,
                    "closer": closer_addr,
                    "closer_address": closer_addr,
                    "closer_contract": closer_addr,
                    "touched_addresses": touched_addrs,
                })
        else:
            eff_end = window_end_block if window_end_block is not None else open_b
            hits_gap = any(max(open_b, g_start) <= min(eff_end, g_end) for g_start, g_end in gap_tuples)
            if hits_gap:
                censored.append({
                    "episode_id": ep_id,
                    "open_block": open_b,
                    "close_block": None,
                    "net_profit_usdg": profit,
                    "trading_day": t_day,
                    "censored_reason": "UNCLOSED_WINDOW_INTERSECTS_GAP",
                })
            else:
                unclosed.append({
                    "episode_id": ep_id,
                    "open_block": open_b,
                    "close_block": None,
                    "net_profit_usdg": profit,
                    "trading_day": t_day,
                })

    return closed_uncensored, censored, unclosed


def evaluate_l_point(
    closed_uncensored: List[Dict[str, Any]],
    l_sec: float,
    block_interval_sec: float,
    denominator_profit: float,
    censored_count: int,
    censored_profit: float,
    unclosed_count: int,
    unclosed_profit: float,
) -> Dict[str, Any]:
    """
    Evaluates race outcomes against reaction latency L (in seconds).
    Rules per SPEC.md:
    - L < R_seconds lower bound -> WIN
    - L >= R_seconds upper bound -> LOSE
    - R_seconds lower <= L < R_seconds upper -> TIE_UNCERTAIN
    - Same block close: only L < block_interval can TIE_UNCERTAIN, otherwise LOSE.
    """
    win_samples = []
    lose_samples = []
    tie_samples = []

    for s in closed_uncensored:
        r_low = s["r_seconds_lower"]
        r_up = s["r_seconds_upper"]

        if s["same_block_close"]:
            if l_sec < block_interval_sec:
                tie_samples.append(s)
            else:
                lose_samples.append(s)
        else:
            if l_sec < r_low:
                win_samples.append(s)
            elif l_sec >= r_up:
                lose_samples.append(s)
            else:
                tie_samples.append(s)

    win_count = len(win_samples)
    win_profit = round(sum(x["net_profit_usdg"] for x in win_samples), 4)
    lose_count = len(lose_samples)
    lose_profit = round(sum(x["net_profit_usdg"] for x in lose_samples), 4)
    tie_count = len(tie_samples)
    tie_profit = round(sum(x["net_profit_usdg"] for x in tie_samples), 4)

    if denominator_profit <= 1e-9:
        win_share: Any = "DEGENERATE"
        win_share_pct = "DEGENERATE"
    else:
        share_val = round(win_profit / denominator_profit, 6)
        win_share = share_val
        win_share_pct = f"{share_val * 100:.2f}%"

    return {
        "latency_sec": round(l_sec, 6),
        "latency_ms": round(l_sec * 1000.0, 3),
        "win_count": win_count,
        "win_net_profit_usdg": win_profit,
        "lose_count": lose_count,
        "lose_net_profit_usdg": lose_profit,
        "tie_uncertain_count": tie_count,
        "tie_uncertain_net_profit_usdg": tie_profit,
        "censored_count": censored_count,
        "censored_net_profit_usdg": round(censored_profit, 4),
        "unclosed_count": unclosed_count,
        "unclosed_net_profit_usdg": round(unclosed_profit, 4),
        "win_share_of_profit": win_share,
        "win_share_of_profit_pct": win_share_pct,
    }


def aggregate_incumbents(
    closed_samples: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Builds incumbent profiles aggregated strictly by closer address.
    Strictly numeric distributions, zero subjective adjectives.
    Does NOT include pool or PoolManager touched addresses.
    """
    by_closer = defaultdict(lambda: {"r_blocks": [], "same_block_count": 0})

    for s in closed_samples:
        rb = s["r_blocks"]
        is_same = s["same_block_close"]

        closer = (
            s.get("closer")
            or s.get("closer_address")
            or s.get("closer_contract")
            or s.get("closer_to")
        )
        if not closer or str(closer).strip().lower() in ("", "none", "unknown"):
            closer = "UNKNOWN_CLOSER"
        else:
            c_str = str(closer).strip()
            closer = c_str if c_str == "UNKNOWN_CLOSER" else c_str.lower()

        by_closer[closer]["r_blocks"].append(rb)
        if is_same:
            by_closer[closer]["same_block_count"] += 1

    results: List[Dict[str, Any]] = []
    for closer_id, data in by_closer.items():
        rb_list = sorted(data["r_blocks"])
        n = len(rb_list)
        p50 = float(rb_list[n // 2]) if n % 2 == 1 else round((rb_list[n // 2 - 1] + rb_list[n // 2]) / 2.0, 2)
        sb_cnt = data["same_block_count"]
        sb_ratio = round(sb_cnt / n, 6) if n > 0 else 0.0

        results.append({
            "closer_address": closer_id,
            "contract_address": closer_id,
            "closed_count": n,
            "r_blocks_distribution": {
                "min": rb_list[0] if rb_list else 0,
                "p50": p50,
                "max": rb_list[-1] if rb_list else 0,
            },
            "same_block_close_count": sb_cnt,
            "same_block_close_ratio": sb_ratio,
            "same_block_close_percentage": f"{sb_ratio * 100:.2f}%",
        })

    results.sort(key=lambda x: (x["closed_count"], x["closer_address"]), reverse=True)
    return results


def aggregate_touched_contracts(
    closed_samples: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Builds a reference profile of all contract addresses touched by close txs
    (including pools and PoolManager, which are NOT competitors).
    """
    by_contract = defaultdict(lambda: {"r_blocks": [], "same_block_count": 0})

    for s in closed_samples:
        rb = s["r_blocks"]
        is_same = s["same_block_close"]
        for a in s.get("touched_addresses", []):
            addr = a.lower()
            by_contract[addr]["r_blocks"].append(rb)
            if is_same:
                by_contract[addr]["same_block_count"] += 1

    results: List[Dict[str, Any]] = []
    for addr, data in by_contract.items():
        rb_list = sorted(data["r_blocks"])
        n = len(rb_list)
        p50 = float(rb_list[n // 2]) if n % 2 == 1 else round((rb_list[n // 2 - 1] + rb_list[n // 2]) / 2.0, 2)
        sb_cnt = data["same_block_count"]
        sb_ratio = round(sb_cnt / n, 6) if n > 0 else 0.0

        results.append({
            "contract_address": addr,
            "touched_count": n,
            "r_blocks_distribution": {
                "min": rb_list[0] if rb_list else 0,
                "p50": p50,
                "max": rb_list[-1] if rb_list else 0,
            },
            "same_block_close_count": sb_cnt,
            "same_block_close_ratio": sb_ratio,
            "same_block_close_percentage": f"{sb_ratio * 100:.2f}%",
        })

    results.sort(key=lambda x: (x["touched_count"], x["contract_address"]), reverse=True)
    return results


def run_fcfs_race_model(
    radar_path: Path,
    tx_positions_path: Path,
    block_logs_path: Path,
    latency_path: Path,
    integrity_path: Path,
    out_path: Path,
) -> Dict[str, Any]:
    """Main execution engine for the FCFS race model."""
    radar_data, tx_positions, block_logs, latency_data, integrity_data, hashes = load_inputs(
        radar_path=radar_path,
        tx_positions_path=tx_positions_path,
        block_logs_path=block_logs_path,
        latency_path=latency_path,
        integrity_path=integrity_path,
    )

    params = extract_parameters(latency_data)
    block_interval_sec = params["empirical_block_interval_sec"]
    scenarios = params["scenarios"]

    ci = radar_data.get("competition_intensity", {})
    cs_map: Dict[str, Dict[str, Any]] = {}
    for cs in ci.get("closing_samples", []):
        if "episode_id" in cs:
            cs_map[cs["episode_id"]] = cs
        if cs.get("close_tx"):
            cs_map[cs["close_tx"].lower()] = cs

    window_end_b = integrity_data.get("latest_durable_block")
    gaps = integrity_data.get("gaps", [])

    all_opps = radar_data.get("verified_opportunities", [])
    pos_opps = [o for o in all_opps if float(o.get("sim_net_profit_usdg", o.get("net_profit_usdg", 0.0))) > 0]

    closed_uncensored, censored, unclosed = classify_race_samples(
        opportunities=pos_opps,
        gaps=gaps,
        window_end_block=window_end_b,
        block_interval_sec=block_interval_sec,
        tx_positions=tx_positions,
        block_logs=block_logs,
        closing_samples_map=cs_map,
    )

    closed_profit = sum(x["net_profit_usdg"] for x in closed_uncensored)
    censored_profit = sum(x["net_profit_usdg"] for x in censored)
    unclosed_profit = sum(x["net_profit_usdg"] for x in unclosed)
    uncensored_pool_profit = closed_profit + unclosed_profit

    valid_sample_count = len(closed_uncensored)
    valid_trading_days = sorted(list({x["trading_day"] for x in closed_uncensored}))
    valid_days_count = len(valid_trading_days)

    degenerate_reasons: List[str] = []
    if valid_sample_count < 20:
        degenerate_reasons.append(
            f"有效（未删失、已关闭）样本量 n={valid_sample_count} < 门槛 20（差值 {20 - valid_sample_count}）"
        )
    if valid_days_count < 3:
        degenerate_reasons.append(
            f"有效美东交易日数 n={valid_days_count} < 门槛 3（差值 {3 - valid_days_count}，观测交易日仅覆盖 {valid_trading_days}）"
        )

    is_degenerate = len(degenerate_reasons) > 0

    per_scenario: Dict[str, Any] = {}
    for sc_name, sc_info in scenarios.items():
        min_sec = sc_info["min_ms"] / 1000.0
        med_sec = sc_info["median_ms"] / 1000.0
        max_sec = sc_info["max_ms"] / 1000.0

        sc_res: Dict[str, Any] = {
            "infrastructure": sc_info.get("infrastructure", ""),
            "lower": evaluate_l_point(
                closed_uncensored=closed_uncensored,
                l_sec=min_sec,
                block_interval_sec=block_interval_sec,
                denominator_profit=uncensored_pool_profit,
                censored_count=len(censored),
                censored_profit=censored_profit,
                unclosed_count=len(unclosed),
                unclosed_profit=unclosed_profit,
            ),
            "median": evaluate_l_point(
                closed_uncensored=closed_uncensored,
                l_sec=med_sec,
                block_interval_sec=block_interval_sec,
                denominator_profit=uncensored_pool_profit,
                censored_count=len(censored),
                censored_profit=censored_profit,
                unclosed_count=len(unclosed),
                unclosed_profit=unclosed_profit,
            ),
            "upper": evaluate_l_point(
                closed_uncensored=closed_uncensored,
                l_sec=max_sec,
                block_interval_sec=block_interval_sec,
                denominator_profit=uncensored_pool_profit,
                censored_count=len(censored),
                censored_profit=censored_profit,
                unclosed_count=len(unclosed),
                unclosed_profit=unclosed_profit,
            ),
        }
        if "assumed_markers" in sc_info:
            sc_res["assumed_markers"] = sc_info["assumed_markers"]
        if "status" in sc_info:
            sc_res["status"] = sc_info["status"]

        per_scenario[sc_name] = sc_res

    all_observed_days = sorted(list({
        *(x["trading_day"] for x in closed_uncensored),
        *(x["trading_day"] for x in censored),
        *(x["trading_day"] for x in unclosed),
    }))

    per_trading_day: Dict[str, Any] = {}
    for day in all_observed_days:
        day_closed = [x for x in closed_uncensored if x["trading_day"] == day]
        day_censored = [x for x in censored if x["trading_day"] == day]
        day_unclosed = [x for x in unclosed if x["trading_day"] == day]

        day_closed_p = sum(x["net_profit_usdg"] for x in day_closed)
        day_censored_p = sum(x["net_profit_usdg"] for x in day_censored)
        day_unclosed_p = sum(x["net_profit_usdg"] for x in day_unclosed)
        day_uncensored_p = day_closed_p + day_unclosed_p

        day_scenarios: Dict[str, Any] = {}
        for sc_name, sc_info in scenarios.items():
            min_sec = sc_info["min_ms"] / 1000.0
            med_sec = sc_info["median_ms"] / 1000.0
            max_sec = sc_info["max_ms"] / 1000.0

            day_scenarios[sc_name] = {
                "lower": evaluate_l_point(
                    closed_uncensored=day_closed,
                    l_sec=min_sec,
                    block_interval_sec=block_interval_sec,
                    denominator_profit=day_uncensored_p,
                    censored_count=len(day_censored),
                    censored_profit=day_censored_p,
                    unclosed_count=len(day_unclosed),
                    unclosed_profit=day_unclosed_p,
                ),
                "median": evaluate_l_point(
                    closed_uncensored=day_closed,
                    l_sec=med_sec,
                    block_interval_sec=block_interval_sec,
                    denominator_profit=day_uncensored_p,
                    censored_count=len(day_censored),
                    censored_profit=day_censored_p,
                    unclosed_count=len(day_unclosed),
                    unclosed_profit=day_unclosed_p,
                ),
                "upper": evaluate_l_point(
                    closed_uncensored=day_closed,
                    l_sec=max_sec,
                    block_interval_sec=block_interval_sec,
                    denominator_profit=day_uncensored_p,
                    censored_count=len(day_censored),
                    censored_profit=day_censored_p,
                    unclosed_count=len(day_unclosed),
                    unclosed_profit=day_unclosed_p,
                ),
            }

        per_trading_day[day] = {
            "closed_uncensored_count": len(day_closed),
            "closed_uncensored_net_profit_usdg": round(day_closed_p, 4),
            "censored_count": len(day_censored),
            "censored_net_profit_usdg": round(day_censored_p, 4),
            "unclosed_count": len(day_unclosed),
            "unclosed_net_profit_usdg": round(day_unclosed_p, 4),
            "uncensored_pool_net_profit_usdg": round(day_uncensored_p, 4),
            "scenarios": day_scenarios,
        }

    incumbents = aggregate_incumbents(closed_uncensored)

    conclusion = build_variable_conclusion(
        is_degenerate=is_degenerate,
        degenerate_reasons=degenerate_reasons,
        valid_sample_count=valid_sample_count,
        valid_net_profit=closed_profit,
        valid_trading_days=valid_trading_days,
        censored_count=len(censored),
        censored_profit=censored_profit,
        unclosed_count=len(unclosed),
        unclosed_profit=unclosed_profit,
        uncensored_pool_profit=uncensored_pool_profit,
        per_scenario=per_scenario,
    )

    output_payload: Dict[str, Any] = {
        "schema_version": "ats-fcfs-race-model/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "inputs": {
            "radar": {"path": str(radar_path), "sha256": hashes["radar"]},
            "tx_positions": {"path": str(tx_positions_path), "sha256": hashes["tx_positions"]},
            "block_logs": {"path": str(block_logs_path), "sha256": hashes["block_logs"]},
            "latency": {"path": str(latency_path), "sha256": hashes["latency"]},
            "integrity": {"path": str(integrity_path), "sha256": hashes["integrity"]},
        },
        "parameters": params,
        "sample_summary": {
            "total_positive_verified_opportunities": len(pos_opps),
            "closed_uncensored_count": valid_sample_count,
            "closed_uncensored_net_profit_usdg": round(closed_profit, 4),
            "censored_count": len(censored),
            "censored_net_profit_usdg": round(censored_profit, 4),
            "unclosed_count": len(unclosed),
            "unclosed_net_profit_usdg": round(unclosed_profit, 4),
            "uncensored_pool_net_profit_usdg": round(uncensored_pool_profit, 4),
            "total_observed_trading_days": all_observed_days,
            "valid_trading_days": valid_trading_days,
            "valid_trading_days_count": valid_days_count,
        },
        "per_scenario": per_scenario,
        "per_trading_day": per_trading_day,
        "incumbents": incumbents,
        "touched_contracts_reference": aggregate_touched_contracts(closed_uncensored),
        "degenerate": {
            "is_degenerate": is_degenerate,
            "thresholds": params["sample_size_gate_thresholds"],
            "observed": {
                "valid_sample_count": valid_sample_count,
                "valid_trading_days_count": valid_days_count,
                "valid_trading_days": valid_trading_days,
            },
            "reasons": degenerate_reasons,
        },
        "conclusion": conclusion,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output_payload, f, indent=2)

    return output_payload


def main() -> None:
    parser = argparse.ArgumentParser(description="FCFS Race Model Offline Tool (R14-FCFS)")
    parser.add_argument("--radar", required=True, type=Path, help="Path to STOCK_TOKEN_ARB_RADAR.json")
    parser.add_argument("--tx-positions", required=True, type=Path, help="Path to tx_positions.jsonl")
    parser.add_argument("--block-logs", required=True, type=Path, help="Path to block_logs_summary.jsonl")
    parser.add_argument("--latency", required=True, type=Path, help="Path to LATENCY_CAPTURE_CURVE.json")
    parser.add_argument("--integrity", required=True, type=Path, help="Path to CAPTURE_INTEGRITY.json")
    parser.add_argument("--out", required=True, type=Path, help="Output destination for FCFS_RACE_MODEL.json")
    args = parser.parse_args()
    result = run_fcfs_race_model(
        radar_path=args.radar,
        tx_positions_path=args.tx_positions,
        block_logs_path=args.block_logs,
        latency_path=args.latency,
        integrity_path=args.integrity,
        out_path=args.out,
    )
    print(f"[✓] FCFS Race Model saved to {args.out} | Degenerate={result['degenerate']['is_degenerate']}")
    print(f"Conclusion: {result['conclusion']}")


def build_variable_conclusion(
    is_degenerate: bool,
    degenerate_reasons: List[str],
    valid_sample_count: int,
    valid_net_profit: float,
    valid_trading_days: List[str],
    censored_count: int,
    censored_profit: float,
    unclosed_count: int,
    unclosed_profit: float,
    uncensored_pool_profit: float,
    per_scenario: Dict[str, Any],
) -> str:
    """Dynamically constructs conclusion strictly using runtime variables (zero hardcoded conclusions)."""
    valid_days_count = len(valid_trading_days)
    verdict_tag = "DEGENERATE" if is_degenerate else "VALID"
    reason_str = "；".join(degenerate_reasons) if is_degenerate else f"n={valid_sample_count}>=20, trading_days={valid_days_count}>=3"
    status_clause = f"样本量闸判定：整体模型判定为 {verdict_tag}（依据：{reason_str}）。"
    summary_clause = (
        f"样本总体构成：未删失已关闭有效竞速机会 {valid_sample_count} 笔（净利 ${valid_net_profit:.4f} USDG），"
        f"未关闭机会 {unclosed_count} 笔（净利 ${unclosed_profit:.4f} USDG），"
        f"跨 gap 删失机会 {censored_count} 笔（净利 ${censored_profit:.4f} USDG），"
        f"未删失池净利总和（分母）为 ${uncensored_pool_profit:.4f} USDG。"
    )
    sc_parts = [
        f"{k}（中位 L={per_scenario.get(k, {}).get('median', {}).get('latency_ms', 0.0):.1f}ms）"
        f"胜出 {per_scenario.get(k, {}).get('median', {}).get('win_count', 0)} 笔、"
        f"净利 ${per_scenario.get(k, {}).get('median', {}).get('win_net_profit_usdg', 0.0):.4f} USDG"
        f"（份额 {per_scenario.get(k, {}).get('median', {}).get('win_share_of_profit_pct', '0.00%')}）"
        for k in ("chengdu_public_rpc_p0", "chengdu_feed_p1", "us_east_2_colocated_p2")
    ]
    extrapolation_clause = (
        f"无法折算日均或年化收益，原因是有效美东交易日数 n={valid_days_count} < 门槛 3（差值 {3 - valid_days_count}）。"
        if is_degenerate
        else f"外推许可：有效美东交易日数 n={valid_days_count} >= 3，日均有效获利折算为 ${valid_net_profit / max(1, valid_days_count):.4f} USDG/日。"
    )
    return f"{status_clause} {summary_clause} 部署场景对比：{'；'.join(sc_parts)}。{extrapolation_clause}"


if __name__ == "__main__":
    main()
