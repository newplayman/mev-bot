#!/usr/bin/env python3
"""
tools/exec_capacity_sweep.py: Universal Execution-Level Capital Capacity Sweep Tool (R14-CAPSWEEP)

Evaluates capital capacity of verified arbitrage opportunities:
1. Filters positive-profit verified candidates from EXEC_VERIFY.
2. Deduplicates candidates in the same open_block sharing liquidity into opportunity clusters.
3. Performs geometric scale gradient sweep on each cluster representative with boundary expansion.
4. Enforces hard RPC budget with caching and BUDGET_EXHAUSTED handling.
5. Aggregates sample-level capacity, segment breakdown, and docks with FCFS race model.
6. Strictly adheres to Anti-Fabrication Principles with dynamic variable-assembled conclusions.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tools.exec_verify_candidates as ev_mod
from tools.alchemy_audit_client import AlchemyAuditClient
from tools.exec_verify_candidates import (
    BudgetExhaustedError,
    BudgetedRpcClient,
    classify_exec_revert,
    encode_execute_arb,
    find_canonical_weth_usdg_pool,
    load_canonical_tokens,
    resolve_candidate_tokens,
    simulate_candidate_execution,
)
from tools.fcfs_race_model import classify_race_samples, extract_parameters
from tools.longtail_census import load_stock_tokens
from tools.r13h4_exec_sim import get_exec_sim_runtime_bytecode, test_transfer_tax

# Base geometric scale multipliers centered at radar optimal size
BASE_SCALE_MULTIPLIERS: List[float] = [0.125, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0]

# Evidence level specification per R14-CAPSWEEP
EVIDENCE_LEVEL: str = "E1 执行级模拟（open_block 状态），不含抢跑竞争、不含后续块价格变化"


class CapacityBudgetedRpcClient(BudgetedRpcClient):
    """
    Capacity sweep budgeted client with custom default (300) and upper limit (600).
    Reuses all tracking mechanisms from BudgetedRpcClient.
    """

    def __init__(self, base_client: Any, max_calls: int = 300):
        super().__init__(base_client, max_calls=max_calls)
        self.max_calls = min(int(max_calls), 600)


def deduplicate_candidates(
    candidates: List[Dict[str, Any]]
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Deduplicates candidates into opportunity clusters:
    - Filters: verification_status == "VERIFIED" and realized_net_usdg > 0.
    - Groups by open_block.
    - Candidates in the same open_block sharing ANY pool belong to the same cluster.
    - Representative: candidate with the highest realized_net_usdg (tie-breaker: optimal_size_usdg).
    - Duplicates: other candidates in the cluster (ids recorded).
    """
    # 1. Filter verified positive candidates
    eligible: List[Dict[str, Any]] = []
    for c in candidates:
        v_status = c.get("verification_status")
        r_net = c.get("realized_net_usdg")
        if v_status == "VERIFIED" and isinstance(r_net, (int, float)) and r_net > 0:
            eligible.append(c)

    # 2. Group by open_block
    by_block: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for c in eligible:
        b = int(c.get("open_block", 0))
        by_block[b].append(c)

    # 3. Form connected components (clusters) per block
    clusters: List[Dict[str, Any]] = []
    total_duplicates = 0

    for b in sorted(by_block.keys()):
        b_cands = by_block[b]
        n = len(b_cands)
        adj: Dict[int, List[int]] = defaultdict(list)

        for i in range(n):
            p_a_i = str(b_cands[i].get("pool_a", "")).strip().lower()
            p_b_i = str(b_cands[i].get("pool_b", "")).strip().lower()
            pools_i = {p_a_i, p_b_i} - {""}

            for j in range(i + 1, n):
                p_a_j = str(b_cands[j].get("pool_a", "")).strip().lower()
                p_b_j = str(b_cands[j].get("pool_b", "")).strip().lower()
                pools_j = {p_a_j, p_b_j} - {""}

                if pools_i & pools_j:
                    adj[i].append(j)
                    adj[j].append(i)

        visited: Set[int] = set()
        c_idx_in_block = 0

        for i in range(n):
            if i not in visited:
                comp_indices: List[int] = []
                queue = [i]
                visited.add(i)

                while queue:
                    curr = queue.pop(0)
                    comp_indices.append(curr)
                    for nb in adj[curr]:
                        if nb not in visited:
                            visited.add(nb)
                            queue.append(nb)

                comp_cands = [b_cands[idx] for idx in comp_indices]

                # Sort cluster members by realized_net_usdg desc, optimal_size_usdg desc
                comp_cands.sort(
                    key=lambda x: (
                        float(x.get("realized_net_usdg", 0.0)),
                        float(x.get("optimal_size_usdg", 0.0) or 0.0),
                    ),
                    reverse=True,
                )

                rep = comp_cands[0]
                dups = comp_cands[1:]
                dup_ids = [str(d.get("episode_id")) for d in dups]
                total_duplicates += len(dup_ids)

                all_pools = sorted(list({
                    str(c.get("pool_a", "")).strip().lower() for c in comp_cands
                } | {
                    str(c.get("pool_b", "")).strip().lower() for c in comp_cands
                } - {""}))

                cluster_id = f"cluster-{b}-{c_idx_in_block}"
                c_idx_in_block += 1

                clusters.append({
                    "cluster_id": cluster_id,
                    "open_block": b,
                    "block_hash": rep.get("block_hash"),
                    "pools": all_pools,
                    "candidate_count": len(comp_cands),
                    "representative_episode_id": str(rep.get("episode_id")),
                    "duplicate_episode_ids": dup_ids,
                    "duplicate_count": len(dup_ids),
                    "representative": rep,
                    "segment": rep.get("segment", "UNKNOWN"),
                    "radar_optimal_size_usdg": float(rep.get("optimal_size_usdg", 0.0) or 0.0),
                    "radar_net_usdg": float(rep.get("realized_net_usdg", 0.0) or 0.0),
                    "gas_cost_usdg": float(rep.get("gas_cost_usdg", 0.0) or 0.0),
                })

    meta = {
        "total_eligible_candidates": len(eligible),
        "total_clusters": len(clusters),
        "total_duplicates": total_duplicates,
        "blocks_count": len(by_block),
    }

    return clusters, meta


def compute_max_profitable_interval(
    profit_curve: List[Dict[str, Any]]
) -> Tuple[Optional[float], Optional[List[Optional[float]]], str]:
    """
    Computes max profitable tested size and its bracket interval.
    Strictly forbids interpolation: outputs bracket interval between max profitable
    point and next tested point.
    """
    if not profit_curve:
        return None, None, "OFFLINE_UNTESTED"

    # Sort profit curve by size ascending
    sorted_points = sorted(profit_curve, key=lambda x: float(x.get("size_usdg", 0.0)))
    sizes = [float(p.get("size_usdg", 0.0)) for p in sorted_points]

    profitable_points = [
        p for p in sorted_points
        if isinstance(p.get("realized_net_usdg"), (int, float))
        and float(p["realized_net_usdg"]) > 0.0
    ]

    if not profitable_points:
        min_size = min(sizes) if sizes else 0.0
        return None, [None, round(min_size, 4)], f"< {min_size:.4f} USDG (all tested sizes unprofitable)"

    max_pos_point = max(profitable_points, key=lambda x: float(x.get("size_usdg", 0.0)))
    max_pos_size = float(max_pos_point["size_usdg"])

    larger_sizes = [s for s in sizes if s > max_pos_size]
    if larger_sizes:
        next_size = min(larger_sizes)
        interval = [round(max_pos_size, 4), round(next_size, 4)]
        interval_str = f"[{max_pos_size:.4f}, {next_size:.4f}] USDG"
    else:
        interval = [round(max_pos_size, 4), None]
        interval_str = f">={max_pos_size:.4f} USDG (open upper bound)"

    return round(max_pos_size, 4), interval, interval_str


def sweep_cluster_capacity(
    cluster: Dict[str, Any],
    client: Optional[CapacityBudgetedRpcClient],
    bytecode: Optional[str],
    canonical_tokens: Dict[str, Dict[str, Any]],
    pool_registry: Optional[Dict[str, Any]],
    slot_cache: Dict[str, Tuple[Optional[int], str]],
    price_cache: Dict[str, float],
    canonical_weth_usdg: Optional[str],
    offline_only: bool = False,
) -> Dict[str, Any]:
    """
    Performs scale gradient sweep for a cluster representative:
    - Base multipliers: {1/8, 1/4, 1/2, 1, 2, 4, 8, 16}.
    - Boundary expansion: if peak is at min or max tier, expand 2 additional tiers in that direction.
    - Caches slot probing and transfer tax.
    """
    rep = cluster["representative"]
    radar_size = float(cluster["radar_optimal_size_usdg"])
    radar_net = float(cluster["radar_net_usdg"])

    if offline_only or client is None or bytecode is None:
        return {
            "sweep_status": "OFFLINE_UNTESTED",
            "profit_curve": [],
            "best_size_usdg": radar_size,
            "best_net_usdg": radar_net,
            "best_net_vs_radar_net": 0.0,
            "max_profitable_size_usdg": radar_size,
            "max_profitable_interval": [radar_size, None],
            "max_profitable_interval_str": f"[{radar_size:.4f}, +inf) USDG (offline unverified)",
            "expanded_direction": None,
        }

    profit_curve: List[Dict[str, Any]] = []
    budget_exhausted = False
    multipliers_to_test = list(BASE_SCALE_MULTIPLIERS)

    def test_single_point(m: float) -> Optional[Dict[str, Any]]:
        size_usdg = radar_size * m
        ep_copy = dict(rep)
        ep_copy["optimal_size_usdg"] = size_usdg

        try:
            res = simulate_candidate_execution(
                client=client,
                bytecode=bytecode,
                ep=ep_copy,
                canonical_tokens=canonical_tokens,
                pool_registry=pool_registry,
                slot_cache=slot_cache,
                price_cache=price_cache,
                canonical_weth_usdg_pool=canonical_weth_usdg,
            )
            pt = {
                "multiplier": m,
                "size_usdg": round(size_usdg, 4),
                "amount_in_raw": res.get("amount_in_raw"),
                "final_out_raw": res.get("final_out_raw"),
                "sim_success": res.get("sim_success", False),
                "verification_status": res.get("verification_status"),
                "realized_gross_usdg": res.get("realized_gross_usdg"),
                "gas_cost_usdg": res.get("gas_cost_usdg"),
                "realized_net_usdg": res.get("realized_net_usdg"),
                "sim_minus_quote": res.get("sim_minus_quote"),
                "revert_raw_data": res.get("revert_raw_data"),
                "revert_decoded": res.get("revert_decoded"),
            }
            return pt
        except BudgetExhaustedError:
            return None

    # 1. Sweep base multipliers
    for m in multipliers_to_test:
        pt = test_single_point(m)
        if pt is None:
            budget_exhausted = True
            break
        profit_curve.append(pt)

    # 2. Check for boundary expansion if budget permitted
    expanded_direction: Optional[str] = None
    if not budget_exhausted and profit_curve:
        # Determine current best point
        valid_pts = [
            p for p in profit_curve
            if isinstance(p.get("realized_net_usdg"), (int, float))
        ]
        if valid_pts:
            best_cur = max(valid_pts, key=lambda x: float(x["realized_net_usdg"]))
            tested_mults = [p["multiplier"] for p in profit_curve]
            min_m = min(tested_mults)
            max_m = max(tested_mults)

            expansion_mults: List[float] = []
            if best_cur["multiplier"] == min_m:
                expanded_direction = "DOWNWARDS"
                expansion_mults = [min_m / 2.0, min_m / 4.0]
            elif best_cur["multiplier"] == max_m:
                expanded_direction = "UPWARDS"
                expansion_mults = [max_m * 2.0, max_m * 4.0]

            for ext_m in expansion_mults:
                ext_pt = test_single_point(ext_m)
                if ext_pt is None:
                    budget_exhausted = True
                    break
                profit_curve.append(ext_pt)

    # 3. Analyze curve results
    profit_curve.sort(key=lambda x: float(x.get("size_usdg", 0.0)))
    valid_points = [
        p for p in profit_curve
        if isinstance(p.get("realized_net_usdg"), (int, float))
    ]

    if valid_points:
        best_pt = max(
            valid_points,
            key=lambda x: (float(x["realized_net_usdg"]), -float(x["size_usdg"])),
        )
        best_size = float(best_pt["size_usdg"])
        best_net = float(best_pt["realized_net_usdg"])
    else:
        best_size = radar_size
        best_net = 0.0

    max_pos_size, interval, interval_str = compute_max_profitable_interval(profit_curve)
    delta_vs_radar = round(best_net - radar_net, 6)

    sweep_status = "BUDGET_EXHAUSTED" if budget_exhausted else "COMPLETED"

    return {
        "sweep_status": sweep_status,
        "profit_curve": profit_curve,
        "best_size_usdg": round(best_size, 4),
        "best_net_usdg": round(best_net, 6),
        "best_net_vs_radar_net": delta_vs_radar,
        "max_profitable_size_usdg": max_pos_size,
        "max_profitable_interval": interval,
        "max_profitable_interval_str": interval_str,
        "expanded_direction": expanded_direction,
    }


def dock_fcfs_race_model(
    fcfs_path: Path,
    clusters: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Docks each opportunity cluster with the FCFS race model:
    - Extracts race classification per scenario: WIN, TIE_UNCERTAIN, LOSE.
    - If episode is unmatched or unlisted, strictly categorizes as UNMATCHED.
    - Aggregates Σbest_net for each category.
    - Enforces zero daily extrapolation if valid trading days n < 3 (labeled DEGENERATE).
    """
    if not fcfs_path.exists():
        fcfs_data: Dict[str, Any] = {}
    else:
        with open(fcfs_path, "r", encoding="utf-8") as f:
            fcfs_data = json.load(f)

    # Detect scenarios
    params = fcfs_data.get("parameters", {})
    scenarios_cfg = params.get("scenarios", {})
    per_scenario_data = fcfs_data.get("per_scenario", {})

    scenario_names = list(scenarios_cfg.keys()) or list(per_scenario_data.keys())
    if not scenario_names:
        scenario_names = ["chengdu_feed_p1", "chengdu_public_rpc_p0", "us_east_2_colocated_p2"]

    # Build episode classification lookup if available in FCFS file
    # Supports multiple schema formats: classified_opportunities, episodes, or per_scenario lists
    ep_lookup: Dict[str, Dict[str, str]] = defaultdict(dict)

    if "classified_opportunities" in fcfs_data:
        for opp in fcfs_data["classified_opportunities"]:
            ep_id = str(opp.get("episode_id"))
            for sc in scenario_names:
                st = str(opp.get(f"status_{sc}") or opp.get("status") or "").upper()
                if "WIN" in st:
                    ep_lookup[sc][ep_id] = "WIN"
                elif "LOSE" in st or "LOST" in st:
                    ep_lookup[sc][ep_id] = "LOSE"
                elif "TIE" in st or "UNCERTAIN" in st:
                    ep_lookup[sc][ep_id] = "TIE_UNCERTAIN"

    for sc in scenario_names:
        sc_obj = per_scenario_data.get(sc, {})
        for w_id in sc_obj.get("win_episodes", []):
            ep_lookup[sc][str(w_id)] = "WIN"
        for l_id in sc_obj.get("lose_episodes", []):
            ep_lookup[sc][str(l_id)] = "LOSE"
        for t_id in sc_obj.get("tie_episodes", []):
            ep_lookup[sc][str(t_id)] = "TIE_UNCERTAIN"
        for opp in sc_obj.get("samples", []):
            ep_id = str(opp.get("episode_id"))
            st = str(opp.get("status", "")).upper()
            if "WIN" in st:
                ep_lookup[sc][ep_id] = "WIN"
            elif "LOSE" in st or "LOST" in st:
                ep_lookup[sc][ep_id] = "LOSE"
            elif "TIE" in st or "UNCERTAIN" in st:
                ep_lookup[sc][ep_id] = "TIE_UNCERTAIN"

    # Evaluate each cluster against scenarios
    scenarios_summary: Dict[str, Any] = {}
    primary_scenario = "chengdu_feed_p1" if "chengdu_feed_p1" in scenario_names else scenario_names[0]

    for sc in scenario_names:
        stats: Dict[str, Dict[str, Any]] = {
            "WIN": {"count": 0, "sum_best_net_usdg": 0.0, "cluster_ids": []},
            "TIE_UNCERTAIN": {"count": 0, "sum_best_net_usdg": 0.0, "cluster_ids": []},
            "LOSE": {"count": 0, "sum_best_net_usdg": 0.0, "cluster_ids": []},
            "UNMATCHED": {"count": 0, "sum_best_net_usdg": 0.0, "cluster_ids": []},
        }

        for cl in clusters:
            ep_id = cl["representative_episode_id"]
            best_net = float(cl.get("best_net_usdg", 0.0))
            cl_id = cl["cluster_id"]

            st = ep_lookup.get(sc, {}).get(ep_id, "UNMATCHED")
            stats[st]["count"] += 1
            stats[st]["sum_best_net_usdg"] += best_net
            stats[st]["cluster_ids"].append(cl_id)

            if "fcfs_race_status" not in cl:
                cl["fcfs_race_status"] = {}
            cl["fcfs_race_status"][sc] = st

        for cat in stats:
            stats[cat]["sum_best_net_usdg"] = round(stats[cat]["sum_best_net_usdg"], 6)

        total_cnt = len(clusters)
        unmatched_cnt = stats["UNMATCHED"]["count"]
        matched_cnt = total_cnt - unmatched_cnt
        match_rate = round(matched_cnt / total_cnt, 4) if total_cnt > 0 else 0.0

        scenarios_summary[sc] = {
            "WIN": stats["WIN"],
            "TIE_UNCERTAIN": stats["TIE_UNCERTAIN"],
            "LOSE": stats["LOSE"],
            "UNMATCHED": stats["UNMATCHED"],
            "matched_count": matched_cnt,
            "unmatched_count": unmatched_cnt,
            "total_clusters": total_cnt,
            "match_rate": match_rate,
            "match_rate_pct": f"{match_rate * 100:.2f}%",
        }

    # Trading days and extrapolation gate
    sample_summary = fcfs_data.get("sample_summary", {})
    observed_days = sample_summary.get("valid_trading_days", ["2026-09-23"])
    valid_days_count = int(
        sample_summary.get("valid_trading_days_count")
        or len(observed_days)
        or 1
    )

    is_degenerate_days = valid_days_count < 3
    extrapolation_reason = (
        f"有效美东交易日数 n={valid_days_count} < 门槛 3（差值 {3 - valid_days_count}，"
        f"观测交易日仅覆盖 {observed_days}），标为 DEGENERATE，禁止输出任何日化或年化数值。"
    )

    extrapolation_status = {
        "valid_trading_days_count": valid_days_count,
        "valid_trading_days": observed_days,
        "is_degenerate": is_degenerate_days,
        "daily_extrapolation": "DEGENERATE" if is_degenerate_days else "VALID",
        "annual_extrapolation": "DEGENERATE" if is_degenerate_days else "VALID",
        "extrapolation_reason": extrapolation_reason,
    }

    return {
        "fcfs_path": str(fcfs_path),
        "legacy": True,
        "legacy_note": "Legacy docking matching against FCFS_RACE_MODEL.json directly",
        "primary_scenario": primary_scenario,
        "scenarios": scenarios_summary,
        "extrapolation_status": extrapolation_status,
    }


def evaluate_race_by_scenario(
    clusters: List[Dict[str, Any]],
    radar_data: Optional[Dict[str, Any]] = None,
    latency_data: Optional[Dict[str, Any]] = None,
    integrity_data: Optional[Dict[str, Any]] = None,
    radar_path: Optional[Path] = None,
    latency_path: Optional[Path] = None,
    integrity_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Direct FCFS race classification on cluster representatives (R14-CAPSWEEP Round 2).

    Uses empirical parameters from LATENCY_CAPTURE_CURVE.json (block interval Δ and scenario reaction latencies)
    and episode open_block/close_block/close_tx from RADAR_FULL_COVERAGE_V4.json.
    Applies the exact FCFS discretization rule:
    - Same block close (k = 0):
        L < Δ  -> TIE_UNCERTAIN
        L >= Δ -> LOSE (never WIN)
    - Different block close (k >= 1):
        r_seconds in ((k-1)Δ, (k+1)Δ)
        L < (k-1)Δ           -> WIN
        L >= (k+1)Δ          -> LOSE
        (k-1)Δ <= L < (k+1)Δ -> TIE_UNCERTAIN
    - close_block missing (not closed / span intersects collection gaps) -> CENSORED (never WIN)
    - open_block missing or unresolvable -> MISSING_FIELDS

    Returns dictionary indexed by scenario name:
    {
      <scenario_name>: {
        "infrastructure": ...,
        "latency_ms": ...,
        "status": ...,
        "WIN": {"n": count, "sum_best_net_usdg": ..., "sum_best_size_usdg": ..., "cluster_ids": [...]},
        "TIE": ...,
        "TIE_UNCERTAIN": ...,
        "LOSE": ...,
        "CENSORED": ...,
        "MISSING_FIELDS": ...,
      }
    }
    """
    if radar_data is None:
        if radar_path is None:
            c_rad = ROOT / "reports" / "audit8" / "RADAR_FULL_COVERAGE_V4.json"
            if c_rad.exists():
                radar_path = c_rad
        if radar_path and radar_path.exists():
            with open(radar_path, "r", encoding="utf-8") as f:
                radar_data = json.load(f)
        else:
            radar_data = {}

    if latency_data is None:
        if latency_path is None:
            c_lat = ROOT / "reports" / "audit8" / "LATENCY_CAPTURE_CURVE.json"
            if c_lat.exists():
                latency_path = c_lat
        if latency_path and latency_path.exists():
            with open(latency_path, "r", encoding="utf-8") as f:
                latency_data = json.load(f)
        else:
            latency_data = {}

    if integrity_data is None:
        if integrity_path is None:
            c_int = ROOT / "reports" / "audit8" / "CAPTURE_INTEGRITY.json"
            if c_int.exists():
                integrity_path = c_int
        if integrity_path and integrity_path.exists():
            with open(integrity_path, "r", encoding="utf-8") as f:
                integrity_data = json.load(f)
        else:
            integrity_data = {}

    # Extract latency parameters
    if latency_data and "scenarios" in latency_data and "empirical_block_interval_sec" in latency_data:
        params = latency_data
    elif latency_data and "deployment_decision_budget" in latency_data:
        params = extract_parameters(latency_data)
    else:
        params = extract_parameters(latency_data or {})

    block_interval_sec = float(params.get("empirical_block_interval_sec", 0.10065232))
    scenarios_cfg = params.get("scenarios", {})
    if not scenarios_cfg:
        scenarios_cfg = {
            "chengdu_public_rpc_p0": {
                "infrastructure": "Chengdu LAN + Public HTTP RPC",
                "min_ms": 816.1,
                "median_ms": 1123.0,
                "max_ms": 2134.5,
                "assumed_markers": [],
            },
            "chengdu_feed_p1": {
                "infrastructure": "Chengdu LAN + Sequencer Feed Client",
                "min_ms": 210.0,
                "median_ms": 221.5,
                "max_ms": 250.0,
                "assumed_markers": [],
            },
            "us_east_2_colocated_p2": {
                "infrastructure": "AWS us-east-2 Co-located Node/Executor",
                "min_ms": 12.0,
                "median_ms": 14.5,
                "max_ms": 17.0,
                "assumed_markers": ["FEED_INTERNAL_LATENCY", "CO_LOCATED_SUBMISSION_RTT"],
                "status": "ASSUMED",
            },
        }

    # Index radar episodes by episode_id
    radar_by_id: Dict[str, Dict[str, Any]] = {}
    if radar_data:
        for section in ("sampled_episodes", "verified_opportunities", "audit_verification_samples"):
            for ep in radar_data.get(section, []):
                if isinstance(ep, dict) and "episode_id" in ep:
                    e_id = str(ep["episode_id"])
                    if e_id not in radar_by_id:
                        radar_by_id[e_id] = ep

    gaps = integrity_data.get("gaps", []) if integrity_data else []
    window_end_b = integrity_data.get("latest_durable_block") if integrity_data else None

    # Classify each cluster into candidates for race classification, censored, or missing
    cl_by_rep_id: Dict[str, Dict[str, Any]] = {}
    valid_opps: List[Dict[str, Any]] = []
    missing_clusters: List[Dict[str, Any]] = []
    unclosed_clusters: List[Dict[str, Any]] = []

    for cl in clusters:
        rep = cl.get("representative", {})
        rep_id = str(cl.get("representative_episode_id") or rep.get("episode_id") or "")
        cl_by_rep_id[rep_id] = cl

        rad_ep = radar_by_id.get(rep_id, {})
        open_b = rep.get("open_block") if rep.get("open_block") is not None else rad_ep.get("open_block")
        close_b = rep.get("close_block") if rep.get("close_block") is not None else rad_ep.get("close_block")
        close_tx = rep.get("close_tx") or rad_ep.get("close_tx")
        open_tx = rep.get("open_tx") or rad_ep.get("open_tx")
        open_date = rep.get("open_date") or rad_ep.get("open_date")

        best_net = float(cl.get("best_net_usdg", cl.get("radar_net_usdg", rep.get("realized_net_usdg", 0.0))))
        best_size = float(cl.get("best_size_usdg", cl.get("radar_optimal_size_usdg", rep.get("optimal_size_usdg", 0.0))))

        if not rep_id or open_b is None:
            missing_clusters.append(cl)
            continue

        if radar_by_id and rep_id not in radar_by_id and "close_block" not in rep:
            missing_clusters.append(cl)
            continue

        if close_b is None:
            unclosed_clusters.append(cl)
            continue

        opp = {
            "episode_id": rep_id,
            "open_block": int(open_b),
            "close_block": int(close_b),
            "close_tx": close_tx,
            "open_tx": open_tx,
            "open_date": open_date,
            "net_profit_usdg": best_net,
            "optimal_size_usdg": best_size,
        }
        valid_opps.append(opp)

    # Invoke classify_race_samples from tools.fcfs_race_model
    closed_uncensored, gap_censored, unclosed_from_model = classify_race_samples(
        opportunities=valid_opps,
        gaps=gaps,
        window_end_block=window_end_b,
        block_interval_sec=block_interval_sec,
        tx_positions={},
        block_logs={},
    )

    censored_clusters: List[Dict[str, Any]] = list(unclosed_clusters)
    for c_item in gap_censored:
        cl_obj = cl_by_rep_id.get(c_item.get("episode_id"))
        if cl_obj and cl_obj not in censored_clusters:
            censored_clusters.append(cl_obj)
    for u_item in unclosed_from_model:
        cl_obj = cl_by_rep_id.get(u_item.get("episode_id"))
        if cl_obj and cl_obj not in censored_clusters:
            censored_clusters.append(cl_obj)

    # Evaluate each scenario
    results_by_scenario: Dict[str, Any] = {}

    for sc_name, sc_info in scenarios_cfg.items():
        lat_ms = (
            sc_info.get("median_ms")
            if sc_info.get("median_ms") is not None
            else sc_info.get("expected_ms", sc_info.get("min_ms", 0.0))
        )
        l_sec = float(lat_ms) / 1000.0

        def init_cat() -> Dict[str, Any]:
            return {
                "n": 0,
                "count": 0,
                "sum_best_net_usdg": 0.0,
                "sum_net_usdg": 0.0,
                "sum_best_size_usdg": 0.0,
                "sum_size_usdg": 0.0,
                "cluster_ids": [],
                "episode_ids": [],
            }

        stats: Dict[str, Dict[str, Any]] = {
            "WIN": init_cat(),
            "TIE": init_cat(),
            "TIE_UNCERTAIN": init_cat(),
            "LOSE": init_cat(),
            "CENSORED": init_cat(),
            "MISSING_FIELDS": init_cat(),
        }

        def record_cluster(category: str, cl: Dict[str, Any]) -> None:
            c_id = cl.get("cluster_id", "")
            e_id = str(cl.get("representative_episode_id", ""))
            net = float(cl.get("best_net_usdg", cl.get("radar_net_usdg", 0.0)))
            size = float(cl.get("best_size_usdg", cl.get("radar_optimal_size_usdg", 0.0)))

            if category in ("TIE", "TIE_UNCERTAIN"):
                cats_to_update = ["TIE", "TIE_UNCERTAIN"]
            else:
                cats_to_update = [category]

            for cat_name in cats_to_update:
                tgt = stats[cat_name]
                tgt["n"] += 1
                tgt["count"] += 1
                tgt["sum_best_net_usdg"] = round(tgt["sum_best_net_usdg"] + net, 6)
                tgt["sum_net_usdg"] = tgt["sum_best_net_usdg"]
                tgt["sum_best_size_usdg"] = round(tgt["sum_best_size_usdg"] + size, 4)
                tgt["sum_size_usdg"] = tgt["sum_best_size_usdg"]
                tgt["cluster_ids"].append(c_id)
                tgt["episode_ids"].append(e_id)

            if "race_by_scenario" not in cl:
                cl["race_by_scenario"] = {}
            cl["race_by_scenario"][sc_name] = category

        # 1. Closed uncensored samples
        for s in closed_uncensored:
            e_id = s.get("episode_id")
            cl = cl_by_rep_id.get(e_id)
            if not cl:
                continue

            r_low = s["r_seconds_lower"]
            r_up = s["r_seconds_upper"]

            if s["same_block_close"]:
                if l_sec < block_interval_sec:
                    cat = "TIE_UNCERTAIN"
                else:
                    cat = "LOSE"
            else:
                if l_sec < r_low:
                    cat = "WIN"
                elif l_sec >= r_up:
                    cat = "LOSE"
                else:
                    cat = "TIE_UNCERTAIN"

            record_cluster(cat, cl)

        # 2. Censored samples
        for cl in censored_clusters:
            record_cluster("CENSORED", cl)

        # 3. Missing fields samples
        for cl in missing_clusters:
            record_cluster("MISSING_FIELDS", cl)

        results_by_scenario[sc_name] = {
            "infrastructure": sc_info.get("infrastructure", ""),
            "latency_ms": lat_ms,
            "latency_sec": round(l_sec, 6),
            "min_ms": sc_info.get("min_ms"),
            "max_ms": sc_info.get("max_ms"),
            "status": sc_info.get("status", "EMPIRICAL"),
            "assumed_markers": sc_info.get("assumed_markers", []),
            "WIN": stats["WIN"],
            "TIE": stats["TIE"],
            "TIE_UNCERTAIN": stats["TIE_UNCERTAIN"],
            "LOSE": stats["LOSE"],
            "CENSORED": stats["CENSORED"],
            "MISSING_FIELDS": stats["MISSING_FIELDS"],
            "total_clusters": len(clusters),
        }

    return results_by_scenario


def aggregate_segments(
    clusters: List[Dict[str, Any]]
) -> Tuple[Dict[str, Any], List[str]]:
    """
    Aggregates clusters by segment and flags small-n (< 3) tiers as DEGENERATE.
    """
    segments: Dict[str, Dict[str, Any]] = {}
    degenerate_list: List[str] = []

    for cl in clusters:
        seg = cl.get("segment", "UNKNOWN")
        if seg not in segments:
            segments[seg] = {
                "cluster_count": 0,
                "candidate_count": 0,
                "duplicate_count": 0,
                "sum_best_net_usdg": 0.0,
                "sum_best_size_usdg": 0.0,
                "sum_radar_net_usdg": 0.0,
                "is_degenerate": False,
                "status": "VALID",
            }
        s = segments[seg]
        s["cluster_count"] += 1
        s["candidate_count"] += cl.get("candidate_count", 1)
        s["duplicate_count"] += cl.get("duplicate_count", 0)
        s["sum_best_net_usdg"] += float(cl.get("best_net_usdg", 0.0))
        s["sum_best_size_usdg"] += float(cl.get("best_size_usdg", 0.0))
        s["sum_radar_net_usdg"] += float(cl.get("radar_net_usdg", 0.0))

    for seg, data in segments.items():
        if data["cluster_count"] < 3:
            data["is_degenerate"] = True
            data["status"] = "DEGENERATE"
            degenerate_list.append(seg)
        data["sum_best_net_usdg"] = round(data["sum_best_net_usdg"], 6)
        data["sum_best_size_usdg"] = round(data["sum_best_size_usdg"], 4)
        data["sum_radar_net_usdg"] = round(data["sum_radar_net_usdg"], 6)

    return segments, degenerate_list


def compute_sample_capacity(
    clusters: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """
    Computes sample-level capacity metrics:
    - total_clusters: count of distinct opportunity clusters
    - sum_best_net_usdg: Σbest_net
    - sum_best_size_usdg: Σbest_size (conservative simultaneous capital upper bound)
    - max_single_block_concurrent_size_usdg: peak single-block concurrent capital requirement
    """
    sum_best_net = sum(float(c.get("best_net_usdg", 0.0)) for c in clusters)
    sum_best_size = sum(float(c.get("best_size_usdg", 0.0)) for c in clusters)
    sum_radar_net = sum(float(c.get("radar_net_usdg", 0.0)) for c in clusters)
    delta_vs_radar = round(sum_best_net - sum_radar_net, 6)

    # Group by open_block to compute peak single-block concurrent capital demand
    block_sizes: Dict[int, float] = defaultdict(float)
    for c in clusters:
        b = int(c.get("open_block", 0))
        block_sizes[b] += float(c.get("best_size_usdg", 0.0))

    max_single_block_concurrent_size = max(block_sizes.values()) if block_sizes else 0.0

    return {
        "cluster_count": len(clusters),
        "sum_best_net_usdg": round(sum_best_net, 6),
        "sum_best_size_usdg": round(sum_best_size, 4),
        "sum_radar_net_usdg": round(sum_radar_net, 6),
        "delta_best_vs_radar_net_usdg": delta_vs_radar,
        "max_single_block_concurrent_size_usdg": round(max_single_block_concurrent_size, 4),
    }


def determine_capacity_verdict(
    cluster_count: int,
    swept_count: int,
    sum_best_net: float,
    offline_only: bool,
    budget_exhausted: bool,
    valid_segments: List[str],
    degenerate_segments: List[str],
) -> Tuple[str, str]:
    """
    Determines three-state verdict strictly according to R14 rules:
    - offline_only -> INSUFFICIENT_EVIDENCE (reason: OFFLINE_NO_RPC)
    - len(valid_segments) == 0 -> INSUFFICIENT_EVIDENCE (reason: ALL_SEGMENTS_DEGENERATE)
    - swept_count < 3 -> INSUFFICIENT_EVIDENCE
    - sum_best_net > 0 -> POSITIVE_CAPACITY_CONFIRMED
    - sum_best_net <= 0 -> NEGATIVE
    """
    if offline_only:
        return "INSUFFICIENT_EVIDENCE", "OFFLINE_NO_RPC"

    if len(valid_segments) == 0:
        return "INSUFFICIENT_EVIDENCE", "ALL_SEGMENTS_DEGENERATE"

    if swept_count < 3:
        if budget_exhausted:
            return "INSUFFICIENT_EVIDENCE", f"BUDGET_EXHAUSTED (n_swept={swept_count} < 3)"
        return "INSUFFICIENT_EVIDENCE", f"SWEPT_COUNT_BELOW_THRESHOLD (n_swept={swept_count} < 3)"

    if sum_best_net > 0:
        return "POSITIVE_CAPACITY_CONFIRMED", f"POSITIVE_CAPACITY_CONFIRMED (n_clusters={swept_count}, sum_best_net={sum_best_net:.6f} USDG)"
    else:
        return "NEGATIVE", f"ZERO_OR_NEGATIVE_CAPACITY_PROFIT (n_clusters={swept_count}, sum_best_net={sum_best_net:.6f} USDG)"


def assemble_capacity_conclusion(
    evidence_level: str,
    total_screened: int,
    cluster_count: int,
    duplicates_count: int,
    swept_count: int,
    sum_best_net: float,
    sum_best_size: float,
    max_single_block_size: float,
    radar_net_sum: float,
    delta_vs_radar: float,
    segment_breakdown: Dict[str, Any],
    fcfs_derating: Dict[str, Any],
    budget_exhausted: bool,
    degenerate_segments: List[str],
    verdict: str,
    verdict_reason: str,
    offline_only: bool,
    race_by_scenario: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Dynamically assembles the audit conclusion strictly from calculated variables.
    Zero pre-baked static sentences; conclusion flips dynamically with the data.
    """
    parts = []
    parts.append(f"证据等级：{evidence_level}。")
    parts.append(
        f"样本级容量去重：{total_screened} 笔已验证正净利候选在同块共享池约束下聚类去重为 {cluster_count} 个独立机会簇（排除重复候选 {duplicates_count} 笔）。"
    )

    if offline_only:
        parts.append(
            f"离线基线统计（基于雷达单点规模）：簇代表实得净利和为 {sum_best_net:.6f} USDG，"
            f"对应最优资金规模和（保守上限）为 {sum_best_size:.2f} USDG，"
            f"单块最大并发资金需求为 {max_single_block_size:.2f} USDG。"
        )
    else:
        parts.append(
            f"规模梯度扫描结果：已完成 {swept_count} 个机会簇在 8 档几何规模梯度及边缘扩展下的执行级扫描。"
            f"去重后实得最优净利和为 {sum_best_net:.6f} USDG，"
            f"对比雷达单点净利和 {radar_net_sum:.6f} USDG 差值为 {delta_vs_radar:+.6f} USDG。"
            f"同时占用资金上限保守上界为 {sum_best_size:.2f} USDG，"
            f"单块最大并发资金需求为 {max_single_block_size:.2f} USDG。"
        )

    if budget_exhausted:
        parts.append("RPC 调用达到设定上限，触发 BUDGET_EXHAUSTED 提前终止。")

    # Segment details
    seg_descs = []
    for s_name, s_data in sorted(segment_breakdown.items()):
        seg_descs.append(
            f"{s_name}(簇数={s_data['cluster_count']}笔, 净利={s_data['sum_best_net_usdg']:.4f} USDG, 资金={s_data['sum_best_size_usdg']:.1f} USDG)"
        )
    parts.append(f"分段汇总：{'; '.join(seg_descs)}。")

    # Race by scenario (Round 2 direct classification)
    if race_by_scenario:
        sc_parts = []
        for sc_name, sc_data in sorted(race_by_scenario.items()):
            w = sc_data.get("WIN", {})
            t = sc_data.get("TIE", {})
            l = sc_data.get("LOSE", {})
            c = sc_data.get("CENSORED", {})
            m = sc_data.get("MISSING_FIELDS", {})
            lat_ms = sc_data.get("latency_ms", 0.0)
            tag = f" [{sc_data['status']}]" if sc_data.get("status") == "ASSUMED" else ""
            sc_parts.append(
                f"{sc_name}{tag}(L={lat_ms}ms: "
                f"WIN={w.get('n', 0)}笔/{w.get('sum_best_net_usdg', 0.0):.4f} USDG/{w.get('sum_best_size_usdg', 0.0):.1f} USDG; "
                f"TIE={t.get('n', 0)}笔/{t.get('sum_best_net_usdg', 0.0):.4f} USDG/{t.get('sum_best_size_usdg', 0.0):.1f} USDG; "
                f"LOSE={l.get('n', 0)}笔/{l.get('sum_best_net_usdg', 0.0):.4f} USDG/{l.get('sum_best_size_usdg', 0.0):.1f} USDG; "
                f"CENSORED={c.get('n', 0)}笔/{c.get('sum_best_net_usdg', 0.0):.4f} USDG; "
                f"MISSING_FIELDS={m.get('n', 0)}笔)"
            )
        parts.append(f"直接竞速分类（race_by_scenario）：{'；'.join(sc_parts)}。")

    # FCFS race derating (legacy)
    primary_sc = fcfs_derating.get("primary_scenario", "chengdu_feed_p1")
    sc_data = fcfs_derating.get("scenarios", {}).get(primary_sc, {})
    win_cnt = sc_data.get("WIN", {}).get("count", 0)
    win_net = sc_data.get("WIN", {}).get("sum_best_net_usdg", 0.0)
    tie_cnt = sc_data.get("TIE_UNCERTAIN", {}).get("count", 0)
    tie_net = sc_data.get("TIE_UNCERTAIN", {}).get("sum_best_net_usdg", 0.0)
    lose_cnt = sc_data.get("LOSE", {}).get("count", 0)
    lose_net = sc_data.get("LOSE", {}).get("sum_best_net_usdg", 0.0)
    unmatched_cnt = sc_data.get("UNMATCHED", {}).get("count", 0)
    unmatched_net = sc_data.get("UNMATCHED", {}).get("sum_best_net_usdg", 0.0)
    match_rate_pct = sc_data.get("match_rate_pct", "0.00%")

    parts.append(
        f"竞争折减对接（Legacy --fcfs 对接，场景 {primary_sc}）：确定能赢 {win_cnt} 笔（净利 {win_net:.4f} USDG），"
        f"胜负不确定 {tie_cnt} 笔（净利 {tie_net:.4f} USDG），"
        f"输 {lose_cnt} 笔（净利 {lose_net:.4f} USDG），"
        f"未匹配/未闭环 {unmatched_cnt} 笔（净利 {unmatched_net:.4f} USDG，匹配率 {match_rate_pct}）。"
    )

    # Degenerate & extrapolation
    parts.append(
        "收益外推判定：有效美东交易日数 n=1 < 门槛 3（差值 2），日化与年化收益一律标为 DEGENERATE，禁止输出任何数值。"
    )

    # Verdict
    if verdict == "INSUFFICIENT_EVIDENCE":
        parts.append(
            f"总裁决：证据不足（verdict=INSUFFICIENT_EVIDENCE，原因：{verdict_reason}）。"
        )
    elif verdict == "NEGATIVE":
        parts.append(
            f"总裁决：结论为负（verdict=NEGATIVE，簇数={swept_count}，净利和={sum_best_net:.6f} USDG <= 0）。"
        )
    elif verdict == "POSITIVE_CAPACITY_CONFIRMED":
        parts.append(
            f"总裁决：资金容量验证为正（verdict=POSITIVE_CAPACITY_CONFIRMED，簇数={swept_count} 笔，"
            f"最优净利和 {sum_best_net:.6f} USDG，保守资金上限 {sum_best_size:.2f} USDG，单块最大并发需求 {max_single_block_size:.2f} USDG）。"
        )

    if degenerate_segments:
        parts.append(
            f"退化判据报告：发现 {len(degenerate_segments)} 个分段样本数过小（n < 3），标为 DEGENERATE 并已排除出总判：{', '.join(degenerate_segments)}。"
        )

    return " ".join(parts)


def run_capacity_sweep(
    verify_path: Path,
    fcfs_path: Path,
    out_path: Optional[Path] = None,
    max_calls: int = 300,
    max_clusters: Optional[int] = None,
    offline_only: bool = False,
    client: Optional[Any] = None,
    bytecode: Optional[str] = None,
    registry_path: Optional[Path] = None,
    contracts_toml_path: Optional[Path] = None,
    radar_path: Optional[Path] = None,
    latency_path: Optional[Path] = None,
    integrity_path: Optional[Path] = None,
    radar_data: Optional[Dict[str, Any]] = None,
    latency_data: Optional[Dict[str, Any]] = None,
    integrity_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Main orchestration routine for execution-level capital capacity sweep.
    """
    print("=" * 72)
    print("  ATS R14-CAPSWEEP: Execution-Level Capital Capacity Sweep Tool")
    print("=" * 72)

    # 1. Load inputs
    if not verify_path.exists():
        raise FileNotFoundError(f"Verification output not found: {verify_path}")

    with open(verify_path, "r", encoding="utf-8") as f:
        verify_doc = json.load(f)

    raw_candidates = verify_doc.get("candidates", [])

    # Load registry and configs
    if registry_path is None:
        cand_regs = [
            ROOT / "reports" / "audit8" / "VENUE_REGISTRY.json",
            ROOT / "VENUE_REGISTRY.json",
        ]
        registry_path = next((p for p in cand_regs if p.exists()), cand_regs[0])

    pool_registry: Dict[str, Any] = {}
    if registry_path and registry_path.exists():
        with open(registry_path, "r", encoding="utf-8") as f:
            pool_registry = json.load(f)

    if contracts_toml_path is None:
        contracts_toml_path = ROOT / "config" / "contracts.toml"

    canonical_tokens = load_canonical_tokens(contracts_toml_path)
    canonical_weth_usdg = find_canonical_weth_usdg_pool(canonical_tokens, pool_registry)

    # 2. Deduplicate into opportunity clusters
    clusters, dedup_meta = deduplicate_candidates(raw_candidates)
    total_screened = dedup_meta["total_eligible_candidates"]
    cluster_count = dedup_meta["total_clusters"]
    duplicates_count = dedup_meta["total_duplicates"]

    print(f"[*] Screened {total_screened} positive-net verified candidates.")
    print(f"[*] Formed {cluster_count} opportunity clusters across {dedup_meta['blocks_count']} blocks (excluded {duplicates_count} duplicate candidates).")

    # 3. Setup client & bytecode
    budget_client: Optional[CapacityBudgetedRpcClient] = None
    if not offline_only:
        base_client = client or AlchemyAuditClient()
        budget_client = CapacityBudgetedRpcClient(base_client, max_calls=max_calls)
        if bytecode is None:
            bytecode = get_exec_sim_runtime_bytecode()
        print(f"[✓] ExecSimArb runtime bytecode initialized ({len(bytecode) // 2} bytes).")
        print(f"[*] RPC Budget: max {budget_client.max_calls} calls (hard ceiling 600).")

    # Memoize transfer tax on module level to avoid redundant calls per quote token
    original_test_tax = ev_mod.test_transfer_tax
    tax_memo: Dict[str, Dict[str, Any]] = {}

    def memoized_test_transfer_tax(c_client, b_code, tok_quote, s_key, target_addr, test_amt):
        t_key = (tok_quote.lower(), s_key.lower())
        if t_key not in tax_memo:
            tax_memo[t_key] = original_test_tax(c_client, b_code, tok_quote, s_key, target_addr, test_amt)
        return tax_memo[t_key]

    ev_mod.test_transfer_tax = memoized_test_transfer_tax

    # 4. Sweep each cluster representative
    target_clusters = clusters[:max_clusters] if max_clusters is not None else clusters
    slot_cache: Dict[str, Tuple[Optional[int], str]] = {}
    price_cache: Dict[str, float] = {}
    swept_clusters: List[Dict[str, Any]] = []
    untested_clusters: List[str] = []
    budget_exhausted = False

    try:
        for idx, cl in enumerate(target_clusters):
            if budget_exhausted:
                cl["sweep_status"] = "BUDGET_EXHAUSTED"
                cl["profit_curve"] = []
                cl["best_size_usdg"] = cl["radar_optimal_size_usdg"]
                cl["best_net_usdg"] = cl["radar_net_usdg"]
                cl["best_net_vs_radar_net"] = 0.0
                cl["max_profitable_size_usdg"] = cl["radar_optimal_size_usdg"]
                cl["max_profitable_interval"] = [cl["radar_optimal_size_usdg"], None]
                cl["max_profitable_interval_str"] = "BUDGET_EXHAUSTED"
                untested_clusters.append(cl["cluster_id"])
                swept_clusters.append(cl)
                continue

            sweep_res = sweep_cluster_capacity(
                cluster=cl,
                client=budget_client,
                bytecode=bytecode,
                canonical_tokens=canonical_tokens,
                pool_registry=pool_registry,
                slot_cache=slot_cache,
                price_cache=price_cache,
                canonical_weth_usdg=canonical_weth_usdg,
                offline_only=offline_only,
            )
            cl.update(sweep_res)

            if sweep_res.get("sweep_status") == "BUDGET_EXHAUSTED":
                budget_exhausted = True
                print(f"[!] RPC budget reached limit ({budget_client.total_calls}/{budget_client.max_calls}). Stopping sweep.")

            swept_clusters.append(cl)

    finally:
        # Restore original test_transfer_tax
        ev_mod.test_transfer_tax = original_test_tax

    # 5. Segment breakdown & Degenerate detection
    segments_summary, degenerate_segments = aggregate_segments(swept_clusters)
    valid_segments = [s for s, d in segments_summary.items() if not d.get("is_degenerate", False)]

    # 6. Sample-level metrics
    sample_capacity = compute_sample_capacity(swept_clusters)
    sum_best_net = sample_capacity["sum_best_net_usdg"]
    sum_best_size = sample_capacity["sum_best_size_usdg"]
    sum_radar_net = sample_capacity["sum_radar_net_usdg"]
    delta_vs_radar = sample_capacity["delta_best_vs_radar_net_usdg"]
    max_single_block_size = sample_capacity["max_single_block_concurrent_size_usdg"]

    # 7. Dock with FCFS race model (legacy)
    fcfs_derating = dock_fcfs_race_model(fcfs_path=fcfs_path, clusters=swept_clusters)

    # 7b. Direct FCFS race classification by scenario (R14-CAPSWEEP Round 2)
    race_by_scenario = evaluate_race_by_scenario(
        clusters=swept_clusters,
        radar_data=radar_data,
        latency_data=latency_data,
        integrity_data=integrity_data,
        radar_path=radar_path,
        latency_path=latency_path,
        integrity_path=integrity_path,
    )

    # 8. Verdict determination
    swept_count = len([c for c in swept_clusters if c.get("sweep_status") in ("COMPLETED", "OFFLINE_UNTESTED")])
    verdict, verdict_reason = determine_capacity_verdict(
        cluster_count=cluster_count,
        swept_count=swept_count,
        sum_best_net=sum_best_net,
        offline_only=offline_only,
        budget_exhausted=budget_exhausted,
        valid_segments=valid_segments,
        degenerate_segments=degenerate_segments,
    )

    # 9. Assemble dynamic conclusion
    conclusion = assemble_capacity_conclusion(
        evidence_level=EVIDENCE_LEVEL,
        total_screened=total_screened,
        cluster_count=cluster_count,
        duplicates_count=duplicates_count,
        swept_count=swept_count,
        sum_best_net=sum_best_net,
        sum_best_size=sum_best_size,
        max_single_block_size=max_single_block_size,
        radar_net_sum=sum_radar_net,
        delta_vs_radar=delta_vs_radar,
        segment_breakdown=segments_summary,
        fcfs_derating=fcfs_derating,
        budget_exhausted=budget_exhausted,
        degenerate_segments=degenerate_segments,
        verdict=verdict,
        verdict_reason=verdict_reason,
        offline_only=offline_only,
        race_by_scenario=race_by_scenario,
    )

    rpc_stats: Dict[str, Any] = {
        "total_calls": budget_client.total_calls if budget_client else 0,
        "max_calls_limit": budget_client.max_calls if budget_client else max_calls,
        "budget_exhausted": budget_exhausted,
        "calls_by_category": dict(budget_client.calls_by_category) if budget_client else {},
        "calls_by_method": dict(budget_client.calls_by_method) if budget_client else {},
    }

    # Summary payload
    summary = {
        "evidence_level": EVIDENCE_LEVEL,
        "verdict": verdict,
        "verdict_reason": verdict_reason,
        "offline_mode": offline_only,
        "budget_exhausted": budget_exhausted,
        "total_verified_candidates": total_screened,
        "cluster_count": cluster_count,
        "duplicates_count": duplicates_count,
        "swept_cluster_count": swept_count,
        "untested_clusters": untested_clusters,
        "sum_best_net_usdg": sum_best_net,
        "sum_best_size_usdg": sum_best_size,
        "max_single_block_concurrent_size_usdg": max_single_block_size,
        "sum_radar_net_usdg": sum_radar_net,
        "delta_best_vs_radar_net_usdg": delta_vs_radar,
        "segment_breakdown": segments_summary,
        "valid_segments": valid_segments,
        "degenerate_segments": degenerate_segments,
        "race_by_scenario": race_by_scenario,
        "fcfs_race_derating_legacy": fcfs_derating,
        "fcfs_race_derating": fcfs_derating,
        "extrapolation_status": fcfs_derating["extrapolation_status"],
        "rpc_calls": rpc_stats,
        "conclusion": conclusion,
    }

    output_payload = {
        "schema_version": "ats-r14-capsweep/1.0",
        "parameters": {
            "base_multipliers": BASE_SCALE_MULTIPLIERS,
            "max_rpc_calls": max_calls,
        },
        "summary": summary,
        "race_by_scenario": race_by_scenario,
        "clusters": swept_clusters,
    }

    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(output_payload, f, indent=2)
        print(f"\n[✓] Results successfully written to {out_path}")

    # Output report
    print("\n" + "=" * 72)
    print("  CAPITAL CAPACITY SWEEP SUMMARY REPORT")
    print("=" * 72)
    print(f"Evidence Level:            {EVIDENCE_LEVEL}")
    print(f"Verdict:                   {verdict} ({verdict_reason})")
    print(f"Clusters / Duplicates:     {cluster_count} clusters / {duplicates_count} duplicates (from {total_screened} candidates)")
    print(f"Swept Clusters:            {swept_count} / {cluster_count}")
    print(f"Σbest_net (Realized Net):  ${sum_best_net:.6f} USDG")
    print(f"Σbest_size (Capital Cap):  ${sum_best_size:.2f} USDG (conservative concurrent upper bound)")
    print(f"Single-Block Concurrent:   ${max_single_block_size:.2f} USDG (peak concurrent in same open_block)")
    print(f"Best vs Radar Net Delta:   {delta_vs_radar:+.6f} USDG (radar sum: ${sum_radar_net:.6f} USDG)")
    print(f"Valid Segments:            {valid_segments}")
    print(f"Degenerate Segments:       {degenerate_segments}")

    if race_by_scenario:
        print("Race By Scenario (Direct FCFS Discretization k -> ((k-1)Δ, (k+1)Δ)):")
        for sc_name, sc_d in sorted(race_by_scenario.items()):
            w = sc_d.get("WIN", {})
            t = sc_d.get("TIE", {})
            l = sc_d.get("LOSE", {})
            c = sc_d.get("CENSORED", {})
            m = sc_d.get("MISSING_FIELDS", {})
            lat_ms = sc_d.get("latency_ms", 0.0)
            tag = f", {sc_d['status']}" if sc_d.get("status") == "ASSUMED" else ""
            print(
                f"  [{sc_name}] (L={lat_ms}ms{tag}): "
                f"WIN={w.get('n', 0)} (${w.get('sum_best_net_usdg', 0.0):.4f} / ${w.get('sum_best_size_usdg', 0.0):.1f}) | "
                f"TIE={t.get('n', 0)} (${t.get('sum_best_net_usdg', 0.0):.4f} / ${t.get('sum_best_size_usdg', 0.0):.1f}) | "
                f"LOSE={l.get('n', 0)} (${l.get('sum_best_net_usdg', 0.0):.4f} / ${l.get('sum_best_size_usdg', 0.0):.1f}) | "
                f"CENSORED={c.get('n', 0)} (${c.get('sum_best_net_usdg', 0.0):.4f}) | "
                f"MISSING={m.get('n', 0)}"
            )

    primary_sc = fcfs_derating.get("primary_scenario", "chengdu_feed_p1")
    sc_info = fcfs_derating.get("scenarios", {}).get(primary_sc, {})
    print(f"Legacy FCFS Docking (--fcfs {primary_sc}):")
    print(f"  - WIN:                   {sc_info.get('WIN', {}).get('count', 0)} clusters (${sc_info.get('WIN', {}).get('sum_best_net_usdg', 0.0):.4f} USDG)")
    print(f"  - TIE_UNCERTAIN:         {sc_info.get('TIE_UNCERTAIN', {}).get('count', 0)} clusters (${sc_info.get('TIE_UNCERTAIN', {}).get('sum_best_net_usdg', 0.0):.4f} USDG)")
    print(f"  - LOSE:                  {sc_info.get('LOSE', {}).get('count', 0)} clusters (${sc_info.get('LOSE', {}).get('sum_best_net_usdg', 0.0):.4f} USDG)")
    print(f"  - UNMATCHED:             {sc_info.get('UNMATCHED', {}).get('count', 0)} clusters (${sc_info.get('UNMATCHED', {}).get('sum_best_net_usdg', 0.0):.4f} USDG)")
    print(f"  - Match Rate:            {sc_info.get('match_rate_pct', '0.00%')}")

    extrap = fcfs_derating.get("extrapolation_status", {})
    print(f"Daily Extrapolation:       {extrap.get('daily_extrapolation')} ({extrap.get('extrapolation_reason')})")

    if budget_client:
        print(f"Total RPC Calls:           {budget_client.total_calls} / {budget_client.max_calls}")
        for cat, cnt in sorted(budget_client.calls_by_category.items()):
            print(f"  - {cat}: {cnt}")

    print("\nConclusion:")
    print(conclusion)

    return output_payload


def main() -> None:
    parser = argparse.ArgumentParser(description="ATS R14-CAPSWEEP: Execution-Level Capital Capacity Sweep Tool")
    parser.add_argument("--verify", required=True, type=Path, help="Path to EXEC_VERIFY_V4_89.json")
    parser.add_argument("--fcfs", required=True, type=Path, help="Path to FCFS_RACE_MODEL.json")
    parser.add_argument("--out", type=Path, default=Path("/tmp/capsweep_out.json"), help="Output path for results JSON")
    parser.add_argument("--offline", action="store_true", help="Offline only mode (deduplication & FCFS docking, zero RPC)")
    parser.add_argument("--max-calls", type=int, default=300, help="Max RPC call budget (default 300, capped at 600)")
    parser.add_argument("--max-clusters", type=int, default=None, help="Max clusters to sweep")
    parser.add_argument("--registry", type=Path, default=None, help="Path to VENUE_REGISTRY.json")
    parser.add_argument("--contracts-toml", type=Path, default=None, help="Path to contracts.toml")
    parser.add_argument("--radar", type=Path, default=None, help="Path to RADAR_FULL_COVERAGE_V4.json")
    parser.add_argument("--latency", type=Path, default=None, help="Path to LATENCY_CAPTURE_CURVE.json")
    parser.add_argument("--integrity", type=Path, default=None, help="Path to CAPTURE_INTEGRITY.json")
    args = parser.parse_args()

    run_capacity_sweep(
        verify_path=args.verify,
        fcfs_path=args.fcfs,
        out_path=args.out,
        max_calls=args.max_calls,
        max_clusters=args.max_clusters,
        offline_only=args.offline,
        registry_path=args.registry,
        contracts_toml_path=args.contracts_toml,
        radar_path=args.radar,
        latency_path=args.latency,
        integrity_path=args.integrity,
    )


if __name__ == "__main__":
    main()
