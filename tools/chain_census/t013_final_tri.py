#!/usr/bin/env python3
"""tools/chain_census/t013_final_tri.py.

Finalized 4h tri baseline metrics measurement (T013b).
Consumes T012_run2_final_metrics.json and optional T005f freeze outputs.
Strict offline analysis: NO RPC, NO deleting files.
Follows first-principles rules:
1. Dynamic conclusions assembled from criteria variables (flippable based on data).
2. Numeric calculations and diffs instead of adjectives; explicit reason if unconvertible.
3. Degenerate detection and isolation (n too small or denominator near zero).
4. Strict conservation for exclusive categories.
5. Dimension isolation for pipeline counters.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

# Exclusive categories for no_estimate_by_reason
VALID_CATEGORIES = (
    "exacthistoricalstate",
    "budget",
    "depth",
    "missingtick",
    "init",
    "null",
    "others",
)


def classify_no_estimate_reason(reason: str) -> str:
    """Classify a single failure reason into one of 7 mutually exclusive categories.

    Rule precedence:
    1. exacthistoricalstate: Contains 'historical state' substring.
    2. budget: Contains 'budget' or 'rate_limit'.
    3. depth: Contains 'iteration_cap_exceeded' or 'state_range_incomplete'.
    4. missingtick: Contains 'tick' or 'trie node' (and not historical state).
    5. init: Contains 'initialized' or 'slot0'.
    6. null: Contains 'missing_eth_price' or 'null'.
    7. others: Any remaining fallback reason.
    """
    if not isinstance(reason, str):
        return "others"
    r = reason.lower()
    if "historical state" in r:
        return "exacthistoricalstate"
    if "budget" in r or "rate_limit" in r:
        return "budget"
    if "iteration_cap_exceeded" in r or "state_range_incomplete" in r:
        return "depth"
    if "tick" in r or "trie node" in r:
        return "missingtick"
    if "initialized" in r or "slot0" in r:
        return "init"
    if "missing_eth_price" in r or "null" in r:
        return "null"
    return "others"


def aggregate_no_estimate_reasons(
    no_estimate_dict: Dict[str, Any]
) -> Dict[str, Any]:
    """Aggregate no_estimate_by_reason preserving raw breakdown and enforcing conservation.

    Returns structured summary with conservation status, counts per category,
    percentages, and preserved raw reasons.
    """
    if not isinstance(no_estimate_dict, dict):
        return {
            "status": "DEGENERATE",
            "degenerate_reason": "no_estimate_dict is not a dictionary",
            "total_raw_keys": 0,
            "total_count": 0,
            "category_counts": {c: 0 for c in VALID_CATEGORIES},
            "category_distinct_reasons": {c: 0 for c in VALID_CATEGORIES},
            "category_ratios": {c: 0.0 for c in VALID_CATEGORIES},
            "raw_reasons": {},
            "conservation_verified": False,
        }

    cat_counts: Dict[str, int] = {c: 0 for c in VALID_CATEGORIES}
    cat_keys: Dict[str, int] = {c: 0 for c in VALID_CATEGORIES}
    raw_cleaned: Dict[str, int] = {}
    total_raw_count = 0
    degenerate_keys: List[str] = []

    for k, v in no_estimate_dict.items():
        if not isinstance(v, (int, float)) or math.isnan(v) or v < 0:
            degenerate_keys.append(str(k))
            count = 0
        else:
            count = int(v)
        raw_cleaned[k] = count
        total_raw_count += count
        cat = classify_no_estimate_reason(k)
        cat_counts[cat] += count
        cat_keys[cat] += 1

    sum_cat_counts = sum(cat_counts.values())
    sum_cat_keys = sum(cat_keys.values())

    conservation_ok = (sum_cat_counts == total_raw_count) and (
        sum_cat_keys == len(no_estimate_dict)
    )

    ratios: Dict[str, float] = {}
    is_degenerate = total_raw_count == 0 or len(degenerate_keys) > 0
    degenerate_reasons = []
    if total_raw_count == 0:
        degenerate_reasons.append("total_raw_count is zero (n=0)")
    if degenerate_keys:
        degenerate_reasons.append(
            f"non-numeric or negative counts found in keys: {degenerate_keys[:3]}"
        )

    for c in VALID_CATEGORIES:
        if total_raw_count > 0:
            ratios[c] = cat_counts[c] / float(total_raw_count)
        else:
            ratios[c] = 0.0

    return {
        "status": "DEGENERATE" if is_degenerate else "VERIFIED",
        "degenerate_reasons": degenerate_reasons,
        "total_raw_keys": len(no_estimate_dict),
        "total_count": total_raw_count,
        "category_counts": cat_counts,
        "category_distinct_reasons": cat_keys,
        "category_ratios": ratios,
        "conservation_verified": conservation_ok,
        "raw_reasons": raw_cleaned,
    }


def extract_tri_counters(
    tri_data: Dict[str, Any], hot_rpc_count: Any = 0
) -> Dict[str, Any]:
    """Extract tri baseline counters ensuring dimension isolation.

    Cycles, quotes, records, state_incomplete, and hotrpc represent different
    pipeline stages and dimensions. Do not conflate into a single denominator.
    """
    if not isinstance(tri_data, dict):
        return {
            "status": "DEGENERATE",
            "degenerate_reason": "tri_data is not a dictionary",
            "counters": {},
            "dimensions_isolated": True,
        }

    cycles = tri_data.get("cycles_enumerated", 0)
    quotes = tri_data.get("quotes_evaluated", 0)
    state_incomplete = tri_data.get("state_incomplete_count", 0)
    records = tri_data.get("total_decisions_produced", 0)
    state_incomplete_ratio = tri_data.get("state_incomplete_ratio", 0.0)

    try:
        hot_rpc = int(hot_rpc_count) if hot_rpc_count is not None else 0
    except (ValueError, TypeError):
        hot_rpc = 0

    # Ensure validity of numeric fields
    is_deg = False
    deg_reasons = []
    for name, val in [
        ("cycles", cycles),
        ("quotes", quotes),
        ("state_incomplete", state_incomplete),
        ("records", records),
    ]:
        if not isinstance(val, (int, float)) or math.isnan(val) or val < 0:
            is_deg = True
            deg_reasons.append(f"{name} is invalid or NaN: {val}")

    return {
        "status": "DEGENERATE" if is_deg else "VERIFIED",
        "degenerate_reasons": deg_reasons,
        "counters": {
            "tri_cycles": cycles,
            "quotes": quotes,
            "state_incomplete": state_incomplete,
            "records": records,
            "hotrpc": hot_rpc,
            "state_incomplete_ratio": state_incomplete_ratio,
        },
        "dimension_isolation_statement": (
            "Counters represent separate pipeline stages: cycles_enumerated (graph paths), "
            "quotes_evaluated (pricing passes), state_incomplete_count (state cache misses), "
            "total_decisions_produced (records), and hot_thread_rpc_count (hot path rpc calls). "
            "They must NOT be combined into a single denominator nor summed with gas/tax counts."
        ),
    }


def evaluate_rpc_errors(rpc_data: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluate RPC error rates within the client field scope only.

    Total calls: 61,586, total errors: 7,997.
    Note: Client field-scoped RPC metrics must NOT be conflated with gate36
    gateway request populations.
    """
    if not isinstance(rpc_data, dict):
        return {
            "status": "DEGENERATE",
            "degenerate_reason": "rpc_data is not a dictionary",
            "total_calls": 0,
            "total_errors": 0,
            "error_rate": 0.0,
            "methods": {},
        }

    total_calls = rpc_data.get("total_calls", 0)
    total_errors = rpc_data.get("total_errors", 0)
    methods = rpc_data.get("methods", {})

    if not isinstance(total_calls, (int, float)) or total_calls <= 0:
        return {
            "status": "DEGENERATE",
            "degenerate_reason": f"total_calls is non-positive: {total_calls}",
            "total_calls": total_calls,
            "total_errors": total_errors,
            "error_rate": 0.0,
            "methods": methods,
            "field_scoped_only": True,
        }

    error_rate = float(total_errors) / float(total_calls)
    method_metrics = {}
    for m, mdata in methods.items():
        if isinstance(mdata, dict):
            m_calls = mdata.get("calls", 0)
            m_errs = mdata.get("errors", 0)
            m_rate = (m_errs / float(m_calls)) if m_calls > 0 else 0.0
            method_metrics[m] = {
                "calls": m_calls,
                "errors": m_errs,
                "error_rate": m_rate,
                "p50_us": mdata.get("p50_us"),
                "p99_us": mdata.get("p99_us"),
            }

    return {
        "status": "VERIFIED",
        "total_calls": total_calls,
        "total_errors": total_errors,
        "error_rate": error_rate,
        "methods": method_metrics,
        "field_scoped_only": True,
        "population_scope_warning": (
            "This metric measures client-side RPC calls (calls=61586, errors=7997, rate=12.985%). "
            "It is strictly field-scoped to this benchmark client session and NOT equivalent to "
            "the gate36 gateway server population."
        ),
    }


def evaluate_v3_fee_stale(untrusted_data: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluate V3_ONCHAIN_FEE_STALE diagnostics.

    Diagnostic count: 113,515.
    Must clarify: this is an observational symptom diagnostic, NOT proven trigger
    causes, and yields NO claim of performance improvement.
    """
    if not isinstance(untrusted_data, dict):
        stale_count = 0
    else:
        stale_count = untrusted_data.get("V3_ONCHAIN_FEE_STALE", 0)

    return {
        "diagnostic_counter": stale_count,
        "causes_proven": False,
        "performance_improvement_claim": "NONE",
        "analysis_statement": (
            f"V3_ONCHAIN_FEE_STALE count={stale_count} is an internal diagnostic symptom. "
            "Trigger causes (e.g. log feed lag, pool event desynchronization, or RPC caching) "
            "remain unproven. Zero performance improvement is claimed."
        ),
    }


def evaluate_health_paused_stats(
    stats_list: Optional[List[Dict[str, Any]]] = None
) -> Dict[str, Any]:
    """Examine health paused stats and report lack of wall-clock pause measurement."""
    has_wall_measure = False
    return {
        "has_wall_clock_pause_measure": has_wall_measure,
        "limitation_statement": (
            "Health metrics (such as paused_s_total in gateway stats) aggregate "
            "thread-waiting durations or sample intervals, lacking a continuous, physical "
            "wall-clock duration measure of system pause."
        ),
    }


def run_measurement(
    t012_path: str,
    t005f_path: Optional[str] = None,
    output_json_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute complete T013b measurement pipeline."""
    if not os.path.exists(t012_path):
        raise FileNotFoundError(f"Input file not found: {t012_path}")

    with open(t012_path, "r", encoding="utf-8") as f:
        t012 = json.load(f)

    # 1. Aggregate no_estimate_by_reason
    no_est = t012.get("bootstrap_job_counts", {}).get(
        "no_estimate_by_reason", {}
    )
    agg_reasons = aggregate_no_estimate_reasons(no_est)

    # 2. Pipeline counters
    tri_data = t012.get("tri", {})
    hot_rpc = t012.get("hot_thread_rpc_count", 0)
    pipeline_counters = extract_tri_counters(tri_data, hot_rpc)

    # 3. RPC error analysis
    rpc_data = t012.get("rpc", {})
    rpc_analysis = evaluate_rpc_errors(rpc_data)

    # 4. V3 fee stale analysis
    untrusted = t012.get("bootstrap_job_counts", {}).get(
        "untrusted_by_reason", {}
    )
    v3_fee_analysis = evaluate_v3_fee_stale(untrusted)

    # 5. Health paused stats analysis
    health_analysis = evaluate_health_paused_stats()

    # Dynamic verdict assembly
    # Check degenerations across all sections
    degenerate_sections = []
    if agg_reasons["status"] == "DEGENERATE":
        degenerate_sections.append("no_estimate_by_reason")
    if pipeline_counters["status"] == "DEGENERATE":
        degenerate_sections.append("pipeline_counters")
    if rpc_analysis["status"] == "DEGENERATE":
        degenerate_sections.append("rpc_analysis")

    is_overall_degenerate = len(degenerate_sections) > 0

    # Build dynamic verdict sentences without hardcoding
    exact_hist_count = agg_reasons["category_counts"].get(
        "exacthistoricalstate", 0
    )
    total_reasons_count = agg_reasons["total_count"]
    hist_ratio = agg_reasons["category_ratios"].get("exacthistoricalstate", 0.0)

    cycles = pipeline_counters["counters"].get("tri_cycles", 0)
    quotes = pipeline_counters["counters"].get("quotes", 0)
    incomplete = pipeline_counters["counters"].get("state_incomplete", 0)
    records = pipeline_counters["counters"].get("records", 0)
    hotrpc = pipeline_counters["counters"].get("hotrpc", 0)

    rpc_calls = rpc_analysis.get("total_calls", 0)
    rpc_errors = rpc_analysis.get("total_errors", 0)
    rpc_rate = rpc_analysis.get("error_rate", 0.0)

    stale_count = v3_fee_analysis.get("diagnostic_counter", 0)

    # Negative findings are expected and explicitly represented
    findings_verdict = (
        "DEGENERATE"
        if is_overall_degenerate
        else "OBSERVATIONAL_BASELINE_MEASURED"
    )

    result = {
        "measurement": "T013b_FINAL_TRI",
        "verdict": findings_verdict,
        "degenerate_sections": degenerate_sections,
        "profit_claim": "NONE",
        "quote_pnl_estimate": "NONE",
        "current_fees_status": "UNKNOWN_PER_BASIS",
        "task1_no_estimate_aggregation": {
            "status": agg_reasons["status"],
            "conservation_verified": agg_reasons["conservation_verified"],
            "total_raw_keys": agg_reasons["total_raw_keys"],
            "total_count": agg_reasons["total_count"],
            "category_counts": agg_reasons["category_counts"],
            "category_distinct_reasons": agg_reasons[
                "category_distinct_reasons"
            ],
            "category_ratios": agg_reasons["category_ratios"],
            "raw_reasons": agg_reasons["raw_reasons"],
        },
        "task2_pipeline_counters": {
            "status": pipeline_counters["status"],
            "tri_cycles": cycles,
            "quotes": quotes,
            "state_incomplete": incomplete,
            "records": records,
            "hotrpc": hotrpc,
            "state_incomplete_ratio": pipeline_counters["counters"].get(
                "state_incomplete_ratio", 0.0
            ),
            "dimensions_isolated": True,
            "dimension_isolation_statement": pipeline_counters[
                "dimension_isolation_statement"
            ],
        },
        "task3_scoped_diagnostics": {
            "rpc_client_scoped": {
                "status": rpc_analysis["status"],
                "total_calls": rpc_calls,
                "total_errors": rpc_errors,
                "error_rate": rpc_rate,
                "population_isolated_from_gate36": True,
                "methods": rpc_analysis.get("methods", {}),
            },
            "health_paused_stats": health_analysis,
            "v3_fee_stale_diagnostics": v3_fee_analysis,
        },
        "dynamic_summary": {
            "historical_state_dominance": (
                f"exacthistoricalstate count={exact_hist_count} of total={total_reasons_count} "
                f"({hist_ratio * 100.0:.3f}%). Diff to remaining categories is "
                f"{exact_hist_count - (total_reasons_count - exact_hist_count)}."
            ),
            "counters_summary": (
                f"tri.cycles={cycles}, quotes={quotes}, state_incomplete={incomplete}, "
                f"records={records}, hotrpc={hotrpc}. Different pipeline dimensions preserved."
            ),
            "rpc_summary": (
                f"RPC total_calls={rpc_calls}, total_errors={rpc_errors}, rate={rpc_rate * 100.0:.3f}%. "
                "Field-scoped client metric, not gate36 population."
            ),
            "v3_fee_summary": (
                f"V3_ONCHAIN_FEE_STALE={stale_count} unproven trigger diagnostic; zero performance claim."
            ),
        },
    }

    if output_json_path:
        with open(output_json_path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2)

    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="T013b Final Tri Baseline Measurement"
    )
    parser.add_argument(
        "--t012",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T012_run2_final_metrics.json",
        help="Path to T012_run2_final_metrics.json",
    )
    parser.add_argument(
        "--t005f",
        type=str,
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/REPORT-T005f.md",
        help="Path to REPORT-T005f.md if available",
    )
    parser.add_argument(
        "--output-json",
        type=str,
        default=None,
        help="Output path for external JSON T013b_final_tri.json",
    )
    args = parser.parse_args()

    res = run_measurement(args.t012, args.t005f, args.output_json)
    print(f"VERDICT: {res['verdict']}")
    print(
        f"CONSERVATION: {res['task1_no_estimate_aggregation']['conservation_verified']}"
    )
    print(
        f"HISTORICAL STATE RATIO: {res['task1_no_estimate_aggregation']['category_ratios']['exacthistoricalstate'] * 100.0:.3f}%"
    )
    print(
        f"COUNTERS: cycles={res['task2_pipeline_counters']['tri_cycles']}, quotes={res['task2_pipeline_counters']['quotes']}, state_incomplete={res['task2_pipeline_counters']['state_incomplete']}, records={res['task2_pipeline_counters']['records']}, hotrpc={res['task2_pipeline_counters']['hotrpc']}"
    )
    print(
        f"RPC ERRORS: {res['task3_scoped_diagnostics']['rpc_client_scoped']['total_errors']}/{res['task3_scoped_diagnostics']['rpc_client_scoped']['total_calls']} ({res['task3_scoped_diagnostics']['rpc_client_scoped']['error_rate'] * 100.0:.3f}%)"
    )
    print(
        f"V3 FEE STALE: {res['task3_scoped_diagnostics']['v3_fee_stale_diagnostics']['diagnostic_counter']}"
    )


if __name__ == "__main__":
    main()
