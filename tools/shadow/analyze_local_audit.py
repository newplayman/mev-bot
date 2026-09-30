#!/usr/bin/env python3
"""
tools/shadow/analyze_local_audit.py -- R20-LPAUDIT offline analysis script for local_audit.jsonl.

Reads local_audit.jsonl and produces precision, recall, latency, and gate threshold verdicts
stratified by pool type (V2, V3, V4, hooked, total), with zero RPC calls.

Threshold criteria from LOCAL_QUOTE_READINESS_20261001_CN.md:
  - G2: |delta_gross| p99 <= 3bps AND p99 <= $0.03
  - G3: Recall for onchain_net_usd >= $0.10: recall >= 95% AND Wilson 95% lower bound >= 90%
  - G6: Pass rate (local positive proportion) <= 8%
  - G7: Local latency p99 <= 5.0ms
  - Population rule: If a stratum has positive samples n < 30, verdict is INSUFFICIENT_SAMPLES.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


def compute_percentiles(values: Sequence[float], percentiles: Sequence[float]) -> Dict[float, float]:
    """Compute linear-interpolated percentiles matching numpy's default behavior."""
    if not values:
        return {p: 0.0 for p in percentiles}
    sorted_v = sorted(values)
    n = len(sorted_v)
    res: Dict[float, float] = {}
    for p in percentiles:
        if n == 1:
            res[p] = sorted_v[0]
            continue
        rank = (p / 100.0) * (n - 1)
        low = int(rank)
        high = min(low + 1, n - 1)
        weight = rank - low
        val = sorted_v[low] * (1.0 - weight) + sorted_v[high] * weight
        res[p] = val
    return res


def compute_wilson_lower_bound(k: int, n: int, confidence: float = 0.95) -> float:
    """Wilson score 95% confidence interval lower bound."""
    if n <= 0:
        return 0.0
    k = max(0, min(k, n))
    p_hat = k / n
    # For 95% two-sided confidence interval, z = 1.959963984540054
    z = 1.959963984540054 if abs(confidence - 0.95) < 1e-4 else 1.96
    z2 = z * z
    denom = 1.0 + z2 / n
    center = p_hat + z2 / (2.0 * n)
    spread = z * math.sqrt((p_hat * (1.0 - p_hat) + z2 / (4.0 * n)) / n)
    lower = (center - spread) / denom
    return max(0.0, min(1.0, lower))


def parse_audit_file(
    file_path: Path,
    m_abs: float = 0.0,
    m_bps: float = 0.0,
    min_net_profit_usd: float = 0.0,
) -> Dict[str, Any]:
    """Reads local_audit.jsonl and computes stratified evaluation metrics."""
    if not file_path.exists():
        raise FileNotFoundError(f"Audit file not found: {file_path}")

    # Stratified collections: key -> list of record dicts
    # Stratum keys: "ALL", pool_type (e.g. "v3/v3", "v3/v4"), "hooked", "ex_hook"
    records_by_stratum: Dict[str, List[Dict[str, Any]]] = {
        "ALL": [],
        "hooked": [],
        "ex_hook": [],
    }

    reason_counts: Dict[str, int] = {}
    total_lines = 0

    with open(file_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            total_lines += 1

            records_by_stratum["ALL"].append(rec)
            is_hooked = bool(rec.get("is_hooked"))
            if is_hooked:
                records_by_stratum["hooked"].append(rec)
            else:
                records_by_stratum["ex_hook"].append(rec)

            ptype = str(rec.get("pool_type") or "unknown").lower()
            if ptype not in records_by_stratum:
                records_by_stratum[ptype] = []
            records_by_stratum[ptype].append(rec)

            loc_reason = str(rec.get("local_reason") or "OK")
            reason_counts[loc_reason] = reason_counts.get(loc_reason, 0) + 1

    strata_results: Dict[str, Any] = {}

    for stratum_name, recs in records_by_stratum.items():
        if not recs and stratum_name not in ("ALL", "hooked", "ex_hook"):
            continue

        n_total = len(recs)
        delta_gross_bps_vals: List[float] = []
        delta_gross_usd_vals: List[float] = []
        latency_vals: List[float] = []

        local_pass_count = 0
        pos_samples = 0
        pos_recalled = 0

        for r in recs:
            # 1. Latency
            lat = r.get("local_latency_ms")
            if lat is not None:
                latency_vals.append(float(lat))

            # 2. Delta gross
            dg_bps = r.get("delta_gross_bps")
            if dg_bps is not None:
                delta_gross_bps_vals.append(float(dg_bps))
            dg_usd = r.get("delta_gross_usd")
            if dg_usd is not None:
                delta_gross_usd_vals.append(float(dg_usd))

            # 3. Additive margin & local pass decision
            # margin = max(m_abs_usd, m_bps * size_usd)
            onchain_size_usd = r.get("onchain_gross_usd") or 0.0  # fallback approximate
            local_best_size = r.get("local_best_size") or 0.0
            margin = max(m_abs, (m_bps / 10000.0) * float(onchain_size_usd or local_best_size or 0.0))
            threshold_with_margin = min_net_profit_usd - margin

            loc_ok = bool(r.get("local_ok"))
            loc_net = r.get("local_best_net_usd")
            is_local_positive = (loc_ok and loc_net is not None and float(loc_net) >= threshold_with_margin)
            if is_local_positive:
                local_pass_count += 1

            # 4. Recall on positive samples (onchain_net_usd >= $0.10)
            onchain_net = r.get("onchain_net_usd")
            if onchain_net is not None and float(onchain_net) >= 0.10:
                pos_samples += 1
                if is_local_positive:
                    pos_recalled += 1

        bps_pcts = compute_percentiles(delta_gross_bps_vals, [50.0, 90.0, 99.0])
        usd_pcts = compute_percentiles(delta_gross_usd_vals, [99.0])
        lat_pcts = compute_percentiles(latency_vals, [50.0, 99.0])

        pass_rate = (local_pass_count / n_total) if n_total > 0 else 0.0
        recall = (pos_recalled / pos_samples) if pos_samples > 0 else 0.0
        wilson_lower = compute_wilson_lower_bound(pos_recalled, pos_samples)

        # Gate threshold checks
        g2_pass = (bps_pcts.get(99.0, 0.0) <= 3.0 and usd_pcts.get(99.0, 0.0) <= 0.03)
        g3_pass = (recall >= 0.95 and wilson_lower >= 0.90) if pos_samples >= 30 else False
        g6_pass = (pass_rate <= 0.08)
        g7_pass = (lat_pcts.get(99.0, 0.0) <= 5.0)

        if pos_samples < 30:
            verdict = "INSUFFICIENT_SAMPLES"
        elif g2_pass and g3_pass and g6_pass and g7_pass:
            verdict = "PASS"
        else:
            verdict = "FAIL"

        strata_results[stratum_name] = {
            "total_rows": n_total,
            "delta_gross_sample_count": len(delta_gross_bps_vals),
            "delta_gross_bps_p50": round(bps_pcts.get(50.0, 0.0), 4),
            "delta_gross_bps_p90": round(bps_pcts.get(90.0, 0.0), 4),
            "delta_gross_bps_p99": round(bps_pcts.get(99.0, 0.0), 4),
            "delta_gross_usd_p99": round(usd_pcts.get(99.0, 0.0), 4),
            "pos_samples_n": pos_samples,
            "pos_recalled_k": pos_recalled,
            "recall": round(recall, 4),
            "wilson_95_lower": round(wilson_lower, 4),
            "pass_rate": round(pass_rate, 4),
            "local_pass_count": local_pass_count,
            "latency_ms_p50": round(lat_pcts.get(50.0, 0.0), 4),
            "latency_ms_p99": round(lat_pcts.get(99.0, 0.0), 4),
            "g2_delta_gross_pass": g2_pass,
            "g3_recall_pass": g3_pass,
            "g6_pass_rate_pass": g6_pass,
            "g7_latency_pass": g7_pass,
            "verdict": verdict,
        }

    return {
        "total_lines": total_lines,
        "m_abs": m_abs,
        "m_bps": m_bps,
        "min_net_profit_usd": min_net_profit_usd,
        "reason_counts": reason_counts,
        "strata": strata_results,
    }


def render_markdown_report(report_data: Dict[str, Any]) -> str:
    """Renders formatted markdown report from analysis data."""
    lines: List[str] = [
        "# 本地预筛校准分析报告 (Local Prescreen Audit Report)",
        "",
        f"- **总分析信号数**: {report_data['total_lines']}",
        f"- **加性余量参数**: `m_abs` = ${report_data['m_abs']:.4f}, `m_bps` = {report_data['m_bps']:.2f} bps",
        f"- **净利判定阈值**: `min_net_profit_usd` = ${report_data['min_net_profit_usd']:.4f}",
        "",
        "## 1. 门槛判定标准 (Gate Thresholds)",
        "",
        "| 门槛 | 指标 | 要求 |",
        "|---|---|---|",
        "| **G2** | 毛利误差 \\|Δgross\\| | p99 ≤ 3.0 bps 且 p99 ≤ $0.03 |",
        "| **G3** | 链上净利 ≥ $0.10 召回率 | Recall ≥ 95.0%，Wilson 95% 下界 ≥ 90.0% |",
        "| **G6** | 放行率 (本地判正比例) | Pass Rate ≤ 8.0% |",
        "| **G7** | 本地估算耗时 | p99 ≤ 5.0 ms |",
        "| **样本量** | 正样本不足规则 | 若链上净利 ≥ $0.10 样本数 n < 30，不下结论 (标记 `INSUFFICIENT_SAMPLES`) |",
        "",
        "## 2. 各层统计与判定结果 (Stratified Results)",
        "",
        "| 池类型/分层 | 样本数 | |Δgross| p50 (bps) | |Δgross| p99 (bps) | |Δgross| p99 ($) | 正样本 n | 召回率 | Wilson下界 | 放行率 | 耗时 p99 (ms) | 最终裁决 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]

    # Order strata: ALL first, then hooked / ex_hook, then alphabetical
    strata = report_data.get("strata", {})
    ordered_keys = ["ALL", "ex_hook", "hooked"] + sorted([k for k in strata.keys() if k not in ("ALL", "ex_hook", "hooked")])

    for key in ordered_keys:
        if key not in strata:
            continue
        s = strata[key]
        n_pos = s["pos_samples_n"]
        recall_str = f"{s['recall'] * 100:.1f}% ({s['pos_recalled_k']}/{n_pos})" if n_pos > 0 else "N/A"
        wilson_str = f"{s['wilson_95_lower'] * 100:.1f}%" if n_pos > 0 else "N/A"
        pass_rate_str = f"{s['pass_rate'] * 100:.2f}%"
        verdict = s["verdict"]

        lines.append(
            f"| `{key}` | {s['total_rows']} | {s['delta_gross_bps_p50']:.2f} | "
            f"{s['delta_gross_bps_p99']:.2f} | ${s['delta_gross_usd_p99']:.4f} | "
            f"{n_pos} | {recall_str} | {wilson_str} | {pass_rate_str} | "
            f"{s['latency_ms_p99']:.2f} | **{verdict}** |"
        )

    lines.extend([
        "",
        "## 3. 本地无法估算原因分布 (Local Quote Ineligible Reasons)",
        "",
        "| 原因码 | 出现次数 | 占比 |",
        "|---|---|---|",
    ])

    reasons = report_data.get("reason_counts", {})
    total_lines = report_data.get("total_lines", 1) or 1
    for rcode, cnt in sorted(reasons.items(), key=lambda x: x[1], reverse=True):
        lines.append(f"| `{rcode}` | {cnt} | {cnt / total_lines * 100:.2f}% |")

    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze local_audit.jsonl and evaluate readiness gates.")
    parser.add_argument("audit_file", type=Path, nargs="?", default=Path("local_audit.jsonl"),
                        help="Path to local_audit.jsonl (default: local_audit.jsonl)")
    parser.add_argument("--m-abs", type=float, default=0.0,
                        help="Additive margin absolute USD value (default: 0.0)")
    parser.add_argument("--m-bps", type=float, default=0.0,
                        help="Additive margin bps value (default: 0.0)")
    parser.add_argument("--min-net-profit-usd", type=float, default=0.0,
                        help="Baseline min net profit USD threshold (default: 0.0)")
    parser.add_argument("--out-md", type=Path, default=None,
                        help="Path to write Markdown analysis report")
    parser.add_argument("--out-json", type=Path, default=None,
                        help="Path to write JSON analysis results")

    args = parser.parse_args()

    try:
        report_data = parse_audit_file(
            file_path=args.audit_file,
            m_abs=args.m_abs,
            m_bps=args.m_bps,
            min_net_profit_usd=args.min_net_profit_usd,
        )
    except Exception as e:
        sys.stderr.write(f"Error parsing audit file {args.audit_file}: {e}\n")
        return 1

    md_content = render_markdown_report(report_data)

    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(md_content, encoding="utf-8")
        print(f"[*] Markdown report written to {args.out_md}")

    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(report_data, indent=2, sort_keys=True), encoding="utf-8")
        print(f"[*] JSON report written to {args.out_json}")

    print(md_content)
    return 0


if __name__ == "__main__":
    sys.exit(main())
