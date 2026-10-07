#!/usr/bin/env python3
"""tools/tri3/t005_state_breakdown.py

Independent measurement & state breakdown analyzer for T-005 forward census.
Classifies state incomplete reason counts by exception family with strict count conservation.
Follows rules:
1. No pre-baked conclusion strings; verdicts assembled dynamically from criteria variables.
2. No adjectives replacing calculations; numerical differences reported explicitly.
3. Degenerate sample sizes (denominator <= 0 or n < 10) flagged as DEGENERATE and isolated.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple


def classify_reason(reason_key: str) -> str:
    """Classify a single state_incomplete_reason string into an exception family.

    Guarantees non-overlapping partition.
    """
    if reason_key.startswith("MISSING_POOL_STATE:"):
        return "missing_pool"
    if reason_key == "MISSING_LOCAL_MARKET_REFERENCE":
        return "local_market_ref"
    if "historical state" in reason_key:
        if "TICKSPACING_CALL_FAILED" in reason_key:
            return "tickspacing_historical"
        if "V4_SLOT0_EXTSLOAD_FAILED" in reason_key:
            return "v4_slot0_historical"
        if "TICKS_CALL_FAILED" in reason_key:
            return "ticks_historical"
        if "TICK_BITMAP_CALL_FAILED" in reason_key:
            return "tick_bitmap_historical"
        if "V4_TICKS_EXTSLOAD_FAILED" in reason_key:
            return "v4_ticks_historical"
        if "V4_TICK_BITMAP_EXTSLOAD_FAILED" in reason_key:
            return "v4_tick_bitmap_historical"
        return "other_historical"
    if "layer stale" in reason_key or "missing trie node" in reason_key:
        return "ticks_layer_stale"
    if "SLOT0_CALL_FAILED: MULTICALL_SUBCALL_FAILED" in reason_key:
        return "slot0_subcall"
    return "unknown_reasons"


def analyze_state_breakdown(
    summary_data: Dict[str, Any],
    recalc_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Analyze summary dictionary and perform state breakdown and independent check."""
    dec_metrics = summary_data.get("decisions_metrics", {})
    provenance = summary_data.get("decisions_provenance", {})

    total_rows = int(dec_metrics.get("total_lines_read", 0))
    complete_count = int(dec_metrics.get("state_complete_true_count", 0))
    incomplete_count = int(dec_metrics.get("state_complete_false_count", 0))
    unknown_complete_count = int(dec_metrics.get("state_complete_unknown_count", 0))

    reasons: Dict[str, int] = dec_metrics.get("state_incomplete_reasons", {})
    raw_reason_sum = sum(reasons.values())

    # Degeneracy checks
    is_degenerate = False
    degenerate_reasons: List[str] = []
    if total_rows <= 0:
        is_degenerate = True
        degenerate_reasons.append("DENOMINATOR_ZERO: total_rows <= 0")
    elif total_rows < 10:
        is_degenerate = True
        degenerate_reasons.append(f"SAMPLE_TOO_SMALL: total_rows={total_rows} < 10")

    if incomplete_count <= 0 and not is_degenerate:
        is_degenerate = True
        degenerate_reasons.append("INCOMPLETE_COUNT_ZERO: incomplete_count <= 0")

    # Group counts
    family_counts: Dict[str, int] = {
        "tickspacing_historical": 0,
        "ticks_historical": 0,
        "v4_slot0_historical": 0,
        "tick_bitmap_historical": 0,
        "v4_ticks_historical": 0,
        "v4_tick_bitmap_historical": 0,
        "other_historical": 0,
        "ticks_layer_stale": 0,
        "slot0_subcall": 0,
        "missing_pool": 0,
        "local_market_ref": 0,
        "unknown_reasons": 0,
    }

    # Distinct pool counters for missing_pool
    missing_pool_addresses: List[str] = []

    for k, v in reasons.items():
        fam = classify_reason(k)
        family_counts[fam] = family_counts.get(fam, 0) + v
        if fam == "missing_pool":
            addr = k.split("MISSING_POOL_STATE:", 1)[1].strip()
            missing_pool_addresses.append(addr)

    family_sum = sum(family_counts.values())
    count_conservation_delta = raw_reason_sum - family_sum
    is_conserved = (count_conservation_delta == 0) and (family_sum == incomplete_count)

    # Rollup groups
    historical_state_total = (
        family_counts["tickspacing_historical"]
        + family_counts["ticks_historical"]
        + family_counts["v4_slot0_historical"]
        + family_counts["tick_bitmap_historical"]
        + family_counts["v4_ticks_historical"]
        + family_counts["v4_tick_bitmap_historical"]
        + family_counts["other_historical"]
    )
    node_state_pruning_total = historical_state_total + family_counts["ticks_layer_stale"]

    # Calculate ratios (safe with degeneracy handling)
    if not is_degenerate and total_rows > 0:
        complete_rate = complete_count / total_rows
        incomplete_rate = incomplete_count / total_rows
    else:
        complete_rate = float("nan")
        incomplete_rate = float("nan")

    if not is_degenerate and incomplete_count > 0:
        historical_share_of_incomplete = historical_state_total / incomplete_count
        node_pruning_share_of_incomplete = node_state_pruning_total / incomplete_count
        family_ratios = {
            k: v / incomplete_count for k, v in family_counts.items()
        }
    else:
        historical_share_of_incomplete = float("nan")
        node_pruning_share_of_incomplete = float("nan")
        family_ratios = {k: float("nan") for k in family_counts}

    # Independent check against recalc if provided
    recalc_comparison: Dict[str, Any] = {}
    if recalc_data:
        recalc_sha = recalc_data.get("sha256", "")
        summary_sha = provenance.get("sha256_prefix", "")
        recalc_counts = recalc_data.get("counts", {})

        r_rows = recalc_counts.get("rows", 0)
        r_incomplete = recalc_counts.get("incomplete", 0)
        r_historical = recalc_counts.get("historical", 0)
        r_complete = recalc_counts.get("complete", 0)
        r_pos = recalc_counts.get("positive", 0)
        r_neg = recalc_counts.get("negative", 0)

        sha_match = (recalc_sha == summary_sha)
        rows_delta = total_rows - r_rows
        incomplete_delta = incomplete_count - r_incomplete
        historical_delta = historical_state_total - r_historical
        complete_delta = complete_count - r_complete

        pos_items = recalc_data.get("positive", [])
        max_pos_usd = max((item.get("net_usd", 0.0) for item in pos_items), default=0.0)

        recalc_comparison = {
            "recalc_sha": recalc_sha,
            "summary_sha": summary_sha,
            "sha_match": sha_match,
            "rows_comparison": {"summary": total_rows, "recalc": r_rows, "delta": rows_delta},
            "incomplete_comparison": {
                "summary": incomplete_count,
                "recalc": r_incomplete,
                "delta": incomplete_delta,
            },
            "historical_comparison": {
                "summary": historical_state_total,
                "recalc": r_historical,
                "delta": historical_delta,
            },
            "complete_comparison": {
                "summary": complete_count,
                "recalc": r_complete,
                "delta": complete_delta,
            },
            "positive_count": r_pos,
            "negative_count": r_neg,
            "max_positive_net_usd": max_pos_usd,
        }

    # Dynamic verdict formulation (No pre-baked conclusions)
    if is_degenerate:
        verdict_status = "DEGENERATE"
        verdict_detail = "; ".join(degenerate_reasons)
    else:
        # Negative results are explicitly acceptable; verdict evaluates data validity & preservation
        checks = [
            ("conservation", is_conserved),
            ("valid_incomplete_count", incomplete_count == raw_reason_sum),
            ("unknown_complete_zero", unknown_complete_count == 0),
        ]
        if recalc_data:
            checks.extend([
                ("sha_match", recalc_comparison.get("sha_match", False)),
                ("rows_match", recalc_comparison["rows_comparison"]["delta"] == 0),
                ("historical_match", recalc_comparison["historical_comparison"]["delta"] == 0),
            ])
        all_passed = all(c[1] for c in checks)
        failed_checks = [c[0] for c in checks if not c[1]]
        verdict_status = "VALID" if all_passed else "INVALID"
        verdict_detail = (
            f"checks_passed={len(checks) - len(failed_checks)}/{len(checks)}"
            + (f"; failed={failed_checks}" if failed_checks else "")
        )

    out = {
        "metadata": {
            "analyzer": "tools/tri3/t005_state_breakdown.py",
            "version": "1.0.0",
        },
        "verdict": {
            "status": verdict_status,
            "is_degenerate": is_degenerate,
            "detail": verdict_detail,
            "negative_verdict_acceptable": True,
        },
        "provenance": provenance,
        "row_metrics": {
            "total_rows": total_rows,
            "complete_count": complete_count,
            "complete_rate": complete_rate,
            "incomplete_count": incomplete_count,
            "incomplete_rate": incomplete_rate,
            "state_complete_unknown_count": unknown_complete_count,
            "raw_reason_sum": raw_reason_sum,
            "distinct_reason_keys": len(reasons),
        },
        "exception_families": {
            "counts": family_counts,
            "ratios_of_incomplete": family_ratios,
            "sum": family_sum,
            "is_conserved": is_conserved,
            "conservation_delta": count_conservation_delta,
        },
        "rollups": {
            "historical_state_unavailable": historical_state_total,
            "historical_state_ratio": historical_share_of_incomplete,
            "ticks_layer_stale": family_counts["ticks_layer_stale"],
            "historical_plus_stale_cause_unverified": node_state_pruning_total,
            "historical_plus_stale_ratio": node_pruning_share_of_incomplete,
            "distinct_missing_pool_addresses": len(set(missing_pool_addresses)),
        },
        "opportunity_attribution_limitation": {
            "row_frequency_vs_opportunity": (
                "Row counts represent cycle evaluation attempts in decision log, "
                "not unique opportunities or distinct trades."
            ),
            "missing_state_net_valuation": (
                "When state is incomplete, net USD cannot be evaluated and is strictly unknown (never 0)."
            ),
        },
        "recalc_comparison": recalc_comparison,
    }
    return out


def render_markdown_report(analysis: Dict[str, Any]) -> str:
    """Render markdown report strictly following numerical and dynamic formatting rules."""
    v = analysis["verdict"]
    rm = analysis["row_metrics"]
    ef = analysis["exception_families"]
    ro = analysis["rollups"]
    rc = analysis.get("recalc_comparison", {})
    prov = analysis.get("provenance", {})

    lines: List[str] = []
    lines.append("# T-005 State Incomplete Breakdown & Independent Check Report")
    lines.append("")
    lines.append(f"- **Verdict Status**: `{v['status']}` (Degenerate: `{v['is_degenerate']}`)")
    lines.append(f"- **Verdict Detail**: {v['detail']}")
    lines.append(f"- **Negative Result Policy**: `negative_verdict_acceptable={v['negative_verdict_acceptable']}`")
    lines.append("")

    lines.append("## 1. Input Provenance & Dataset Baseline")
    lines.append(f"- Filepath: `{prov.get('filepath', 'UNKNOWN')}`")
    lines.append(f"- Size Bytes: `{prov.get('initial_size_bytes', 0)}`")
    lines.append(f"- SHA256 Prefix: `{prov.get('sha256_prefix', 'UNKNOWN')}`")
    lines.append(f"- Total Rows: `{rm['total_rows']}`")
    lines.append(f"- Complete Rows: `{rm['complete_count']}` ({rm['complete_rate'] * 100:.6f}%)")
    lines.append(f"- Incomplete Rows: `{rm['incomplete_count']}` ({rm['incomplete_rate'] * 100:.6f}%)")
    lines.append(f"- Complete Unknown Rows: `{rm['state_complete_unknown_count']}`")
    lines.append("")

    lines.append("## 2. Incomplete State Cohort Breakdown (Sum Partition)")
    lines.append("| Exception Family | Count | Ratio of Incomplete | Description |")
    lines.append("| :--- | :--- | :--- | :--- |")

    descriptions = {
        "tickspacing_historical": "V3 tickSpacing multicall failed due to historical state unavailable",
        "ticks_historical": "V3 ticks() multicall failed due to historical state unavailable",
        "v4_slot0_historical": "V4 slot0 extsload failed due to historical state unavailable",
        "tick_bitmap_historical": "V3 tickBitmap multicall failed due to historical state unavailable",
        "v4_ticks_historical": "V4 ticks extsload failed due to historical state unavailable",
        "v4_tick_bitmap_historical": "V4 tickBitmap extsload failed due to historical state unavailable",
        "other_historical": "Other calls failed due to historical state unavailable",
        "ticks_layer_stale": "Layer stale / missing trie node error; root cause unverified",
        "slot0_subcall": "V3 slot0 multicall subcall failed (cause unverified RPC subcall error)",
        "missing_pool": "PoolState absent from PoolStateStore (pool event not yet ingested)",
        "local_market_ref": "Base fee or ETH price reference missing at evaluation time",
        "unknown_reasons": "Unrecognized error reason strings (count conservation buffer)",
    }

    counts = ef["counts"]
    ratios = ef["ratios_of_incomplete"]
    for fam in sorted(counts.keys(), key=lambda k: -counts[k]):
        c = counts[fam]
        r = ratios[fam]
        r_str = f"{r * 100:.4f}%" if (r == r) else "DEGENERATE"
        desc = descriptions.get(fam, "")
        lines.append(f"| `{fam}` | {c} | {r_str} | {desc} |")

    lines.append("")
    lines.append(f"- **Total Partition Sum**: `{ef['sum']}`")
    lines.append(f"- **Raw Incomplete Count**: `{rm['raw_reason_sum']}`")
    lines.append(f"- **Conservation Delta**: `{ef['conservation_delta']}` (Is Conserved: `{ef['is_conserved']}`)")
    lines.append("")

    lines.append("## 3. High-Level Rollups & State Pruning Impact")
    lines.append(f"- **Historical State Unavailable (`code -32000`)**: `{ro['historical_state_unavailable']}` ({ro['historical_state_ratio'] * 100:.4f}%)")
    lines.append(f"- **Layer Stale Trie Pruned**: `{ro['ticks_layer_stale']}`")
    lines.append(f"- **Historical + stale rows (root cause unverified)**: `{ro['historical_plus_stale_cause_unverified']}` ({ro['historical_plus_stale_ratio'] * 100:.4f}%)")
    lines.append(f"- **Missing Pool State Rows**: `{counts['missing_pool']}` (Distinct Pool Addresses: `{ro['distinct_missing_pool_addresses']}`)")
    lines.append(f"- **Slot0 Subcall Failed**: `{counts['slot0_subcall']}`")
    lines.append(f"- **Missing Local Market Reference**: `{counts['local_market_ref']}`")
    lines.append("")

    lines.append("## 4. Attribution & Economic Boundary Disclaimers")
    lines.append(f"- **Row Frequency Limitation**: {analysis['opportunity_attribution_limitation']['row_frequency_vs_opportunity']}")
    lines.append(f"- **Missing State Valuation**: {analysis['opportunity_attribution_limitation']['missing_state_net_valuation']}")
    lines.append("")

    if rc:
        lines.append("## 5. Independent Recalc Cross-Validation")
        lines.append(f"- Summary SHA: `{rc['summary_sha']}`")
        lines.append(f"- Recalc SHA:  `{rc['recalc_sha']}`")
        lines.append(f"- SHA Match: `{rc['sha_match']}`")
        lines.append(f"- Rows Check: Summary `{rc['rows_comparison']['summary']}`, Recalc `{rc['rows_comparison']['recalc']}`, Delta `{rc['rows_comparison']['delta']}`")
        lines.append(f"- Incomplete Check: Summary `{rc['incomplete_comparison']['summary']}`, Recalc `{rc['incomplete_comparison']['recalc']}`, Delta `{rc['incomplete_comparison']['delta']}`")
        lines.append(f"- Historical Check: Summary `{rc['historical_comparison']['summary']}`, Recalc `{rc['historical_comparison']['recalc']}`, Delta `{rc['historical_comparison']['delta']}`")
        lines.append(f"- Complete Check: Summary `{rc['complete_comparison']['summary']}`, Recalc `{rc['complete_comparison']['recalc']}`, Delta `{rc['complete_comparison']['delta']}`")
        lines.append(f"- Positive Rows: `{rc['positive_count']}` (Max Net USD: `${rc['max_positive_net_usd']:.6f}`)")
        lines.append(f"- Negative Complete Rows: `{rc['negative_count']}`")
        lines.append("- Note: Positive quotes are simulated pre-trade indications without execution verification, gas is estimated, not realized EV.")
        lines.append("")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="T-005 State Incomplete Breakdown Analyzer")
    parser.add_argument("--input", required=True, help="Path to summary.json or containing folder")
    parser.add_argument("--recalc", default=None, help="Optional path to T005_forward_primary_recalc.json")
    parser.add_argument("--out-dir", default=None, help="Output directory for breakdown artifacts")
    args = parser.parse_args()

    input_path = args.input
    if os.path.isdir(input_path):
        input_path = os.path.join(input_path, "summary.json")

    if not os.path.exists(input_path):
        print(f"Error: input file {input_path} does not exist", file=sys.stderr)
        return 1

    with open(input_path, "r", encoding="utf-8") as f:
        summary_data = json.load(f)

    recalc_data = None
    recalc_path = args.recalc
    if recalc_path and os.path.exists(recalc_path):
        with open(recalc_path, "r", encoding="utf-8") as f:
            recalc_data = json.load(f)
    elif not recalc_path:
        # Check standard location if present
        default_recalc = os.path.join(os.path.dirname(os.path.dirname(input_path)), "T005_forward_primary_recalc.json")
        if os.path.exists(default_recalc):
            with open(default_recalc, "r", encoding="utf-8") as f:
                recalc_data = json.load(f)

    analysis = analyze_state_breakdown(summary_data, recalc_data)
    md_report = render_markdown_report(analysis)

    if args.out_dir:
        os.makedirs(args.out_dir, exist_ok=True)
        json_out_path = os.path.join(args.out_dir, "state_breakdown.json")
        md_out_path = os.path.join(args.out_dir, "state_breakdown.md")
        with open(json_out_path, "w", encoding="utf-8") as f:
            json.dump(analysis, f, indent=2)
        with open(md_out_path, "w", encoding="utf-8") as f:
            f.write(md_report)
        print(f"Artifacts written to {json_out_path} and {md_out_path}")

    print(json.dumps(analysis, indent=2))
    return 0 if analysis["verdict"]["status"] in ("VALID", "DEGENERATE") else 1


if __name__ == "__main__":
    sys.exit(main())
