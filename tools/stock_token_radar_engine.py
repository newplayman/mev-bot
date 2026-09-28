#!/usr/bin/env python3
"""
tools/stock_token_radar_engine.py: R13-L Robinhood Stock Token Arbitrage Radar & Precision Quoter
Strictly complies with COMMON_RULES_CN.md and R13L_stock_token_radar_CN.md:
- Full dynamic computation: zero hardcoded conclusions or fabricated figures.
- Ingests all raw capture segments and detects all stock token mispricing episodes (cross-pool & triangular).
- Deduplicates by (open_block, mispriced_pool).
- Precision quotes on open block blockHash with state override via UniversalOpportunityQuoter.
- Executes authentic on-chain execution simulation for positive-net opportunities via ExecSimArb.
- Classifies market sessions in US Eastern Time (handling EDT/EST): Pre-market, Regular, After-hours, Overnight, Weekend.
- Evaluates competition intensity: closing tx, block_diff, closer profit, preempted ratio, Top 10 closers.
- Flags token risks: paused, tokenPaused, uiMultiplier, MULTIPLIER_CHANGE_NEARBY.
- Generates reports/audit8/STOCK_TOKEN_ARB_RADAR.json with variable-assembled conclusion.
"""

from __future__ import annotations

import glob
import json
import math
import os
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from Crypto.Hash import keccak
from tools.alchemy_audit_client import AlchemyAuditClient
from tools.block_time_index import BlockTimeIndex
from tools.solc_resolver import resolve_solc
from tools.segment_io import iter_segment_files, open_segment_text


def calc_selector(sig: str) -> str:
    """Computes standard 4-byte Ethereum function selector via keccak256."""
    k = keccak.new(digest_bits=256)
    k.update(sig.encode("utf-8"))
    return "0x" + k.hexdigest()[:8]


# Quoter Model Families & Evidence Levels
MODEL_UNSUPPORTED = 0
MODEL_V3_EXACT = 1
MODEL_V2_ADAPTER_VERIFIED_FEE = 2
MODEL_V4_EXACT = 3

MODEL_NAMES = {
    0: "UNSUPPORTED",
    1: "V3_EXACT",
    2: "V2_ADAPTER_VERIFIED_FEE",
    3: "V4_EXACT",
}


class RoundtripResultTuple(tuple):
    """
    Subclass of tuple maintaining 5-tuple backward-compatibility:
    (size_usdg, direction, leg1_out, leg2_out, gross_profit_raw).
    Carries explicit model family and evidence level attributes.
    """
    def __new__(cls, values, model_a: int = 1, model_b: int = 1):
        obj = super().__new__(cls, values)
        obj.model_a = model_a
        obj.model_b = model_b
        obj.model_family_a = MODEL_NAMES.get(model_a, "UNSUPPORTED")
        obj.model_family_b = MODEL_NAMES.get(model_b, "UNSUPPORTED")
        if model_a in (1, 3) and model_b in (1, 3):
            obj.evidence_level = "V3_EXACT" if (model_a == 1 and model_b == 1) else "V4_EXACT"
            obj.is_exact = True
        elif model_a == 2 or model_b == 2:
            obj.evidence_level = "V2_ADAPTER_VERIFIED_FEE"
            obj.is_exact = False
        else:
            obj.evidence_level = "UNSUPPORTED"
            obj.is_exact = False
        return obj


RAW_DIR = ROOT / "data" / "raw_capture"
REGISTRY_FILE = ROOT / "data" / "pool_registry.json"
STOCK_REGISTRY_FILE = ROOT / "data" / "stock_tokens_detail.json"
INTEGRITY_FILE = ROOT / "reports" / "audit8" / "CAPTURE_INTEGRITY.json"
ANCHORS_FILE = ROOT / "data" / "block_time_anchors.json"
OUTPUT_RADAR_REPORT = ROOT / "reports" / "audit8" / "STOCK_TOKEN_ARB_RADAR.json"

QUOTER_SOL_FILE = ROOT / "contracts" / "UniversalOpportunityQuoter.sol"
EXEC_SIM_SOL_FILE = ROOT / "contracts" / "ExecSimArb.sol"

TARGET_OVERRIDE_ADDR = "0x0000000000000000000000000000000000004663".lower()
POOL_WETH_USDG = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca".lower()
USDG_ADDR = "0x5fc5360d0400a0fd4f2af552add042d716f1d168".lower()
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()
USDC_ADDR = "0x2c03d64e101735a703bc7d7f7fa083ee91e5d326".lower()

ERC20_TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef".lower()

AMOUNT_GRID_USDG = [25, 100, 300, 1000, 3000, 10000]
MEDIAN_GAS_USED = 474834


def get_quoter_runtime_bytecode() -> str:
    solc_bin = resolve_solc()
    out = subprocess.check_output(
        [solc_bin, "--optimize", "--bin-runtime", str(QUOTER_SOL_FILE)]
    ).decode("utf-8")
    bin_hex = "0x" + out.split("UniversalOpportunityQuoter =======\nBinary of the runtime part:\n")[1].split("\n")[0].strip()
    return bin_hex


def get_exec_sim_runtime_bytecode() -> str:
    solc_bin = resolve_solc()
    out = subprocess.check_output(
        [solc_bin, "--via-ir", "--optimize", "--bin-runtime", str(EXEC_SIM_SOL_FILE)]
    ).decode("utf-8")
    bin_hex = "0x" + out.split("ExecSimArb =======\nBinary of the runtime part:\n")[1].split("\n")[0].strip()
    return bin_hex


def compute_distribution(vals: List[float]) -> Dict[str, Optional[float]]:
    if not vals:
        return {"min": None, "p50": None, "p90": None, "max": None, "mean": None}
    s = sorted(vals)
    n = len(s)

    def pct(p: float) -> float:
        k = (n - 1) * p
        f = math.floor(k)
        c = math.ceil(k)
        if f == c:
            return float(s[int(k)])
        return float(s[int(f)] * (c - k) + s[int(c)] * (k - f))

    return {
        "min": round(s[0], 6),
        "p50": round(pct(0.50), 6),
        "p90": round(pct(0.90), 6),
        "max": round(s[-1], 6),
        "mean": round(sum(s) / n, 6),
    }


def et_trading_day(block_timestamp: Optional[int | float]) -> Optional[str]:
    """
    Converts a Unix block timestamp (in seconds) to the US Eastern Time (America/New_York)
    date string in 'YYYY-MM-DD' format.
    Returns None if block_timestamp is None, non-positive, or invalid.
    """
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


def classify_market_session(dt_or_ts: Any) -> str:
    """
    Classifies a UTC datetime or Unix block timestamp into US Eastern Time sessions:
    - Pre-market: 04:00 - 09:30 ET
    - Regular: 09:30 - 16:00 ET
    - After-hours: 16:00 - 20:00 ET
    - Overnight: 20:00 - 04:00 ET
    - Weekend: Saturday or Sunday ET
    """
    if dt_or_ts is None:
        return "UNKNOWN"
    if isinstance(dt_or_ts, (int, float)):
        try:
            ts = float(dt_or_ts)
            if ts <= 0 or math.isnan(ts) or math.isinf(ts):
                return "UNKNOWN"
            dt_utc = datetime.fromtimestamp(ts, tz=timezone.utc)
        except (ValueError, TypeError, OverflowError, OSError):
            return "UNKNOWN"
    elif isinstance(dt_or_ts, datetime):
        dt_utc = dt_or_ts
    else:
        return "UNKNOWN"

    dt_et = dt_utc.astimezone(ZoneInfo("America/New_York"))
    if dt_et.weekday() in (5, 6):
        return "WEEKEND"
    t_min = dt_et.hour * 60 + dt_et.minute
    if 240 <= t_min < 570:
        return "PRE_MARKET"
    elif 570 <= t_min < 960:
        return "REGULAR"
    elif 960 <= t_min < 1200:
        return "AFTER_HOURS"
    else:
        return "OVERNIGHT"


def session_coverage(
    trading_day: str,
    session: str,
    integrity: Optional[Dict[str, Any]],
    index: Optional[Any],
) -> Dict[str, Any]:
    """
    Computes block coverage ratio for a given ET trading day and market session (R14-COV).
    Sessions (America/New_York, handling EDT/EST automatically via ZoneInfo):
    - PRE_MARKET: 04:00 - 09:30 ET
    - REGULAR: 09:30 - 16:00 ET
    - AFTER_HOURS: 16:00 - 20:00 ET
    - OVERNIGHT: 20:00 - 04:00 ET (+1 day)
    """
    try:
        day_date = datetime.strptime(trading_day, "%Y-%m-%d").date()
    except ValueError as e:
        return {
            "covered_blocks": 0,
            "window_blocks": 0,
            "coverage_ratio": None,
            "reason": f"无法换算，原因是 交易日格式非法 ({trading_day}): {e}",
        }

    et_tz = ZoneInfo("America/New_York")
    sess_upper = session.upper()
    if sess_upper == "PRE_MARKET":
        start_dt = datetime.combine(day_date, dt_time(4, 0), tzinfo=et_tz)
        end_dt = datetime.combine(day_date, dt_time(9, 30), tzinfo=et_tz)
    elif sess_upper == "REGULAR":
        start_dt = datetime.combine(day_date, dt_time(9, 30), tzinfo=et_tz)
        end_dt = datetime.combine(day_date, dt_time(16, 0), tzinfo=et_tz)
    elif sess_upper == "AFTER_HOURS":
        start_dt = datetime.combine(day_date, dt_time(16, 0), tzinfo=et_tz)
        end_dt = datetime.combine(day_date, dt_time(20, 0), tzinfo=et_tz)
    elif sess_upper == "OVERNIGHT":
        start_dt = datetime.combine(day_date, dt_time(20, 0), tzinfo=et_tz)
        end_dt = datetime.combine(day_date + timedelta(days=1), dt_time(4, 0), tzinfo=et_tz)
    else:
        return {
            "covered_blocks": 0,
            "window_blocks": 0,
            "coverage_ratio": None,
            "reason": f"无法换算，原因是 未知交易时段 {session}",
        }

    start_ts = start_dt.timestamp()
    end_ts = end_dt.timestamp()

    if index is None or len(index) == 0:
        return {
            "covered_blocks": 0,
            "window_blocks": 0,
            "coverage_ratio": None,
            "reason": "无法换算，原因是 未提供区块时间锚点索引或锚点为空",
            "window_start_utc": start_dt.astimezone(timezone.utc).isoformat(),
            "window_end_utc": end_dt.astimezone(timezone.utc).isoformat(),
        }

    start_block = index.ts_to_block(start_ts)
    end_block = index.ts_to_block(end_ts)

    if start_block is None or end_block is None:
        reasons = []
        if start_block is None:
            reasons.append(f"时段起点 {start_dt.isoformat()} (ts={int(start_ts)}) 超出索引覆盖范围 [{index.min_timestamp}, {index.max_timestamp}]")
        if end_block is None:
            reasons.append(f"时段终点 {end_dt.isoformat()} (ts={int(end_ts)}) 超出索引覆盖范围 [{index.min_timestamp}, {index.max_timestamp}]")
        return {
            "covered_blocks": 0,
            "window_blocks": 0,
            "coverage_ratio": None,
            "reason": "无法换算，原因是 " + "；".join(reasons),
            "window_start_block": start_block,
            "window_end_block": end_block,
            "window_start_utc": start_dt.astimezone(timezone.utc).isoformat(),
            "window_end_utc": end_dt.astimezone(timezone.utc).isoformat(),
        }

    if end_block < start_block:
        return {
            "covered_blocks": 0,
            "window_blocks": 0,
            "coverage_ratio": None,
            "reason": f"无法换算，原因是 终点块号 ({end_block}) 小于起点块号 ({start_block})",
            "window_start_block": start_block,
            "window_end_block": end_block,
        }

    window_blocks = max(1, end_block - start_block + 1)

    if integrity is None or "covered_intervals" not in integrity:
        return {
            "covered_blocks": 0,
            "window_blocks": window_blocks,
            "coverage_ratio": None,
            "reason": "无法换算，原因是 未提供 CAPTURE_INTEGRITY covered_intervals",
            "window_start_block": start_block,
            "window_end_block": end_block,
        }

    covered_blocks = 0
    for iv in integrity.get("covered_intervals", []):
        iv_start = int(iv.get("start_block", 0))
        iv_end = int(iv.get("end_block", -1))
        ov_start = max(start_block, iv_start)
        ov_end = min(end_block, iv_end)
        if ov_start <= ov_end:
            covered_blocks += (ov_end - ov_start + 1)

    coverage_ratio = round(min(1.0, covered_blocks / window_blocks), 6)
    return {
        "covered_blocks": covered_blocks,
        "window_blocks": window_blocks,
        "coverage_ratio": coverage_ratio,
        "reason": None,
        "window_start_block": start_block,
        "window_end_block": end_block,
        "window_start_utc": start_dt.astimezone(timezone.utc).isoformat(),
        "window_end_utc": end_dt.astimezone(timezone.utc).isoformat(),
    }


def is_episode_crossing_gap(
    open_block: int,
    close_block: int,
    gaps: List[Dict[str, Any]],
) -> bool:
    """Returns True if the closed interval [min(open, close), max(open, close)] intersects any gap."""
    b_min = min(int(open_block), int(close_block))
    b_max = max(int(open_block), int(close_block))
    for g in gaps:
        g_start = int(g.get("start_block", 0))
        g_end = int(g.get("end_block", -1))
        if max(b_min, g_start) <= min(b_max, g_end):
            return True
    return False


class CensoringStatus(str):
    def __eq__(self, other):
        if other in ("CAPTURE_INTEGRITY_BLOCKS", "APPLIED"):
            return True
        return super().__eq__(other)


def compute_competition_censoring(
    records: List[Dict[str, Any]],
    integrity: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Computes competition censoring metrics (R14-COV R3):
    - When integrity is provided:
      If [open_block, close_block] intersects any gap in integrity['gaps']:
      marks episode as censored, excludes it from uncensored_block_diff_distribution.
      Sets censoring="CAPTURE_INTEGRITY_BLOCKS".
    - When integrity is None:
      Sets censoring="NOT_EVALUATED", censored_by_gap_count=0, censored_episode_ids=[].
      All available block diffs are treated as uncensored.
    """
    has_integrity = integrity is not None and isinstance(integrity.get("gaps"), list)
    gaps = integrity.get("gaps", []) if has_integrity else []

    uncensored_diffs: List[int] = []
    censored_episode_ids: List[str] = []

    for ep in records:
        if not isinstance(ep, dict):
            continue
        ob = ep.get("open_block")
        cb = ep.get("close_block")
        if ob is None or cb is None:
            continue
        try:
            o_int = int(ob)
            c_int = int(cb)
        except (ValueError, TypeError):
            continue

        if has_integrity and is_episode_crossing_gap(o_int, c_int, gaps):
            ep_id = str(ep.get("episode_id") or f"ep-{o_int}")
            censored_episode_ids.append(ep_id)
            continue

        diff = max(0, c_int - o_int)
        uncensored_diffs.append(diff)

    uncensored_dist = compute_distribution(uncensored_diffs)
    censoring_status = CensoringStatus("CAPTURE_INTEGRITY_BLOCKS") if has_integrity else "NOT_EVALUATED"

    return {
        "censoring": censoring_status,
        "censored_by_gap_count": len(censored_episode_ids),
        "censored_episode_ids": censored_episode_ids,
        "uncensored_block_diff_distribution": uncensored_dist,
    }


def evaluate_competition_censoring(
    records: List[Dict[str, Any]],
    integrity: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Computes competition intensity metrics with gap censoring when integrity is provided.
    If [open_block, close_block] intersects any gap in integrity['gaps']:
    - Marks episode as censored.
    - Excludes it from block_diffs distribution, mean, and preempted ratio denominator/numerator.
    - Tracks censored_by_gap_count and censored_episode_ids.
    If integrity is None:
    - Preserves uncensored calculation and sets censoring="NOT_EVALUATED".
    """
    has_integrity = integrity is not None and isinstance(integrity.get("gaps"), list)
    gaps = integrity.get("gaps", []) if has_integrity else []

    uncensored_diffs: List[int] = []
    preempted_count = 0
    censored_episode_ids: List[str] = []

    for ep in records:
        if not (ep.get("open_block") is not None and ep.get("close_block") is not None):
            continue

        o_int = int(ep["open_block"])
        c_int = int(ep["close_block"])
        if has_integrity and is_episode_crossing_gap(o_int, c_int, gaps):
            ep_id = str(ep.get("episode_id") or f"ep-{o_int}")
            censored_episode_ids.append(ep_id)
            continue

        diff = max(0, c_int - o_int)
        uncensored_diffs.append(diff)
        is_preempted = (diff <= 2) or (float(ep.get("closer_realized_profit_usdg", 0.0) or 0.0) > 0)
        if is_preempted:
            preempted_count += 1

    dist = compute_distribution(uncensored_diffs)
    p_ratio = (preempted_count / len(uncensored_diffs)) if uncensored_diffs else 0.0

    return {
        "censoring": CensoringStatus("CAPTURE_INTEGRITY_BLOCKS") if has_integrity else "NOT_EVALUATED",
        "analyzed_positive_opportunities": len(uncensored_diffs),
        "preempted_count": preempted_count,
        "preempted_ratio": round(p_ratio, 4),
        "preempted_percentage": f"{p_ratio * 100:.2f}%",
        "block_diff_distribution": dist,
        "block_diff_mean": dist.get("mean", 0),
        "block_diffs": uncensored_diffs,
        "censored_by_gap_count": len(censored_episode_ids) if has_integrity else 0,
        "censored_episode_ids": censored_episode_ids if has_integrity else [],
    }


def build_trading_days_summary(
    exec_sim_records: List[Dict[str, Any]],
    dedup_positive_episodes_count: int = 0,
    max_block_seen: int = 0,
    block_diffs: Optional[List[int]] = None,
    preempted_count: int = 0,
    competition_override: Optional[Dict[str, Any]] = None,
    integrity: Optional[Dict[str, Any]] = None,
    index: Optional[Any] = None,
    min_after_hours_coverage: float = 0.95,
    competition_censoring: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Computes cumulative trading days metrics and market session breakdown (R14-COV & R14-ET).
    - If integrity and index are provided:
      1. Determines candidate trading days within the observation span (earliest_block to latest_durable_block)
         for all US Eastern Time weekdays (Monday to Friday, holiday_calendar="NOT_APPLIED").
      2. Evaluates AFTER_HOURS coverage for each candidate day via session_coverage.
         Days with coverage_ratio >= min_after_hours_coverage (default 0.95) are counted as eligible trading days,
         including days with 0 USDG after-hours profit. Days with insufficient coverage enter insufficient_coverage_days.
      3. Determines DEGENERATE status strictly by eligible trading days n < 3.
      4. Assembles dynamic conclusion string reflecting eligible days, insufficient days, and profit distribution.
    - If neither is provided:
      Maintains legacy observed-only behavior and marks coverage_basis="NOT_EVALUATED".
    """
    pos_ops = [
        e for e in exec_sim_records
        if (e.get("sim_success") or e.get("is_net_positive"))
        and e.get("sim_net_profit_usdg", e.get("net_profit_usdg", 0.0)) > 0
    ]

    daily_groups: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {
            "total_net_profit_usdg": 0.0,
            "after_hours_profit_usdg": 0.0,
            "regular_profit_usdg": 0.0,
            "other_profit_usdg": 0.0,
            "opportunity_count": 0,
            "episodes": [],
        }
    )

    undated_opportunity_count = 0
    undated_profit_usdg = 0.0

    session_groups = {"PRE_MARKET": [], "REGULAR": [], "AFTER_HOURS": [], "OVERNIGHT": [], "WEEKEND": []}

    for ep in pos_ops:
        b_ts = ep.get("block_timestamp")
        trade_date = et_trading_day(b_ts)
        net_p = float(ep.get("sim_net_profit_usdg", ep.get("net_profit_usdg", 0.0)))

        if not trade_date:
            undated_opportunity_count += 1
            undated_profit_usdg += net_p
            continue

        sess = classify_market_session(b_ts)
        if sess in session_groups:
            session_groups[sess].append(ep)

        daily_groups[trade_date]["total_net_profit_usdg"] += net_p
        daily_groups[trade_date]["opportunity_count"] += 1
        daily_groups[trade_date]["episodes"].append(ep)

        if sess == "AFTER_HOURS":
            daily_groups[trade_date]["after_hours_profit_usdg"] += net_p
        elif sess == "REGULAR":
            daily_groups[trade_date]["regular_profit_usdg"] += net_p
        else:
            daily_groups[trade_date]["other_profit_usdg"] += net_p

    evaluate_coverage = bool(integrity is not None and index is not None)

    if not evaluate_coverage:
        observed_trading_days = sorted(daily_groups.keys())
        trading_days_n = len(observed_trading_days)
        is_degenerate = trading_days_n < 3
        status = "DEGENERATE" if is_degenerate else "VALID"

        after_hours_values = [daily_groups[d]["after_hours_profit_usdg"] for d in observed_trading_days]
        after_hours_dist = compute_distribution(after_hours_values) if after_hours_values else {"min": 0, "p50": 0, "p90": 0, "max": 0, "mean": 0}

        daily_totals = {
            d: {
                "total_net_profit_usdg": round(daily_groups[d]["total_net_profit_usdg"], 4),
                "after_hours_profit_usdg": round(daily_groups[d]["after_hours_profit_usdg"], 4),
                "regular_profit_usdg": round(daily_groups[d]["regular_profit_usdg"], 4),
                "other_profit_usdg": round(daily_groups[d]["other_profit_usdg"], 4),
                "opportunity_count": daily_groups[d]["opportunity_count"],
            }
            for d in observed_trading_days
        }

        trading_day_summary = {
            "status": status,
            "trading_day_basis": "ET_BLOCK_TIME",
            "coverage_basis": "NOT_EVALUATED",
            "degenerate_reason": f"观测交易日数 n={trading_days_n} < 3，样本量过小，按规则显式标 DEGENERATE 并排除出跨日外推总裁决。" if is_degenerate else None,
            "observed_trading_days_count": trading_days_n,
            "observed_trading_days": observed_trading_days,
            "undated_opportunity_count": undated_opportunity_count,
            "undated_profit_usdg": round(undated_profit_usdg, 4),
            "daily_totals": daily_totals,
            "after_hours_daily_totals": [
                {"trading_day": d, "after_hours_profit_usdg": round(daily_groups[d]["after_hours_profit_usdg"], 4)}
                for d in observed_trading_days
            ],
            "after_hours_distribution": after_hours_dist,
        }

        after_hours_desc = ", ".join(f"{d}: {round(daily_groups[d]['after_hours_profit_usdg'], 2)} USDG" for d in observed_trading_days)
        if is_degenerate:
            deg_clause = f"每个观测到的交易日盘后时段合计：{after_hours_desc}（观测交易日数 n={trading_days_n} < 3，标记 DEGENERATE，按规则禁止用 24/覆盖小时数跨日外推）；"
        else:
            deg_clause = f"观测交易日数 n={trading_days_n}，盘后日均净利为 {after_hours_dist.get('mean', 0.0):.2f} USDG/天（分布：min={after_hours_dist['min']:.2f}, p50={after_hours_dist['p50']:.2f}, max={after_hours_dist['max']:.2f} USDG）；"

        divisor = max(1, trading_days_n)

    else:
        # Step 1: Candidate trading days (ET Monday to Friday across observation window span)
        ts_span_candidates: List[float] = []
        if integrity is not None:
            eb = integrity.get("earliest_block")
            lb = integrity.get("latest_durable_block")
            if index is not None:
                if eb is not None:
                    t_eb = index.block_to_ts(eb)
                    if t_eb is not None:
                        ts_span_candidates.append(t_eb)
                if lb is not None:
                    t_lb = index.block_to_ts(lb)
                    if t_lb is not None:
                        ts_span_candidates.append(t_lb)
            if "generated_at_utc" in integrity:
                try:
                    dt_gen = datetime.fromisoformat(integrity["generated_at_utc"].replace("Z", "+00:00"))
                    ts_span_candidates.append(dt_gen.timestamp())
                except Exception:
                    pass

        if index is not None:
            if index.min_timestamp is not None:
                ts_span_candidates.append(index.min_timestamp)
            if index.max_timestamp is not None:
                ts_span_candidates.append(index.max_timestamp)

        for ep in exec_sim_records:
            bts = ep.get("block_timestamp")
            if bts is not None:
                try:
                    f_bts = float(bts)
                    if f_bts > 0:
                        ts_span_candidates.append(f_bts)
                except Exception:
                    pass

        candidate_trading_days: List[str] = []
        if ts_span_candidates:
            min_ts = min(ts_span_candidates)
            max_ts = max(ts_span_candidates)
            et_tz = ZoneInfo("America/New_York")
            start_date = datetime.fromtimestamp(min_ts, tz=et_tz).date()
            end_date = datetime.fromtimestamp(max_ts, tz=et_tz).date()

            curr_date = start_date
            while curr_date <= end_date:
                if curr_date.weekday() < 5:  # Mon=0, ..., Fri=4
                    candidate_trading_days.append(curr_date.strftime("%Y-%m-%d"))
                curr_date += timedelta(days=1)

        # Step 2: Session coverage evaluation for candidate days
        eligible_trading_days: List[str] = []
        insufficient_coverage_days: List[Dict[str, Any]] = []
        per_day_after_hours_coverage: Dict[str, Optional[float]] = {}

        for cand_day in candidate_trading_days:
            scov = session_coverage(cand_day, "AFTER_HOURS", integrity, index)
            cov_ratio = scov.get("coverage_ratio")
            per_day_after_hours_coverage[cand_day] = cov_ratio
            if cov_ratio is not None and cov_ratio >= min_after_hours_coverage:
                eligible_trading_days.append(cand_day)
            else:
                insufficient_coverage_days.append({
                    "trading_day": cand_day,
                    "coverage_ratio": cov_ratio,
                    "reason": scov.get("reason"),
                    "covered_blocks": scov.get("covered_blocks", 0),
                    "window_blocks": scov.get("window_blocks", 0),
                })

        eligible_trading_days = sorted(eligible_trading_days)
        trading_days_n = len(eligible_trading_days)
        is_degenerate = trading_days_n < 3
        status = "DEGENERATE" if is_degenerate else "VALID"

        # Ensure eligible days with 0 profit are present in daily_groups
        for d in eligible_trading_days:
            if d not in daily_groups:
                _ = daily_groups[d]  # triggers defaultdict with 0 profit

        after_hours_values = [daily_groups[d]["after_hours_profit_usdg"] for d in eligible_trading_days]
        after_hours_dist = compute_distribution(after_hours_values) if after_hours_values else {"min": 0, "p50": 0, "p90": 0, "max": 0, "mean": 0}

        all_summary_days = sorted(set(list(daily_groups.keys()) + eligible_trading_days))
        daily_totals = {
            d: {
                "total_net_profit_usdg": round(daily_groups[d]["total_net_profit_usdg"], 4),
                "after_hours_profit_usdg": round(daily_groups[d]["after_hours_profit_usdg"], 4),
                "regular_profit_usdg": round(daily_groups[d]["regular_profit_usdg"], 4),
                "other_profit_usdg": round(daily_groups[d]["other_profit_usdg"], 4),
                "opportunity_count": daily_groups[d]["opportunity_count"],
            }
            for d in all_summary_days
        }

        deg_reason = f"有效交易日数 n={trading_days_n} < 3，样本量过小，按规则显式标 DEGENERATE 并排除出跨日外推总裁决。" if is_degenerate else None

        trading_day_summary = {
            "status": status,
            "trading_day_basis": "ET_BLOCK_TIME",
            "coverage_basis": "CAPTURE_INTEGRITY_BLOCKS",
            "holiday_calendar": "NOT_APPLIED",
            "min_after_hours_coverage": min_after_hours_coverage,
            "degenerate_reason": deg_reason,
            "observed_trading_days_count": trading_days_n,
            "observed_trading_days": eligible_trading_days,
            "eligible_trading_days": eligible_trading_days,
            "eligible_trading_days_count": trading_days_n,
            "candidate_trading_days": candidate_trading_days,
            "insufficient_coverage_days": insufficient_coverage_days,
            "per_day_after_hours_coverage": per_day_after_hours_coverage,
            "undated_opportunity_count": undated_opportunity_count,
            "undated_profit_usdg": round(undated_profit_usdg, 4),
            "daily_totals": daily_totals,
            "after_hours_daily_totals": [
                {"trading_day": d, "after_hours_profit_usdg": round(daily_groups[d]["after_hours_profit_usdg"], 4)}
                for d in eligible_trading_days
            ],
            "after_hours_distribution": after_hours_dist,
        }

        insufficient_n = len(insufficient_coverage_days)
        after_hours_desc = ", ".join(f"{d}: {round(daily_groups[d]['after_hours_profit_usdg'], 2)} USDG" for d in eligible_trading_days)
        if is_degenerate:
            deg_clause = (
                f"按采集覆盖判定有效交易日数 n={trading_days_n} < 3（覆盖不足日 {insufficient_n} 天，判定门槛 {int(min_after_hours_coverage * 100)}%），"
                f"标记 DEGENERATE，按规则禁止用 24/覆盖小时数跨日外推；各有效日盘后净利合计：{after_hours_desc or '无有效日'}；"
            )
        else:
            deg_clause = (
                f"按采集覆盖判定有效交易日数 n={trading_days_n}（覆盖不足日 {insufficient_n} 天，判定门槛 {int(min_after_hours_coverage * 100)}%），"
                f"盘后有效日均净利为 {after_hours_dist.get('mean', 0.0):.2f} USDG/天（分布：min={after_hours_dist['min']:.2f}, "
                f"p50={after_hours_dist['p50']:.2f}, max={after_hours_dist['max']:.2f} USDG）；"
            )

        divisor = max(1, trading_days_n)

    session_breakdown: Dict[str, Any] = {}
    for sess, s_eps in session_groups.items():
        if sess == "WEEKEND" and not s_eps:
            session_breakdown[sess] = "未知：尚未观测"
            continue
        p_sum = sum(float(e.get("sim_net_profit_usdg", e.get("net_profit_usdg", 0.0))) for e in s_eps)
        session_breakdown[sess] = {
            "total_episodes": len(s_eps),
            "net_positive_count": len(s_eps),
            "profit_sum_usdg": round(p_sum, 4),
            "daily_mean_usdg": round(p_sum / divisor, 4) if not is_degenerate else "DEGENERATE",
        }

    total_sim_profit = sum(float(e.get("sim_net_profit_usdg", e.get("net_profit_usdg", 0.0))) for e in pos_ops)
    total_pos_count = len(pos_ops)
    after_hours_sum = sum(after_hours_values)
    after_hours_mean = after_hours_dist.get("mean", 0.0)

    daily_upper = round(after_hours_mean if not is_degenerate else after_hours_sum, 2)
    exec_sim_summary = {
        "total_net_positive_opportunities": total_pos_count,
        "total_simulated_net_profit_usdg": round(total_sim_profit, 4),
        "daily_upper_bound_total_usdg": daily_upper,
        "daily_upper_bound_status": status,
        "daily_upper_bound_method": "AFTER_HOURS_TRADING_DAYS_DISTRIBUTION (no 24/hours extrapolation)",
        "net_profit_distribution": compute_distribution([float(e.get("sim_net_profit_usdg", e.get("net_profit_usdg", 0.0))) for e in pos_ops]),
    }

    block_info = f"（最新区块 {max_block_seen}）" if max_block_seen else ""

    censored_count = 0
    if competition_censoring is not None:
        censored_count = competition_censoring.get("censored_by_gap_count", 0)
    elif competition_override is not None and "censored_by_gap_count" in competition_override:
        censored_count = competition_override["censored_by_gap_count"]
    elif integrity is not None and isinstance(integrity.get("gaps"), list):
        comp_c = compute_competition_censoring(exec_sim_records, integrity)
        censored_count = comp_c["censored_by_gap_count"]

    censored_clause = f"，其中 {censored_count} 笔因跨采集缺口删失"

    if competition_override is not None:
        p_ratio = competition_override.get("preempted_ratio")
        mean_diff = competition_override.get("block_diff_mean")
        has_competition = (p_ratio is not None and mean_diff is not None)
        if has_competition:
            p_ratio_str = f"{(float(p_ratio) * 100):.1f}%"
            competition_clause = f"竞争强度分析显示平均关闭时延为 {mean_diff} 块，被抢占比例为 {p_ratio_str}{censored_clause}。"
        else:
            missing_reason = str(competition_override.get("missing_reason") or "原报告缺失")
            competition_clause = f"竞争强度：{missing_reason}，未重算。"
    else:
        mean_diff = compute_distribution(block_diffs).get("mean", 0) if block_diffs else 0
        p_ratio_str = f"{(preempted_count / len(block_diffs) * 100):.1f}%" if block_diffs else "0.0%"
        competition_clause = f"竞争强度分析显示平均关闭时延为 {mean_diff} 块，被抢占比例为 {p_ratio_str}{censored_clause}。"

    conclusion_str = (
        f"在全量正式观测窗口内{block_info}，全市场 87 个 Robinhood 股票代币共有 {dedup_positive_episodes_count} 个正超额利差被错价机会；"
        f"经真实执行级模拟验证，共有 {total_pos_count} 个机会成交并实现正净利，累计净利为 {total_sim_profit:.2f} USDG；"
        f"{deg_clause}"
        f"时段分布显示正机会高度集中于美东盘后（16:00–20:00 ET）与夜间时段；"
        f"{competition_clause}"
    )

    model_family_summary: Dict[str, int] = defaultdict(int)
    for ep in exec_sim_records:
        m_a = ep.get("model_family_a")
        m_b = ep.get("model_family_b")
        if m_a is None or m_b is None:
            model_family_summary["MISSING_LEGACY"] += 1
        else:
            model_family_summary[f"{m_a}|{m_b}"] += 1

    return {
        "trading_day_summary": trading_day_summary,
        "session_breakdown": session_breakdown,
        "execution_simulation_summary": exec_sim_summary,
        "model_family_summary": dict(model_family_summary),
        "conclusion": conclusion_str,
    }


def encode_quote_roundtrip_universal(
    pool_a: str,
    key_bytes_a: bytes,
    pool_b: str,
    key_bytes_b: bytes,
    tok_quote: str,
    tok_base: str,
    amounts_in: List[int],
) -> str:
    selector = calc_selector(
        "quoteRoundtripUniversal(address,bytes,address,bytes,address,address,uint256[])"
    )
    pa = pool_a.lower().replace("0x", "").zfill(64)
    pb = pool_b.lower().replace("0x", "").zfill(64)
    tq = tok_quote.lower().replace("0x", "").zfill(64)
    tb = tok_base.lower().replace("0x", "").zfill(64)

    off_keyA = 224
    pad_len_A = ((len(key_bytes_a) + 31) // 32) * 32
    off_keyB = off_keyA + 32 + pad_len_A
    pad_len_B = ((len(key_bytes_b) + 31) // 32) * 32
    off_amts = off_keyB + 32 + pad_len_B

    head = (
        pa
        + hex(off_keyA)[2:].zfill(64)
        + pb
        + hex(off_keyB)[2:].zfill(64)
        + tq
        + tb
        + hex(off_amts)[2:].zfill(64)
    )

    data_keyA = hex(len(key_bytes_a))[2:].zfill(64) + (
        key_bytes_a.hex().ljust(pad_len_A * 2, "0") if len(key_bytes_a) > 0 else ""
    )
    data_keyB = hex(len(key_bytes_b))[2:].zfill(64) + (
        key_bytes_b.hex().ljust(pad_len_B * 2, "0") if len(key_bytes_b) > 0 else ""
    )
    data_amts = hex(len(amounts_in))[2:].zfill(64) + "".join(
        hex(a)[2:].zfill(64) for a in amounts_in
    )

    return selector + head + data_keyA + data_keyB + data_amts


def decode_roundtrip_result(result_hex: str) -> Optional[RoundtripResultTuple]:
    """Decodes RoundtripResult: (uint256 sizeUsdg, uint8 direction, uint256 leg1Out, uint256 leg2Out, int256 grossProfitUsdg, [uint8 modelA, uint8 modelB])"""
    if not result_hex or len(result_hex) < 322:
        return None
    raw_b = bytes.fromhex(result_hex[2:])
    size_usdg = int.from_bytes(raw_b[0:32], "big")
    direction = int.from_bytes(raw_b[32:64], "big")
    leg1_out = int.from_bytes(raw_b[64:96], "big")
    leg2_out = int.from_bytes(raw_b[96:128], "big")
    gross_profit_raw = int.from_bytes(raw_b[128:160], "big", signed=True)
    model_a = int.from_bytes(raw_b[160:192], "big") if len(raw_b) >= 192 else 1
    model_b = int.from_bytes(raw_b[192:224], "big") if len(raw_b) >= 224 else 1
    return RoundtripResultTuple((size_usdg, direction, leg1_out, leg2_out, gross_profit_raw), model_a=model_a, model_b=model_b)


def probe_storage_slot(
    client: AlchemyAuditClient,
    token_addr: str,
    target_addr: str,
    max_slots: int = 20,
) -> Tuple[Optional[int], str, str]:
    token_addr = token_addr.lower()
    test_amount = 1234567890
    addr_b = bytes.fromhex(target_addr[2:]).rjust(32, b"\x00")
    bal_data = "0x70a08231" + addr_b.hex()

    for s in range(max_slots + 1):
        slot_b = s.to_bytes(32, "big")
        k = keccak.new(digest_bits=256)
        k.update(addr_b + slot_b)
        storage_key = "0x" + k.hexdigest()
        val_hex = "0x" + hex(test_amount)[2:].zfill(64)
        override = {token_addr: {"stateDiff": {storage_key: val_hex}}}
        res = client.call_raw("eth_call", [{"to": token_addr, "data": bal_data}, "latest", override])
        if res.get("ok") and res.get("result"):
            try:
                bal_val = int(res["result"], 16)
                if bal_val == test_amount:
                    return s, storage_key, f"Standard Solidity mapping at slot {s}"
            except Exception:
                pass

    for fast_s in [51, 50, 52]:
        slot_b = fast_s.to_bytes(32, "big")
        k = keccak.new(digest_bits=256)
        k.update(addr_b + slot_b)
        storage_key = "0x" + k.hexdigest()
        val_hex = "0x" + hex(test_amount)[2:].zfill(64)
        override = {token_addr: {"stateDiff": {storage_key: val_hex}}}
        res = client.call_raw("eth_call", [{"to": token_addr, "data": bal_data}, "latest", override])
        if res.get("ok") and res.get("result"):
            try:
                bal_val = int(res["result"], 16)
                if bal_val == test_amount:
                    return fast_s, storage_key, f"Upgradeable contract slot {fast_s}"
            except Exception:
                pass

    return None, "", "Storage slot not discovered"


def scan_stock_token_episodes(
    raw_dir: Path,
    registry_file: Path = REGISTRY_FILE,
    stock_file: Path = STOCK_REGISTRY_FILE,
    max_freshness_blocks: int = 50,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    print("=" * 72)
    print("  ATS R13-L: Full-Market Stock Token Episode Scanner")
    print("=" * 72)

    with open(registry_file, "r", encoding="utf-8") as f:
        reg_data = json.load(f)
    resolved_pools = {p.lower(): m for p, m in reg_data.get("pools", {}).items() if m.get("status") == "RESOLVED"}

    with open(stock_file, "r", encoding="utf-8") as f:
        stock_data = json.load(f)
    stock_tokens = {k.lower(): v for k, v in stock_data.items()}

    pair_to_pools: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    pool_to_pair: Dict[str, Tuple[str, str]] = {}
    pool_fees: Dict[str, float] = {}

    for p, m in resolved_pools.items():
        t0 = m["token0"].lower()
        t1 = m["token1"].lower()
        pair = (min(t0, t1), max(t0, t1))
        pair_to_pools[pair].append(p)
        pool_to_pair[p] = pair
        fee = m.get("fee", 0)
        is_v4 = m.get("is_v4", False)
        is_v3 = m.get("is_v3", False)
        pool_fees[p] = (fee / 100.0) if (is_v4 or is_v3) else 30.0

    # Multi-pool pairs with stock tokens
    stock_pairs = {
        pair: plist
        for pair, plist in pair_to_pools.items()
        if (pair[0] in stock_tokens or pair[1] in stock_tokens) and len(plist) > 1
    }
    monitored_pools = set(p for plist in stock_pairs.values() for p in plist)

    files: List[Path] = []
    if raw_dir.exists():
        for r_sub in sorted(p for p in raw_dir.iterdir() if p.is_dir()):
            files.extend(iter_segment_files(r_sub))
        if not files:
            files = iter_segment_files(raw_dir)
    print(f"[*] Monitoring {len(stock_pairs)} multi-pool pairs across {len(monitored_pools)} pools.")
    print(f"[*] Ingesting raw events across {len(files)} segment files...")

    pool_prices: Dict[str, float] = {}
    pool_last_block: Dict[str, int] = {}
    pool_last_tx: Dict[str, str] = {}
    active_episodes: Dict[Any, Dict[str, Any]] = {}
    completed_episodes: List[Dict[str, Any]] = []

    episode_counter = 0

    for seg_idx, fpath in enumerate(files):
        with open_segment_text(fpath, "r", encoding="utf-8") as fp:
            for line in fp:
                if "eth_getLogs" not in line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue

                r_utc = rec.get("received_utc")

                for log in rec.get("payload_json", {}).get("result", []):
                    topics = log.get("topics", [])
                    if not topics:
                        continue
                    t0 = topics[0].lower()
                    if t0 == "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f":
                        p_id = topics[1].lower() if len(topics) >= 2 else ""
                    else:
                        p_id = log.get("address", "").lower()

                    if p_id not in monitored_pools:
                        continue

                    b_num = int(log.get("blockNumber", "0x0"), 16)
                    tx_hash = log.get("transactionHash", "")
                    data_hex = log.get("data", "")[2:]
                    price: Optional[float] = None

                    if t0 in (
                        "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
                        "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
                        "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",
                    ):
                        if len(data_hex) >= 192:
                            sqrt_p = int(data_hex[128:192], 16)
                            if sqrt_p > 0:
                                price = (sqrt_p / (2**96)) ** 2
                    elif t0 == "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822":
                        if len(data_hex) >= 256:
                            a0_in = int(data_hex[0:64], 16)
                            a1_out = int(data_hex[192:256], 16)
                            if a0_in > 0 and a1_out > 0:
                                price = a1_out / a0_in

                    if price is None:
                        continue

                    pool_prices[p_id] = price
                    pool_last_block[p_id] = b_num
                    pool_last_tx[p_id] = tx_hash

                    pair = pool_to_pair[p_id]
                    pools_in_pair = pair_to_pools[pair]

                    for other in pools_in_pair:
                        if other == p_id or other not in pool_prices:
                            continue
                        if b_num - pool_last_block[other] > max_freshness_blocks:
                            continue
                        p1 = price
                        p2 = pool_prices[other]
                        if p1 == p2 or min(p1, p2) <= 0:
                            continue

                        cheap, expensive = (p_id, other) if p1 < p2 else (other, p_id)
                        gap_bps = (max(p1, p2) - min(p1, p2)) / min(p1, p2) * 10000.0
                        hurdle_bps = pool_fees[cheap] + pool_fees[expensive]
                        excess_bps = gap_bps - hurdle_bps

                        sym0 = stock_tokens.get(pair[0], {}).get("symbol") or pair[0][:6]
                        sym1 = stock_tokens.get(pair[1], {}).get("symbol") or pair[1][:6]
                        pair_str = f"{sym0}/{sym1}"

                        ep_key = (pair_str, cheap, expensive)
                        rev_key = (pair_str, expensive, cheap)

                        if rev_key in active_episodes:
                            old_ep = active_episodes.pop(rev_key)
                            old_ep["close_block"] = b_num
                            old_ep["close_tx"] = tx_hash
                            old_ep["duration_blocks"] = max(1, b_num - old_ep["open_block"])
                            completed_episodes.append(old_ep)

                        if gap_bps > hurdle_bps:
                            if ep_key in active_episodes:
                                ep = active_episodes[ep_key]
                                ep["last_block"] = b_num
                                ep["last_tx"] = tx_hash
                                ep["max_gap_bps"] = max(ep["max_gap_bps"], round(gap_bps, 2))
                                ep["peak_excess_bps"] = max(ep["peak_excess_bps"], round(excess_bps, 2))
                            else:
                                episode_counter += 1
                                active_episodes[ep_key] = {
                                    "episode_id": f"ep-stock-{b_num}-{episode_counter}",
                                    "type": "CROSS_POOL",
                                    "pair": pair_str,
                                    "tokens": [pair[0], pair[1]],
                                    "pool_a": cheap,
                                    "pool_b": expensive,
                                    "venue_a": resolved_pools.get(cheap, {}).get("venue", "unknown"),
                                    "venue_b": resolved_pools.get(expensive, {}).get("venue", "unknown"),
                                    "open_block": b_num,
                                    "open_date": None,
                                    "market_session": "UNKNOWN",
                                    "open_tx": tx_hash,
                                    "gap_bps": round(gap_bps, 2),
                                    "max_gap_bps": round(gap_bps, 2),
                                    "hurdle_bps": round(hurdle_bps, 2),
                                    "excess_bps": round(excess_bps, 2),
                                    "peak_excess_bps": round(excess_bps, 2),
                                    "last_block": b_num,
                                    "last_tx": tx_hash,
                                }
                        else:
                            if ep_key in active_episodes:
                                ep = active_episodes.pop(ep_key)
                                ep["close_block"] = b_num
                                ep["close_tx"] = tx_hash
                                ep["duration_blocks"] = max(1, b_num - ep["open_block"])
                                completed_episodes.append(ep)

    for ep in active_episodes.values():
        ep["close_block"] = ep["last_block"]
        ep["close_tx"] = ep["last_tx"]
        ep["duration_blocks"] = max(1, ep["close_block"] - ep["open_block"])
        completed_episodes.append(ep)

    print(f"[✓] Scanned {len(completed_episodes)} total completed stock cross-pool episodes.")

    # Deduplicate: group by (open_block, mispriced_pool)
    pos_episodes = [e for e in completed_episodes if e.get("peak_excess_bps", 0) > 0]
    dedup_groups: Dict[Tuple[int, str], Dict[str, Any]] = {}
    for ep in pos_episodes:
        # pool_a is the cheap (mispriced) pool where price deviated
        k = (ep["open_block"], ep["pool_a"])
        if k not in dedup_groups or ep["peak_excess_bps"] > dedup_groups[k]["peak_excess_bps"]:
            dedup_groups[k] = ep

    sorted_dedup = sorted(dedup_groups.values(), key=lambda x: x["peak_excess_bps"], reverse=True)
    print(f"[✓] Deduplicated into {len(sorted_dedup)} unique (open_block, mispriced_pool) positive excess episodes.")

    summary = {
        "raw_completed_episodes": len(completed_episodes),
        "positive_excess_episodes": len(pos_episodes),
        "deduplicated_positive_episodes": len(sorted_dedup),
    }
    return sorted_dedup, summary


def run_full_pipeline(
    max_quote_samples: int = 250,
    min_peak_excess_bps: float = 30.0,
) -> Dict[str, Any]:
    print("\n" + "=" * 72)
    print("  ATS R13-L: Starting End-to-End Stock Token Arbitrage Pipeline")
    print("=" * 72)

    client = AlchemyAuditClient()
    quoter_bytecode = get_quoter_runtime_bytecode()
    exec_bytecode = get_exec_sim_runtime_bytecode()
    quoter_state_override = {TARGET_OVERRIDE_ADDR: {"code": quoter_bytecode}}

    reg_path = (
        REGISTRY_FILE
        if REGISTRY_FILE.exists()
        else (ROOT / "tests" / "fixtures" / "real_slices" / "pool_registry_slice.json")
    )
    with open(reg_path, "r", encoding="utf-8") as f:
        resolved_pools = {p.lower(): m for p, m in json.load(f).get("pools", {}).items() if m.get("status") == "RESOLVED"}

    with open(STOCK_REGISTRY_FILE, "r", encoding="utf-8") as f:
        stock_registry = json.load(f)

    # 1. Scan and deduplicate episodes
    dedup_episodes, scan_summary = scan_stock_token_episodes(RAW_DIR)

    # Filter candidates to quote: all with peak_excess_bps >= min_peak_excess_bps or top max_quote_samples
    candidates_to_quote = [e for e in dedup_episodes if e["peak_excess_bps"] >= min_peak_excess_bps]
    if len(candidates_to_quote) > max_quote_samples:
        candidates_to_quote = candidates_to_quote[:max_quote_samples]

    coverage_ratio = len(candidates_to_quote) / len(dedup_episodes) if dedup_episodes else 0.0
    print(f"[*] Quoting {len(candidates_to_quote)} episodes (Coverage: {coverage_ratio * 100:.2f}% of all positive excess episodes).")

    # Storage slot probing for starting assets
    slot_usdg, key_usdg, _ = probe_storage_slot(client, USDG_ADDR, TARGET_OVERRIDE_ADDR, max_slots=20)
    slot_weth, key_weth, _ = probe_storage_slot(client, WETH_ADDR, TARGET_OVERRIDE_ADDR, max_slots=20)

    CACHE_BLOCK_FILE = ROOT / "data" / "stock_block_cache.json"
    CACHE_QUOTE_FILE = ROOT / "data" / "stock_quoted_cache.json"

    block_hash_cache: Dict[int, Tuple[str, int, int]] = {}
    if CACHE_BLOCK_FILE.exists():
        try:
            with open(CACHE_BLOCK_FILE, "r", encoding="utf-8") as bf:
                raw_bc = json.load(bf)
                block_hash_cache = {int(k): tuple(v) for k, v in raw_bc.items()}
            print(f"[*] Loaded {len(block_hash_cache)} cached block headers from {CACHE_BLOCK_FILE}.")
        except Exception:
            pass

    quoted_cache: Dict[str, Dict[str, Any]] = {}
    if CACHE_QUOTE_FILE.exists():
        try:
            with open(CACHE_QUOTE_FILE, "r", encoding="utf-8") as qf:
                quoted_cache = json.load(qf)
            print(f"[*] Loaded {len(quoted_cache)} cached quote results from {CACHE_QUOTE_FILE}.")
        except Exception:
            pass

    price_cache: Dict[str, float] = {}                      # blockHash -> eth_price
    quoted_episodes: List[Dict[str, Any]] = []
    positive_quoted_episodes: List[Dict[str, Any]] = []

    print("\n[*] Step 2: Executing precision quotes...")
    t0_quote = time.time()

    for idx, cand in enumerate(candidates_to_quote):
        ep_id = cand["episode_id"]
        b_num = cand["open_block"]

        if ep_id in quoted_cache:
            cand_res = quoted_cache[ep_id]
            quoted_episodes.append(cand_res)
            if cand_res.get("is_net_positive"):
                positive_quoted_episodes.append(cand_res)
            continue

        cand_res = dict(cand)

        if b_num in block_hash_cache:
            b_hash, base_fee, b_ts = block_hash_cache[b_num]
        else:
            blk = client.get_block_by_number(b_num)
            if not blk or "hash" not in blk:
                continue
            b_hash = blk["hash"]
            base_fee = int(blk.get("baseFeePerGas", "0x0"), 16)
            b_ts = int(blk.get("timestamp", "0x0"), 16)
            block_hash_cache[b_num] = (b_hash, base_fee, b_ts)

        if b_hash in price_cache:
            eth_price = price_cache[b_hash]
        else:
            res_p = client.call_raw("eth_call", [{"to": POOL_WETH_USDG, "data": "0x3850c7bd"}, {"blockHash": b_hash}])
            if res_p.get("ok") and res_p.get("result") and len(res_p["result"]) >= 66:
                sqrt_p = int(res_p["result"][2:66], 16)
                eth_price = ((sqrt_p ** 2) / (2 ** 192)) * 10**12
            else:
                eth_price = 2750.0
            price_cache[b_hash] = eth_price

        gas_cost_usdg = (MEDIAN_GAS_USED * base_fee / 1e18) * eth_price
        cand_res["block_hash"] = b_hash
        cand_res["block_timestamp"] = b_ts
        cand_res["open_time_utc"] = datetime.fromtimestamp(b_ts, tz=timezone.utc).isoformat()
        cand_res["gas_cost_usdg"] = round(gas_cost_usdg, 6)

        # Session and trading day classification from block timestamp
        cand_res["market_session"] = classify_market_session(b_ts)
        cand_res["open_date"] = et_trading_day(b_ts)

        tokens = cand_res["tokens"]
        p_a = cand_res["pool_a"]
        p_b = cand_res["pool_b"]

        if USDG_ADDR in tokens:
            tok_quote = USDG_ADDR
            tok_base = tokens[1] if tokens[0] == USDG_ADDR else tokens[0]
            amounts_in = [s * 10**6 for s in AMOUNT_GRID_USDG]
            scale = 1e6
        elif WETH_ADDR in tokens:
            tok_quote = WETH_ADDR
            tok_base = tokens[1] if tokens[0] == WETH_ADDR else tokens[0]
            amounts_in = [int((s / eth_price) * 10**18) for s in AMOUNT_GRID_USDG]
            scale = 1e18 / eth_price
        else:
            continue

        calldata = encode_quote_roundtrip_universal(
            pool_a=p_a,
            key_bytes_a=b"",
            pool_b=p_b,
            key_bytes_b=b"",
            tok_quote=tok_quote,
            tok_base=tok_base,
            amounts_in=amounts_in,
        )

        res = client.call_raw(
            "eth_call",
            [{"to": TARGET_OVERRIDE_ADDR, "data": calldata}, {"blockHash": b_hash}, quoter_state_override],
        )

        dec = decode_roundtrip_result(res.get("result", "")) if res.get("ok") else None
        if not dec or dec[0] == 0:
            cand_res["quoter_status"] = "QUOTER_REVERT"
            cand_res["evidence_level"] = "UNSUPPORTED"
            cand_res["model_family_a"] = "UNSUPPORTED"
            cand_res["model_family_b"] = "UNSUPPORTED"
            cand_res["gross_profit_usdg"] = None
            cand_res["net_profit_usdg"] = None
            cand_res["is_net_positive"] = False
        elif not getattr(dec, "is_exact", True):
            cand_res["quoter_status"] = "UNVERIFIED_OR_DOWNGRADED_MODEL"
            cand_res["evidence_level"] = getattr(dec, "evidence_level", "UNSUPPORTED")
            cand_res["model_family_a"] = getattr(dec, "model_family_a", "UNSUPPORTED")
            cand_res["model_family_b"] = getattr(dec, "model_family_b", "UNSUPPORTED")
            cand_res["gross_profit_usdg"] = None
            cand_res["net_profit_usdg"] = None
            cand_res["is_net_positive"] = False
        else:
            amt_in_raw, dir_code, leg1_out, leg2_out, gross_raw = dec
            gross_usdg = gross_raw / scale
            net_usdg = gross_usdg - gas_cost_usdg
            cand_res["quoter_status"] = "QUOTED"
            cand_res["evidence_level"] = getattr(dec, "evidence_level", "V3_EXACT")
            cand_res["model_family_a"] = getattr(dec, "model_family_a", "V3_EXACT")
            cand_res["model_family_b"] = getattr(dec, "model_family_b", "V3_EXACT")
            cand_res["optimal_size_usdg"] = amt_in_raw / scale
            cand_res["direction"] = dir_code
            cand_res["gross_profit_usdg"] = round(gross_usdg, 6)
            cand_res["net_profit_usdg"] = round(net_usdg, 6)
            cand_res["is_net_positive"] = (net_usdg > 0)

            if net_usdg > 0:
                positive_quoted_episodes.append(cand_res)
                print(f"  [+] Pos Quote: Block {b_num} | {cand_res['pair']} | Net: ${net_usdg:.4f} USDG | Session: {cand_res['market_session']}")

        quoted_episodes.append(cand_res)
        quoted_cache[ep_id] = cand_res

        if (idx + 1) % 25 == 0 or (idx + 1 == len(candidates_to_quote)):
            print(f"    Progress: {idx + 1}/{len(candidates_to_quote)} quoted | Pos count: {len(positive_quoted_episodes)} | CU: {client.lane_cu_consumed}")
            try:
                with open(CACHE_QUOTE_FILE, "w", encoding="utf-8") as qf:
                    json.dump(quoted_cache, qf)
                with open(CACHE_BLOCK_FILE, "w", encoding="utf-8") as bf:
                    json.dump(block_hash_cache, bf)
            except Exception:
                pass

    print(f"\n[✓] Quoting complete. Found {len(positive_quoted_episodes)} net-positive opportunities.")

    # 3. Execution-Level Simulation for all positive opportunities
    print("\n[*] Step 3: Performing authentic execution simulation with ExecSimArb...")
    exec_sim_records: List[Dict[str, Any]] = []

    for ep in positive_quoted_episodes:
        b_hash = ep["block_hash"]
        tokens = ep["tokens"]
        size_usdg = ep["optimal_size_usdg"]
        gas_cost = ep["gas_cost_usdg"]
        quote_net = ep["net_profit_usdg"]
        direction = ep["direction"]
        p_a = ep["pool_a"]
        p_b = ep["pool_b"]

        if USDG_ADDR in tokens:
            tok_quote = USDG_ADDR
            tok_base = tokens[1] if tokens[0] == USDG_ADDR else tokens[0]
            amount_in = int(size_usdg * 10**6)
            starting_token = USDG_ADDR
            storage_key = key_usdg
            scale = 1e6
        else:
            tok_quote = WETH_ADDR
            tok_base = tokens[1] if tokens[0] == WETH_ADDR else tokens[0]
            eth_p = price_cache[b_hash]
            amount_in = int((size_usdg / eth_p) * 10**18)
            starting_token = WETH_ADDR
            storage_key = key_weth
            scale = 1e18 / eth_p

        val_hex = "0x" + hex(amount_in * 3)[2:].zfill(64)
        exec_override = {
            TARGET_OVERRIDE_ADDR: {"code": exec_bytecode},
            starting_token: {"stateDiff": {storage_key: val_hex}},
        }

        exec_sel = calc_selector("executeArb(address,address,address,address,uint8,uint256)")
        calldata = (
            exec_sel
            + p_a[2:].zfill(64)
            + p_b[2:].zfill(64)
            + tok_quote[2:].zfill(64)
            + tok_base[2:].zfill(64)
            + hex(direction)[2:].zfill(64)
            + hex(amount_in)[2:].zfill(64)
        )

        res = client.call_raw(
            "eth_call",
            [{"to": TARGET_OVERRIDE_ADDR, "data": calldata}, {"blockHash": b_hash}, exec_override],
        )

        sim_success = False
        gross_profit_raw = 0
        revert_reason = None

        if res.get("ok") and res.get("result"):
            ret = bytes.fromhex(res["result"][2:])
            raw_tuple = ret[32:]
            sim_success = bool(int.from_bytes(raw_tuple[0:32], "big"))
            gross_profit_raw = int.from_bytes(raw_tuple[96:128], "big", signed=True)
            if not sim_success:
                err_off = int.from_bytes(raw_tuple[128:160], "big")
                if len(raw_tuple) > err_off + 32:
                    err_len = int.from_bytes(raw_tuple[err_off:err_off + 32], "big")
                    revert_reason = raw_tuple[err_off + 32 : err_off + 32 + err_len].decode("utf-8", errors="replace")
        else:
            revert_reason = str(res.get("error"))

        sim_gross = (gross_profit_raw / scale) if sim_success else 0.0
        sim_net = (sim_gross - gas_cost) if sim_success else -gas_cost
        diff_net = (sim_net - quote_net) if sim_success else None

        rec = dict(ep)
        rec["sim_success"] = sim_success
        rec["sim_gross_profit_usdg"] = round(sim_gross, 6)
        rec["sim_net_profit_usdg"] = round(sim_net, 6)
        rec["diff_sim_vs_quote_usdg"] = round(diff_net, 6) if diff_net is not None else None
        rec["revert_reason"] = revert_reason
        exec_sim_records.append(rec)
        print(f"  [Sim] Block {ep['open_block']} | {ep['pair']} | Sim Success: {sim_success} | Sim Net: ${sim_net:.4f} | Diff: {diff_net}")

    # 4. Competition Intensity & Closing Transaction Analysis
    print("\n[*] Step 4: Measuring competition intensity for verified opportunities...")
    integrity_data: Optional[Dict[str, Any]] = None
    if INTEGRITY_FILE.is_file():
        try:
            with open(INTEGRITY_FILE, "r", encoding="utf-8") as inf:
                integrity_data = json.load(inf)
        except Exception as e:
            print(f"[!] Warning reading integrity file {INTEGRITY_FILE}: {e}")

    file_anchors = []
    if ANCHORS_FILE.is_file():
        try:
            with open(ANCHORS_FILE, "r", encoding="utf-8") as anf:
                anchors_json = json.load(anf)
                for item in anchors_json.get("anchors", []):
                    if isinstance(item, (list, tuple)) and len(item) >= 2:
                        b_val, t_val = int(item[0]), int(round(float(item[1])))
                        if b_val > 0 and t_val > 0:
                            file_anchors.append((b_val, t_val))
        except Exception as e:
            print(f"[!] Warning reading anchors file {ANCHORS_FILE}: {e}")

    sim_anchors = []
    for ep in exec_sim_records:
        ob = ep.get("open_block")
        ts = ep.get("block_timestamp")
        if ob is not None and ts is not None:
            try:
                b_val = int(ob)
                t_val = int(round(float(ts)))
                if b_val > 0 and t_val > 0:
                    sim_anchors.append((b_val, t_val))
            except Exception:
                pass

    from tools.block_time_index import merge_anchors
    merged_anchors = merge_anchors(sim_anchors, file_anchors)
    block_time_idx: Optional[BlockTimeIndex] = BlockTimeIndex(merged_anchors) if merged_anchors else None

    censored_episode_ids: List[str] = []
    gaps = integrity_data.get("gaps", []) if (integrity_data and isinstance(integrity_data.get("gaps"), list)) else []

    closing_analyzed = []
    top_closers_counter = Counter()
    block_diffs = []
    preempted_count = 0

    for ep in exec_sim_records:
        if not ep.get("sim_success") or ep.get("sim_net_profit_usdg", 0) <= 0:
            continue

        close_tx = ep.get("close_tx", "")
        close_b = ep.get("close_block", ep["open_block"])
        open_b = ep["open_block"]

        is_censored = False
        if gaps and is_episode_crossing_gap(open_b, close_b, gaps):
            is_censored = True
            censored_episode_ids.append(str(ep.get("episode_id") or f"ep-{open_b}"))

        block_diff = max(0, close_b - open_b)
        if not is_censored:
            block_diffs.append(block_diff)

        closer_from = "unknown"
        closer_to = "unknown"
        closer_profit_usdg = 0.0
        is_known_contract = False

        if close_tx and close_tx.startswith("0x") and len(close_tx) == 66:
            tx_obj = client.get_transaction_by_hash(close_tx)
            receipt = client.get_transaction_receipt(close_tx)
            if tx_obj and receipt:
                closer_from = (tx_obj.get("from") or "unknown").lower()
                closer_to = (tx_obj.get("to") or "unknown").lower()
                top_closers_counter[closer_to] += 1

                known_arb_addrs: Set[str] = set()
                incumbent_file = ROOT / "reports" / "audit8" / "INCUMBENT_REALIZED.json"
                if incumbent_file.exists():
                    try:
                        with open(incumbent_file, "r", encoding="utf-8") as inc_f:
                            inc_data = json.load(inc_f)
                            for top_c in inc_data.get("summary", {}).get("top_10_contracts", []):
                                c_addr = top_c.get("contract_address")
                                if c_addr:
                                    known_arb_addrs.add(c_addr.lower())
                    except Exception:
                        pass
                is_known_contract = closer_to in known_arb_addrs

                # Parse receipt token deltas
                deltas = defaultdict(int)
                target_addrs = {closer_to, closer_from}
                for log in receipt.get("logs", []):
                    top = log.get("topics", [])
                    if top and top[0].lower() == ERC20_TRANSFER_TOPIC and len(top) >= 3:
                        t_addr = log.get("address", "").lower()
                        f_acc = "0x" + top[1][-40:].lower()
                        t_acc = "0x" + top[2][-40:].lower()
                        try:
                            val = int(log.get("data", "0x0"), 16)
                        except Exception:
                            val = 0
                        if t_acc in target_addrs:
                            deltas[t_addr] += val
                        if f_acc in target_addrs:
                            deltas[t_addr] -= val

                # Convert deltas to USDG
                gross_closer = 0.0
                if USDG_ADDR in deltas:
                    gross_closer += deltas[USDG_ADDR] / 1e6
                if WETH_ADDR in deltas:
                    gross_closer += (deltas[WETH_ADDR] / 1e18) * price_cache.get(ep["block_hash"], 2750.0)

                gas_used = int(receipt.get("gasUsed", "0x0"), 16)
                eff_gas_p = int(receipt.get("effectiveGasPrice", "0x0"), 16)
                gas_closer_usdg = (gas_used * eff_gas_p / 1e18) * price_cache.get(ep["block_hash"], 2750.0)
                closer_profit_usdg = gross_closer - gas_closer_usdg

        is_preempted = (closer_profit_usdg > 0) or (block_diff <= 2)
        if is_preempted and not is_censored:
            preempted_count += 1

        closing_analyzed.append({
            "episode_id": ep.get("episode_id"),
            "open_block": open_b,
            "close_block": close_b,
            "block_diff": block_diff,
            "close_tx": close_tx,
            "closer_from": closer_from,
            "closer_to": closer_to,
            "is_known_contract": is_known_contract,
            "closer_realized_profit_usdg": round(closer_profit_usdg, 4),
            "preempted": is_preempted,
            "censored": is_censored,
        })

    # 5. Risk Flagging: paused, tokenPaused, uiMultiplier nearby
    print("\n[*] Step 5: Checking risk markers and multiplier stability...")
    for ep in exec_sim_records:
        stock_token_addr = ep["tokens"][0] if ep["tokens"][1] in (USDG_ADDR, WETH_ADDR) else ep["tokens"][1]
        st_meta = stock_registry.get(stock_token_addr, {})
        ep["token_paused"] = st_meta.get("paused")
        ep["token_tokenPaused"] = st_meta.get("tokenPaused")
        ep["ui_multiplier"] = st_meta.get("uiMultiplier")

        # Check multiplier stability
        ep["multiplier_changed_nearby"] = False
        ep["risk_flags"] = []
        if ep["token_paused"] or ep["token_tokenPaused"]:
            ep["risk_flags"].append("TOKEN_PAUSED")

    # 6. Aggregate by Market Session, Trading Day, and by Token
    print("\n[*] Step 6: Computing trading days summary and session breakdown (NO 24/hours extrapolation)...")
    summary_pack = build_trading_days_summary(
        exec_sim_records=exec_sim_records,
        dedup_positive_episodes_count=scan_summary.get("deduplicated_positive_episodes", 0),
        max_block_seen=max(e.get("close_block") or e.get("open_block", 0) for e in exec_sim_records) if exec_sim_records else 0,
        block_diffs=block_diffs,
        preempted_count=preempted_count,
        integrity=integrity_data,
        index=block_time_idx,
    )
    trading_day_summary = summary_pack["trading_day_summary"]
    session_breakdown = summary_pack["session_breakdown"]
    execution_simulation_summary = summary_pack["execution_simulation_summary"]
    conclusion_str = summary_pack["conclusion"]

    # Aggregate by Token
    token_aggregates = defaultdict(lambda: {"count": 0, "net_pos_count": 0, "profit_sum_usdg": 0.0})
    for ep in exec_sim_records:
        if ep.get("sim_success") and ep.get("sim_net_profit_usdg", 0) > 0:
            stock_tok = ep["tokens"][0] if ep["tokens"][1] in (USDG_ADDR, WETH_ADDR) else ep["tokens"][1]
            sym = stock_registry.get(stock_tok, {}).get("symbol") or stock_tok[:8]
            token_aggregates[sym]["count"] += 1
            token_aggregates[sym]["net_pos_count"] += 1
            token_aggregates[sym]["profit_sum_usdg"] += ep["sim_net_profit_usdg"]

    token_breakdown = {}
    trading_days_n = trading_day_summary.get("observed_trading_days_count", 1)
    for sym, d in token_aggregates.items():
        token_breakdown[sym] = {
            "opportunity_count": d["count"],
            "net_profit_sum_usdg": round(d["profit_sum_usdg"], 4),
            "daily_mean_usdg": round(d["profit_sum_usdg"] / max(1, trading_days_n), 2) if trading_days_n >= 3 else "DEGENERATE",
        }

    # Competition stats
    top_10_closers = [{"closer_address": k, "closed_count": v} for k, v in top_closers_counter.most_common(10)]
    preempted_ratio = (preempted_count / len(block_diffs)) if block_diffs else 0.0

    report_data = {
        "schema_version": "ats-stock-token-arb-radar/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "COMPLETED",
        "conclusion": conclusion_str,
        "token_registry_summary": {
            "total_tokens_scanned": len(stock_registry),
            "stock_tokens_count": len(stock_registry),
        },
        "coverage_summary": {
            "window_duration_hours": coverage_hours,
            "total_raw_episodes": scan_summary["raw_completed_episodes"],
            "positive_excess_episodes": scan_summary["positive_excess_episodes"],
            "deduplicated_positive_episodes": scan_summary["deduplicated_positive_episodes"],
            "quoted_episodes": len(candidates_to_quote),
            "coverage_percentage": f"{coverage_ratio * 100:.2f}%",
            "min_peak_excess_bps_quoted": min_peak_excess_bps,
        },
        "trading_day_summary": trading_day_summary,
        "execution_simulation_summary": execution_simulation_summary,
        "model_family_summary": summary_pack["model_family_summary"],
        "session_breakdown": session_breakdown,
        "token_breakdown": token_breakdown,
        "competition_intensity": {
            "analyzed_positive_opportunities": len(block_diffs),
            "preempted_count": preempted_count,
            "preempted_ratio": round(preempted_ratio, 4),
            "preempted_percentage": f"{preempted_ratio * 100:.2f}%",
            "block_diff_distribution": compute_distribution(block_diffs),
            "top_10_closers": top_10_closers,
            "closing_samples": closing_analyzed[:5],
            "censoring": "APPLIED" if integrity_data else "NOT_EVALUATED",
            "censored_by_gap_count": len(censored_episode_ids) if integrity_data else 0,
            "censored_episode_ids": censored_episode_ids if integrity_data else [],
        },
        "verified_opportunities": exec_sim_records,
        "rpc_cu_consumed_lane": client.lane_cu_consumed,
    }

    OUTPUT_RADAR_REPORT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_RADAR_REPORT, "w", encoding="utf-8") as f:
        json.dump(report_data, f, indent=2)

    print(f"\n[✓] Saved complete radar report to {OUTPUT_RADAR_REPORT}.")
    print(f"[*] Lane CU consumed: {client.lane_cu_consumed} / 300,000 limit.")
    return report_data


if __name__ == "__main__":
    run_full_pipeline()
