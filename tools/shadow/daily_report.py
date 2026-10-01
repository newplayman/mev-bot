#!/usr/bin/env python3
"""
tools/shadow/daily_report.py -- R18-C5 daily/session summary generator.

Reads ONE session's output directory (whatever --out tools/shadow/runner.py
or tools/shadow/replay.py was given for that run) and produces a single
JSON + Markdown report covering:

  - signal / order counts, and the dispatch (DISPATCH_R18_CN.md) §4 "valid
    sample" definition: report success AND lag_blocks_at_quote<=2 AND
    tax_status=="KNOWN" AND (verdict in {WIN,LOSE,TIE} OR (verdict ==
    STILL_OPEN and reason_code == NO_CLOSE_WITHIN_HORIZON)). The primary
    headline metric is the VALID sample count/ratio, never the raw order
    count (per that same section: "日报的首要指标是有效样本数和有效样本占
    比，不看总单数").
  - RU usage (from ru_meter.jsonl's periodic flush lines) and the fraction
    of session wall time spent under each RU-degradation level (from
    ru_meter.jsonl's "ru_degradation_change" event lines, written by
    tools/shadow/pipeline.py's _maybe_apply_ru_degradation).
  - STILL_OPEN counts by reason_code, quote_fail_reasons, and every other
    signals_skipped_*/degradation counter (from run_summary.json --
    written by runner.py/replay.py at shutdown; see
    SignalPipeline.stats_summary -- NOT recoverable from the per-order
    JSONL files alone).
  - signals_dropped_stale (cross-checked against dropped_signals.jsonl's
    own DROPPED_STALE line count when that file is present).
  - feed_offset_check.jsonl's alignment summary, when present (only
    written when the live runner ran with --block-clock feed).
  - the full submit-latency sensitivity table (tools/shadow/sensitivity.py),
    computed inline unless a pre-existing sensitivity.json is found in the
    same directory.

Zero RPC: every input is a file this session's own run already wrote to
disk.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.sensitivity import (  # noqa: E402
    DEFAULT_SUBMIT_LATENCIES_MS, load_run_data, compute_sensitivity, check_direction_stable,
    trigger_cluster_key, scheduler_info, filter_run_data_by_scheduler, SCHEDULER_COMPARABILITY_NOTE,
    extract_prescreen_mode, prescreen_info, filter_run_data_by_prescreen, PRESCREEN_COMPARABILITY_NOTE,
    resolve_min_net_profit, filter_run_data_by_min_net, render_min_net_profit_lines,  # R20-S8
)
from tools.rh_radar_rollup import classify_order_hooks, load_pool_registry  # noqa: E402
from tools.radar_full_scanner import AMOUNT_GRID_USDG  # noqa: E402

GRID_MAX_USDG = float(max(AMOUNT_GRID_USDG))
GRID_SATURATED_REL_TOL = 1e-6


def classify_order_size_grid(order: Dict[str, Any]) -> str:
    """
    R20 grid saturation detector: tags an order as SIZE_GRID_SATURATED if its
    chosen size equals the grid maximum (10,000 USDG equivalent) within 1e-6 relative tolerance.

    Quote paths not using the grid (e.g. quote_mode != "rpc", such as local
    golden-section search) are recognized from order["quote_mode"] and NOT tagged ("CLEAN").

    If size conversion to USDG-equivalent is impossible (e.g. missing size_in_wei/size_asset,
    WETH with missing/non-positive eth_price_usd_used, or unhandled asset), tags "SIZE_UNKNOWN".

    Otherwise returns "SIZE_GRID_SATURATED" if within 1e-6 rel tol of GRID_MAX_USDG, else "CLEAN".
    """
    quote_mode = str(order.get("quote_mode") or "rpc").strip().lower()
    if quote_mode != "rpc":
        return "CLEAN"

    size_in_wei = order.get("size_in_wei")
    size_asset = order.get("size_asset")
    if size_in_wei is None or size_asset is None:
        return "SIZE_UNKNOWN"

    try:
        size_wei = int(size_in_wei)
        if size_wei <= 0:
            return "SIZE_UNKNOWN"
    except (ValueError, TypeError):
        return "SIZE_UNKNOWN"

    asset = str(size_asset).strip().upper()
    if not asset:
        return "SIZE_UNKNOWN"

    if asset in ("USDG", "USDC"):
        size_usdg = size_wei / 1e6
    elif asset in ("WETH", "ETH"):
        eth_price = order.get("eth_price_usd_used")
        if eth_price is None:
            eth_price = order.get("eth_price")
        if eth_price is None:
            return "SIZE_UNKNOWN"
        try:
            eth_price_val = float(eth_price)
            if eth_price_val <= 0:
                return "SIZE_UNKNOWN"
        except (ValueError, TypeError):
            return "SIZE_UNKNOWN"
        size_usdg = (size_wei / 1e18) * eth_price_val
    else:
        return "SIZE_UNKNOWN"

    if abs(size_usdg - GRID_MAX_USDG) <= (GRID_MAX_USDG * GRID_SATURATED_REL_TOL):
        return "SIZE_GRID_SATURATED"
    return "CLEAN"


def _read_jsonl(path: Optional[Path]) -> List[Dict[str, Any]]:
    if path is None or not path.exists():
        return []
    out: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def is_valid_sample(order: Dict[str, Any], closing: Optional[Dict[str, Any]]) -> bool:
    """Dispatch §4's exact four-part definition. `order` already existing
    means the quote succeeded (a failed quote never produces a written
    ShadowOrder -- see pipeline._finalize_quote_result).

    §4 requires BOTH tax_status AND fee_status to be known (UNVERIFIED
    bucketed separately -- coordinator review, 2026-09-28: this function
    previously checked tax_status only, which was an optimistic gap since
    fee_status can be "UNVERIFIED" (a pool_registry.json fallback fee, or a
    config/v2_fee_table.toml entry with verified=false -- see
    pipeline.py:FeeResolution / shadow_order.py's fee_status docstring)
    while still producing a WIN/LOSE/TIE verdict. order.fee_status only
    ever takes "VERIFIED" or "UNVERIFIED" on a record this pipeline itself
    wrote (pipeline.py:1995-1998); a historical record written before
    R18-C4 added this field has NO "fee_status" key at all, and
    order.get("fee_status") on it returns None -- treated the same as
    UNVERIFIED here (never defaulted to KNOWN/VERIFIED)."""
    return sample_invalid_reason(order, closing) is None


def _effective_raw_lag(order: Dict[str, Any], which: str) -> Optional[int]:
    """R20-S3FIX: the unclamped lag for `which` in ("signal", "quote"):
    lag_at_<which>_raw when the record has it, else the legacy
    lag_blocks_at_<which> field itself."""
    raw = order.get(f"lag_at_{which}_raw")
    return raw if raw is not None else order.get(f"lag_blocks_at_{which}")


def lag_class(order: Dict[str, Any]) -> Optional[str]:
    """R20-S3FIX: "FEED_STALLED" if either effective raw lag is <= -2,
    "CLAMPED_NEGATIVE" if either is exactly -1 (and none <= -2), else None."""
    vals = [v for v in (_effective_raw_lag(order, "signal"), _effective_raw_lag(order, "quote")) if v is not None]
    if any(v <= -2 for v in vals):
        return "FEED_STALLED"
    if any(v == -1 for v in vals):
        return "CLAMPED_NEGATIVE"
    return None


def sample_invalid_reason(order: Dict[str, Any], closing: Optional[Dict[str, Any]]) -> Optional[str]:
    """R20-S3FIX: None when (order, closing) is a dispatch §4 valid sample,
    else the FIRST failing condition's label -- is_valid_sample() is exactly
    `sample_invalid_reason(...) is None`, so every consumer (daily_report,
    sensitivity, gate_check) shares one definition.

    FEED_STALLED_LAG (coordinator ruling): the recorded lag is judged on its
    UNCLAMPED value (lag_at_signal_raw / lag_at_quote_raw; for records that
    only have the lag fields, on lag_blocks_at_signal / lag_blocks_at_quote
    themselves):
      - raw == -1: the log reached us before its newHeads frame -- normal
        ordering, treated as 0, may be valid;
      - raw <= -2: the feed's read loop was stalled (S2b: -1..-73 while it
        was blocked inside handle_log), so the head was stale and the order's
        freshness is unknown -> FEED_STALLED_LAG, not a valid sample. Applies
        to historical records too, so a recompute excludes them.
    A missing (None) signal-side lag (pre-R18 records) is NOT penalised."""
    if lag_class(order) == "FEED_STALLED":
        return "FEED_STALLED_LAG"
    lag = order.get("lag_blocks_at_quote")
    if lag is not None:
        lag = max(0, lag)  # a legacy -1 record == 0 (see above)
    if lag is None or lag > 2:
        return "LAG_MISSING_OR_HIGH"
    if order.get("tax_status") != "KNOWN":
        return "TAX_NOT_KNOWN"
    if order.get("fee_status") != "VERIFIED":
        return "FEE_NOT_VERIFIED"
    if closing is None:
        return "NO_CLOSING_EVIDENCE"  # no closing evidence at all yet -- cannot classify as valid
    verdict = closing.get("verdict")
    if verdict in ("WIN", "LOSE", "TIE"):
        return None
    if verdict == "STILL_OPEN" and closing.get("reason_code") == "NO_CLOSE_WITHIN_HORIZON":
        return None
    return "VERDICT_NOT_QUALIFYING"


def compute_ru_degradation_windows(
    events: List[Dict[str, Any]], session_start: Optional[float], session_end: Optional[float],
) -> Dict[str, Any]:
    """
    Computes wall-clock seconds spent at each RU-degradation level (0 = no
    degradation) from ru_meter.jsonl's "ru_degradation_change" event lines
    (schema: {"event": "ru_degradation_change", "ts_utc", "level", "tokens",
    "direction", "step"} -- see tools/shadow/ru_meter.py's write_event and
    pipeline.py's _maybe_apply_ru_degradation). Returns {} if there is not
    enough information (no events at all, or no session bounds) to say
    anything -- never guesses a session length.
    """
    change_events = sorted(
        [e for e in events if e.get("event") == "ru_degradation_change"], key=lambda e: e.get("ts_utc", 0.0),
    )
    if session_start is None or session_end is None or session_end <= session_start:
        return {"seconds_by_level": {}, "pct_by_level": {}, "note": "insufficient session bounds"}

    seconds_by_level: Dict[int, float] = {}
    current_level = 0
    current_ts = session_start
    for ev in change_events:
        ts = ev.get("ts_utc")
        if ts is None or ts < current_ts:
            continue
        seconds_by_level[current_level] = seconds_by_level.get(current_level, 0.0) + (ts - current_ts)
        current_level = int(ev.get("level", current_level))
        current_ts = ts
    if current_ts < session_end:
        seconds_by_level[current_level] = seconds_by_level.get(current_level, 0.0) + (session_end - current_ts)

    total = session_end - session_start
    pct_by_level = {str(k): round(100.0 * v / total, 4) for k, v in seconds_by_level.items()} if total > 0 else {}
    return {
        "seconds_by_level": {str(k): round(v, 3) for k, v in seconds_by_level.items()},
        "pct_by_level": pct_by_level,
        "session_seconds": round(total, 3),
        "degradation_events": len(change_events),
    }


def _percentile(sorted_vals: List[float], q: float) -> Optional[float]:
    if not sorted_vals:
        return None
    idx = min(len(sorted_vals) - 1, max(0, int(round(q * (len(sorted_vals) - 1)))))
    return sorted_vals[idx]


def compute_trigger_cluster_summary(
    joined: List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]], stats: Dict[str, Any],
) -> Dict[str, Any]:
    """R20-QSCHED: REFERENCE-ONLY trigger-cluster口径 next to the unchanged
    per-order figures: how many of the level-0 (non-warmup) orders / §4 valid
    samples are distinct trigger clusters (same target_block + trigger pool +
    direction -- see sensitivity.trigger_cluster_key), plus the queue
    scheduler counters and the per-order quote_queue_wait_ms distribution
    that run_summary / the orders carry. No gate reads any of this."""
    level0_clusters: set = set()
    valid_clusters: set = set()
    level0_orders = 0
    valid_orders = 0
    waits: List[float] = []
    coalesced_total = 0
    orders_with_coalesced = 0
    for order, closing in joined:
        cc = order.get("coalesced_count") or 0
        coalesced_total += cc
        orders_with_coalesced += 1 if cc else 0
        w = order.get("quote_queue_wait_ms")
        if isinstance(w, (int, float)):
            waits.append(float(w))
        if order.get("warmup") or (order.get("ru_degrade_level_at_detection") or 0) != 0:
            continue
        key = trigger_cluster_key(order)
        level0_orders += 1
        level0_clusters.add(key)
        if is_valid_sample(order, closing):
            valid_orders += 1
            valid_clusters.add(key)
    waits.sort()
    return {
        "definition": "cluster = same target_block + same trigger pool + same direction (per-order figures unchanged, cluster figures are reference only)",
        "orders_level0": level0_orders,
        "trigger_clusters_level0": len(level0_clusters),
        "valid_orders_level0": valid_orders,
        "valid_trigger_clusters_level0": len(valid_clusters),
        "orders_per_cluster_level0": round(level0_orders / len(level0_clusters), 4) if level0_clusters else None,
        "coalesced_count_total": coalesced_total,
        "orders_with_coalesced": orders_with_coalesced,
        "quote_queue_wait_ms": {
            "orders_with_wait": len(waits),
            "p50": _percentile(waits, 0.5), "p90": _percentile(waits, 0.9),
        },
        "scheduler_counters": {
            "signals_coalesced": stats.get("signals_coalesced"),
            "queue_evicted_low_priority": stats.get("queue_evicted_low_priority"),
            "signals_dropped_queue_full": stats.get("signals_dropped_queue_full"),
            "signals_dropped_stale": stats.get("signals_dropped_stale"),
            "dropped_big_signals_by_reason": dict(stats.get("dropped_big_signals_by_reason") or {}),
            "dropped_big_signals_written": stats.get("dropped_big_signals_written"),
        },
    }


def build_report(
    run_dir: Path,
    submit_latencies_ms: Tuple[float, ...] = DEFAULT_SUBMIT_LATENCIES_MS,
    pool_registry: Optional[Path] = None,
    _scheduler_filter: Optional[str] = None,
    _prescreen_filter: Optional[str] = None,
    min_net_profit_usd: Optional[float] = None,
) -> Dict[str, Any]:
    run_data = load_run_data(run_dir)

    run_summary_path = run_dir / "run_summary.json"
    run_summary = json.loads(run_summary_path.read_text(encoding="utf-8")) if run_summary_path.exists() else None
    stats = (run_summary or {}).get("stats", {})
    # R20-S8: min-net-profit threshold (explicit arg > run_summary.json > none). Only orders with
    # est_net >= threshold count as "planned execution" in every population below (valid-sample ratio included).
    thr_info = resolve_min_net_profit(run_summary if isinstance(run_summary, dict) else None, min_net_profit_usd)
    run_data = filter_run_data_by_min_net(run_data, thr_info["threshold_usd"])
    _thr_report = (dict(thr_info, **{k: v for k, v in (run_data.get("min_net_profit_filter") or {}).items()
                                     if k != "threshold_usd"})
                   if (thr_info["threshold_usd"] is not None or thr_info["warning"]) else None)

    # R20-QSCHED: never pool quote-scheduler modes. One run = one scheduler, so
    # a mixed directory (e.g. orders from a fifo and a priority run) gets a
    # per-mode sub-report for each and NO pooled headline.
    sched_info = scheduler_info(run_data, (run_summary or {}).get("quote_scheduler") or stats.get("quote_scheduler"))
    if _scheduler_filter is None and sched_info["mixed"]:
        by_scheduler = {
            m: build_report(run_dir, submit_latencies_ms, pool_registry, _scheduler_filter=m, _prescreen_filter=_prescreen_filter,
                            min_net_profit_usd=min_net_profit_usd)
            for m in sorted(sched_info["order_counts"])
        }
        return {
            "schema_version": "r18-daily-report/1.0",
            "run_dir": str(run_dir),
            "run_summary_available": run_summary is not None,
            "mixed_quote_scheduler": True,
            "quote_scheduler": sched_info,
            "by_scheduler": by_scheduler,
            "files": run_data["files"],
        }
    if _scheduler_filter is not None:
        run_data = filter_run_data_by_scheduler(run_data, _scheduler_filter)
        sched_info = dict(sched_info, mode=_scheduler_filter, mixed=False, sub_report_of_mixed=True)

    # R20-LPON: never pool local_prescreen modes.
    run_summary_prescreen_mode = extract_prescreen_mode(run_summary)
    p_info = prescreen_info(run_data, run_summary_prescreen_mode)
    if _prescreen_filter is None and p_info["mixed"]:
        by_prescreen = {
            m: build_report(run_dir, submit_latencies_ms, pool_registry, _scheduler_filter=_scheduler_filter, _prescreen_filter=m,
                            min_net_profit_usd=min_net_profit_usd)
            for m in sorted(p_info["population_counts"])
        }
        return {
            "schema_version": "r18-daily-report/1.0",
            "run_dir": str(run_dir),
            "run_summary_available": run_summary is not None,
            "mixed_local_prescreen": True,
            "local_prescreen": p_info,
            "by_local_prescreen": by_prescreen,
            "files": run_data["files"],
        }
    if _prescreen_filter is not None:
        run_data = filter_run_data_by_prescreen(run_data, _prescreen_filter, fallback_mode=run_summary_prescreen_mode)
        p_info = dict(p_info, mode=_prescreen_filter, mixed=False, sub_report_of_mixed=True)
    orders = run_data["orders"]
    joined = run_data["joined"]

    registry_pools = load_pool_registry(pool_registry) if pool_registry is not None else None

    # Q1 review (PR #60): valid-sample counts must be shown for a HEALTHY RU
    # budget (ru_degrade_level_at_detection == 0) separately from a degraded
    # period's own samples -- never silently pooled into one headline ratio,
    # since a degraded period's signal population is itself biased (e.g. the
    # raised min-excess-multiplier step only lets larger-than-normal gaps
    # through).
    valid_count_level0 = 0
    valid_count_degraded = 0
    total_orders_level0 = 0
    total_orders_degraded = 0
    # R19-RU: a warmup order (signal detected before eth_price_usd/
    # base_fee_wei were known -- see pipeline.PipelineStats.signals_warmup)
    # is kept in a bucket of its own, EXCLUDED from total_orders/valid_count
    # (and therefore from total_orders_level0/degraded too) entirely --
    # never pooled with either the level0 or the degraded split, same
    # separation principle as that existing split already applies.
    valid_count_warmup = 0
    total_orders_warmup = 0
    tax_unknown = 0
    fee_unverified = 0
    hook_risk_orders = 0
    hook_unknown_orders = 0
    hook_risk_orders_level0 = 0
    hook_unknown_orders_level0 = 0
    hook_risk_valid_samples_level0 = 0
    hook_unknown_valid_samples_level0 = 0
    hook_risk_valid_count = 0
    hook_unknown_valid_count = 0
    size_grid_saturated_orders = 0
    size_grid_saturated_valid_samples = 0
    size_grid_saturated_profit_usd_sum = 0.0
    size_unknown_orders = 0
    size_unknown_valid_samples = 0
    size_grid_saturated_orders_level0 = 0
    size_grid_saturated_valid_samples_level0 = 0
    size_grid_saturated_profit_usd_sum_level0 = 0.0
    size_unknown_orders_level0 = 0
    size_unknown_valid_samples_level0 = 0
    ex_hook_and_sat_orders = 0
    ex_hook_and_sat_valid_count = 0
    ex_hook_and_sat_orders_level0 = 0
    ex_hook_and_sat_valid_samples_level0 = 0
    tax_models_seen: Dict[str, int] = {}
    still_open_by_reason: Dict[str, int] = {}
    lag_clamped_negative_orders = 0
    feed_stalled_lag_orders = 0
    for order, closing in joined:
        _lag_cls = lag_class(order)
        if _lag_cls == "FEED_STALLED":
            feed_stalled_lag_orders += 1
        elif _lag_cls == "CLAMPED_NEGATIVE":
            lag_clamped_negative_orders += 1
        if order.get("tax_status") != "KNOWN":
            tax_unknown += 1
        if order.get("fee_status") != "VERIFIED":
            fee_unverified += 1
        tax_model = order.get("tax_model") or "UNKNOWN"
        tax_models_seen[tax_model] = tax_models_seen.get(tax_model, 0) + 1
        if closing is not None and closing.get("verdict") == "STILL_OPEN":
            rc = closing.get("reason_code") or "UNKNOWN"
            still_open_by_reason[rc] = still_open_by_reason.get(rc, 0) + 1

        hook_tag = classify_order_hooks(order, registry_pools) if pool_registry is not None else None
        size_tag = classify_order_size_grid(order)

        if order.get("warmup"):
            total_orders_warmup += 1
            if is_valid_sample(order, closing):
                valid_count_warmup += 1
            continue  # excluded from the level0/degraded split below, and
            # therefore also from hook_risk_orders/hook_unknown_orders below
            # (which must mirror the total_orders/valid_count population --
            # see R19-RU note above compute of total_orders/valid_count).

        valid_here = is_valid_sample(order, closing)
        profit_usd = float(order.get("est_net_profit_usd") or 0.0)

        if size_tag == "SIZE_GRID_SATURATED":
            size_grid_saturated_orders += 1
            size_grid_saturated_profit_usd_sum += profit_usd
            if valid_here:
                size_grid_saturated_valid_samples += 1
        elif size_tag == "SIZE_UNKNOWN":
            size_unknown_orders += 1
            if valid_here:
                size_unknown_valid_samples += 1

        # hook_risk_orders/hook_unknown_orders/*_valid_count are the
        # ex-hook-risk counterparts of total_orders/valid_count (level0+
        # degraded pool ONLY). They must be accumulated over exactly that
        # same population, so this block sits after the warmup `continue`
        # above -- a warmup order that happens to touch a hook-risk/unknown
        # pool must NOT be subtracted from total_orders/valid_count, since
        # it was never included in them to begin with (bug found in R20
        # PR #75 review: the original placement counted warmup orders here,
        # which could under/over-count total_orders_ex_hook_risk /
        # valid_samples_ex_hook_risk whenever a warmup order touched a
        # hook-risk/unknown-hooks pool).
        if pool_registry is not None:
            if hook_tag == "HOOK_RISK":
                hook_risk_orders += 1
                if valid_here:
                    hook_risk_valid_count += 1
            elif hook_tag == "HOOK_UNKNOWN":
                hook_unknown_orders += 1
                if valid_here:
                    hook_unknown_valid_count += 1

            if hook_tag not in ("HOOK_RISK", "HOOK_UNKNOWN") and size_tag != "SIZE_GRID_SATURATED":
                ex_hook_and_sat_orders += 1
                if valid_here:
                    ex_hook_and_sat_valid_count += 1

        is_degraded = (order.get("ru_degrade_level_at_detection") or 0) > 0
        if is_degraded:
            total_orders_degraded += 1
        else:
            total_orders_level0 += 1
            if size_tag == "SIZE_GRID_SATURATED":
                size_grid_saturated_orders_level0 += 1
                size_grid_saturated_profit_usd_sum_level0 += profit_usd
                if valid_here:
                    size_grid_saturated_valid_samples_level0 += 1
            elif size_tag == "SIZE_UNKNOWN":
                size_unknown_orders_level0 += 1
                if valid_here:
                    size_unknown_valid_samples_level0 += 1

            if pool_registry is not None:
                if hook_tag == "HOOK_RISK":
                    hook_risk_orders_level0 += 1
                    if valid_here:
                        hook_risk_valid_samples_level0 += 1
                elif hook_tag == "HOOK_UNKNOWN":
                    hook_unknown_orders_level0 += 1
                    if valid_here:
                        hook_unknown_valid_samples_level0 += 1

                if hook_tag not in ("HOOK_RISK", "HOOK_UNKNOWN") and size_tag != "SIZE_GRID_SATURATED":
                    ex_hook_and_sat_orders_level0 += 1
                    if valid_here:
                        ex_hook_and_sat_valid_samples_level0 += 1

        if valid_here:
            if is_degraded:
                valid_count_degraded += 1
            else:
                valid_count_level0 += 1

    # R19-RU: total_orders/valid_count are the level0+degraded pool ONLY --
    # warmup orders are reported separately (orders.warmup below), never
    # folded into this headline denominator.
    total_orders = total_orders_level0 + total_orders_degraded
    valid_count = valid_count_level0 + valid_count_degraded
    valid_ratio = (valid_count / total_orders) if total_orders else 0.0
    # HEADLINE ratio: level-0 (healthy RU budget) samples only -- this is
    # the number a GO/NO-GO decision should read, per dispatch §4/§6.
    valid_ratio_level0 = (valid_count_level0 / total_orders_level0) if total_orders_level0 else 0.0
    valid_ratio_degraded = (valid_count_degraded / total_orders_degraded) if total_orders_degraded else 0.0
    valid_ratio_warmup = (valid_count_warmup / total_orders_warmup) if total_orders_warmup else 0.0

    dropped_signals_path = run_dir / "dropped_signals.jsonl"
    dropped_signal_records = _read_jsonl(dropped_signals_path)
    dropped_stale_from_file = sum(1 for r in dropped_signal_records if r.get("status") == "DROPPED_STALE")

    ru_meter_records = _read_jsonl(run_dir / "ru_meter.jsonl")
    ru_flush_lines = [r for r in ru_meter_records if r.get("schema_version", "").startswith("r18-ru-meter/")]
    ru_events = [r for r in ru_meter_records if r.get("event") is not None]
    ru_cumulative_estimate = ru_flush_lines[-1]["cumulative_ru_estimate"] if ru_flush_lines else None

    detected_ats = [o.get("detected_at_utc") for o in orders if o.get("detected_at_utc") is not None]
    quote_completed_ats = [o.get("quote_completed_at_utc") for o in orders if o.get("quote_completed_at_utc") is not None]
    ru_ts = [r.get("ts_utc") for r in ru_meter_records if r.get("ts_utc") is not None]
    all_ts = detected_ats + quote_completed_ats + ru_ts
    session_start = min(all_ts) if all_ts else None
    session_end = max(all_ts) if all_ts else None
    ru_degradation_windows = compute_ru_degradation_windows(ru_events, session_start, session_end)

    feed_offset_records = _read_jsonl(run_dir / "feed_offset_check.jsonl")
    feed_offset_summary: Optional[Dict[str, Any]] = None
    if feed_offset_records:
        matched = sum(1 for r in feed_offset_records if r.get("matched"))
        total_checked = len(feed_offset_records)
        feed_offset_summary = {
            "total_checked": total_checked, "matched": matched, "mismatched": total_checked - matched,
            "alignment_rate": (matched / total_checked) if total_checked else 0.0,
        }

    sensitivity_path = run_dir / "sensitivity.json"
    if sensitivity_path.exists() and _scheduler_filter is None:
        sensitivity_report = json.loads(sensitivity_path.read_text(encoding="utf-8"))
        sensitivity_results = sensitivity_report.get("submit_latency_ms_results", {})
    else:
        sensitivity_results = compute_sensitivity(run_data, submit_latencies_ms)

    total_orders_level0_ex_sat = total_orders_level0 - size_grid_saturated_orders_level0
    valid_samples_level0_ex_sat = valid_count_level0 - size_grid_saturated_valid_samples_level0
    valid_ratio_level0_ex_sat = (valid_samples_level0_ex_sat / total_orders_level0_ex_sat) if total_orders_level0_ex_sat else 0.0

    total_orders_ex_sat = total_orders - size_grid_saturated_orders
    valid_samples_ex_sat = valid_count - size_grid_saturated_valid_samples
    valid_ratio_ex_sat = (valid_samples_ex_sat / total_orders_ex_sat) if total_orders_ex_sat else 0.0

    signals_by_type = dict(stats.get("signals_detected_by_type") or {})
    stale_drops_by_type = dict(stats.get("signals_dropped_stale_by_type") or {})
    queue_full_drops_by_type = dict(stats.get("signals_dropped_queue_full_by_type") or {})
    orders_by_type = dict(stats.get("orders_written_by_type") or {})
    stale_by_hour = dict(stats.get("signals_dropped_stale_by_hour") or {})
    queue_full_by_hour = dict(stats.get("signals_dropped_queue_full_by_hour") or {})

    total_signals_type = sum(signals_by_type.values())
    total_stale_drops_type = sum(stale_drops_by_type.values())
    total_queue_full_drops_type = sum(queue_full_drops_by_type.values())
    total_orders_type = sum(orders_by_type.values())

    all_drop_buckets = sorted(
        set(signals_by_type.keys())
        | set(stale_drops_by_type.keys())
        | set(queue_full_drops_by_type.keys())
        | set(orders_by_type.keys())
    )

    drop_selection_by_bucket: Dict[str, Dict[str, Any]] = {}
    max_abs_diff_pp = 0.0
    for b in all_drop_buckets:
        s_cnt = int(signals_by_type.get(b, 0))
        st_cnt = int(stale_drops_by_type.get(b, 0))
        qf_cnt = int(queue_full_drops_by_type.get(b, 0))
        ord_cnt = int(orders_by_type.get(b, 0))

        s_share = (s_cnt / total_signals_type) if total_signals_type > 0 else 0.0
        st_share = (st_cnt / total_stale_drops_type) if total_stale_drops_type > 0 else 0.0
        qf_share = (qf_cnt / total_queue_full_drops_type) if total_queue_full_drops_type > 0 else 0.0
        ord_share = (ord_cnt / total_orders_type) if total_orders_type > 0 else 0.0

        diff_pp = abs(ord_share - s_share) * 100.0
        if diff_pp > max_abs_diff_pp:
            max_abs_diff_pp = diff_pp

        drop_selection_by_bucket[b] = {
            "signals_count": s_cnt,
            "signals_share": round(s_share, 4),
            "stale_drops_count": st_cnt,
            "stale_drops_share": round(st_share, 4),
            "queue_full_drops_count": qf_cnt,
            "queue_full_drops_share": round(qf_share, 4),
            "orders_count": ord_cnt,
            "orders_share": round(ord_share, 4),
            "abs_share_diff_orders_signals_pp": round(diff_pp, 4),
        }

    report: Dict[str, Any] = {
        "schema_version": "r18-daily-report/1.0",
        "run_dir": str(run_dir),
        "run_summary_available": run_summary is not None,
        "quote_scheduler": sched_info,
        "local_prescreen": p_info,
        **({"min_net_profit": _thr_report} if _thr_report is not None else {}),  # R20-S8
        # R20: additive-only -- surfaced straight from run_summary.json
        # (None if that file is missing/older-schema, never fabricated).
        # shutdown_reason: "max_runtime" | "signal:SIGTERM" | "signal:SIGINT"
        # | "signal:SIGHUP" | "exception:<type>" | None (no run_summary.json,
        # or a pre-R20 run that predates this field).
        # tax_cache_missing_or_empty: True if the resolved transfer-tax
        # probe cache was missing/empty at this session's startup -- see
        # runner.py's TAX_CACHE_MISSING_OR_EMPTY gate; every order in a
        # session with this flag True is expected to have tax_status
        # UNKNOWN, not a data quality bug of this report.
        "shutdown_reason": (run_summary or {}).get("shutdown_reason"),
        "tax_cache_missing_or_empty": stats.get("tax_cache_missing_or_empty"),
        "signals": {
            "signals_detected": stats.get("signals_detected"),
            "signals_skipped_unpriced": stats.get("signals_skipped_unpriced"),
            "signals_skipped_fee_unresolved": stats.get("signals_skipped_fee_unresolved"),
            "signals_skipped_excess_threshold_degraded": stats.get("signals_skipped_excess_threshold_degraded"),
            "signals_dropped_stale_from_stats": stats.get("signals_dropped_stale"),
            "signals_dropped_stale_from_file": dropped_stale_from_file,
            # R19-RU: see pipeline.PipelineStats.signals_warmup's docstring.
            "signals_warmup": stats.get("signals_warmup"),
        },
        "orders": {
            "total_orders": total_orders,
            "valid_samples": valid_count,
            "valid_ratio": round(valid_ratio, 4),
            # Q1 review (PR #60): HEADLINE = level-0 (healthy RU budget)
            # only. A GO/NO-GO decision should read valid_ratio_level0, not
            # the pooled valid_ratio above.
            "total_orders_level0": total_orders_level0,
            "valid_samples_level0": valid_count_level0,
            "valid_ratio_level0": round(valid_ratio_level0, 4),
            "total_orders_degraded": total_orders_degraded,
            "valid_samples_degraded": valid_count_degraded,
            "valid_ratio_degraded": round(valid_ratio_degraded, 4),
            # R19-RU: warmup orders (market refs unknown at detection) --
            # kept OUT of total_orders/valid_samples above entirely (see the
            # loop above's `continue`), reported here only for visibility.
            "total_orders_warmup": total_orders_warmup,
            "valid_samples_warmup": valid_count_warmup,
            "valid_ratio_warmup": round(valid_ratio_warmup, 4),
            "tax_status_unknown": tax_unknown,
            "fee_status_unverified": fee_unverified,
            # R20-S3FIX (all orders incl. warmup/degraded; see lag_class):
            # raw lag == -1 (log before newHeads, treated as 0, still
            # eligible as a valid sample) vs raw lag <= -2 (feed stalled,
            # FEED_STALLED_LAG, excluded from valid samples).
            "lag_clamped_negative_orders": lag_clamped_negative_orders,
            "feed_stalled_lag_orders": feed_stalled_lag_orders,
            # session-wide measurement counters from run_summary stats
            # (per recorded lag measurement, signal- and quote-time).
            "lag_clamped_negative_measurements": stats.get("lag_clamped_negative"),
            "lag_feed_stalled_measurements": stats.get("lag_feed_stalled"),
            "unmatched_orders_no_closing_record": run_data["unmatched_orders"],
            # R18-C1 (merged, "DATA_GAP" reason_code): a watch finalized
            # STILL_OPEN while the logs WS was disconnected/backfilling (see
            # pipeline.py's FeedHealth-gated stall fallback) is explicitly
            # NOT a valid sample (is_valid_sample only accepts
            # NO_CLOSE_WITHIN_HORIZON) -- broken out here so a reader cannot
            # mistake a degraded-ingestion period's samples for genuine
            # "ran the full horizon with nothing closing" ones.
            "still_open_data_gap": still_open_by_reason.get("DATA_GAP", 0),
            # R20 grid saturation reporting (default ON, no extra input file needed)
            "size_grid_saturated_orders": size_grid_saturated_orders,
            "size_grid_saturated_valid_samples": size_grid_saturated_valid_samples,
            "size_grid_saturated_profit_usd_sum": round(size_grid_saturated_profit_usd_sum, 6),
            "size_unknown_orders": size_unknown_orders,
            "size_unknown_valid_samples": size_unknown_valid_samples,
            "size_grid_saturated_orders_level0": size_grid_saturated_orders_level0,
            "size_grid_saturated_valid_samples_level0": size_grid_saturated_valid_samples_level0,
            "size_grid_saturated_profit_usd_sum_level0": round(size_grid_saturated_profit_usd_sum_level0, 6),
            "size_unknown_orders_level0": size_unknown_orders_level0,
            "size_unknown_valid_samples_level0": size_unknown_valid_samples_level0,
            "total_orders_level0_ex_grid_saturated": total_orders_level0_ex_sat,
            "valid_samples_level0_ex_grid_saturated": valid_samples_level0_ex_sat,
            "valid_ratio_level0_ex_grid_saturated": round(valid_ratio_level0_ex_sat, 4),
            "total_orders_ex_grid_saturated": total_orders_ex_sat,
            "valid_samples_ex_grid_saturated": valid_samples_ex_sat,
            "valid_ratio_ex_grid_saturated": round(valid_ratio_ex_sat, 4),
        },
        "caveats": {
            # R18-C4 (PR #60 review): tax_cost_usd's methodology, surfaced
            # explicitly so a report reader never mistakes it for an exact
            # execution-trace simulation -- see pipeline.py's
            # TAX_MODEL_CONSERVATIVE_BOTH_LEGS / _finalize_quote_result for
            # exactly which transfers are summed and why it is deliberately
            # pessimistic (never optimistic).
            "tax_model_counts": tax_models_seen,
            "tax_model_note": (
                "CONSERVATIVE_BOTH_LEGS sums BOTH pool legs' measured transfer-tax deficit_bps against "
                "tok_base against the trade's own USD notional -- an intentional OVER-count (only ever "
                "makes net profit look worse, never better), not a wei-exact simulation. See "
                "tools/shadow/pipeline.py's _finalize_quote_result for the full explanation."
            ),
        },
        "closing_verdicts": {
            "still_open_by_reason_code": still_open_by_reason,
            "per_order_counts": {
                v: sum(1 for _, c in joined if c is not None and c.get("verdict") == v)
                for v in ("WIN", "LOSE", "TIE", "STILL_OPEN")
            },
        },
        "quote_fail_reasons": stats.get("quote_fail_reasons", {}),
        "ru": {
            "cumulative_ru_estimate": ru_cumulative_estimate,
            "ru_degradations_activation_counts": stats.get("ru_degradations", {}),
            "ru_degradation_time": ru_degradation_windows,
        },
        "feed_offset_check": feed_offset_summary,
        "sensitivity": sensitivity_results,
        "direction_stable_12_to_60ms": check_direction_stable(sensitivity_results),
        # R20-QSCHED: reference-only trigger-cluster口径 (see the function's docstring).
        "trigger_cluster": compute_trigger_cluster_summary(joined, stats),
        "drop_selection_bias": {
            "total_signals": total_signals_type,
            "total_stale_drops": total_stale_drops_type,
            "total_queue_full_drops": total_queue_full_drops_type,
            "total_orders": total_orders_type,
            "max_absolute_share_diff_pp": round(max_abs_diff_pp, 4),
            "by_bucket": drop_selection_by_bucket,
            "hourly_drops": {
                "signals_dropped_stale_by_hour": stale_by_hour,
                "signals_dropped_queue_full_by_hour": queue_full_by_hour,
            },
        },
        "files": run_data["files"],
    }

    if pool_registry is not None:
        total_orders_level0_ex_hook_risk = total_orders_level0 - (hook_risk_orders_level0 + hook_unknown_orders_level0)
        valid_samples_level0_ex_hook_risk = valid_count_level0 - (hook_risk_valid_samples_level0 + hook_unknown_valid_samples_level0)
        valid_ratio_level0_ex_hook_risk = (valid_samples_level0_ex_hook_risk / total_orders_level0_ex_hook_risk) if total_orders_level0_ex_hook_risk else 0.0

        total_orders_ex_hook_risk = total_orders - (hook_risk_orders + hook_unknown_orders)
        valid_samples_ex_hook_risk = valid_count - (hook_risk_valid_count + hook_unknown_valid_count)
        valid_ratio_ex_hook_risk = (valid_samples_ex_hook_risk / total_orders_ex_hook_risk) if total_orders_ex_hook_risk else 0.0

        valid_ratio_level0_ex_both = (ex_hook_and_sat_valid_samples_level0 / ex_hook_and_sat_orders_level0) if ex_hook_and_sat_orders_level0 else 0.0
        valid_ratio_ex_both = (ex_hook_and_sat_valid_count / ex_hook_and_sat_orders) if ex_hook_and_sat_orders else 0.0

        report["pool_registry"] = str(pool_registry)
        report["orders"].update({
            "hook_risk_orders": hook_risk_orders,
            "hook_unknown_orders": hook_unknown_orders,
            "hook_risk_orders_level0": hook_risk_orders_level0,
            "hook_unknown_orders_level0": hook_unknown_orders_level0,
            "hook_risk_valid_samples_level0": hook_risk_valid_samples_level0,
            "hook_unknown_valid_samples_level0": hook_unknown_valid_samples_level0,
            "total_orders_level0_ex_hook_risk": total_orders_level0_ex_hook_risk,
            "valid_samples_level0_ex_hook_risk": valid_samples_level0_ex_hook_risk,
            "valid_ratio_level0_ex_hook_risk": round(valid_ratio_level0_ex_hook_risk, 4),
            "total_orders_ex_hook_risk": total_orders_ex_hook_risk,
            "valid_samples_ex_hook_risk": valid_samples_ex_hook_risk,
            "valid_ratio_ex_hook_risk": round(valid_ratio_ex_hook_risk, 4),
            "total_orders_level0_ex_hook_and_grid_saturated": ex_hook_and_sat_orders_level0,
            "valid_samples_level0_ex_hook_and_grid_saturated": ex_hook_and_sat_valid_samples_level0,
            "valid_ratio_level0_ex_hook_and_grid_saturated": round(valid_ratio_level0_ex_both, 4),
            "total_orders_ex_hook_and_grid_saturated": ex_hook_and_sat_orders,
            "valid_samples_ex_hook_and_grid_saturated": ex_hook_and_sat_valid_count,
            "valid_ratio_ex_hook_and_grid_saturated": round(valid_ratio_ex_both, 4),
        })

    from tools.shadow.gate_check import evaluate_gate2_strict_for_run
    report["gate2_strict"] = evaluate_gate2_strict_for_run(
        run_data,
        submit_latency_ms=30.0,
        registry_pools=registry_pools if pool_registry is not None else None,
        exclude_hook_risk=bool(pool_registry is not None),
        exclude_grid_saturated=True,
        valid_only=True,
    )

    return report


def render_markdown(report: Dict[str, Any]) -> str:
    if report.get("mixed_quote_scheduler"):
        info = report["quote_scheduler"]
        lines = [
            f"# Daily / session report: {report['run_dir']}", "",
            f"**WARNING (quote_scheduler 混合): {info['warning']}**", "",
            "下面按模式分别给出完整报告，互不合并；本目录不产生合并口径的统计，门槛判定对混合数据为 UNKNOWN。", "",
        ]
        for mode, sub in report["by_scheduler"].items():
            lines += [f"# ===== quote_scheduler = {mode}（独立章节，不得与其他模式相加）=====", "", render_markdown(sub), ""]
        return "\n".join(lines) + "\n"
    if report.get("mixed_local_prescreen"):
        info = report["local_prescreen"]
        lines = [
            f"# Daily / session report: {report['run_dir']}", "",
            f"**WARNING (local_prescreen 混合): {info['warning']}**", "",
            "下面按模式分别给出完整报告，互不合并；本目录不产生合并口径的统计，门槛判定对混合数据为 UNKNOWN。", "",
        ]
        for mode, sub in report["by_local_prescreen"].items():
            lines += [f"# ===== local_prescreen = {mode}（独立章节，不得与其他模式相加）=====", "", render_markdown(sub), ""]
        return "\n".join(lines) + "\n"
    o = report["orders"]
    s = report["signals"]
    skipped = report.get("files", {}).get("skipped_non_order_files") or []
    lines = [
        f"# Daily / session report: {report['run_dir']}",
        "",
        # R20: shutdown_reason/tax_cache_missing_or_empty surfaced right at
        # the top -- both are exactly the kind of "silently wrong all
        # session" condition (see runner.py's TAX_CACHE_MISSING_OR_EMPTY
        # gate) a reader must see before trusting any ratio below.
        f"- shutdown_reason: {report.get('shutdown_reason')}",
        f"- tax_cache_missing_or_empty: {report.get('tax_cache_missing_or_empty')}"
        + (" -- ALL tax_status=UNKNOWN this session is expected, not a data quality bug"
           if report.get("tax_cache_missing_or_empty") else ""),
    ]
    if skipped:
        lines.append(f"- skipped_non_order_files: {', '.join(skipped)}")
    mnp = report.get("min_net_profit")
    if mnp:  # R20-S8
        lines += render_min_net_profit_lines(
            mnp, {"threshold_usd": mnp.get("threshold_usd"), "orders_before": mnp.get("orders_before"),
                  "orders_after": mnp.get("orders_after"),
                  "orders_excluded_below_threshold": mnp.get("orders_excluded_below_threshold")}
            if mnp.get("orders_before") is not None else None)
    lines += [
        "",
        "## Headline: valid samples (per dispatch §4 -- NOT raw order count)",
        "",
        f"- **Valid samples (level 0, healthy RU budget -- the GO/NO-GO number): "
        f"{o['valid_samples_level0']} / {o['total_orders_level0']} (ratio {o['valid_ratio_level0']:.2%})**",
    ]
    if "pool_registry" in report:
        lines += [
            f"- **Valid samples (level 0, EXCLUDING hook risk/unknown): "
            f"{o['valid_samples_level0_ex_hook_risk']} / {o['total_orders_level0_ex_hook_risk']} (ratio {o['valid_ratio_level0_ex_hook_risk']:.2%})**",
            f"- **Valid samples (level 0, EXCLUDING hook risk and grid saturation): "
            f"{o['valid_samples_level0_ex_hook_and_grid_saturated']} / {o['total_orders_level0_ex_hook_and_grid_saturated']} (ratio {o['valid_ratio_level0_ex_hook_and_grid_saturated']:.2%})**",
            f"- HOOK_RISK orders (touching V4 hooks!=0): {o['hook_risk_orders']} (level 0 valid: {o['hook_risk_valid_samples_level0']})",
            f"- HOOK_UNKNOWN orders (touching V4 unknown hooks): {o['hook_unknown_orders']} (level 0 valid: {o['hook_unknown_valid_samples_level0']})",
        ]
    lines += [
        f"- SIZE_GRID_SATURATED orders (chosen size = grid max {GRID_MAX_USDG:,.0f} USDG): {o['size_grid_saturated_orders']} (level 0 valid: {o['size_grid_saturated_valid_samples_level0']}, sum profit ${o['size_grid_saturated_profit_usd_sum']:.4f})",
        f"- SIZE_UNKNOWN orders (conversion impossible): {o['size_unknown_orders']} (level 0 valid: {o['size_unknown_valid_samples_level0']})",
        f"- Valid samples (degraded, ru_degrade_level_at_detection > 0 -- kept SEPARATE, never pooled above): "
        f"{o['valid_samples_degraded']} / {o['total_orders_degraded']} (ratio {o['valid_ratio_degraded']:.2%})",
        f"- Valid samples (all, pooled -- total visibility only): {o['valid_samples']} / {o['total_orders']} (ratio {o['valid_ratio']:.2%})",
        f"- Valid samples (warmup -- market refs unknown at detection, EXCLUDED from every ratio above): "
        f"{o['valid_samples_warmup']} / {o['total_orders_warmup']} (ratio {o['valid_ratio_warmup']:.2%})",
        f"- raw-lag -1 orders (log arrived before newHeads; treated as lag 0, still eligible): {o['lag_clamped_negative_orders']} "
        f"(run_summary lag_clamped_negative measurements: {o['lag_clamped_negative_measurements']})",
        f"- FEED_STALLED_LAG orders (raw lag <= -2, feed stalled; EXCLUDED from valid samples): {o['feed_stalled_lag_orders']} "
        f"(run_summary lag_feed_stalled measurements: {o['lag_feed_stalled_measurements']})",
        f"- tax_status != KNOWN: {o['tax_status_unknown']}",
        f"- fee_status != VERIFIED (UNVERIFIED bucket): {o['fee_status_unverified']}",
        f"- orders with no matching closing-verdict record: {o['unmatched_orders_no_closing_record']}",
        f"- STILL_OPEN due to a logs-feed DATA_GAP (excluded from valid samples): {o['still_open_data_gap']}",
    ]

    g2s = report.get("gate2_strict")
    if g2s:
        p_all_str = f"{g2s['profit_to_cost_multiple']:.4f}x" if g2s.get('profit_to_cost_multiple') is not None else "N/A"
        p_ex5_str = f"{g2s['ex_top5_multiple']:.4f}x" if g2s.get('ex_top5_multiple') is not None else "N/A"
        mc = g2s.get("median_check") or {}
        cr = g2s.get("criteria_results") or {}
        lines += [
            "",
            "## Gate 2 严格门槛关键指标 (G2-STRICT @ 30ms)",
            "",
            f"- **判定结果**: {g2s.get('verdict')}",
            f"- **全部簇利润/成本比**: {p_all_str} (阈值 >= 3.0x: {'PASS' if cr.get('a_all_clusters_multiple_gte_3') else 'FAIL'})",
            f"- **去Top5后利润/成本比**: {p_ex5_str} (阈值 >= 3.0x: {'PASS' if cr.get('b_ex_top5_multiple_gte_3') else 'FAIL'}) [去Top5时分子和分母同时剔除这 5 个簇]",
            f"- **WIN 触发簇数量**: {g2s.get('win_cluster_count', 0)} / 全部簇 {g2s.get('total_clusters', 0)} (阈值 >= 30: {'PASS' if cr.get('c_win_clusters_gte_30') else 'FAIL'})",
            f"- **中位数检查**: WIN 簇净利中位数 ${mc.get('median_win_est_net_usd', 0.0):.4f} vs 2x成本中位数 ${mc.get('required_hurdle_usd', 0.0):.4f} ({'PASS' if mc.get('passes') else 'FAIL'})",
        ]

    lines += [
        "",
        "## Caveats",
        "",
        f"- tax_model breakdown: {report['caveats']['tax_model_counts']}",
        f"- {report['caveats']['tax_model_note']}",
        "",
        "## Signals",
        "",
        f"- signals_detected: {s['signals_detected']}",
        f"- signals_skipped_unpriced: {s['signals_skipped_unpriced']}",
        f"- signals_skipped_fee_unresolved: {s['signals_skipped_fee_unresolved']}",
        f"- signals_skipped_excess_threshold_degraded (RU-degradation ladder): {s['signals_skipped_excess_threshold_degraded']}",
        f"- signals_dropped_stale: {s['signals_dropped_stale_from_stats']} (dropped_signals.jsonl count: {s['signals_dropped_stale_from_file']})",
        f"- signals_warmup (market refs unknown at detection -- excluded from valid samples): {s['signals_warmup']}",
        "",
        "## Closing verdicts",
        "",
        f"- per-order counts: {report['closing_verdicts']['per_order_counts']}",
        f"- STILL_OPEN by reason_code: {report['closing_verdicts']['still_open_by_reason_code']}",
        "",
        "## quote_fail_reasons",
        "",
        f"{json.dumps(report['quote_fail_reasons'], indent=2, sort_keys=True)}",
        "",
        "## RU usage",
        "",
        f"- cumulative_ru_estimate: {report['ru']['cumulative_ru_estimate']}",
        f"- degradation activation counts: {report['ru']['ru_degradations_activation_counts']}",
        f"- % session time by degradation level: {report['ru']['ru_degradation_time'].get('pct_by_level', {})}",
        "",
        "## Feed offset check (C6/M4)",
        "",
        f"{json.dumps(report['feed_offset_check'], indent=2, sort_keys=True) if report['feed_offset_check'] else 'not available (this run did not use --block-clock feed, or no logs matched)'}",
        "",
        "## Submit-latency sensitivity -- VALID samples only (dispatch §4 is_valid_sample, level 0, non-warmup: the decision basis)",
        "",
        "| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for latency_ms in sorted(report["sensitivity"].keys(), key=float):
        r = report["sensitivity"][latency_ms]
        po, pe = r.get("per_order_valid", {}), r.get("per_event_valid", {})
        lines.append(
            f"| {latency_ms} | {po.get('WIN', 0)} | {po.get('LOSE', 0)} | {po.get('TIE', 0)} | "
            f"{po.get('STILL_OPEN', 0)} | {pe.get('WIN', 0)} | {pe.get('LOSE', 0)} | {pe.get('TIE', 0)} |"
        )
    lines += [
        "",
        "## Submit-latency sensitivity -- ALL level-0 orders (includes tax UNKNOWN / fee UNVERIFIED / negative-lag "
        "orders: REFERENCE ONLY, NOT a decision basis)",
        "",
        f"**12ms->60ms WIN-direction stable (all level-0 orders, reference):** {report['direction_stable_12_to_60ms']}",
        "",
        "| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for latency_ms in sorted(report["sensitivity"].keys(), key=float):
        r = report["sensitivity"][latency_ms]
        po, pe = r["per_order"], r["per_event"]
        lines.append(
            f"| {latency_ms} | {po.get('WIN', 0)} | {po.get('LOSE', 0)} | {po.get('TIE', 0)} | "
            f"{po.get('STILL_OPEN', 0)} | {pe.get('WIN', 0)} | {pe.get('LOSE', 0)} | {pe.get('TIE', 0)} |"
        )
    lines += [
        "",
        "### Degraded (ru_degrade_level_at_detection > 0 -- kept separate, never pooled above)",
        "",
        "| submit_latency_ms | WIN (order) | LOSE (order) | TIE (order) | STILL_OPEN | WIN (event) | LOSE (event) | TIE (event) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for latency_ms in sorted(report["sensitivity"].keys(), key=float):
        r = report["sensitivity"][latency_ms]
        po, pe = r.get("per_order_degraded", {}), r.get("per_event_degraded", {})
        lines.append(
            f"| {latency_ms} | {po.get('WIN', 0)} | {po.get('LOSE', 0)} | {po.get('TIE', 0)} | "
            f"{po.get('STILL_OPEN', 0)} | {pe.get('WIN', 0)} | {pe.get('LOSE', 0)} | {pe.get('TIE', 0)} |"
        )

    qs = report.get("quote_scheduler") or {}
    lines += [
        "",
        "## 报价调度器 (quote_scheduler, R20-QSCHED)",
        "",
        f"- 本报告订单的 quote_scheduler: {qs.get('order_counts') or 'n/a'}（run_summary: {qs.get('run_summary')}；缺字段的历史订单按 fifo 计）",
        f"- **口径说明：** {SCHEDULER_COMPARABILITY_NOTE}",
        "- 每个订单的 coalesced_count = 该订单的任务合并了多少个同键信号（fifo 恒为 0）。",
    ]
    lp = report.get("local_prescreen") or {}
    lines += [
        "",
        "## 本地预筛 (local_prescreen, R20-LPON)",
        "",
        f"- 本报告订单的 local_prescreen: {lp.get('order_counts') or 'n/a'}（run_summary: {lp.get('run_summary')}；缺字段的历史订单按 off 计）",
        f"- **口径说明：** {PRESCREEN_COMPARABILITY_NOTE}",
    ]
    tc = report.get("trigger_cluster")
    if tc:
        sc = tc["scheduler_counters"]
        qw = tc["quote_queue_wait_ms"]
        lines += [
            "",
            "## 触发簇口径 (R20-QSCHED, 仅参考 -- 不参与任何门槛判定)",
            "",
            "本报告有两种统计口径并列：**订单口径**（每个 ShadowOrder 算一次，上文所有表格与门槛判定沿用它）与 "
            "**触发簇口径**（同 target_block + 同一触发池 + 同方向 的订单合并为一个簇；同一笔触发日志会对每个对手池"
            "各派生一个订单，实为同一个机会）。下表只新增参考，不改变任何既有数字。",
            "",
            "| 口径 | level0 订单/簇 | 有效样本(§4) 订单/簇 |",
            "|---|---|---|",
            f"| 订单口径 | {tc['orders_level0']} | {tc['valid_orders_level0']} |",
            f"| 触发簇口径 | {tc['trigger_clusters_level0']} | {tc['valid_trigger_clusters_level0']} |",
            "",
            f"- level0 每簇平均订单数: {tc['orders_per_cluster_level0']}",
            f"- quote_queue_wait_ms (订单自身出队-入队, 有值订单 {qw['orders_with_wait']}): p50={qw['p50']}, p90={qw['p90']}",
            f"- 调度器计数: signals_coalesced={sc['signals_coalesced']}, queue_evicted_low_priority={sc['queue_evicted_low_priority']}, "
            f"signals_dropped_queue_full={sc['signals_dropped_queue_full']}, signals_dropped_stale={sc['signals_dropped_stale']}",
            f"- 合并信号总数 (订单 coalesced_count 之和): {tc['coalesced_count_total']}，涉及订单 {tc['orders_with_coalesced']}",
            f"- 被自己丢弃的大信号 (gap_bps >= --dropped-big-signal-bps) 按原因: {sc['dropped_big_signals_by_reason']}；"
            f"抽样写入 dropped_big_signals.jsonl 行数: {sc['dropped_big_signals_written']}",
            "  - 口径：stats 按**信号**计数（每个达标丢弃算一次）；文件按 (pair, 触发块) 去重、每组只写第一条，所以行数 <= 计数。",
            "  - coalesced 另列：同键胜者（excess 更大者）替它报价，**不算信息丢失**；真正的丢失看 stale / queue_full。",
            "",
            "| submit_latency_ms | WIN (order) | WIN (cluster) | LOSE (order) | LOSE (cluster) | TIE (order) | TIE (cluster) | trigger_clusters (valid) |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for latency_ms in sorted(report["sensitivity"].keys(), key=float):
            r = report["sensitivity"][latency_ms]
            po, pc = r.get("per_order_valid", {}), r.get("per_cluster_valid", {})
            lines.append(
                f"| {latency_ms} | {po.get('WIN', 0)} | {pc.get('WIN', 0)} | {po.get('LOSE', 0)} | {pc.get('LOSE', 0)} | "
                f"{po.get('TIE', 0)} | {pc.get('TIE', 0)} | {r.get('total_trigger_clusters_valid', 0)} |"
            )

    bias = report.get("drop_selection_bias", {})
    by_bucket = bias.get("by_bucket", {})
    lines += [
        "",
        "## 丢弃选择偏差",
        "",
    ]
    if not by_bucket:
        lines.append("- 暂无分桶丢弃数据 (no drop counter data available)")
    else:
        max_diff = bias.get("max_absolute_share_diff_pp", 0.0)
        lines += [
            f"- **最大绝对份额偏差 (orders vs signals): {max_diff:.2f} pp**",
            "",
            "| 类别 (bucket) | 信号 (signals) | 信号份额 | 过期丢弃 (stale) | 过期丢弃份额 | 队列满丢弃 (queue_full) | 队列满丢弃份额 | 订单 (orders) | 订单份额 | 偏差 (pp) |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for b in sorted(by_bucket.keys()):
            row = by_bucket[b]
            lines.append(
                f"| {b} | {row['signals_count']} | {row['signals_share']:.2%} | "
                f"{row['stale_drops_count']} | {row['stale_drops_share']:.2%} | "
                f"{row['queue_full_drops_count']} | {row['queue_full_drops_share']:.2%} | "
                f"{row['orders_count']} | {row['orders_share']:.2%} | "
                f"{row['abs_share_diff_orders_signals_pp']:.2f} |"
            )
        hourly = bias.get("hourly_drops", {})
        stale_hr = hourly.get("signals_dropped_stale_by_hour", {})
        qf_hr = hourly.get("signals_dropped_queue_full_by_hour", {})
        all_hours = sorted(set(stale_hr.keys()) | set(qf_hr.keys()))
        if all_hours:
            lines += [
                "",
                "### 按小时丢弃统计",
                "",
                "| UTC 小时 | 过期丢弃 (stale) | 队列满丢弃 (queue_full) |",
                "|---|---|---|",
            ]
            for hr in all_hours:
                lines.append(f"| {hr} | {stale_hr.get(hr, 0)} | {qf_hr.get(hr, 0)} |")

    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(description="R18-C5 daily/session report generator")
    p.add_argument("--run-dir", type=Path, required=True)
    p.add_argument("--pool-registry", type=Path, default=None, help="Optional pool registry JSON to filter V4 hook risk")
    p.add_argument("--out-json", type=Path, default=None, help="Defaults to <run-dir>/daily_report.json")
    p.add_argument("--out-md", type=Path, default=None, help="Defaults to <run-dir>/daily_report.md")
    p.add_argument("--min-net-profit-usd", type=float, default=None,
                   help="R20-S8: only orders with est_net >= this count as planned executions. Default: the value the "
                        "run registered in run_summary.json (none -> no filter). An explicit value wins; a disagreement "
                        "with run_summary is reported as a warning.")
    args = p.parse_args()

    report = build_report(args.run_dir, pool_registry=args.pool_registry, min_net_profit_usd=args.min_net_profit_usd)
    _w = (report.get("min_net_profit") or {}).get("warning")
    if _w:
        print(f"[R20-S8] WARNING: {_w}")
    skipped = report.get("files", {}).get("skipped_non_order_files") or []
    if skipped:
        print(f"[R20-DISCOVER] skipped non-order files: {skipped}")
    out_json = args.out_json or (args.run_dir / "daily_report.json")
    out_md = args.out_md or (args.run_dir / "daily_report.md")
    out_json.write_text(json.dumps(report, indent=2, sort_keys=True, default=str), encoding="utf-8")
    out_md.write_text(render_markdown(report), encoding="utf-8")
    print(f"[*] wrote {out_json}")
    print(f"[*] wrote {out_md}")


if __name__ == "__main__":
    main()
