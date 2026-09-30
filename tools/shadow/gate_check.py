#!/usr/bin/env python3
"""
tools/shadow/gate_check.py -- R20 offline (ZERO RPC) multi-session micro-live
gate checker for docs/r18/DISPATCH_R18_CN.md §6 (10/1 微实盘建议门槛).

Reads one or more already-written shadow-session output directories (the
same --out a run of tools/shadow/runner.py or tools/shadow/replay.py was
given) and evaluates gates 1-3 of §6 against them:

  1. >=2 COMPLETE sessions, each with valid-sample ratio >= 70% AND
     >= 30 valid events (dispatch §4's valid-sample definition, level-0
     i.e. non-degraded population only -- see daily_report.py).
  2. At 30ms assumed submit latency: event-level WIN rate > 0, AND the
     predicted net profit summed over WIN events > 3x the gas cost
     incurred over the same (non-degraded, non-warmup) population.
  3. The WIN/no-WIN direction does not flip between 12ms and 60ms assumed
     submit latency (tools/shadow/sensitivity.check_direction_stable).

Gates 4 (C6 feed-offset calibration) and 5 (Governor M3 fix / ArbExecutorV1
audit / ArbPlan builder shadow-proven) are NOT computable from a session
output directory at all -- they are always reported as MANUAL with a note
pointing at the relevant dispatch item, never PASS/FAIL/UNKNOWN.

This module deliberately REUSES, and never reimplements, the verdict and
valid-sample logic that already lives in tools/shadow/sensitivity.py
(rejudge_verdict, compute_sensitivity, check_direction_stable, load_run_data)
and tools/shadow/daily_report.py (build_report, is_valid_sample). The one
piece of new logic here is compute_gate2_inputs() below, which the existing
modules do not expose: the event-level predicted-net-profit-of-WIN-events
sum and the gas-cost-of-the-same-population sum that dispatch §6 gate 2
needs, deduplicated onto INDEPENDENT market events the same way
pipeline.aggregate_closing_verdicts_by_event already does for plain counts
(see that function's docstring for why one real-world triggering log can
register several ShadowOrders sharing one target_block+pool-pair).

Anti-fabrication rules this module follows (see also its test file):
  - No hardcoded verdict sentences. Every conclusion string is assembled
    from the numbers that produced it, and a negative/NO-GO conclusion is
    an expected, acceptable output, not something to soften.
  - No adjective-only claims. Every comparison in the rendered Markdown is
    printed with the actual numbers and their delta/ratio; where a ratio
    cannot be computed (e.g. zero gas cost on record), the report says so
    explicitly instead of guessing.
  - Degenerate inputs are surfaced, not silently absorbed into a verdict:
    a session with no data files is reported INCOMPLETE (never silently
    skipped); missing gas-cost provenance makes gate 2 UNKNOWN (never
    PASS); a multi-order event whose members disagree on profit/gas
    beyond a small tolerance is listed under degenerate_*_events.

Zero RPC: every input is a file some earlier run already wrote to disk.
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
    DEFAULT_SUBMIT_LATENCIES_MS, check_direction_stable, load_run_data, rejudge_verdict, trigger_cluster_key,
    SCHEDULER_COMPARABILITY_NOTE,
)
from tools.shadow.daily_report import build_report, classify_order_size_grid, is_valid_sample  # noqa: E402
from tools.rh_radar_rollup import classify_order_hooks, load_pool_registry  # noqa: E402

SCHEMA_VERSION = "r20-gate-check/1.0"

# ---- Dispatch §6 thresholds (docs/r18/DISPATCH_R18_CN.md §6, items 1-3) ----
GATE1_MIN_COMPLETE_QUALIFYING_SESSIONS = 2
GATE1_MIN_VALID_RATIO = 0.70
GATE1_MIN_VALID_EVENTS = 30
GATE2_SUBMIT_LATENCY_MS = 30.0
GATE2_MIN_PROFIT_TO_GAS_MULTIPLE = 3.0
GATE3_LOW_MS = 12.0
GATE3_HIGH_MS = 60.0

# Same priority order pipeline.aggregate_closing_verdicts_by_event uses when
# a group's members disagree on verdict -- reused here for the same reason
# (a shared target_block+pool-pair group is resolved against the SAME pool
# state, so disagreement should not normally happen; when it does, WIN is
# never silently outvoted by a majority of STILL_OPEN/INDETERMINATE noise).
_VERDICT_PRIORITY = {"WIN": 0, "TIE": 1, "LOSE": 2, "STILL_OPEN": 3, "INDETERMINATE": 4, "UNMATCHED": 5}

# A multi-order event's members' profit/gas values are flagged as
# DEGENERATE (reported, never averaged away) when they differ by more than
# this relative tolerance (or this absolute floor, whichever is larger) --
# same-block-and-pool-pair duplicates are resolved against identical pool
# state (see pipeline.aggregate_closing_verdicts_by_event's docstring) so in
# practice they should match closely; anything beyond this is real
# disagreement worth a human look, not an offline-tool judgment call.
_DEGENERATE_REL_TOLERANCE = 0.01
_DEGENERATE_ABS_FLOOR = 0.01


def _is_level0_nonwarmup(order: Dict[str, Any]) -> bool:
    """Same population daily_report.py's headline valid_ratio_level0 uses:
    excludes both a degraded-RU-budget order (ru_degrade_level_at_detection
    > 0 -- that period's own signal population is itself biased) and a
    warm-up order (market refs unknown at detection, R19-RU) -- never
    pooled into a GO/NO-GO-relevant figure."""
    return not order.get("warmup") and (order.get("ru_degrade_level_at_detection") or 0) == 0


def _event_key(order: Dict[str, Any]) -> Tuple[Any, Tuple[str, str]]:
    venues = tuple(sorted([order.get("pool_cheap") or "", order.get("pool_expensive") or ""]))
    return (order.get("target_block"), venues)


def compute_gate2_inputs(
    run_data: Dict[str, Any],
    submit_latency_ms: float = GATE2_SUBMIT_LATENCY_MS,
    registry_pools: Optional[Dict[str, Any]] = None,
    exclude_hook_risk: bool = False,
    exclude_grid_saturated: bool = False,
    valid_only: bool = False,
) -> Dict[str, Any]:
    """
    R20-S3FIX: valid_only=True restricts the population to dispatch §4 valid
    samples (daily_report.is_valid_sample: tax KNOWN, fee VERIFIED, lag in
    [0,2] and not negative, qualifying closing verdict). Gate 2's DECISION
    must use valid_only=True: tax-UNKNOWN orders carry tax_cost_usd=0.0
    (pipeline.py), so their profit is not tax-adjusted, and DISPATCH §C4 says
    UNKNOWN must not count toward net-positive statistics (S2b at 30ms: 58%
    of WIN orders were tax UNKNOWN). valid_only=False is the old all-level0
    population, kept as a REFERENCE output only.

    Dispatch §6 gate 2's two missing numbers, computed from data
    sensitivity.load_run_data() already loaded with zero further RPC.
    Verdict determination is reused unchanged from
    sensitivity.rejudge_verdict -- this function only aggregates.

    Population: non-degraded, non-warmup orders only (see
    _is_level0_nonwarmup), matching daily_report.py's own headline
    population. When exclude_hook_risk=True and registry_pools is provided,
    orders touching a V4 hooks!=0 or unknown-hooks leg are excluded.
    When exclude_grid_saturated=True, orders tagged SIZE_GRID_SATURATED
    (chosen size equal to grid max) are excluded.

    Event de-duplication: orders sharing (target_block, sorted pool pair)
    are collapsed to ONE event, since they are the same real-world
    opportunity (pipeline.aggregate_closing_verdicts_by_event's own
    rationale) -- otherwise a repeated detection of one opportunity would
    multiply its counted profit or gas cost. Profit for a WIN event takes
    the MINIMUM est_net_profit_usd among its WIN-verdict members (never
    overstates profit); gas cost for ANY event takes the value from its
    earliest-detected member (arbitrary but deterministic -- duplicates
    are resolved against the same pool state and should closely agree, see
    below). A group whose members disagree beyond _DEGENERATE_REL_TOLERANCE
    is listed in degenerate_profit_events / degenerate_gas_events rather
    than silently averaged.
    """
    block_time_table = run_data["block_time_table"]
    joined = run_data["joined"]

    profit_groups: Dict[Any, List[Tuple[str, Dict[str, Any]]]] = {}
    gas_groups: Dict[Any, List[Dict[str, Any]]] = {}

    for order, closing in joined:
        if not _is_level0_nonwarmup(order):
            continue
        if valid_only and not is_valid_sample(order, closing):
            continue
        if exclude_hook_risk and registry_pools is not None:
            tag = classify_order_hooks(order, registry_pools)
            if tag in ("HOOK_RISK", "HOOK_UNKNOWN"):
                continue
        if exclude_grid_saturated:
            size_tag = classify_order_size_grid(order)
            if size_tag == "SIZE_GRID_SATURATED":
                continue
        key = _event_key(order)
        gas_groups.setdefault(key, []).append(order)
        if closing is None:
            continue
        verdict = rejudge_verdict(order, closing, block_time_table, submit_latency_ms)
        profit_groups.setdefault(key, []).append((verdict, order))

    degenerate_profit_events: List[Dict[str, Any]] = []
    win_profit_total_usd = 0.0
    win_event_count = 0
    total_profit_events = 0
    for key, members in profit_groups.items():
        total_profit_events += 1
        verdicts = {v for v, _ in members}
        rep_verdict = min(verdicts, key=lambda v: _VERDICT_PRIORITY.get(v, 99))
        if rep_verdict != "WIN":
            continue
        win_event_count += 1
        profits = [float(o.get("est_net_profit_usd") or 0.0) for v, o in members if v == rep_verdict]
        chosen = min(profits)
        if max(profits) - min(profits) > max(_DEGENERATE_ABS_FLOOR, _DEGENERATE_REL_TOLERANCE * abs(chosen)):
            degenerate_profit_events.append({"event_key": str(key), "member_profits_usd": profits})
        win_profit_total_usd += chosen

    degenerate_gas_events: List[Dict[str, Any]] = []
    missing_gas_provenance_events: List[Dict[str, Any]] = []
    gas_cost_total_usd = 0.0
    orders_in_scope = 0
    for key, members in gas_groups.items():
        orders_in_scope += len(members)
        members_sorted = sorted(members, key=lambda o: o.get("detected_at_utc") or 0.0)
        chosen = members_sorted[0]
        chosen_gas = float(chosen.get("gas_cost_usd") or 0.0)
        # Coordinator review 2026-09-28: provenance must be checked on the
        # EVENT actually contributing to gas_cost_total_usd (`chosen`), not
        # "does ANY order anywhere in this session have a gas_source" -- the
        # old any()-over-every-group check let a single provenanced order
        # mask hundreds of others silently defaulting gas_cost_usd to 0.0,
        # understating total gas cost and overstating the profit/gas
        # multiple (a session that truly nets 2x gas could misreport 8x and
        # PASS gate 2). Every event without provenance on its chosen member
        # is listed here and gate 2 is UNKNOWN whenever this list is
        # non-empty (see evaluate_gate2) -- never averaged/masked away.
        if not chosen.get("gas_source"):
            missing_gas_provenance_events.append({"event_key": str(key), "gas_cost_usd": chosen_gas})
        gas_costs = [float(o.get("gas_cost_usd") or 0.0) for o in members]
        if max(gas_costs) - min(gas_costs) > max(_DEGENERATE_ABS_FLOOR, _DEGENERATE_REL_TOLERANCE * abs(chosen_gas)):
            degenerate_gas_events.append({"event_key": str(key), "member_gas_costs_usd": gas_costs})
        gas_cost_total_usd += chosen_gas

    return {
        "submit_latency_ms": submit_latency_ms,
        "valid_only": valid_only,
        "win_event_count": win_event_count,
        "total_profit_events": total_profit_events,
        "win_profit_total_usd": round(win_profit_total_usd, 6),
        "gas_cost_total_usd": round(gas_cost_total_usd, 6),
        "orders_in_scope": orders_in_scope,
        # True only when EVERY in-scope event's chosen gas contributor has
        # gas_source set -- see missing_gas_provenance_events above.
        "gas_data_available": len(missing_gas_provenance_events) == 0,
        "degenerate_profit_events": degenerate_profit_events,
        "degenerate_gas_events": degenerate_gas_events,
        "missing_gas_provenance_events": missing_gas_provenance_events,
    }


def compute_trigger_cluster_reference(
    run_data: Dict[str, Any],
    submit_latency_ms: float = GATE2_SUBMIT_LATENCY_MS,
    valid_only: bool = True,
) -> Dict[str, Any]:
    """R20-QSCHED: REFERENCE-ONLY trigger-cluster口径 sibling of
    compute_gate2_inputs -- same population (level0, non-warmup, optionally
    §4-valid) and same verdicts, but orders are merged per trigger cluster
    (same target_block + trigger pool + direction, see
    sensitivity.trigger_cluster_key) instead of per (block, pool pair) event:
    one real triggering log fans out to an order per counterparty pool.
    WIN clusters contribute the MIN est_net_profit_usd among their WIN
    members (never overstates); gas takes the earliest-detected member.
    Nothing here feeds evaluate_gate1/2/3 -- the gate decision still reads
    compute_gate2_inputs' per-event figures unchanged."""
    block_time_table = run_data["block_time_table"]
    profit_groups: Dict[Any, List[Tuple[str, Dict[str, Any]]]] = {}
    gas_groups: Dict[Any, List[Dict[str, Any]]] = {}
    for order, closing in run_data["joined"]:
        if not _is_level0_nonwarmup(order):
            continue
        if valid_only and not is_valid_sample(order, closing):
            continue
        key = trigger_cluster_key(order)
        gas_groups.setdefault(key, []).append(order)
        if closing is None:
            continue
        verdict = rejudge_verdict(order, closing, block_time_table, submit_latency_ms)
        profit_groups.setdefault(key, []).append((verdict, order))
    win_clusters = 0
    win_profit_total_usd = 0.0
    for members in profit_groups.values():
        verdicts = {v for v, _ in members}
        if min(verdicts, key=lambda v: _VERDICT_PRIORITY.get(v, 99)) != "WIN":
            continue
        win_clusters += 1
        win_profit_total_usd += min(float(o.get("est_net_profit_usd") or 0.0) for v, o in members if v == "WIN")
    gas_cost_total_usd = 0.0
    orders_in_scope = 0
    for members in gas_groups.values():
        orders_in_scope += len(members)
        first = min(members, key=lambda o: o.get("detected_at_utc") or 0.0)
        gas_cost_total_usd += float(first.get("gas_cost_usd") or 0.0)
    return {
        "submit_latency_ms": submit_latency_ms,
        "valid_only": valid_only,
        "orders_in_scope": orders_in_scope,
        "trigger_clusters_in_scope": len(gas_groups),
        "total_profit_clusters": len(profit_groups),
        "win_cluster_count": win_clusters,
        "win_profit_total_usd": round(win_profit_total_usd, 6),
        "gas_cost_total_usd": round(gas_cost_total_usd, 6),
        "reference_only": True,
    }


def build_session_report(
    session_dir: Path,
    submit_latencies_ms: Tuple[float, ...] = DEFAULT_SUBMIT_LATENCIES_MS,
    pool_registry: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Loads and evaluates ONE session directory. Never raises -- any failure
    (missing directory, unreadable/corrupt file, exception anywhere in the
    zero-RPC load path) is captured and reported as an INCOMPLETE session
    with its reason, never silently dropped from the multi-session report.
    """
    session_dir = Path(session_dir)
    result: Dict[str, Any] = {"session_dir": str(session_dir), "complete": False, "incomplete_reason": None}
    if not session_dir.is_dir():
        result["incomplete_reason"] = f"session directory does not exist: {session_dir}"
        return result
    try:
        report = build_report(session_dir, submit_latencies_ms, pool_registry=pool_registry)
        run_data = load_run_data(session_dir)
    except Exception as exc:  # noqa: BLE001 -- one bad session must never crash the whole multi-session run
        result["incomplete_reason"] = f"failed to load/parse session data: {exc!r}"
        return result
    if report.get("mixed_quote_scheduler"):
        # R20-QSCHED: one session directory holding orders of more than one
        # quote scheduler cannot be judged -- modes are never pooled.
        result["quote_scheduler_mixed"] = True
        result["quote_scheduler"] = report["quote_scheduler"]
        result["incomplete_reason"] = report["quote_scheduler"]["warning"]
        return result
    if not report.get("run_summary_available"):
        result["incomplete_reason"] = (
            "run_summary.json missing from this session directory -- the run never wrote its shutdown "
            "summary (did not finish cleanly, or is still in progress)"
        )
        return result

    if pool_registry is not None:
        registry_pools = load_pool_registry(pool_registry)
        gate2_all = compute_gate2_inputs(run_data, GATE2_SUBMIT_LATENCY_MS, registry_pools=registry_pools, exclude_hook_risk=False, exclude_grid_saturated=False, valid_only=True)
        gate2_ex_hook = compute_gate2_inputs(run_data, GATE2_SUBMIT_LATENCY_MS, registry_pools=registry_pools, exclude_hook_risk=True, exclude_grid_saturated=False, valid_only=True)
        gate2_ex_both = compute_gate2_inputs(run_data, GATE2_SUBMIT_LATENCY_MS, registry_pools=registry_pools, exclude_hook_risk=True, exclude_grid_saturated=True, valid_only=True)
        # R20-S3FIX: same exclusions as the decision population, but ALL
        # level0 orders (tax UNKNOWN etc. included) -- reference only.
        gate2_ref = compute_gate2_inputs(run_data, GATE2_SUBMIT_LATENCY_MS, registry_pools=registry_pools, exclude_hook_risk=True, exclude_grid_saturated=True, valid_only=False)
        result.update({
            "complete": True,
            "daily_report": report,
            "gate2_inputs_ref_all_level0": gate2_ref,
            "gate2_inputs": gate2_ex_both,
            "gate2_inputs_all": gate2_all,
            "gate2_inputs_ex_hook": gate2_ex_hook,
            "gate2_inputs_ex_hook_and_sat": gate2_ex_both,
        })
    else:
        gate2_ex_sat = compute_gate2_inputs(run_data, GATE2_SUBMIT_LATENCY_MS, exclude_grid_saturated=True, valid_only=True)
        gate2_ref = compute_gate2_inputs(run_data, GATE2_SUBMIT_LATENCY_MS, exclude_grid_saturated=True, valid_only=False)
        result.update({
            "complete": True,
            "daily_report": report,
            "gate2_inputs_ref_all_level0": gate2_ref,
            "gate2_inputs": gate2_ex_sat,
        })
    result["quote_scheduler_mode"] = (report.get("quote_scheduler") or {}).get("mode")
    # R20-QSCHED: reference-only trigger-cluster口径 (never read by any gate).
    result["trigger_cluster_reference"] = compute_trigger_cluster_reference(
        run_data, GATE2_SUBMIT_LATENCY_MS, valid_only=True,
    )
    return result


def evaluate_gate1(sessions: List[Dict[str, Any]]) -> Dict[str, Any]:
    per_session: List[Dict[str, Any]] = []
    qualifying: List[str] = []
    qualifying_ex: List[str] = []
    has_hook_data = False

    for s in sessions:
        if not s["complete"]:
            per_session.append({
                "session_dir": s["session_dir"], "status": "INCOMPLETE", "reason": s["incomplete_reason"],
            })
            continue
        o = s["daily_report"]["orders"]
        ratio = o["valid_ratio_level0"]
        count = o["valid_samples_level0"]
        qualifies = ratio >= GATE1_MIN_VALID_RATIO and count >= GATE1_MIN_VALID_EVENTS
        if qualifies:
            qualifying.append(s["session_dir"])
        sess_entry = {
            "session_dir": s["session_dir"], "status": "COMPLETE",
            "valid_ratio_level0": ratio, "valid_samples_level0": count, "qualifies": qualifies,
        }
        if "valid_samples_level0_ex_hook_risk" in o:
            has_hook_data = True
            r_ex = o["valid_ratio_level0_ex_hook_risk"]
            c_ex = o["valid_samples_level0_ex_hook_risk"]
            q_ex = r_ex >= GATE1_MIN_VALID_RATIO and c_ex >= GATE1_MIN_VALID_EVENTS
            if q_ex:
                qualifying_ex.append(s["session_dir"])
            sess_entry.update({
                "valid_ratio_level0_ex_hook_risk": r_ex,
                "valid_samples_level0_ex_hook_risk": c_ex,
                "qualifies_ex_hook_risk": q_ex,
            })
        per_session.append(sess_entry)

    verdict = "PASS" if len(qualifying) >= GATE1_MIN_COMPLETE_QUALIFYING_SESSIONS else "FAIL"
    if has_hook_data:
        note = (
            f"{len(qualifying)}/{GATE1_MIN_COMPLETE_QUALIFYING_SESSIONS} required qualifying sessions "
            f"(all orders: {len(qualifying)}, ex-hook-risk: {len(qualifying_ex)} qualifying): {qualifying}"
        )
    else:
        note = (
            f"{len(qualifying)}/{GATE1_MIN_COMPLETE_QUALIFYING_SESSIONS} required qualifying sessions "
            f"(ratio>={GATE1_MIN_VALID_RATIO:.0%} and valid_samples>={GATE1_MIN_VALID_EVENTS}): {qualifying}"
        )
    res = {
        "gate": 1, "verdict": verdict,
        "required_qualifying_sessions": GATE1_MIN_COMPLETE_QUALIFYING_SESSIONS,
        "threshold_valid_ratio": GATE1_MIN_VALID_RATIO,
        "threshold_valid_events": GATE1_MIN_VALID_EVENTS,
        "qualifying_session_count": len(qualifying),
        "qualifying_sessions": qualifying,
        "note": note,
        "per_session": per_session,
    }
    if has_hook_data:
        res["qualifying_ex_hook_session_count"] = len(qualifying_ex)
        res["qualifying_ex_hook_sessions"] = qualifying_ex
    return res


def evaluate_gate2(sessions: List[Dict[str, Any]]) -> Dict[str, Any]:
    complete = [s for s in sessions if s["complete"]]
    per_session: List[Dict[str, Any]] = []
    total_win_events = 0
    total_win_profit_usd = 0.0
    total_gas_cost_usd = 0.0
    any_gas_missing = False
    degenerate_events: List[Dict[str, Any]] = []
    missing_gas_provenance_events: List[Dict[str, Any]] = []

    has_hook_data = any("gate2_inputs_all" in s for s in complete)
    total_all_win_events = 0
    total_all_win_profit_usd = 0.0
    total_all_gas_cost_usd = 0.0

    total_ex_hook_win_events = 0
    total_ex_hook_win_profit_usd = 0.0
    total_ex_hook_gas_cost_usd = 0.0

    # R20-S3FIX: reference-only totals over ALL level-0 orders (tax UNKNOWN
    # included) -- NOT used for the verdict.
    ref_win_events = 0
    ref_win_profit_usd = 0.0
    ref_gas_cost_usd = 0.0
    ref_orders_in_scope = 0
    total_valid_orders_in_scope = 0

    for s in complete:
        gi = s["gate2_inputs"]
        total_valid_orders_in_scope += gi["orders_in_scope"]
        gi_ref = s.get("gate2_inputs_ref_all_level0")
        if gi_ref is not None:
            ref_win_events += gi_ref["win_event_count"]
            ref_win_profit_usd += gi_ref["win_profit_total_usd"]
            ref_gas_cost_usd += gi_ref["gas_cost_total_usd"]
            ref_orders_in_scope += gi_ref["orders_in_scope"]
        gas_missing_here = gi["orders_in_scope"] > 0 and not gi["gas_data_available"]
        if gas_missing_here:
            any_gas_missing = True

        sess_entry = {
            "session_dir": s["session_dir"],
            "win_event_count": gi["win_event_count"],
            "win_profit_total_usd": gi["win_profit_total_usd"],
            "gas_cost_total_usd": gi["gas_cost_total_usd"],
            "orders_in_scope": gi["orders_in_scope"],
            "gas_data_available": gi["gas_data_available"],
            "missing_gas_provenance_event_count": len(gi.get("missing_gas_provenance_events", [])),
        }
        if gi_ref is not None:
            sess_entry["reference_all_level0_not_for_decision"] = {
                "win_event_count": gi_ref["win_event_count"],
                "win_profit_total_usd": gi_ref["win_profit_total_usd"],
                "gas_cost_total_usd": gi_ref["gas_cost_total_usd"],
                "orders_in_scope": gi_ref["orders_in_scope"],
            }
        if "gate2_inputs_all" in s:
            gi_all = s["gate2_inputs_all"]
            sess_entry["all_orders"] = {
                "win_event_count": gi_all["win_event_count"],
                "win_profit_total_usd": gi_all["win_profit_total_usd"],
                "gas_cost_total_usd": gi_all["gas_cost_total_usd"],
                "orders_in_scope": gi_all["orders_in_scope"],
                "gas_data_available": gi_all["gas_data_available"],
            }
            total_all_win_events += gi_all["win_event_count"]
            total_all_win_profit_usd += gi_all["win_profit_total_usd"]
            total_all_gas_cost_usd += gi_all["gas_cost_total_usd"]

        if "gate2_inputs_ex_hook" in s:
            gi_ex_hook = s["gate2_inputs_ex_hook"]
            sess_entry["hook_only_excluded"] = {
                "win_event_count": gi_ex_hook["win_event_count"],
                "win_profit_total_usd": gi_ex_hook["win_profit_total_usd"],
                "gas_cost_total_usd": gi_ex_hook["gas_cost_total_usd"],
                "orders_in_scope": gi_ex_hook["orders_in_scope"],
                "gas_data_available": gi_ex_hook["gas_data_available"],
            }
            total_ex_hook_win_events += gi_ex_hook["win_event_count"]
            total_ex_hook_win_profit_usd += gi_ex_hook["win_profit_total_usd"]
            total_ex_hook_gas_cost_usd += gi_ex_hook["gas_cost_total_usd"]

        per_session.append(sess_entry)
        total_win_events += gi["win_event_count"]
        total_win_profit_usd += gi["win_profit_total_usd"]
        total_gas_cost_usd += gi["gas_cost_total_usd"]
        degenerate_events.extend(gi["degenerate_profit_events"])
        degenerate_events.extend(gi["degenerate_gas_events"])
        missing_gas_provenance_events.extend(gi.get("missing_gas_provenance_events", []))

    win_rate_positive = total_win_events > 0
    profit_to_gas_multiple: Optional[float] = None
    note = ""

    if not complete:
        verdict = "UNKNOWN"
        note = "no complete session available to evaluate gate 2"
    elif any_gas_missing:
        verdict = "UNKNOWN"
        note = (
            f"{len(missing_gas_provenance_events)} in-scope event(s), across one or more sessions, have no "
            "gas-cost provenance on the member used for their gas figure (empty gas_source) -- gate 2 cannot "
            "be judged, never defaults to PASS (see missing_gas_provenance_events)"
        )
    elif total_gas_cost_usd <= 0:
        verdict = "UNKNOWN"
        note = (
            f"total gas cost over the scoped population is {total_gas_cost_usd} (<=0) -- "
            "the >3x profit-to-gas multiple cannot be computed (division undefined), never defaults to PASS"
        )
    else:
        profit_to_gas_multiple = total_win_profit_usd / total_gas_cost_usd
        verdict = "PASS" if (win_rate_positive and profit_to_gas_multiple > GATE2_MIN_PROFIT_TO_GAS_MULTIPLE) else "FAIL"
        if has_hook_data:
            all_mult = (total_all_win_profit_usd / total_all_gas_cost_usd) if total_all_gas_cost_usd > 0 else None
            all_mult_str = f" -- multiple {all_mult:.4f}x" if all_mult is not None else ""
            ex_hook_mult = (total_ex_hook_win_profit_usd / total_ex_hook_gas_cost_usd) if total_ex_hook_gas_cost_usd > 0 else None
            ex_hook_mult_str = f" -- multiple {ex_hook_mult:.4f}x" if ex_hook_mult is not None else ""
            note = (
                "(三组均为 §4 有效样本口径，区别只在 Hook/网格饱和排除；[VALID ONLY]=不做这两项排除) "
                f"[EX-HOOK-AND-SAT] WIN events: {total_win_events} (rate positive: {win_rate_positive}); "
                f"sum WIN predicted net profit ${total_win_profit_usd:.4f} vs. gas cost ${total_gas_cost_usd:.4f} "
                f"over the same population -- multiple {profit_to_gas_multiple:.4f}x "
                f"(threshold > {GATE2_MIN_PROFIT_TO_GAS_MULTIPLE}x) | "
                f"[EX-HOOK-RISK] WIN events: {total_ex_hook_win_events}; "
                f"sum WIN predicted net profit ${total_ex_hook_win_profit_usd:.4f} vs. gas cost ${total_ex_hook_gas_cost_usd:.4f}"
                f"{ex_hook_mult_str} | "
                f"[VALID ONLY] WIN events: {total_all_win_events}; "
                f"sum WIN predicted net profit ${total_all_win_profit_usd:.4f} vs. gas cost ${total_all_gas_cost_usd:.4f}"
                f"{all_mult_str}"
            )
        else:
            note = (
                f"WIN events: {total_win_events} (rate positive: {win_rate_positive}); "
                f"sum WIN predicted net profit ${total_win_profit_usd:.4f} vs. gas cost ${total_gas_cost_usd:.4f} "
                f"over the same population -- multiple {profit_to_gas_multiple:.4f}x "
                f"(threshold > {GATE2_MIN_PROFIT_TO_GAS_MULTIPLE}x)"
            )

    # R20-S3FIX: both populations always printed side by side; only the
    # valid-sample one decided the verdict above.
    ref_mult = (ref_win_profit_usd / ref_gas_cost_usd) if ref_gas_cost_usd > 0 else None
    ref_mult_str = f"{ref_mult:.4f}x" if ref_mult is not None else "N/A"
    note += (
        f" | [判定口径: 仅 §4 有效样本, in-scope orders {total_valid_orders_in_scope}] "
        f"| [参考, 不作判定: 全部 level0 订单(含 tax UNKNOWN), in-scope orders {ref_orders_in_scope}] "
        f"WIN events: {ref_win_events}; sum WIN predicted net profit ${ref_win_profit_usd:.4f} vs. gas cost "
        f"${ref_gas_cost_usd:.4f} -- multiple {ref_mult_str}"
    )

    res = {
        "gate": 2, "verdict": verdict,
        "submit_latency_ms": GATE2_SUBMIT_LATENCY_MS,
        "population": "valid_samples_only (dispatch §4 is_valid_sample, level0, non-warmup)",
        "reference_all_level0_not_for_decision": {
            "total_win_event_count": ref_win_events,
            "total_win_profit_total_usd": round(ref_win_profit_usd, 6),
            "total_gas_cost_total_usd": round(ref_gas_cost_usd, 6),
            "profit_to_gas_multiple": round(ref_mult, 4) if ref_mult is not None else None,
            "orders_in_scope": ref_orders_in_scope,
            "note": "all level-0 orders incl. tax UNKNOWN (tax_cost_usd=0.0); reference only, never judged",
        },
        "valid_orders_in_scope": total_valid_orders_in_scope,
        "required_profit_to_gas_multiple": GATE2_MIN_PROFIT_TO_GAS_MULTIPLE,
        "total_win_event_count": total_win_events,
        "total_win_profit_total_usd": round(total_win_profit_usd, 6),
        "total_gas_cost_total_usd": round(total_gas_cost_usd, 6),
        "profit_to_gas_multiple": profit_to_gas_multiple,
        "note": note,
        "degenerate_events": degenerate_events,
        "missing_gas_provenance_events": missing_gas_provenance_events,
        "per_session": per_session,
    }
    if has_hook_data:
        all_mult = (total_all_win_profit_usd / total_all_gas_cost_usd) if total_all_gas_cost_usd > 0 else None
        res["all_orders"] = {
            "total_win_event_count": total_all_win_events,
            "total_win_profit_total_usd": round(total_all_win_profit_usd, 6),
            "total_gas_cost_total_usd": round(total_all_gas_cost_usd, 6),
            "profit_to_gas_multiple": round(all_mult, 4) if all_mult is not None else None,
        }
        ex_hook_mult = (total_ex_hook_win_profit_usd / total_ex_hook_gas_cost_usd) if total_ex_hook_gas_cost_usd > 0 else None
        res["hook_only_excluded"] = {
            "total_win_event_count": total_ex_hook_win_events,
            "total_win_profit_total_usd": round(total_ex_hook_win_profit_usd, 6),
            "total_gas_cost_total_usd": round(total_ex_hook_gas_cost_usd, 6),
            "profit_to_gas_multiple": round(ex_hook_mult, 4) if ex_hook_mult is not None else None,
        }
    return res


GATE3_CRITERION_CAVEAT = (
    "判据说明（如实）：门槛 3 的判据只要求 12ms 与 60ms 下「事件级 WIN 数是否 >0」这一布尔值方向一致，"
    "不比较 WIN 数量或利润的大小变化；只要两个延迟下各自至少有 1 个 WIN 事件（或都没有），就判 PASS，"
    "因此在有任何 WIN 事件的会话上基本必然 PASS，区分力很弱。本次仅把判定人群切到 §4 有效样本，判据本身未改；"
    "若要收紧判据（例如比较 WIN 数/利润的相对变化），需另行裁决。"
)


def evaluate_gate3(sessions: List[Dict[str, Any]]) -> Dict[str, Any]:
    """R20-S3FIX: the DECISION reads sensitivity's per_event_valid (§4 valid
    samples: level0, non-warmup, is_valid_sample -- tax KNOWN, fee VERIFIED,
    lag in [0,2]); the old all-level0 per_event is carried as a REFERENCE
    (never judged). A session whose sensitivity result has no per_event_valid
    (a pre-fix sensitivity.json) makes the gate UNKNOWN -- it never silently
    falls back to the all-orders population. The criterion itself (WIN>0
    boolean direction) is unchanged; see GATE3_CRITERION_CAVEAT."""
    complete = [s for s in sessions if s["complete"]]
    per_session: List[Dict[str, Any]] = []
    total_win_low = 0
    total_win_high = 0
    ref_win_low = 0
    ref_win_high = 0
    have_both_latencies = True

    for s in complete:
        sens = s["daily_report"]["sensitivity"]
        low = sens.get(str(GATE3_LOW_MS))
        high = sens.get(str(GATE3_HIGH_MS))
        if low is None or high is None or "per_event_valid" not in low or "per_event_valid" not in high:
            have_both_latencies = False
            per_session.append({"session_dir": s["session_dir"], "status": "MISSING_LATENCY_RESULT"})
            continue
        win_low = low["per_event_valid"].get("WIN", 0)
        win_high = high["per_event_valid"].get("WIN", 0)
        r_low = low["per_event"].get("WIN", 0)
        r_high = high["per_event"].get("WIN", 0)
        total_win_low += win_low
        total_win_high += win_high
        ref_win_low += r_low
        ref_win_high += r_high
        per_session.append({
            "session_dir": s["session_dir"],
            "win_event_count_12ms": win_low, "win_event_count_60ms": win_high,
            "direction_stable_this_session": check_direction_stable(sens, GATE3_LOW_MS, GATE3_HIGH_MS, "per_event_valid"),
            "reference_all_level0_not_for_decision": {
                "win_event_count_12ms": r_low, "win_event_count_60ms": r_high,
                "direction_stable_this_session": check_direction_stable(sens, GATE3_LOW_MS, GATE3_HIGH_MS),
            },
        })

    ref_stable: Optional[bool] = None
    if not complete:
        verdict = "UNKNOWN"
        note = "no complete session available to evaluate gate 3"
        pooled_stable = None
    elif not have_both_latencies:
        verdict = "UNKNOWN"
        note = (
            f"at least one complete session has no valid-sample (per_event_valid) sensitivity result at "
            f"{GATE3_LOW_MS}ms and/or {GATE3_HIGH_MS}ms (e.g. a pre-fix sensitivity.json -- re-run "
            f"tools/shadow/sensitivity.py) -- direction stability cannot be pooled"
        )
        pooled_stable = None
    else:
        low_win_positive = total_win_low > 0
        high_win_positive = total_win_high > 0
        pooled_stable = low_win_positive == high_win_positive
        ref_stable = (ref_win_low > 0) == (ref_win_high > 0)
        verdict = "PASS" if pooled_stable else "FAIL"
        note = (
            f"[判定口径: 仅 §4 有效样本] pooled event-level WIN count at {GATE3_LOW_MS}ms = {total_win_low} "
            f"(positive: {low_win_positive}); at {GATE3_HIGH_MS}ms = {total_win_high} (positive: {high_win_positive}); "
            f"direction stable: {pooled_stable} | "
            f"[参考, 不作判定: 全部 level0 订单(含 tax UNKNOWN)] WIN at {GATE3_LOW_MS}ms = {ref_win_low}, "
            f"at {GATE3_HIGH_MS}ms = {ref_win_high}; direction stable: {ref_stable}"
        )
    note += " | " + GATE3_CRITERION_CAVEAT

    return {
        "gate": 3, "verdict": verdict,
        "low_ms": GATE3_LOW_MS, "high_ms": GATE3_HIGH_MS,
        "population": "valid_samples_only (dispatch §4 is_valid_sample, level0, non-warmup)",
        "pooled_win_event_count_low": total_win_low, "pooled_win_event_count_high": total_win_high,
        "pooled_direction_stable": pooled_stable,
        "reference_all_level0_not_for_decision": {
            "pooled_win_event_count_low": ref_win_low, "pooled_win_event_count_high": ref_win_high,
            "pooled_direction_stable": ref_stable,
        },
        "criterion_caveat": GATE3_CRITERION_CAVEAT,
        "note": note,
        "per_session": per_session,
    }


def gate4_manual() -> Dict[str, Any]:
    return {
        "gate": 4, "verdict": "MANUAL",
        "note": (
            "dispatch §6 item 4: C6 的 offset 校准通过 -- not derivable from a shadow session output "
            "directory offline; requires the C6 feed-offset calibration evidence to be reviewed separately."
        ),
    }


def gate5_manual() -> Dict[str, Any]:
    return {
        "gate": 5, "verdict": "MANUAL",
        "note": (
            "dispatch §6 item 5: Governor 的 M3 修复完成（R19）；ArbExecutorV1 有第三方审计，或用户书面接受"
            "风险；ArbPlan builder 已实现并在 shadow 中跑通 -- these are engineering/process/audit "
            "prerequisites, not derivable from session output data; verify separately."
        ),
    }


def build_gate_report(
    session_dirs: List[Path],
    submit_latencies_ms: Tuple[float, ...] = DEFAULT_SUBMIT_LATENCIES_MS,
    pool_registry: Optional[Path] = None,
) -> Dict[str, Any]:
    sessions = [build_session_report(d, submit_latencies_ms, pool_registry=pool_registry) for d in session_dirs]
    # R20-QSCHED: gates are judged only over sessions of ONE quote_scheduler
    # mode. A mixed session, or complete sessions of different modes, makes
    # gates 1-3 UNKNOWN (never pooled, never "best mode wins").
    block_reason = _scheduler_gate_block_reason(sessions)
    if block_reason is not None:
        gate1 = {"gate": 1, "verdict": "UNKNOWN", "note": block_reason}
        gate2 = {"gate": 2, "verdict": "UNKNOWN", "note": block_reason}
        gate3 = {"gate": 3, "verdict": "UNKNOWN", "note": block_reason}
    else:
        gate1 = evaluate_gate1(sessions)
        gate2 = evaluate_gate2(sessions)
        gate3 = evaluate_gate3(sessions)
    gate4 = gate4_manual()
    gate5 = gate5_manual()

    gaps: List[str] = []
    for g in (gate1, gate2, gate3):
        if g["verdict"] != "PASS":
            gaps.append(f"gate {g['gate']}: {g['verdict']} -- {g.get('note') or g}")
    decision = "GO" if not gaps else "NO-GO"

    rep = {
        "schema_version": SCHEMA_VERSION,
        "session_dirs": [str(d) for d in session_dirs],
        "sessions": sessions,
        "gates": {"1": gate1, "2": gate2, "3": gate3, "4": gate4, "5": gate5},
        "decision": decision,
        "gaps": gaps,
        "manual_prerequisites": [gate4["note"], gate5["note"]],
    }
    if pool_registry is not None:
        rep["pool_registry"] = str(pool_registry)
    modes = sorted({s["quote_scheduler_mode"] for s in sessions if s.get("complete") and s.get("quote_scheduler_mode")})
    rep["quote_scheduler_modes"] = modes
    rep["quote_scheduler_gate_block"] = block_reason
    return rep


def _scheduler_gate_block_reason(sessions: List[Dict[str, Any]]) -> Optional[str]:
    mixed = [s["session_dir"] for s in sessions if s.get("quote_scheduler_mixed")]
    modes = sorted({s["quote_scheduler_mode"] for s in sessions if s.get("complete") and s.get("quote_scheduler_mode")})
    if mixed:
        return (
            f"UNKNOWN: session(s) {mixed} contain orders of more than one quote_scheduler; gates are only judged "
            f"on a single mode and statistics are never pooled across modes. " + SCHEDULER_COMPARABILITY_NOTE
        )
    if len(modes) > 1:
        return (
            f"UNKNOWN: complete sessions use different quote_scheduler modes {modes}; gates are only judged on "
            f"sessions of a single mode and statistics are never pooled across modes. " + SCHEDULER_COMPARABILITY_NOTE
        )
    return None


def _fmt_pct(x: Optional[float]) -> str:
    return "N/A" if x is None else f"{x:.2%}"


def render_markdown(report: Dict[str, Any]) -> str:
    g1, g2, g3, g4, g5 = (report["gates"][k] for k in ("1", "2", "3", "4", "5"))
    lines = [
        f"# 微实盘门槛检查（docs/r18/DISPATCH_R18_CN.md §6，门槛 1-3）",
        "",
        f"**总裁决：{report['decision']}**",
        "",
        f"- quote_scheduler（完整会话）: {report.get('quote_scheduler_modes') or 'n/a'}",
        f"- 口径说明: {SCHEDULER_COMPARABILITY_NOTE}",
        "",
    ]
    if report.get("quote_scheduler_gate_block"):
        lines += [
            f"**门槛 1-3 判定为 UNKNOWN：{report['quote_scheduler_gate_block']}**",
            "",
            "| 会话目录 | 状态 | quote_scheduler |",
            "|---|---|---|",
        ]
        for s_ in report["sessions"]:
            mode = (s_.get("quote_scheduler") or {}).get("order_counts") if s_.get("quote_scheduler_mixed") else s_.get("quote_scheduler_mode")
            lines.append(f"| {s_['session_dir']} | {'COMPLETE' if s_['complete'] else 'INCOMPLETE'} | {mode} |")
        lines.append("")
        return "\n".join(lines) + "\n"
    if report["gaps"]:
        lines.append("未满足的门槛（缺口）：")
        for gap in report["gaps"]:
            lines.append(f"- {gap}")
        lines.append("")
    else:
        lines.append("门槛 1-3 全部 PASS。")
        lines.append("")

    lines += [
        "## 门槛判定表",
        "",
        "| 门槛 | 判定 | 证据 |",
        "|---|---|---|",
        f"| 1. >=2 完整会话，有效样本占比>=70%，有效样本>=30 | {g1['verdict']} | "
        f"合格会话数 {g1['qualifying_session_count']}/{g1['required_qualifying_sessions']}（阈值：占比>= "
        f"{g1['threshold_valid_ratio']:.0%}，样本>={g1['threshold_valid_events']}） |",
        f"| 2. 30ms 延迟下 WIN 率>0 且 WIN 净利合计 > 3x 同期 gas 成本（仅 §4 有效样本） | {g2['verdict']} | {g2['note']} |",
        f"| 3. 12ms->60ms 结论方向不翻转（仅 §4 有效样本；判据仅为 WIN>0 布尔方向） | {g3['verdict']} | {g3['note']} |",
        f"| 4. C6 offset 校准（人工确认） | {g4['verdict']} | {g4['note']} |",
        f"| 5. Governor/审计/ArbPlan（人工确认） | {g5['verdict']} | {g5['note']} |",
        "",
        "## 各会话明细",
        "",
        "注：fee_status UNVERIFIED（含缺失该字段的历史记录）桶单独计数，从不计入有效样本"
        "（dispatch §4 要求 tax_status 与 fee_status 均已知才算有效样本，coordinator review "
        "2026-09-28 修复）。",
        "",
    ]
    has_registry = "pool_registry" in report
    if has_registry:
        lines += [
            "| 会话目录 | 状态 | 有效样本(level0) | 有效占比(level0) | 有效(排除Hook) | 占比(排除Hook) | tax UNKNOWN 桶 | fee UNVERIFIED 桶 | WIN/LOSE/TIE@30ms(事件) | RU累计估计 |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
    else:
        lines += [
            "| 会话目录 | 状态 | 有效样本(level0) | 有效占比(level0) | tax UNKNOWN 桶 | fee UNVERIFIED 桶 | WIN/LOSE/TIE@30ms(事件) | RU累计估计 |",
            "|---|---|---|---|---|---|---|---|",
        ]

    for s in report["sessions"]:
        if not s["complete"]:
            if has_registry:
                lines.append(f"| {s['session_dir']} | INCOMPLETE | - | - | - | - | - | - | - | - |（原因：{s['incomplete_reason']}） ")
            else:
                lines.append(f"| {s['session_dir']} | INCOMPLETE | - | - | - | - | - | - |（原因：{s['incomplete_reason']}） ")
            continue
        o = s["daily_report"]["orders"]
        sens30 = s["daily_report"]["sensitivity"].get(str(GATE2_SUBMIT_LATENCY_MS), {})
        pe = sens30.get("per_event", {})
        ru = s["daily_report"]["ru"]["cumulative_ru_estimate"]
        if has_registry:
            cnt_ex = o.get("valid_samples_level0_ex_hook_risk", "-")
            tot_ex = o.get("total_orders_level0_ex_hook_risk", "-")
            rat_ex = _fmt_pct(o.get("valid_ratio_level0_ex_hook_risk"))
            lines.append(
                f"| {s['session_dir']} | COMPLETE | {o['valid_samples_level0']}/{o['total_orders_level0']} | "
                f"{_fmt_pct(o['valid_ratio_level0'])} | {cnt_ex}/{tot_ex} | {rat_ex} | {o['tax_status_unknown']} | {o['fee_status_unverified']} | "
                f"{pe.get('WIN', 0)}/{pe.get('LOSE', 0)}/{pe.get('TIE', 0)} | {ru if ru is not None else 'N/A'} |"
            )
        else:
            lines.append(
                f"| {s['session_dir']} | COMPLETE | {o['valid_samples_level0']}/{o['total_orders_level0']} | "
                f"{_fmt_pct(o['valid_ratio_level0'])} | {o['tax_status_unknown']} | {o['fee_status_unverified']} | "
                f"{pe.get('WIN', 0)}/{pe.get('LOSE', 0)}/{pe.get('TIE', 0)} | {ru if ru is not None else 'N/A'} |"
            )

    ref2 = g2.get("reference_all_level0_not_for_decision") or {}
    lines += [
        "",
        "## 门槛 2 口径对照（判定只用 §4 有效样本；tax UNKNOWN 单的利润未扣税，DISPATCH §C4 要求不计入净正统计）",
        "",
        "| 口径 | in-scope 订单 | WIN 事件 | WIN 净利合计 USD | 同期 gas USD | 倍数 | 是否用于判定 |",
        "|---|---|---|---|---|---|---|",
        f"| §4 有效样本 | {g2.get('valid_orders_in_scope')} | {g2['total_win_event_count']} | "
        f"{g2['total_win_profit_total_usd']} | {g2['total_gas_cost_total_usd']} | "
        f"{('%.4fx' % g2['profit_to_gas_multiple']) if g2['profit_to_gas_multiple'] is not None else 'N/A'} | 是 |",
        f"| 全部 level0 订单（含 tax UNKNOWN，参考） | {ref2.get('orders_in_scope')} | {ref2.get('total_win_event_count')} | "
        f"{ref2.get('total_win_profit_total_usd')} | {ref2.get('total_gas_cost_total_usd')} | "
        f"{('%.4fx' % ref2['profit_to_gas_multiple']) if ref2.get('profit_to_gas_multiple') is not None else 'N/A'} | 否（仅参考） |",
        "",
        "## 触发簇口径（R20-QSCHED，仅参考，不参与任何门槛判定）",
        "",
        "两种口径并列：**订单/事件口径**（上文各表与门槛 1-3 判定沿用，未改动）与 **触发簇口径**"
        "（同 target_block + 同一触发池 + 同方向 的订单合并为一个簇；同一笔触发日志会对每个对手池各派生一个订单，"
        "实为同一个机会）。下表为 §4 有效样本 @30ms 的对照，簇内 WIN 利润取最小值、gas 取最早成员。",
        "",
        "| 会话目录 | in-scope 订单 | 触发簇 | WIN 簇 | WIN 净利合计 USD(簇) | gas USD(簇) |",
        "|---|---|---|---|---|---|",
    ]
    for s_ in report["sessions"]:
        tcr = s_.get("trigger_cluster_reference") if s_.get("complete") else None
        if tcr is None:
            continue
        lines.append(
            f"| {s_['session_dir']} | {tcr['orders_in_scope']} | {tcr['trigger_clusters_in_scope']} | "
            f"{tcr['win_cluster_count']} | {tcr['win_profit_total_usd']} | {tcr['gas_cost_total_usd']} |"
        )
    lines += [
        "",
        "## 门槛 3 口径对照与判据说明",
        "",
        "| 口径 | 12ms WIN 事件 | 60ms WIN 事件 | 方向稳定 | 是否用于判定 |",
        "|---|---|---|---|---|",
        f"| §4 有效样本 | {g3['pooled_win_event_count_low']} | {g3['pooled_win_event_count_high']} | "
        f"{g3['pooled_direction_stable']} | 是 |",
        f"| 全部 level0 订单（含 tax UNKNOWN，参考） | {g3['reference_all_level0_not_for_decision']['pooled_win_event_count_low']} | "
        f"{g3['reference_all_level0_not_for_decision']['pooled_win_event_count_high']} | "
        f"{g3['reference_all_level0_not_for_decision']['pooled_direction_stable']} | 否（仅参考） |",
        "",
        f"- {g3['criterion_caveat']}",
        "",
        "## 门槛 4/5（始终人工确认，非本工具可离线判定）",
        "",
        f"- 门槛 4：{g4['note']}",
        f"- 门槛 5：{g5['note']}",
        "",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(description="R20 offline (zero-RPC) multi-session micro-live gate checker")
    p.add_argument("--session-dir", type=Path, action="append", required=True, dest="session_dirs",
                    help="A shadow-session output directory. May be given multiple times.")
    p.add_argument("--pool-registry", type=Path, default=None, help="Optional pool registry JSON to filter V4 hook risk")
    p.add_argument("--out-json", type=Path, default=None, help="Defaults to gate_check.json in the first session dir")
    p.add_argument("--out-md", type=Path, default=None, help="Defaults to gate_check.md in the first session dir")
    args = p.parse_args()

    report = build_gate_report(args.session_dirs, pool_registry=args.pool_registry)
    for s in report.get("sessions", []):
        skipped = s.get("daily_report", {}).get("files", {}).get("skipped_non_order_files") or []
        if skipped:
            print(f"[R20-DISCOVER] skipped non-order files under {s.get('session_dir')}: {skipped}")

    out_json = args.out_json or (args.session_dirs[0] / "gate_check.json")
    out_md = args.out_md or (args.session_dirs[0] / "gate_check.md")
    out_json.write_text(json.dumps(report, indent=2, sort_keys=True, default=str), encoding="utf-8")
    out_md.write_text(render_markdown(report), encoding="utf-8")
    print(f"[*] decision: {report['decision']}")
    print(f"[*] wrote {out_json}")
    print(f"[*] wrote {out_md}")


if __name__ == "__main__":
    main()
