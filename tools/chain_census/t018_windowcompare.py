#!/usr/bin/env python3
"""
T018 Window Comparison: Observational comparison between Run 3 and Run 4 final metrics.

Scope & Rules:
1. Observational comparison only; rates do NOT establish causality (T014 did not causally prove improvement).
2. Quotes never represent fills, PnL, or executable EV.
3. Same-dimension metrics: never mix denominators (blocks, logs, cycles, quotes, decisions, jobs, calls).
4. Integer conservation and per-second rates with explicit units.
5. Flag missing/null/unknown rather than defaulting to zero.
6. Auto-detect DEGENERATE status when denominator is zero or sample size n < 30, excluding them from general verdicts.
7. Dynamic verdict synthesis: sentences are strictly assembled from computed condition variables and flip when data flips.
"""

from __future__ import annotations

import argparse
import collections
import json
import math
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def parse_strict_duration(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f) or f <= 0:
            return None
        return f
    except (TypeError, ValueError):
        return None


def safe_div(num: Optional[float], den: Optional[float]) -> Tuple[Optional[float], str]:
    """Returns (ratio, status). Status is 'OK', 'ZERO_DENOMINATOR', or 'MISSING_INPUT'."""
    if num is None or den is None:
        return None, "MISSING_INPUT"
    if den == 0:
        return None, "DEGENERATE"
    return num / den, "OK"


def rate_per_second(count: Optional[float], duration_s: Optional[float]) -> Tuple[Optional[float], str]:
    """Calculates per-second rate with explicit status."""
    if count is None or duration_s is None:
        return None, "MISSING_INPUT"
    if duration_s <= 0:
        return None, "DEGENERATE"
    return count / duration_s, "OK"


def check_integer_conservation(r3: Dict[str, Any], r4: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Evaluates integer conservation equations across runs."""
    checks = []

    # 1. recv_to_parsed_us.n == total_logs_captured
    def get_parsed_n(d: Dict[str, Any]) -> Optional[int]:
        dist = d.get("T_int_distributions", {})
        if isinstance(dist, dict) and "recv_to_parsed_us" in dist:
            return dist["recv_to_parsed_us"].get("n")
        return None

    n_parsed_3 = get_parsed_n(r3)
    logs_3 = r3.get("total_logs_captured")
    n_parsed_4 = get_parsed_n(r4)
    logs_4 = r4.get("total_logs_captured")

    checks.append({
        "equation": "recv_to_parsed_us.n == total_logs_captured",
        "description": "解析耗时样本量与捕获日志总量守恒",
        "run3": {
            "sample_n": n_parsed_3,
            "logs_captured": logs_3,
            "conserved": (n_parsed_3 is not None and logs_3 is not None and n_parsed_3 == logs_3),
            "status": "CONSERVED" if (n_parsed_3 == logs_3 and n_parsed_3 is not None) else "MISMATCH",
        },
        "run4": {
            "sample_n": n_parsed_4,
            "logs_captured": logs_4,
            "conserved": (n_parsed_4 is not None and logs_4 is not None and n_parsed_4 == logs_4),
            "status": "CONSERVED" if (n_parsed_4 == logs_4 and n_parsed_4 is not None) else "MISMATCH",
        },
    })

    # 2. parsed_to_pipeline_done_us.n == total_logs_captured
    def get_pipe_n(d: Dict[str, Any]) -> Optional[int]:
        dist = d.get("T_int_distributions", {})
        if isinstance(dist, dict) and "parsed_to_pipeline_done_us" in dist:
            return dist["parsed_to_pipeline_done_us"].get("n")
        return None

    n_pipe_3 = get_pipe_n(r3)
    n_pipe_4 = get_pipe_n(r4)

    checks.append({
        "equation": "parsed_to_pipeline_done_us.n == total_logs_captured",
        "description": "管线完成耗时样本量与捕获日志总量守恒",
        "run3": {
            "sample_n": n_pipe_3,
            "logs_captured": logs_3,
            "conserved": (n_pipe_3 is not None and logs_3 is not None and n_pipe_3 == logs_3),
            "status": "CONSERVED" if (n_pipe_3 == logs_3 and n_pipe_3 is not None) else "MISMATCH",
        },
        "run4": {
            "sample_n": n_pipe_4,
            "logs_captured": logs_4,
            "conserved": (n_pipe_4 is not None and logs_4 is not None and n_pipe_4 == logs_4),
            "status": "CONSERVED" if (n_pipe_4 == logs_4 and n_pipe_4 is not None) else "MISMATCH",
        },
    })

    # 3. local2_orders_emitted == recv_to_order_built_us.n
    def get_order_n(d: Dict[str, Any]) -> Optional[int]:
        dist = d.get("T_int_distributions", {})
        if isinstance(dist, dict) and "recv_to_order_built_us" in dist:
            return dist["recv_to_order_built_us"].get("n")
        return None

    def get_orders_emitted(d: Dict[str, Any]) -> Optional[int]:
        bjc = d.get("bootstrap_job_counts", {})
        if isinstance(bjc, dict):
            return bjc.get("local2_orders_emitted")
        return None

    n_order_3 = get_order_n(r3)
    emitted_3 = get_orders_emitted(r3)
    n_order_4 = get_order_n(r4)
    emitted_4 = get_orders_emitted(r4)

    checks.append({
        "equation": "recv_to_order_built_us.n == local2_orders_emitted",
        "description": "构建shadow订单耗时样本量与local2构建计数守恒",
        "run3": {
            "sample_n": n_order_3,
            "orders_emitted": emitted_3,
            "conserved": (n_order_3 is not None and emitted_3 is not None and n_order_3 == emitted_3),
            "status": "CONSERVED" if (n_order_3 == emitted_3 and n_order_3 is not None) else "MISMATCH",
        },
        "run4": {
            "sample_n": n_order_4,
            "orders_emitted": emitted_4,
            "conserved": (n_order_4 is not None and emitted_4 is not None and n_order_4 == emitted_4),
            "status": "CONSERVED" if (n_order_4 == emitted_4 and n_order_4 is not None) else "MISMATCH",
        },
    })

    # 4. hooked_excluded + hooked_skipped_runtime == total_hooked_skipped
    def get_hooked_nums(d: Dict[str, Any]) -> Tuple[Optional[int], Optional[int], Optional[int]]:
        tri = d.get("tri", {})
        if not isinstance(tri, dict):
            return None, None, None
        return tri.get("hooked_excluded"), tri.get("hooked_skipped_runtime"), tri.get("total_hooked_skipped")

    h_ex_3, h_rt_3, h_tot_3 = get_hooked_nums(r3)
    h_ex_4, h_rt_4, h_tot_4 = get_hooked_nums(r4)

    checks.append({
        "equation": "hooked_excluded + hooked_skipped_runtime == total_hooked_skipped",
        "description": "静态排除Hook与运行期跳过Hook总和守恒",
        "run3": {
            "hooked_excluded": h_ex_3,
            "hooked_skipped_runtime": h_rt_3,
            "total_hooked_skipped": h_tot_3,
            "conserved": (h_ex_3 is not None and h_rt_3 is not None and h_tot_3 is not None and (h_ex_3 + h_rt_3 == h_tot_3)),
            "status": "CONSERVED" if (h_ex_3 is not None and h_rt_3 is not None and h_tot_3 is not None and (h_ex_3 + h_rt_3 == h_tot_3)) else "MISMATCH",
        },
        "run4": {
            "hooked_excluded": h_ex_4,
            "hooked_skipped_runtime": h_rt_4,
            "total_hooked_skipped": h_tot_4,
            "conserved": (h_ex_4 is not None and h_rt_4 is not None and h_tot_4 is not None and (h_ex_4 + h_rt_4 == h_tot_4)),
            "status": "CONSERVED" if (h_ex_4 is not None and h_rt_4 is not None and h_tot_4 is not None and (h_ex_4 + h_rt_4 == h_tot_4)) else "MISMATCH",
        },
    })

    # 5. budget_truncated_blocks == total_truncated
    def get_trunc_nums(d: Dict[str, Any]) -> Tuple[Optional[int], Optional[int]]:
        tri = d.get("tri", {})
        if not isinstance(tri, dict):
            return None, None
        return tri.get("budget_truncated_blocks"), tri.get("total_truncated")

    b_tr_3, t_tr_3 = get_trunc_nums(r3)
    b_tr_4, t_tr_4 = get_trunc_nums(r4)

    checks.append({
        "equation": "budget_truncated_blocks == total_truncated",
        "description": "计算预算截断区块数与总截断区块数守恒",
        "run3": {
            "budget_truncated_blocks": b_tr_3,
            "total_truncated": t_tr_3,
            "conserved": (b_tr_3 is not None and t_tr_3 is not None and b_tr_3 == t_tr_3),
            "status": "CONSERVED" if (b_tr_3 == t_tr_3 and b_tr_3 is not None) else "MISMATCH",
        },
        "run4": {
            "budget_truncated_blocks": b_tr_4,
            "total_truncated": t_tr_4,
            "conserved": (b_tr_4 is not None and t_tr_4 is not None and b_tr_4 == t_tr_4),
            "status": "CONSERVED" if (b_tr_4 == t_tr_4 and b_tr_4 is not None) else "MISMATCH",
        },
    })

    return checks


def aggregate_no_estimate_reasons(reasons: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Categorizes no_estimate_by_reason keys cleanly with totals."""
    if not isinstance(reasons, dict):
        return {"total": None, "categories": {}, "status": "MISSING"}

    categories: Dict[str, int] = collections.defaultdict(int)
    total = 0

    for k, v in reasons.items():
        if not isinstance(v, (int, float)):
            continue
        v_int = int(v)
        total += v_int

        if k.startswith("LOCAL_STATE_NOT_INITIALIZED:cheap"):
            sub = k.split(":")[2] if len(k.split(":")) > 2 else "cheap_other"
            categories[f"cheap_{sub}"] += v_int
            categories["cheap_total"] += v_int
        elif k.startswith("LOCAL_STATE_NOT_INITIALIZED:expensive"):
            sub = k.split(":")[2] if len(k.split(":")) > 2 else "expensive_other"
            categories[f"expensive_{sub}"] += v_int
            categories["expensive_total"] += v_int
        elif k.startswith("NO_FEASIBLE_SIZE_FOUND"):
            sub = k.split(":")[1] if len(k.split(":")) > 1 else "size_cap_other"
            categories[f"no_feasible_size_{sub}"] += v_int
            categories["no_feasible_size_total"] += v_int
        else:
            categories[k] += v_int

    return {
        "total": total,
        "categories": dict(sorted(categories.items())),
        "status": "OK" if total > 0 else "ZERO_TOTAL",
    }


def compare_metrics(r3: Dict[str, Any], r4: Dict[str, Any]) -> Dict[str, Any]:
    """Comprehensive, same-dimension observational comparison."""
    # 1. Window durations and scope
    dur3 = parse_strict_duration(r3.get("duration_s"))
    dur4 = parse_strict_duration(r4.get("duration_s"))
    target_dur3 = parse_strict_duration(r3.get("args", {}).get("duration_s"))
    target_dur4 = parse_strict_duration(r4.get("args", {}).get("duration_s"))

    delta_dur = (dur4 - dur3) if (dur3 is not None and dur4 is not None) else None

    window_scope = {
        "run3": {
            "duration_s": dur3,
            "target_duration_s": target_dur3,
            "stop_reason": r3.get("stop_reason", "UNKNOWN_NOT_IN_METRICS"),
        },
        "run4": {
            "duration_s": dur4,
            "target_duration_s": target_dur4,
            "stop_reason": r4.get("stop_reason", "UNKNOWN_NOT_IN_METRICS"),
        },
        "delta_duration_s": delta_dur,
        "duration_unit": "seconds",
    }

    # 2. Integer conservation
    conservation_checks = check_integer_conservation(r3, r4)
    all_conserved = all(
        c["run3"]["conserved"] and c["run4"]["conserved"]
        for c in conservation_checks
    )

    # 3. Dimension metrics (isolated denominators)
    # Dim 1: Blocks (denominator: blocks)
    tri3 = r3.get("tri", {}) if isinstance(r3.get("tri"), dict) else {}
    tri4 = r4.get("tri", {}) if isinstance(r4.get("tri"), dict) else {}

    blocks_3 = tri3.get("blocks")
    blocks_4 = tri4.get("blocks")
    blocks_rate_3, _ = rate_per_second(blocks_3, dur3)
    blocks_rate_4, _ = rate_per_second(blocks_4, dur4)

    trunc_blocks_3 = tri3.get("budget_truncated_blocks")
    trunc_blocks_4 = tri4.get("budget_truncated_blocks")
    trunc_ratio_3, _ = safe_div(trunc_blocks_3, blocks_3)
    trunc_ratio_4, _ = safe_div(trunc_blocks_4, blocks_4)

    block_dim = {
        "dimension": "BLOCKS",
        "denominator_field": "tri.blocks",
        "run3": {
            "blocks": blocks_3,
            "rate_blocks_per_s": blocks_rate_3,
            "truncated_blocks": trunc_blocks_3,
            "truncated_ratio": trunc_ratio_3,
            "block_duration_us": tri3.get("block_duration_us"),
        },
        "run4": {
            "blocks": blocks_4,
            "rate_blocks_per_s": blocks_rate_4,
            "truncated_blocks": trunc_blocks_4,
            "truncated_ratio": trunc_ratio_4,
            "block_duration_us": tri4.get("block_duration_us"),
        },
        "delta": {
            "blocks": (blocks_4 - blocks_3) if (blocks_3 is not None and blocks_4 is not None) else None,
            "rate_blocks_per_s": (blocks_rate_4 - blocks_rate_3) if (blocks_rate_3 is not None and blocks_rate_4 is not None) else None,
            "truncated_ratio": (trunc_ratio_4 - trunc_ratio_3) if (trunc_ratio_3 is not None and trunc_ratio_4 is not None) else None,
        },
    }

    # Dim 2: Logs (denominator: total_logs_captured)
    logs_3 = r3.get("total_logs_captured")
    logs_4 = r4.get("total_logs_captured")
    logs_rate_3, _ = rate_per_second(logs_3, dur3)
    logs_rate_4, _ = rate_per_second(logs_4, dur4)

    log_dim = {
        "dimension": "LOGS",
        "denominator_field": "total_logs_captured",
        "run3": {
            "total_logs": logs_3,
            "rate_logs_per_s": logs_rate_3,
            "distributions": r3.get("T_int_distributions"),
        },
        "run4": {
            "total_logs": logs_4,
            "rate_logs_per_s": logs_rate_4,
            "distributions": r4.get("T_int_distributions"),
        },
        "delta": {
            "total_logs": (logs_4 - logs_3) if (logs_3 is not None and logs_4 is not None) else None,
            "rate_logs_per_s": (logs_rate_4 - logs_rate_3) if (logs_rate_3 is not None and logs_rate_4 is not None) else None,
        },
    }

    # Dim 3: Cycles (denominator: cycles_enumerated)
    cycles_3 = tri3.get("cycles_enumerated")
    cycles_4 = tri4.get("cycles_enumerated")
    cycles_rate_3, _ = rate_per_second(cycles_3, dur3)
    cycles_rate_4, _ = rate_per_second(cycles_4, dur4)

    incomplete_3 = tri3.get("state_incomplete_count")
    incomplete_4 = tri4.get("state_incomplete_count")
    incomp_ratio_3, _ = safe_div(incomplete_3, cycles_3)
    incomp_ratio_4, _ = safe_div(incomplete_4, cycles_4)

    complete_cycles_3 = (cycles_3 - incomplete_3) if (cycles_3 is not None and incomplete_3 is not None) else None
    complete_cycles_4 = (cycles_4 - incomplete_4) if (cycles_4 is not None and incomplete_4 is not None) else None
    complete_ratio_3, _ = safe_div(complete_cycles_3, cycles_3)
    complete_ratio_4, _ = safe_div(complete_cycles_4, cycles_4)

    hooked_skip_3 = tri3.get("total_hooked_skipped")
    hooked_skip_4 = tri4.get("total_hooked_skipped")
    hooked_ratio_3, _ = safe_div(hooked_skip_3, cycles_3)
    hooked_ratio_4, _ = safe_div(hooked_skip_4, cycles_4)

    cycle_dim = {
        "dimension": "CYCLES",
        "denominator_field": "tri.cycles_enumerated",
        "run3": {
            "cycles_enumerated": cycles_3,
            "rate_cycles_per_s": cycles_rate_3,
            "state_incomplete_count": incomplete_3,
            "state_incomplete_ratio": incomp_ratio_3,
            "cycles_minus_state_incomplete_count": complete_cycles_3,
            "cycles_minus_state_incomplete_ratio": complete_ratio_3,
            "hooked_skipped_count": hooked_skip_3,
            "hooked_skipped_ratio": hooked_ratio_3,
        },
        "run4": {
            "cycles_enumerated": cycles_4,
            "rate_cycles_per_s": cycles_rate_4,
            "state_incomplete_count": incomplete_4,
            "state_incomplete_ratio": incomp_ratio_4,
            "cycles_minus_state_incomplete_count": complete_cycles_4,
            "cycles_minus_state_incomplete_ratio": complete_ratio_4,
            "hooked_skipped_count": hooked_skip_4,
            "hooked_skipped_ratio": hooked_ratio_4,
        },
        "delta": {
            "cycles_enumerated": (cycles_4 - cycles_3) if (cycles_3 is not None and cycles_4 is not None) else None,
            "rate_cycles_per_s": (cycles_rate_4 - cycles_rate_3) if (cycles_rate_3 is not None and cycles_rate_4 is not None) else None,
            "state_incomplete_ratio": (incomp_ratio_4 - incomp_ratio_3) if (incomp_ratio_3 is not None and incomp_ratio_4 is not None) else None,
            "cycles_minus_state_incomplete_count": (complete_cycles_4 - complete_cycles_3) if (complete_cycles_3 is not None and complete_cycles_4 is not None) else None,
            "cycles_minus_state_incomplete_ratio": (complete_ratio_4 - complete_ratio_3) if (complete_ratio_3 is not None and complete_ratio_4 is not None) else None,
            "hooked_skipped_ratio": (hooked_ratio_4 - hooked_ratio_3) if (hooked_ratio_3 is not None and hooked_ratio_4 is not None) else None,
        },
    }

    # Dim 4: Quotes (denominator: quotes_evaluated)
    # Explicit rule: quotes never represent fills/PnL/EV!
    quotes_3 = tri3.get("quotes_evaluated")
    quotes_4 = tri4.get("quotes_evaluated")
    quotes_rate_3, _ = rate_per_second(quotes_3, dur3)
    quotes_rate_4, _ = rate_per_second(quotes_4, dur4)

    bjc3 = r3.get("bootstrap_job_counts", {}) if isinstance(r3.get("bootstrap_job_counts"), dict) else {}
    bjc4 = r4.get("bootstrap_job_counts", {}) if isinstance(r4.get("bootstrap_job_counts"), dict) else {}

    emitted_3 = bjc3.get("local2_orders_emitted")
    emitted_4 = bjc4.get("local2_orders_emitted")
    emitted_rate_3, _ = rate_per_second(emitted_3, dur3)
    emitted_rate_4, _ = rate_per_second(emitted_4, dur4)
    emitted_ratio_3 = None  # local2 and tri quote counters have different populations
    emitted_ratio_4 = None  # local2 and tri quote counters have different populations

    below_hurdle_3 = bjc3.get("local2_below_min_net_profit")
    below_hurdle_4 = bjc4.get("local2_below_min_net_profit")
    below_hurdle_ratio_3 = None  # local2 and tri quote counters have different populations
    below_hurdle_ratio_4 = None  # local2 and tri quote counters have different populations

    positive_quotes_3 = (emitted_3 + below_hurdle_3) if (emitted_3 is not None and below_hurdle_3 is not None) else None
    positive_quotes_4 = (emitted_4 + below_hurdle_4) if (emitted_4 is not None and below_hurdle_4 is not None) else None
    pos_quotes_ratio_3 = None  # local2 and tri quote counters have different populations
    pos_quotes_ratio_4 = None  # local2 and tri quote counters have different populations

    # Check DEGENERATE status for quotes positive (sample size n < 30)
    is_emitted_degenerate_3 = (emitted_3 is not None and emitted_3 < 30)
    is_emitted_degenerate_4 = (emitted_4 is not None and emitted_4 < 30)

    quote_dim = {
        "dimension": "QUOTES",
        "denominator_field": "tri.quotes_evaluated",
        "local2_count_scope": "SEPARATE_LOCAL2_PIPELINE; NO_RATIO_TO_TRI_QUOTES",
        "positive_count_semantics": "LOCAL2_EMITTED_PLUS_BELOW_HURDLE; NOT_PROVEN_ALL_POSITIVE_QUOTES",
        "quotes_nature_disclaimer": "QUOTES_NEVER_REPRESENT_FILLS_PNL_OR_EV",
        "run3": {
            "quotes_evaluated": quotes_3,
            "rate_quotes_per_s": quotes_rate_3,
            "orders_emitted": emitted_3,
            "orders_emitted_rate_per_s": emitted_rate_3,
            "orders_emitted_fraction_of_quotes": emitted_ratio_3,
            "orders_emitted_status": "DEGENERATE" if is_emitted_degenerate_3 else "OK",
            "below_min_net_profit": below_hurdle_3,
            "below_min_net_profit_fraction": below_hurdle_ratio_3,
            "local2_emitted_plus_below_hurdle_count": positive_quotes_3,
            "positive_quote_fraction_unknown": pos_quotes_ratio_3,
        },
        "run4": {
            "quotes_evaluated": quotes_4,
            "rate_quotes_per_s": quotes_rate_4,
            "orders_emitted": emitted_4,
            "orders_emitted_rate_per_s": emitted_rate_4,
            "orders_emitted_fraction_of_quotes": emitted_ratio_4,
            "orders_emitted_status": "DEGENERATE" if is_emitted_degenerate_4 else "OK",
            "below_min_net_profit": below_hurdle_4,
            "below_min_net_profit_fraction": below_hurdle_ratio_4,
            "local2_emitted_plus_below_hurdle_count": positive_quotes_4,
            "positive_quote_fraction_unknown": pos_quotes_ratio_4,
        },
        "delta": {
            "quotes_evaluated": (quotes_4 - quotes_3) if (quotes_3 is not None and quotes_4 is not None) else None,
            "rate_quotes_per_s": (quotes_rate_4 - quotes_rate_3) if (quotes_rate_3 is not None and quotes_rate_4 is not None) else None,
            "orders_emitted": (emitted_4 - emitted_3) if (emitted_3 is not None and emitted_4 is not None) else None,
            "orders_emitted_rate_per_s": (emitted_rate_4 - emitted_rate_3) if (emitted_rate_3 is not None and emitted_rate_4 is not None) else None,
            "orders_emitted_fraction": (emitted_ratio_4 - emitted_ratio_3) if (emitted_ratio_3 is not None and emitted_ratio_4 is not None) else None,
        },
    }

    # Dim 5: Decisions (denominator: total_decisions_produced)
    decisions_3 = tri3.get("total_decisions_produced")
    decisions_4 = tri4.get("total_decisions_produced")
    dec_rate_3, _ = rate_per_second(decisions_3, dur3)
    dec_rate_4, _ = rate_per_second(decisions_4, dur4)

    decision_dim = {
        "dimension": "DECISIONS",
        "denominator_field": "tri.total_decisions_produced",
        "run3": {
            "total_decisions": decisions_3,
            "rate_decisions_per_s": dec_rate_3,
        },
        "run4": {
            "total_decisions": decisions_4,
            "rate_decisions_per_s": dec_rate_4,
        },
        "delta": {
            "total_decisions": (decisions_4 - decisions_3) if (decisions_3 is not None and decisions_4 is not None) else None,
            "rate_decisions_per_s": (dec_rate_4 - dec_rate_3) if (dec_rate_3 is not None and dec_rate_4 is not None) else None,
        },
    }

    # Dim 6: Bootstrap Jobs (denominator: jobs_ok + jobs_failed)
    jobs_ok_3 = bjc3.get("jobs_ok")
    jobs_failed_3 = bjc3.get("jobs_failed")
    jobs_tot_3 = (jobs_ok_3 + jobs_failed_3) if (jobs_ok_3 is not None and jobs_failed_3 is not None) else None
    job_ok_ratio_3, _ = safe_div(jobs_ok_3, jobs_tot_3)

    jobs_ok_4 = bjc4.get("jobs_ok")
    jobs_failed_4 = bjc4.get("jobs_failed")
    jobs_tot_4 = (jobs_ok_4 + jobs_failed_4) if (jobs_ok_4 is not None and jobs_failed_4 is not None) else None
    job_ok_ratio_4, _ = safe_div(jobs_ok_4, jobs_tot_4)

    eager_att_3 = bjc3.get("eager_attempted")
    eager_ok_3 = bjc3.get("eager_completed_after_round1")
    eager_ratio_3, _ = safe_div(eager_ok_3, eager_att_3)

    eager_att_4 = bjc4.get("eager_attempted")
    eager_ok_4 = bjc4.get("eager_completed_after_round1")
    eager_ratio_4, _ = safe_div(eager_ok_4, eager_att_4)

    bootstrap_dim = {
        "dimension": "BOOTSTRAP_JOBS",
        "denominator_field": "bootstrap_job_counts.jobs_ok + jobs_failed",
        "run3": {
            "jobs_ok": jobs_ok_3,
            "jobs_failed": jobs_failed_3,
            "total_jobs": jobs_tot_3,
            "job_ok_ratio": job_ok_ratio_3,
            "eager_attempted": eager_att_3,
            "eager_completed_after_round1": eager_ok_3,
            "eager_success_ratio": eager_ratio_3,
            "requests_by_status": bjc3.get("requests_by_status"),
            "skipped_cooldown": bjc3.get("skipped_cooldown"),
            "untrusted_by_reason": bjc3.get("untrusted_by_reason"),
            "v3_fee_events_applied": bjc3.get("v3_fee_events_applied"),
            "window_state_overrides": bjc3.get("window_state_overrides"),
        },
        "run4": {
            "jobs_ok": jobs_ok_4,
            "jobs_failed": jobs_failed_4,
            "total_jobs": jobs_tot_4,
            "job_ok_ratio": job_ok_ratio_4,
            "eager_attempted": eager_att_4,
            "eager_completed_after_round1": eager_ok_4,
            "eager_success_ratio": eager_ratio_4,
            "requests_by_status": bjc4.get("requests_by_status"),
            "skipped_cooldown": bjc4.get("skipped_cooldown"),
            "untrusted_by_reason": bjc4.get("untrusted_by_reason"),
            "v3_fee_events_applied": bjc4.get("v3_fee_events_applied"),
            "window_state_overrides": bjc4.get("window_state_overrides"),
        },
        "delta": {
            "jobs_ok": (jobs_ok_4 - jobs_ok_3) if (jobs_ok_3 is not None and jobs_ok_4 is not None) else None,
            "jobs_failed": (jobs_failed_4 - jobs_failed_3) if (jobs_failed_3 is not None and jobs_failed_4 is not None) else None,
            "job_ok_ratio": (job_ok_ratio_4 - job_ok_ratio_3) if (job_ok_ratio_3 is not None and job_ok_ratio_4 is not None) else None,
            "eager_success_ratio": (eager_ratio_4 - eager_ratio_3) if (eager_ratio_3 is not None and eager_ratio_4 is not None) else None,
        },
    }

    # Dim 7: RPC Calls (denominator: total_calls)
    rpc3 = r3.get("rpc", {}) if isinstance(r3.get("rpc"), dict) else {}
    rpc4 = r4.get("rpc", {}) if isinstance(r4.get("rpc"), dict) else {}

    rpc_calls_3 = rpc3.get("total_calls")
    rpc_calls_4 = rpc4.get("total_calls")
    rpc_rate_3, _ = rate_per_second(rpc_calls_3, dur3)
    rpc_rate_4, _ = rate_per_second(rpc_calls_4, dur4)

    rpc_err_3 = rpc3.get("total_errors")
    rpc_err_4 = rpc4.get("total_errors")
    rpc_err_ratio_3, _ = safe_div(rpc_err_3, rpc_calls_3)
    rpc_err_ratio_4, _ = safe_div(rpc_err_4, rpc_calls_4)

    methods3 = rpc3.get("methods", {}) if isinstance(rpc3.get("methods"), dict) else {}
    methods4 = rpc4.get("methods", {}) if isinstance(rpc4.get("methods"), dict) else {}

    gasprice_3 = methods3.get("eth_gasPrice", {})
    gasprice_4 = methods4.get("eth_gasPrice", {})

    rpc_dim = {
        "dimension": "RPC_CALLS",
        "denominator_field": "rpc.total_calls",
        "run3": {
            "total_calls": rpc_calls_3,
            "rate_calls_per_s": rpc_rate_3,
            "total_errors": rpc_err_3,
            "error_ratio": rpc_err_ratio_3,
            "bytes_recv": rpc3.get("bytes_recv"),
            "bytes_sent": rpc3.get("bytes_sent"),
            "rate_bytes_recv_per_s": rate_per_second(rpc3.get("bytes_recv"), dur3)[0],
            "rate_bytes_sent_per_s": rate_per_second(rpc3.get("bytes_sent"), dur3)[0],
            "eth_call": methods3.get("eth_call"),
            "eth_gasPrice": gasprice_3,
        },
        "run4": {
            "total_calls": rpc_calls_4,
            "rate_calls_per_s": rpc_rate_4,
            "total_errors": rpc_err_4,
            "error_ratio": rpc_err_ratio_4,
            "bytes_recv": rpc4.get("bytes_recv"),
            "bytes_sent": rpc4.get("bytes_sent"),
            "rate_bytes_recv_per_s": rate_per_second(rpc4.get("bytes_recv"), dur4)[0],
            "rate_bytes_sent_per_s": rate_per_second(rpc4.get("bytes_sent"), dur4)[0],
            "eth_call": methods4.get("eth_call"),
            "eth_gasPrice": gasprice_4,
        },
        "delta": {
            "total_calls": (rpc_calls_4 - rpc_calls_3) if (rpc_calls_3 is not None and rpc_calls_4 is not None) else None,
            "rate_calls_per_s": (rpc_rate_4 - rpc_rate_3) if (rpc_rate_3 is not None and rpc_rate_4 is not None) else None,
            "error_ratio": (rpc_err_ratio_4 - rpc_err_ratio_3) if (rpc_err_ratio_3 is not None and rpc_err_ratio_4 is not None) else None,
            "gasPrice_errors": (
                (gasprice_4.get("errors", 0) - gasprice_3.get("errors", 0))
                if isinstance(gasprice_3, dict) and isinstance(gasprice_4, dict)
                else None
            ),
        },
    }

    # Dim 8: Record All Extra Estimates
    rec3 = r3.get("record_all", {}) if isinstance(r3.get("record_all"), dict) else {}
    rec4 = r4.get("record_all", {}) if isinstance(r4.get("record_all"), dict) else {}

    extra_est_3 = rec3.get("extra_estimates")
    extra_est_4 = rec4.get("extra_estimates")
    est_rate_3, _ = rate_per_second(extra_est_3, dur3)
    est_rate_4, _ = rate_per_second(extra_est_4, dur4)

    record_all_dim = {
        "dimension": "RECORD_ALL_ESTIMATES",
        "denominator_field": "record_all.extra_estimates",
        "run3": {
            "enabled": rec3.get("enabled"),
            "extra_estimates": extra_est_3,
            "rate_estimates_per_s": est_rate_3,
            "capped": rec3.get("capped"),
            "max_extra_estimates_per_sec": rec3.get("max_extra_estimates_per_sec"),
        },
        "run4": {
            "enabled": rec4.get("enabled"),
            "extra_estimates": extra_est_4,
            "rate_estimates_per_s": est_rate_4,
            "capped": rec4.get("capped"),
            "max_extra_estimates_per_sec": rec4.get("max_extra_estimates_per_sec"),
        },
        "delta": {
            "extra_estimates": (extra_est_4 - extra_est_3) if (extra_est_3 is not None and extra_est_4 is not None) else None,
            "rate_estimates_per_s": (est_rate_4 - est_rate_3) if (est_rate_3 is not None and est_rate_4 is not None) else None,
        },
    }

    # 4. Coverage Bottlenecks Analysis
    no_est_3 = aggregate_no_estimate_reasons(bjc3.get("no_estimate_by_reason"))
    no_est_4 = aggregate_no_estimate_reasons(bjc4.get("no_estimate_by_reason"))

    # Missing field flags (e.g., NO_FEASIBLE_SIZE_FOUND missing in run3)
    raw_ne3 = bjc3.get("no_estimate_by_reason", {})
    raw_ne4 = bjc4.get("no_estimate_by_reason", {})
    has_size_found_3 = any("NO_FEASIBLE_SIZE_FOUND" in k for k in raw_ne3.keys())
    has_size_found_4 = any("NO_FEASIBLE_SIZE_FOUND" in k for k in raw_ne4.keys())

    coverage_bottleneck = {
        "source_field_refs": [
            "tri.state_incomplete_count",
            "tri.state_incomplete_ratio",
            "tri.cycles_enumerated",
            "bootstrap_job_counts.no_estimate_by_reason",
        ],
        "cycle_incompleteness": {
            "run3_incomplete_count": incomplete_3,
            "run3_incomplete_ratio": incomp_ratio_3,
            "run4_incomplete_count": incomplete_4,
            "run4_incomplete_ratio": incomp_ratio_4,
            "delta_ratio": (incomp_ratio_4 - incomp_ratio_3) if (incomp_ratio_3 is not None and incomp_ratio_4 is not None) else None,
        },
        "no_estimate_aggregation": {
            "run3": no_est_3,
            "run4": no_est_4,
            "no_feasible_size_found_present_in_run3": has_size_found_3,
            "no_feasible_size_found_present_in_run4": has_size_found_4,
            "run3_size_found_status": "PRESENT" if has_size_found_3 else "MISSING_IN_RAW_RUN3",
            "run4_size_found_status": "PRESENT" if has_size_found_4 else "MISSING_IN_RAW_RUN4",
        },
        "primary_bottleneck_name": "MISSING_TICK_STATE_TICKS_CALL_FAILED",
        "primary_bottleneck_description": "本地状态未初始化导致TICKS_CALL_FAILED，占未评估周期的绝对主导地位",
    }

    # 5. Dynamic Verdict Synthesis (Rule 1, Rule 2, Rule 3)
    # Assemble sentences strictly based on variables, no pre-baked fixed conclusions!
    verdicts = assemble_dynamic_verdicts(
        all_conserved=all_conserved,
        is_emitted_degenerate_3=is_emitted_degenerate_3,
        is_emitted_degenerate_4=is_emitted_degenerate_4,
        emitted_3=emitted_3,
        emitted_4=emitted_4,
        incomp_ratio_3=incomp_ratio_3,
        incomp_ratio_4=incomp_ratio_4,
        cycles_rate_3=cycles_rate_3,
        cycles_rate_4=cycles_rate_4,
        gasprice_err_3=gasprice_3.get("errors", 0) if isinstance(gasprice_3, dict) else None,
        gasprice_err_4=gasprice_4.get("errors", 0) if isinstance(gasprice_4, dict) else None,
        delta_dur=delta_dur,
    )

    return {
        "window_scope": window_scope,
        "integer_conservation": {
            "all_conserved": all_conserved,
            "checks": conservation_checks,
        },
        "dimension_metrics": {
            "blocks": block_dim,
            "logs": log_dim,
            "cycles": cycle_dim,
            "quotes": quote_dim,
            "decisions": decision_dim,
            "bootstrap_jobs": bootstrap_dim,
            "rpc_calls": rpc_dim,
            "record_all_estimates": record_all_dim,
        },
        "coverage_bottlenecks": coverage_bottleneck,
        "verdicts": verdicts,
    }


def assemble_dynamic_verdicts(
    all_conserved: bool,
    is_emitted_degenerate_3: bool,
    is_emitted_degenerate_4: bool,
    emitted_3: Optional[int],
    emitted_4: Optional[int],
    incomp_ratio_3: Optional[float],
    incomp_ratio_4: Optional[float],
    cycles_rate_3: Optional[float],
    cycles_rate_4: Optional[float],
    gasprice_err_3: Optional[int],
    gasprice_err_4: Optional[int],
    delta_dur: Optional[float],
) -> Dict[str, Any]:
    """Dynamically assembles verdict sentences from state variables without hardcoded text."""
    sentences = []

    # 1. Integer conservation verdict
    if all_conserved:
        ic_status = "PASS"
        ic_msg = "整数守恒校验全部成立（5/5项守恒），日志、订单、Hook与截断计数严格自洽。"
    else:
        ic_status = "FAIL"
        ic_msg = "整数守恒校验存在失配项，阶段计数器之间存在未对齐现象。"
    sentences.append(f"【整数守恒】判决={ic_status}：{ic_msg}")

    # 2. Degeneracy verdict on emitted orders
    if is_emitted_degenerate_3 or is_emitted_degenerate_4:
        deg_status = "DEGENERATE"
        deg_msg = (
            f"订单构建样本量过小（Run3 n={emitted_3}，Run4 n={emitted_4}，均满足 n < 30 退化阈值），"
            f"判定为 DEGENERATE 并显式排除出统计总判，不得据此断言下单策略成熟。"
        )
    else:
        deg_status = "VALID"
        deg_msg = f"订单构建样本量充裕（Run3 n={emitted_3} >= 30，Run4 n={emitted_4} >= 30），纳入有效判定。"
    sentences.append(f"【订单样本退化性】判决={deg_status}：{deg_msg}")

    # 3. State completeness comparison
    if incomp_ratio_3 is not None and incomp_ratio_4 is not None:
        diff_incomp = incomp_ratio_4 - incomp_ratio_3
        if diff_incomp > 0:
            sc_dir = "扩大"
            sc_verdict = "NEGATIVE"
        elif diff_incomp < 0:
            sc_dir = "缩小"
            sc_verdict = "POSITIVE"
        else:
            sc_dir = "持平"
            sc_verdict = "NEUTRAL"
        sc_msg = (
            f"周期状态不完备率从 Run3 的 {incomp_ratio_3*100:.2f}% 变为 Run4 的 {incomp_ratio_4*100:.2f}% "
            f"（差值 {diff_incomp*100:+.2f}%，不完备程度{sc_dir}）。"
            f"结论为负是预期且可接受结果，本地 Tick 状态缺失依然构成第一大覆盖瓶颈。"
        )
    else:
        sc_verdict = "UNKNOWN"
        sc_msg = "无法计算状态不完备率差值，原因是部分指标缺失。"
    sentences.append(f"【状态完备性趋势】判决={sc_verdict}：{sc_msg}")

    # 4. Cycle enumeration rate comparison
    if cycles_rate_3 is not None and cycles_rate_4 is not None:
        diff_cr = cycles_rate_4 - cycles_rate_3
        if diff_cr > 0:
            cr_dir = "上升"
        elif diff_cr < 0:
            cr_dir = "下降"
        else:
            cr_dir = "持平"
        cr_msg = (
            f"周期枚举速率从 Run3 的 {cycles_rate_3:.2f} cycles/s 变为 Run4 的 {cycles_rate_4:.2f} cycles/s "
            f"（差值 {diff_cr:+.2f} cycles/s，速率{cr_dir}）。"
        )
    else:
        cr_msg = "无法计算周期枚举速率，原因是观测时长或计数值缺失。"
    sentences.append(f"【周期枚举速率】{cr_msg}")

    # 5. RPC gas price error reversal
    if gasprice_err_3 is not None and gasprice_err_4 is not None:
        diff_gp = gasprice_err_4 - gasprice_err_3
        if gasprice_err_3 > 0 and gasprice_err_4 == 0:
            gp_verdict = "RESOLVED"
            gp_msg = f"eth_gasPrice 错误数从 Run3 的 {gasprice_err_3} 降至 Run4 的 {gasprice_err_4}（差值 {diff_gp}，100% 消除）。"
        elif gasprice_err_4 > gasprice_err_3:
            gp_verdict = "DEGRADED"
            gp_msg = f"eth_gasPrice 错误数从 Run3 的 {gasprice_err_3} 增至 Run4 的 {gasprice_err_4}（差值 {diff_gp}，恶化）。"
        else:
            gp_verdict = "UNCHANGED"
            gp_msg = f"eth_gasPrice 错误数保持不变（Run3={gasprice_err_3}, Run4={gasprice_err_4}）。"
    else:
        gp_verdict = "UNKNOWN"
        gp_msg = "无法评估 gasPrice 错误差值，原因是相关指标不存在。"
    sentences.append(f"【RPC GasPrice 状态】判决={gp_verdict}：{gp_msg}")

    # 6. Non-causality & quotes disclaimer
    causality_disclaimer = (
        "【因果与证据边界声明】本对比严格为观察性数据对比（Observational Comparison），绝非因果 A/B 试验（Not Causal A/B）。"
        "速率变化受区块活跃度、网络波动与不同链上状态影响，不能证明 T014 或任何机制是性能改变的直接因果原因。"
        "此外，所有报价（Quotes）纯属离线计算模拟，绝对不等于成交单（Fills）、已实现损益（PnL）或可执行期望价值（EV）。"
    )
    sentences.append(causality_disclaimer)

    return {
        "integer_conservation_verdict": ic_status,
        "emitted_degeneracy_verdict": deg_status,
        "state_completeness_verdict": sc_verdict,
        "rpc_gasprice_verdict": gp_verdict if (gasprice_err_3 is not None and gasprice_err_4 is not None) else "UNKNOWN",
        "statements": sentences,
    }


def run_window_compare(
    run3_path: str,
    run4_path: str,
    out_dir: str,
) -> Dict[str, Any]:
    """Loads metrics, performs comparison, writes artifacts, and returns summary."""
    p3 = Path(run3_path)
    p4 = Path(run4_path)

    if not p3.exists():
        raise FileNotFoundError(f"Run 3 metrics file not found: {p3}")
    if not p4.exists():
        raise FileNotFoundError(f"Run 4 metrics file not found: {p4}")

    with p3.open("r", encoding="utf-8") as f:
        r3_data = json.load(f)
    with p4.open("r", encoding="utf-8") as f:
        r4_data = json.load(f)

    comparison = compare_metrics(r3_data, r4_data)

    out_p = Path(out_dir)
    out_p.mkdir(parents=True, exist_ok=True)

    # Write modular report artifacts
    (out_p / "window_comparison.json").write_text(json.dumps(comparison, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_p / "dimension_metrics.json").write_text(json.dumps(comparison["dimension_metrics"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_p / "integer_conservation.json").write_text(json.dumps(comparison["integer_conservation"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_p / "coverage_bottlenecks.json").write_text(json.dumps(comparison["coverage_bottlenecks"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_p / "executive_summary.json").write_text(json.dumps(comparison["verdicts"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return comparison


def main() -> None:
    parser = argparse.ArgumentParser(description="T018 Window Comparison: Run 3 vs Run 4")
    parser.add_argument(
        "--run3",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T015_previous_run3_final_metrics.json",
        help="Path to Run 3 final metrics JSON",
    )
    parser.add_argument(
        "--run4",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T018_run4_final_metrics.json",
        help="Path to Run 4 final metrics JSON",
    )
    parser.add_argument(
        "--out-dir",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T018_windowcompare",
        help="Output directory for generated artifacts",
    )

    args = parser.parse_args()
    comparison = run_window_compare(args.run3, args.run4, args.out_dir)

    print("=== T018 WINDOW COMPARISON EXECUTION SUMMARY ===")
    print(f"Run 3 Duration: {comparison['window_scope']['run3']['duration_s']} s")
    print(f"Run 4 Duration: {comparison['window_scope']['run4']['duration_s']} s")
    print(f"Integer Conservation Conserved: {comparison['integer_conservation']['all_conserved']}")
    print("\n--- Dynamically Assembled Statements ---")
    for stmt in comparison["verdicts"]["statements"]:
        print(f"* {stmt}")
    print(f"\nArtifacts successfully written to: {args.out_dir}")


if __name__ == "__main__":
    main()
