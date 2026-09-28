#!/usr/bin/env python3
"""
tools/rh_radar_rollup.py -- R20 offline roll-up and risk screening tool for
Robinhood radar hourly reports (schema ats-rh-radar-hourly/1.2+).

De-duplicates persistent dislocation pseudo-arbitrages and screens custom-hook
gated pools across all hourly reports in a specified directory.

De-duplication method:
  Per directed (pool_a, pool_b) pair, all net-positive quotes across reports
  sorted by timestamp_utc are grouped by report index. Consecutive report
  indices (gap <= 1, where gap = current_index - previous_index) collapse
  into a single unique opportunity valued at the MAX net_profit_usdg of that
  continuous run.

Flagging criteria:
  - STALE_PERSISTENT: >= K consecutive reports with |Δpeak_excess_bps| < eps.
  - HOOK_RISK: Either leg is a Uniswap V4 pool whose registry hooks != 0x0.
  - UNKNOWN_HOOKS: Either leg is a Uniswap V4 pool and pool registry is missing
    or has no valid 'hooks' field.
  - HEADLINE: Unique opportunities with NO flags.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.radar_full_scanner import AMOUNT_GRID_USDG  # noqa: E402

SCHEMA_VERSION = "ats-rh-radar-rollup/1.0"
DEFAULT_STALE_K = 3
DEFAULT_STALE_EPS_BPS = 1.0
GRID_MAX_USDG = float(max(AMOUNT_GRID_USDG))
GRID_SATURATED_REL_TOL = 1e-6
HEADLINE_EXCLUDE_FLAGS = {"STALE_PERSISTENT", "HOOK_RISK", "UNKNOWN_HOOKS", "GRID_SATURATED"}


def classify_opportunity_size_grid(optimal_size_usdg: Any) -> str:
    """
    R20 radar roll-up grid saturation detector.
    Returns:
      - "SIZE_UNKNOWN" if optimal_size_usdg is None, cannot be converted to float, or <= 0
      - "GRID_SATURATED" if within 1e-6 relative tolerance of GRID_MAX_USDG (10,000 USDG)
      - "CLEAN" otherwise
    """
    if optimal_size_usdg is None:
        return "SIZE_UNKNOWN"
    try:
        val = float(optimal_size_usdg)
        if val <= 0:
            return "SIZE_UNKNOWN"
    except (ValueError, TypeError):
        return "SIZE_UNKNOWN"
    if abs(val - GRID_MAX_USDG) <= (GRID_MAX_USDG * GRID_SATURATED_REL_TOL):
        return "GRID_SATURATED"
    return "CLEAN"


def load_pool_registry(registry_path: Optional[Path]) -> Optional[Dict[str, Dict[str, Any]]]:
    """
    Loads pool registry JSON into a lowercase poolId/address mapping.
    Handles schema with top-level 'pools' dict or flat dictionary.
    """
    if registry_path is None:
        return None
    p = Path(registry_path)
    if not p.is_file():
        raise FileNotFoundError(f"Pool registry file not found: {p}")
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        raw_pools = data.get("pools", data)
    else:
        raw_pools = {}
    if not isinstance(raw_pools, dict):
        return {}
    return {str(k).strip().lower(): v for k, v in raw_pools.items() if isinstance(v, dict)}


def classify_v4_hook(
    pool_id: str,
    venue: str,
    registry_pools: Optional[Dict[str, Dict[str, Any]]],
) -> str:
    """
    Classifies a single pool leg's V4 hook status:
      - "CLEAN": Not a V4 pool, or is a V4 pool whose registry entry has hooks == 0.
      - "HOOK_RISK": V4 pool whose registry entry has hooks != 0.
      - "UNKNOWN_HOOKS": V4 pool, but registry is None, pool is missing from registry,
        or registry entry has no valid 'hooks' field.
    """
    pool_key = (pool_id or "").strip().lower()
    venue_lower = (venue or "").strip().lower()
    reg_entry = registry_pools.get(pool_key) if registry_pools is not None else None

    # Check explicit non-V4 venues
    is_explicit_non_v4 = (
        ("v2" in venue_lower or "v3" in venue_lower)
        and "v4" not in venue_lower
    ) or (
        reg_entry is not None
        and (
            reg_entry.get("is_v3") is True
            or ("v2" in str(reg_entry.get("venue", "")).lower() and "v4" not in str(reg_entry.get("venue", "")).lower())
            or ("v3" in str(reg_entry.get("venue", "")).lower() and "v4" not in str(reg_entry.get("venue", "")).lower())
        )
    )

    is_v4 = ("v4" in venue_lower) or bool(
        reg_entry and (
            "v4" in str(reg_entry.get("venue", "")).lower()
            or reg_entry.get("is_v4") is True
            or "hooks" in reg_entry
        )
    )
    if not is_v4 and not is_explicit_non_v4 and len(pool_key) == 66 and pool_key.startswith("0x"):
        is_v4 = True

    if not is_v4:
        return "CLEAN"

    if registry_pools is None or reg_entry is None:
        return "UNKNOWN_HOOKS"

    if "hooks" not in reg_entry or reg_entry["hooks"] is None:
        return "UNKNOWN_HOOKS"

    hooks_val = reg_entry["hooks"]
    if not isinstance(hooks_val, str) or not hooks_val.strip():
        return "UNKNOWN_HOOKS"

    s = hooks_val.strip().lower()
    try:
        val = int(s, 16)
    except ValueError:
        return "UNKNOWN_HOOKS"

    return "HOOK_RISK" if val != 0 else "CLEAN"


def classify_pair_hooks(
    pool_a: str,
    pool_b: str,
    venue_a: str,
    venue_b: str,
    registry_pools: Optional[Dict[str, Dict[str, Any]]],
) -> Tuple[Optional[str], str, str]:
    """
    Evaluates both legs of a directed pool pair.
    Returns (pair_hook_flag, status_a, status_b).
    pair_hook_flag is "HOOK_RISK" if either leg is HOOK_RISK,
    else "UNKNOWN_HOOKS" if either leg is UNKNOWN_HOOKS, else None.
    """
    status_a = classify_v4_hook(pool_a, venue_a, registry_pools)
    status_b = classify_v4_hook(pool_b, venue_b, registry_pools)

    if status_a == "HOOK_RISK" or status_b == "HOOK_RISK":
        return "HOOK_RISK", status_a, status_b
    if status_a == "UNKNOWN_HOOKS" or status_b == "UNKNOWN_HOOKS":
        return "UNKNOWN_HOOKS", status_a, status_b
    return None, status_a, status_b


def classify_order_hooks(
    order: Dict[str, Any],
    registry_pools: Optional[Dict[str, Dict[str, Any]]],
) -> str:
    """
    Returns "HOOK_RISK", "HOOK_UNKNOWN", or "CLEAN" for a shadow order.
    """
    pool_cheap = order.get("pool_cheap") or ""
    pool_expensive = order.get("pool_expensive") or ""
    venue_cheap = order.get("venue_cheap") or ""
    venue_expensive = order.get("venue_expensive") or ""

    st_c = classify_v4_hook(pool_cheap, venue_cheap, registry_pools)
    st_e = classify_v4_hook(pool_expensive, venue_expensive, registry_pools)

    if st_c == "HOOK_RISK" or st_e == "HOOK_RISK":
        return "HOOK_RISK"
    if st_c == "UNKNOWN_HOOKS" or st_e == "UNKNOWN_HOOKS":
        return "HOOK_UNKNOWN"
    return "CLEAN"


def evaluate_stale_persistent(
    per_report_peak_excess: List[float],
    stale_k: int,
    stale_eps_bps: float,
) -> Tuple[bool, int]:
    """
    Evaluates whether >= K consecutive reports have |Δpeak_excess_bps| < eps.
    Returns (is_stale, max_streak).
    """
    n = len(per_report_peak_excess)
    if n < stale_k or stale_k <= 0:
        return False, n if n > 0 else 0

    if stale_k == 1:
        return True, 1

    current_streak = 1
    max_streak = 1
    for i in range(1, n):
        diff = abs(per_report_peak_excess[i] - per_report_peak_excess[i - 1])
        if diff < stale_eps_bps:
            current_streak += 1
            if current_streak > max_streak:
                max_streak = current_streak
        else:
            current_streak = 1

    return max_streak >= stale_k, max_streak


def _safe_median(values: List[float]) -> Optional[float]:
    if not values:
        return None
    return round(float(statistics.median(values)), 4)


def _safe_mean(values: List[float]) -> Optional[float]:
    if not values:
        return None
    return round(float(statistics.mean(values)), 4)


def load_hourly_reports(reports_dir: Path) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Loads all hourly report JSON files from reports_dir.
    Returns (valid_reports, corrupt_or_invalid_files).
    Valid reports are sorted chronologically by timestamp_utc.
    """
    valid: List[Dict[str, Any]] = []
    corrupt: List[Dict[str, Any]] = []

    reports_dir = Path(reports_dir)
    if not reports_dir.is_dir():
        corrupt.append({
            "path": str(reports_dir),
            "reason": f"reports directory does not exist or is not a directory: {reports_dir}",
        })
        return valid, corrupt

    json_files = sorted(reports_dir.glob("*.json"))
    if not json_files:
        corrupt.append({
            "path": str(reports_dir),
            "reason": "no .json files found in reports directory",
        })
        return valid, corrupt

    for f in json_files:
        try:
            content = f.read_text(encoding="utf-8")
            data = json.loads(content)
        except Exception as exc:
            corrupt.append({"path": str(f), "reason": f"JSON parse error: {exc!r}"})
            continue

        if not isinstance(data, dict):
            corrupt.append({"path": str(f), "reason": "root JSON is not an object"})
            continue

        schema = data.get("schema_version", "")
        if not str(schema).startswith("ats-rh-radar-hourly/"):
            corrupt.append({"path": str(f), "reason": f"unrecognized or missing schema_version: {schema!r}"})
            continue

        ts_str = data.get("timestamp_utc")
        if not ts_str:
            corrupt.append({"path": str(f), "reason": "missing timestamp_utc"})
            continue

        try:
            ts_parsed = datetime.fromisoformat(str(ts_str).replace("Z", "+00:00"))
        except Exception as exc:
            corrupt.append({"path": str(f), "reason": f"invalid timestamp_utc format: {exc!r}"})
            continue

        ep_details = data.get("episode_details")
        if not isinstance(ep_details, dict) or "quoted" not in ep_details:
            corrupt.append({"path": str(f), "reason": "missing episode_details.quoted"})
            continue

        data["_parsed_ts"] = ts_parsed
        data["_file_path"] = str(f)
        valid.append(data)

    valid.sort(key=lambda r: r["_parsed_ts"])
    return valid, corrupt


def deduplicate_radar_episodes(
    valid_reports: List[Dict[str, Any]],
    registry_pools: Optional[Dict[str, Dict[str, Any]]],
    stale_k: int = DEFAULT_STALE_K,
    stale_eps_bps: float = DEFAULT_STALE_EPS_BPS,
) -> Dict[str, Any]:
    """
    Executes de-duplication across all sorted valid hourly reports.
    """
    raw_quoted_count = 0
    raw_net_positive_quotes_count = 0
    raw_net_profit_sum_usdg = 0.0

    pair_quotes: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}

    for report_idx, report in enumerate(valid_reports):
        episodes = report.get("episode_details", {}).get("quoted", [])
        raw_quoted_count += len(episodes)
        report_ts = report.get("timestamp_utc", "")

        for ep in episodes:
            net_prof = float(ep.get("net_profit_usdg") or 0.0)
            is_pos = bool(ep.get("is_net_positive")) or (net_prof > 0.0)
            if not is_pos:
                continue

            raw_net_positive_quotes_count += 1
            raw_net_profit_sum_usdg += net_prof

            p_a = str(ep.get("pool_a") or "").strip().lower()
            p_b = str(ep.get("pool_b") or "").strip().lower()
            pair_key = (p_a, p_b)

            pair_quotes.setdefault(pair_key, []).append({
                "report_index": report_idx,
                "timestamp_utc": report_ts,
                "net_profit_usdg": net_prof,
                "peak_excess_bps": float(ep.get("peak_excess_bps") or 0.0),
                "optimal_size_usdg": ep.get("optimal_size_usdg"),
                "pool_a": p_a,
                "pool_b": p_b,
                "venue_a": str(ep.get("venue_a") or ""),
                "venue_b": str(ep.get("venue_b") or ""),
                "direction": ep.get("direction"),
                "quote_block_number": ep.get("quote_block_number"),
                "evidence_level": ep.get("evidence_level"),
            })

    unique_opportunities: List[Dict[str, Any]] = []

    for (p_a, p_b), quotes in pair_quotes.items():
        # Group quotes by report_index
        quotes_by_idx: Dict[int, List[Dict[str, Any]]] = {}
        for q in quotes:
            quotes_by_idx.setdefault(q["report_index"], []).append(q)

        sorted_indices = sorted(quotes_by_idx.keys())
        if not sorted_indices:
            continue

        # Split into consecutive runs (gap <= 1)
        runs: List[List[int]] = []
        current_run: List[int] = [sorted_indices[0]]

        for idx in sorted_indices[1:]:
            if idx - current_run[-1] <= 1:
                current_run.append(idx)
            else:
                runs.append(current_run)
                current_run = [idx]
        if current_run:
            runs.append(current_run)

        # For each run, collapse into one opportunity
        for run_indices in runs:
            run_quotes: List[Dict[str, Any]] = []
            per_report_peak_excess: List[float] = []

            for r_idx in run_indices:
                rep_quotes = quotes_by_idx[r_idx]
                run_quotes.extend(rep_quotes)
                # Representative quote for this report: quote with max net_profit_usdg
                best_rep_q = max(rep_quotes, key=lambda x: x["net_profit_usdg"])
                per_report_peak_excess.append(best_rep_q["peak_excess_bps"])

            max_net_profit = max(q["net_profit_usdg"] for q in run_quotes)
            rep_quote = max(run_quotes, key=lambda q: q["net_profit_usdg"])

            is_stale, max_streak = evaluate_stale_persistent(per_report_peak_excess, stale_k, stale_eps_bps)
            hook_flag, hook_st_a, hook_st_b = classify_pair_hooks(
                p_a, p_b, rep_quote["venue_a"], rep_quote["venue_b"], registry_pools,
            )

            opt_size = rep_quote.get("optimal_size_usdg")
            if opt_size is None:
                for q in run_quotes:
                    if q.get("optimal_size_usdg") is not None:
                        opt_size = q["optimal_size_usdg"]
                        break

            size_tag = classify_opportunity_size_grid(opt_size)

            flags: List[str] = []
            if is_stale:
                flags.append("STALE_PERSISTENT")
            if hook_flag is not None:
                flags.append(hook_flag)
            if size_tag == "GRID_SATURATED":
                flags.append("GRID_SATURATED")
            elif size_tag == "SIZE_UNKNOWN":
                flags.append("SIZE_UNKNOWN")

            unique_opportunities.append({
                "pool_a": p_a,
                "pool_b": p_b,
                "venue_a": rep_quote["venue_a"],
                "venue_b": rep_quote["venue_b"],
                "direction": rep_quote["direction"],
                "net_profit_usdg": round(max_net_profit, 6),
                "peak_excess_bps": rep_quote["peak_excess_bps"],
                "max_peak_excess_bps": max(q["peak_excess_bps"] for q in run_quotes),
                "min_peak_excess_bps": min(q["peak_excess_bps"] for q in run_quotes),
                "first_report_index": run_indices[0],
                "last_report_index": run_indices[-1],
                "report_indices_count": len(run_indices),
                "quotes_count": len(run_quotes),
                "first_timestamp_utc": run_quotes[0]["timestamp_utc"],
                "last_timestamp_utc": run_quotes[-1]["timestamp_utc"],
                "flags": sorted(flags),
                "is_stale": is_stale,
                "max_stale_streak": max_streak,
                "hook_flag": hook_flag,
                "hook_status_a": hook_st_a,
                "hook_status_b": hook_st_b,
                "optimal_size_usdg": opt_size,
                "size_flag": size_tag,
                "is_grid_saturated": (size_tag == "GRID_SATURATED"),
                "is_size_unknown": (size_tag == "SIZE_UNKNOWN"),
            })

    unique_opportunities.sort(key=lambda opp: opp["net_profit_usdg"], reverse=True)

    # Bucketing
    headline_opps = [o for o in unique_opportunities if not any(f in HEADLINE_EXCLUDE_FLAGS for f in o["flags"])]
    hook_risk_opps = [o for o in unique_opportunities if "HOOK_RISK" in o["flags"]]
    unknown_hooks_opps = [o for o in unique_opportunities if "UNKNOWN_HOOKS" in o["flags"]]
    stale_opps = [o for o in unique_opportunities if "STALE_PERSISTENT" in o["flags"]]
    grid_saturated_opps = [o for o in unique_opportunities if "GRID_SATURATED" in o["flags"]]
    size_unknown_opps = [o for o in unique_opportunities if "SIZE_UNKNOWN" in o["flags"]]
    flagged_opps = [o for o in unique_opportunities if any(f in HEADLINE_EXCLUDE_FLAGS for f in o["flags"])]

    def _bucket_stats(opp_list: List[Dict[str, Any]]) -> Dict[str, Any]:
        profits = [o["net_profit_usdg"] for o in opp_list]
        return {
            "count": len(opp_list),
            "sum_usdg": round(sum(profits), 6),
            "median_usdg": _safe_median(profits),
            "mean_usdg": _safe_mean(profits),
            "min_usdg": min(profits) if profits else None,
            "max_usdg": max(profits) if profits else None,
        }

    # Concentration (Top-10 directed pairs by de-duplicated sum USDG)
    pair_profit_sums: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for o in unique_opportunities:
        pair_key = (o["pool_a"], o["pool_b"])
        if pair_key not in pair_profit_sums:
            pair_profit_sums[pair_key] = {
                "pool_a": o["pool_a"],
                "pool_b": o["pool_b"],
                "venue_a": o["venue_a"],
                "venue_b": o["venue_b"],
                "unique_opp_count": 0,
                "sum_usdg": 0.0,
                "flags_seen": set(),
                "hook_flag": o["hook_flag"],
            }
        rec = pair_profit_sums[pair_key]
        rec["unique_opp_count"] += 1
        rec["sum_usdg"] += o["net_profit_usdg"]
        rec["flags_seen"].update(o["flags"])

    total_unique_usdg = sum(o["net_profit_usdg"] for o in unique_opportunities)
    sorted_pairs = sorted(pair_profit_sums.values(), key=lambda x: x["sum_usdg"], reverse=True)

    top10_pairs_list: List[Dict[str, Any]] = []
    for idx, p in enumerate(sorted_pairs[:10], start=1):
        share = (p["sum_usdg"] / total_unique_usdg) if total_unique_usdg > 0 else None
        top10_pairs_list.append({
            "rank": idx,
            "pool_a": p["pool_a"],
            "pool_b": p["pool_b"],
            "venue_a": p["venue_a"],
            "venue_b": p["venue_b"],
            "unique_opp_count": p["unique_opp_count"],
            "sum_usdg": round(p["sum_usdg"], 6),
            "share_of_total": round(share, 4) if share is not None else None,
            "flags_seen": sorted(list(p["flags_seen"])),
            "hook_flag": p["hook_flag"],
        })

    top1_share = (sorted_pairs[0]["sum_usdg"] / total_unique_usdg) if sorted_pairs and total_unique_usdg > 0 else None
    top5_share = (sum(p["sum_usdg"] for p in sorted_pairs[:5]) / total_unique_usdg) if total_unique_usdg > 0 else None
    top10_share = (sum(p["sum_usdg"] for p in sorted_pairs[:10]) / total_unique_usdg) if total_unique_usdg > 0 else None

    # Per-day breakdown
    days_data: Dict[str, Dict[str, Any]] = {}

    for report in valid_reports:
        day_str = report.get("timestamp_utc", "")[:10]
        if not day_str:
            continue
        if day_str not in days_data:
            days_data[day_str] = {
                "day_utc": day_str,
                "reports_count": 0,
                "raw_quoted_count": 0,
                "raw_net_positive_count": 0,
                "raw_net_positive_sum_usdg": 0.0,
                "unique_opp_count": 0,
                "unique_opp_sum_usdg": 0.0,
                "headline_count": 0,
                "headline_sum_usdg": 0.0,
                "hook_risk_count": 0,
                "hook_risk_sum_usdg": 0.0,
                "unknown_hooks_count": 0,
                "unknown_hooks_sum_usdg": 0.0,
                "stale_persistent_count": 0,
                "stale_persistent_sum_usdg": 0.0,
                "grid_saturated_count": 0,
                "grid_saturated_sum_usdg": 0.0,
                "size_unknown_count": 0,
                "size_unknown_sum_usdg": 0.0,
            }
        d = days_data[day_str]
        d["reports_count"] += 1
        q_list = report.get("episode_details", {}).get("quoted", [])
        d["raw_quoted_count"] += len(q_list)
        for ep in q_list:
            np = float(ep.get("net_profit_usdg") or 0.0)
            if bool(ep.get("is_net_positive")) or np > 0:
                d["raw_net_positive_count"] += 1
                d["raw_net_positive_sum_usdg"] += np

    for o in unique_opportunities:
        day_str = o.get("first_timestamp_utc", "")[:10]
        if day_str not in days_data:
            days_data[day_str] = {
                "day_utc": day_str,
                "reports_count": 0,
                "raw_quoted_count": 0,
                "raw_net_positive_count": 0,
                "raw_net_positive_sum_usdg": 0.0,
                "unique_opp_count": 0,
                "unique_opp_sum_usdg": 0.0,
                "headline_count": 0,
                "headline_sum_usdg": 0.0,
                "hook_risk_count": 0,
                "hook_risk_sum_usdg": 0.0,
                "unknown_hooks_count": 0,
                "unknown_hooks_sum_usdg": 0.0,
                "stale_persistent_count": 0,
                "stale_persistent_sum_usdg": 0.0,
                "grid_saturated_count": 0,
                "grid_saturated_sum_usdg": 0.0,
                "size_unknown_count": 0,
                "size_unknown_sum_usdg": 0.0,
            }
        d = days_data[day_str]
        d["unique_opp_count"] += 1
        d["unique_opp_sum_usdg"] += o["net_profit_usdg"]
        if not any(f in HEADLINE_EXCLUDE_FLAGS for f in o["flags"]):
            d["headline_count"] += 1
            d["headline_sum_usdg"] += o["net_profit_usdg"]
        if "HOOK_RISK" in o["flags"]:
            d["hook_risk_count"] += 1
            d["hook_risk_sum_usdg"] += o["net_profit_usdg"]
        if "UNKNOWN_HOOKS" in o["flags"]:
            d["unknown_hooks_count"] += 1
            d["unknown_hooks_sum_usdg"] += o["net_profit_usdg"]
        if "STALE_PERSISTENT" in o["flags"]:
            d["stale_persistent_count"] += 1
            d["stale_persistent_sum_usdg"] += o["net_profit_usdg"]
        if "GRID_SATURATED" in o["flags"]:
            d["grid_saturated_count"] += 1
            d["grid_saturated_sum_usdg"] += o["net_profit_usdg"]
        if "SIZE_UNKNOWN" in o["flags"]:
            d["size_unknown_count"] += 1
            d["size_unknown_sum_usdg"] += o["net_profit_usdg"]

    per_day_table = [
        {
            "day_utc": d["day_utc"],
            "reports_count": d["reports_count"],
            "raw_quoted_count": d["raw_quoted_count"],
            "raw_net_positive_count": d["raw_net_positive_count"],
            "raw_net_positive_sum_usdg": round(d["raw_net_positive_sum_usdg"], 6),
            "unique_opp_count": d["unique_opp_count"],
            "unique_opp_sum_usdg": round(d["unique_opp_sum_usdg"], 6),
            "headline_count": d["headline_count"],
            "headline_sum_usdg": round(d["headline_sum_usdg"], 6),
            "hook_risk_count": d["hook_risk_count"],
            "hook_risk_sum_usdg": round(d["hook_risk_sum_usdg"], 6),
            "unknown_hooks_count": d["unknown_hooks_count"],
            "unknown_hooks_sum_usdg": round(d["unknown_hooks_sum_usdg"], 6),
            "stale_persistent_count": d["stale_persistent_count"],
            "stale_persistent_sum_usdg": round(d["stale_persistent_sum_usdg"], 6),
            "grid_saturated_count": d.get("grid_saturated_count", 0),
            "grid_saturated_sum_usdg": round(d.get("grid_saturated_sum_usdg", 0.0), 6),
            "size_unknown_count": d.get("size_unknown_count", 0),
            "size_unknown_sum_usdg": round(d.get("size_unknown_sum_usdg", 0.0), 6),
        }
        for d in sorted(days_data.values(), key=lambda x: x["day_utc"])
    ]

    return {
        "raw_totals": {
            "valid_reports_count": len(valid_reports),
            "raw_quoted_count": raw_quoted_count,
            "raw_net_positive_quotes_count": raw_net_positive_quotes_count,
            "raw_net_positive_sum_usdg": round(raw_net_profit_sum_usdg, 6),
        },
        "unique_opportunities_total": _bucket_stats(unique_opportunities),
        "headline_unflagged": _bucket_stats(headline_opps),
        "flagged_buckets": {
            "all_flagged": _bucket_stats(flagged_opps),
            "hook_risk": _bucket_stats(hook_risk_opps),
            "unknown_hooks": _bucket_stats(unknown_hooks_opps),
            "stale_persistent": _bucket_stats(stale_opps),
            "grid_saturated": _bucket_stats(grid_saturated_opps),
            "size_unknown": _bucket_stats(size_unknown_opps),
            "hook_risk_only": _bucket_stats([o for o in unique_opportunities if set(o["flags"]) - {"SIZE_UNKNOWN"} == {"HOOK_RISK"}]),
            "stale_only": _bucket_stats([o for o in unique_opportunities if set(o["flags"]) - {"SIZE_UNKNOWN"} == {"STALE_PERSISTENT"}]),
            "unknown_hooks_only": _bucket_stats([o for o in unique_opportunities if set(o["flags"]) - {"SIZE_UNKNOWN"} == {"UNKNOWN_HOOKS"}]),
            "grid_saturated_only": _bucket_stats([o for o in unique_opportunities if set(o["flags"]) - {"SIZE_UNKNOWN"} == {"GRID_SATURATED"}]),
            "hook_risk_and_stale": _bucket_stats([o for o in unique_opportunities if "HOOK_RISK" in o["flags"] and "STALE_PERSISTENT" in o["flags"]]),
            "unknown_hooks_and_stale": _bucket_stats([o for o in unique_opportunities if "UNKNOWN_HOOKS" in o["flags"] and "STALE_PERSISTENT" in o["flags"]]),
            "grid_saturated_and_hook_risk": _bucket_stats([o for o in unique_opportunities if "GRID_SATURATED" in o["flags"] and "HOOK_RISK" in o["flags"]]),
            "grid_saturated_and_stale": _bucket_stats([o for o in unique_opportunities if "GRID_SATURATED" in o["flags"] and "STALE_PERSISTENT" in o["flags"]]),
        },
        "concentration": {
            "top1_share": round(top1_share, 4) if top1_share is not None else None,
            "top5_share": round(top5_share, 4) if top5_share is not None else None,
            "top10_share": round(top10_share, 4) if top10_share is not None else None,
            "top10_pairs": top10_pairs_list,
        },
        "per_day": per_day_table,
        "top20_unique_opportunities": unique_opportunities[:20],
        "all_unique_opportunities": unique_opportunities,
    }


def build_radar_rollup(
    reports_dir: Path,
    registry_path: Optional[Path] = None,
    stale_k: int = DEFAULT_STALE_K,
    stale_eps_bps: float = DEFAULT_STALE_EPS_BPS,
) -> Dict[str, Any]:
    """
    Main entry point for building the radar roll-up.
    """
    valid_reports, corrupt_files = load_hourly_reports(reports_dir)
    registry_pools = load_pool_registry(registry_path) if registry_path else None

    if not valid_reports:
        return {
            "schema_version": SCHEMA_VERSION,
            "reports_dir": str(reports_dir),
            "registry_file": str(registry_path) if registry_path else None,
            "stale_k": stale_k,
            "stale_eps_bps": stale_eps_bps,
            "status": "DEGENERATE",
            "status_reason": "No valid ats-rh-radar-hourly reports found in reports_dir",
            "corrupt_or_invalid_files": corrupt_files,
            "raw_totals": {
                "valid_reports_count": 0, "raw_quoted_count": 0,
                "raw_net_positive_quotes_count": 0, "raw_net_positive_sum_usdg": 0.0,
            },
            "unique_opportunities_total": {"count": 0, "sum_usdg": 0.0, "median_usdg": None, "mean_usdg": None},
            "headline_unflagged": {"count": 0, "sum_usdg": 0.0, "median_usdg": None, "mean_usdg": None},
            "flagged_buckets": {},
            "concentration": {"top1_share": None, "top5_share": None, "top10_share": None, "top10_pairs": []},
            "per_day": [],
            "top20_unique_opportunities": [],
        }

    stats = deduplicate_radar_episodes(
        valid_reports=valid_reports,
        registry_pools=registry_pools,
        stale_k=stale_k,
        stale_eps_bps=stale_eps_bps,
    )

    first_ts = valid_reports[0].get("timestamp_utc", "")
    last_ts = valid_reports[-1].get("timestamp_utc", "")

    return {
        "schema_version": SCHEMA_VERSION,
        "reports_dir": str(reports_dir),
        "registry_file": str(registry_path) if registry_path else None,
        "stale_k": stale_k,
        "stale_eps_bps": stale_eps_bps,
        "status": "OK",
        "timestamp_first_utc": first_ts,
        "timestamp_last_utc": last_ts,
        "corrupt_or_invalid_files": corrupt_files,
        "dedup_method": (
            "Per directed (pool_a, pool_b) pair, all net-positive quotes across reports "
            "sorted by timestamp_utc are grouped by report index. Consecutive report "
            "indices (gap <= 1) collapse into a single opportunity valued at MAX(net_profit_usdg)."
        ),
        "size_unknown_rule": (
            "Older-schema entries lacking optimal_size_usdg are marked SIZE_UNKNOWN "
            "(reported in separate bucket, not silently dropped, not excluded from headline)."
        ),
        "raw_totals": stats["raw_totals"],
        "unique_opportunities_total": stats["unique_opportunities_total"],
        "headline_unflagged": stats["headline_unflagged"],
        "flagged_buckets": stats["flagged_buckets"],
        "concentration": stats["concentration"],
        "per_day": stats["per_day"],
        "top20_unique_opportunities": stats["top20_unique_opportunities"],
    }


def _fmt_pct(x: Optional[float]) -> str:
    return "N/A" if x is None else f"{x:.2%}"


def _fmt_num(x: Optional[float]) -> str:
    return "N/A" if x is None else f"{x:.4f}"


def render_markdown(rollup: Dict[str, Any]) -> str:
    raw = rollup.get("raw_totals", {})
    u_total = rollup.get("unique_opportunities_total", {})
    headline = rollup.get("headline_unflagged", {})
    flagged = rollup.get("flagged_buckets", {})
    conc = rollup.get("concentration", {})
    corrupt = rollup.get("corrupt_or_invalid_files", [])

    lines = [
        "# RH Radar 小时报告汇总与风险排查（RH Radar Rollup）",
        "",
        f"**执行状态：{rollup.get('status', 'UNKNOWN')}**",
        "",
        "## 1. 核心结论与去重汇总",
        "",
        f"- 报告目录：`{rollup.get('reports_dir')}`",
        f"- 池注册表：`{rollup.get('registry_file') or '未指定（所有 V4 池均按 UNKNOWN_HOOKS 处理）'}`",
        f"- 报告跨度：{rollup.get('timestamp_first_utc', 'N/A')} 至 {rollup.get('timestamp_last_utc', 'N/A')}",
        f"- 有效小时报告数：{raw.get('valid_reports_count', 0)} 份；异常/损坏文件数：{len(corrupt)} 份",
        "",
        f"- **Headline（无任何风险标记的干净独立机会）：{headline.get('count', 0)} 笔，"
        f"净利润合计 {headline.get('sum_usdg', 0.0):.2f} USDG，中位数 {_fmt_num(headline.get('median_usdg'))} USDG**",
        f"- 全量去重独立机会：{u_total.get('count', 0)} 笔，净利润合计 {u_total.get('sum_usdg', 0.0):.2f} USDG，中位数 {_fmt_num(u_total.get('median_usdg'))} USDG",
        f"- 原始上报毛计数：{raw.get('raw_net_positive_quotes_count', 0)} 笔净正报价，毛累计净利润 {raw.get('raw_net_positive_sum_usdg', 0.0):.2f} USDG",
        "",
        "### 去重方法说明",
        f"- {rollup.get('dedup_method', '')}",
        f"- STALE_PERSISTENT 判据：连续 >= {rollup.get('stale_k', 3)} 份报告间 |Δpeak_excess_bps| < {rollup.get('stale_eps_bps', 1.0)} bps",
        "- HOOK_RISK 判据：任一腿为 Uniswap V4 池且注册表 hooks != 0x0",
        "- UNKNOWN_HOOKS 判据：任一腿为 Uniswap V4 池但无注册表或缺失 hooks 字段",
        f"- GRID_SATURATED 判据：最优规模等于网格上限（{GRID_MAX_USDG:,.0f} USDG，相对容差 1e-6），真实最优点可能更高且报价存疑，Headline 予以剔除",
        "- SIZE_UNKNOWN 规则：旧 schema 记录缺少 optimal_size_usdg 标记为 SIZE_UNKNOWN（独立分桶报告，不静默丢弃，不从 Headline 剔除）",
        "",
        "## 2. 原始报告 vs 去重独立机会 对比表",
        "",
        "| 统计口径 | 笔数/机会数 | 净利润合计 (USDG) | 中位数 (USDG) | 均值 (USDG) | 相比原始净利润占比 |",
        "|---|---|---|---|---|---|",
        f"| 原始净正报价（Raw Quoted） | {raw.get('raw_net_positive_quotes_count', 0)} | {raw.get('raw_net_positive_sum_usdg', 0.0):.2f} | - | - | 100.00% |",
        f"| 全量去重独立机会（De-duplicated Total） | {u_total.get('count', 0)} | {u_total.get('sum_usdg', 0.0):.2f} | {_fmt_num(u_total.get('median_usdg'))} | {_fmt_num(u_total.get('mean_usdg'))} | {_fmt_pct((u_total.get('sum_usdg', 0.0) / raw.get('raw_net_positive_sum_usdg', 1.0)) if raw.get('raw_net_positive_sum_usdg') else None)} |",
        f"| **Headline（剔除所有标记）** | **{headline.get('count', 0)}** | **{headline.get('sum_usdg', 0.0):.2f}** | **{_fmt_num(headline.get('median_usdg'))}** | **{_fmt_num(headline.get('mean_usdg'))}** | **{_fmt_pct((headline.get('sum_usdg', 0.0) / raw.get('raw_net_positive_sum_usdg', 1.0)) if raw.get('raw_net_positive_sum_usdg') else None)}** |",
        "",
        "## 3. 风险分桶明细表",
        "",
        "| 分桶名称 | 机会数 | 净利润合计 (USDG) | 中位数 (USDG) | 均值 (USDG) | 占去重总利润比例 |",
        "|---|---|---|---|---|---|",
    ]

    total_usdg = u_total.get("sum_usdg", 0.0) or 1.0
    buckets_to_display = [
        ("Headline（无风险标记）", headline),
        ("所有被标记机会（All Flagged）", flagged.get("all_flagged", {})),
        ("含 GRID_SATURATED（网格达上限）", flagged.get("grid_saturated", {})),
        ("含 SIZE_UNKNOWN（旧schema缺少规模）", flagged.get("size_unknown", {})),
        ("含 HOOK_RISK（任意腿 hooks!=0）", flagged.get("hook_risk", {})),
        ("含 UNKNOWN_HOOKS（V4 hooks未知）", flagged.get("unknown_hooks", {})),
        ("含 STALE_PERSISTENT（持续钝化）", flagged.get("stale_persistent", {})),
        ("纯 GRID_SATURATED 独占", flagged.get("grid_saturated_only", {})),
        ("纯 HOOK_RISK 独占", flagged.get("hook_risk_only", {})),
        ("纯 STALE_PERSISTENT 独占", flagged.get("stale_only", {})),
        ("HOOK_RISK + STALE 复合", flagged.get("hook_risk_and_stale", {})),
        ("UNKNOWN_HOOKS + STALE 复合", flagged.get("unknown_hooks_and_stale", {})),
        ("GRID_SATURATED + HOOK_RISK 复合", flagged.get("grid_saturated_and_hook_risk", {})),
        ("GRID_SATURATED + STALE 复合", flagged.get("grid_saturated_and_stale", {})),
    ]

    for label, b in buckets_to_display:
        cnt = b.get("count", 0)
        s = b.get("sum_usdg", 0.0)
        ratio = (s / total_usdg) if u_total.get("sum_usdg") else None
        lines.append(
            f"| {label} | {cnt} | {s:.2f} | {_fmt_num(b.get('median_usdg'))} | {_fmt_num(b.get('mean_usdg'))} | {_fmt_pct(ratio)} |"
        )

    lines += [
        "",
        "## 4. 逐日分布表 (Per-Day Breakdown)",
        "",
        "| 日期 (UTC) | 报告数 | 原始净正笔数 | 原始净利 (USDG) | 去重机会数 | 去重净利 (USDG) | Headline 数 | Headline 净利 | HOOK_RISK 净利 | STALE 净利 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]

    for d in rollup.get("per_day", []):
        lines.append(
            f"| {d['day_utc']} | {d['reports_count']} | {d['raw_net_positive_count']} | {d['raw_net_positive_sum_usdg']:.2f} | "
            f"{d['unique_opp_count']} | {d['unique_opp_sum_usdg']:.2f} | {d['headline_count']} | {d['headline_sum_usdg']:.2f} | "
            f"{d['hook_risk_sum_usdg']:.2f} | {d['stale_persistent_sum_usdg']:.2f} |"
        )

    lines += [
        "",
        "## 5. 集中度分析 (Top 10 池对份额)",
        "",
        f"- Top 1 池对份额：{_fmt_pct(conc.get('top1_share'))}",
        f"- Top 5 池对份额：{_fmt_pct(conc.get('top5_share'))}",
        f"- Top 10 池对份额：{_fmt_pct(conc.get('top10_share'))}",
        "",
        "| 排名 | Pool A | Pool B | 场所 A | 场所 B | 机会数 | 净利合计 (USDG) | 占比 | 包含标记 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]

    for p in conc.get("top10_pairs", []):
        flags_str = ",".join(p.get("flags_seen", [])) if p.get("flags_seen") else "CLEAN"
        lines.append(
            f"| {p['rank']} | `{p['pool_a'][:14]}...` | `{p['pool_b'][:14]}...` | {p['venue_a']} | {p['venue_b']} | "
            f"{p['unique_opp_count']} | {p['sum_usdg']:.2f} | {_fmt_pct(p.get('share_of_total'))} | {flags_str} |"
        )

    lines += [
        "",
        "## 6. Top 20 独立机会清单",
        "",
        "| 排名 | Pool A | Pool B | 净利润 (USDG) | 峰值价差 (bps) | 跨越报告数 | 首次时间 (UTC) | 标记 |",
        "|---|---|---|---|---|---|---|---|",
    ]

    for rank, o in enumerate(rollup.get("top20_unique_opportunities", []), start=1):
        flags_str = ",".join(o.get("flags", [])) if o.get("flags") else "CLEAN"
        lines.append(
            f"| {rank} | `{o['pool_a'][:14]}...` | `{o['pool_b'][:14]}...` | {o['net_profit_usdg']:.2f} | "
            f"{o['peak_excess_bps']:.1f} | {o['report_indices_count']} | {o['first_timestamp_utc']} | {flags_str} |"
        )

    lines += [
        "",
        "## 7. 缺失或损坏报告文件清单",
        "",
    ]
    if corrupt:
        lines.append("| 文件路径 | 错误原因 |")
        lines.append("|---|---|")
        for c in corrupt:
            lines.append(f"| `{c['path']}` | {c['reason']} |")
    else:
        lines.append("未发现损坏或不合规的报告文件。")

    lines.append("")
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser(description="RH Radar hourly reports roll-up and risk screening tool")
    p.add_argument("--reports-dir", type=Path, required=True, help="Directory containing hourly radar reports")
    p.add_argument("--registry", type=Path, default=None, help="Optional pool registry JSON file")
    p.add_argument("--stale-k", type=int, default=DEFAULT_STALE_K, help="Minimum consecutive reports for STALE_PERSISTENT")
    p.add_argument("--stale-eps-bps", type=float, default=DEFAULT_STALE_EPS_BPS, help="Max delta peak excess bps for STALE_PERSISTENT")
    p.add_argument("--out-json", type=Path, default=None, help="Output JSON path")
    p.add_argument("--out-md", type=Path, default=None, help="Output Markdown path")
    args = p.parse_args()

    rollup = build_radar_rollup(
        reports_dir=args.reports_dir,
        registry_path=args.registry,
        stale_k=args.stale_k,
        stale_eps_bps=args.stale_eps_bps,
    )

    out_json = args.out_json or (args.reports_dir / "rh_radar_rollup.json")
    out_md = args.out_md or (args.reports_dir / "rh_radar_rollup.md")

    out_json.write_text(json.dumps(rollup, indent=2, sort_keys=True, default=str), encoding="utf-8")
    out_md.write_text(render_markdown(rollup), encoding="utf-8")

    print(f"[*] Rollup status: {rollup.get('status')}")
    print(f"[*] Valid reports: {rollup.get('raw_totals', {}).get('valid_reports_count', 0)}")
    print(f"[*] Headline clean opportunities: {rollup.get('headline_unflagged', {}).get('count', 0)} "
          f"({rollup.get('headline_unflagged', {}).get('sum_usdg', 0.0):.2f} USDG)")
    print(f"[*] Wrote {out_json}")
    print(f"[*] Wrote {out_md}")


if __name__ == "__main__":
    main()
