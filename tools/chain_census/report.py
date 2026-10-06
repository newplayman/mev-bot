#!/usr/bin/env python3
"""
tools/chain_census/report.py: Stratified opportunity census reporting (Markdown + JSON).
Conforms strictly to:
- Stratification: (Two-leg / Three-leg) x (in_whitelist) x (tax_covered) x (passed_persistence) x (passed_min_excess).
- Segment metrics: sample count, duration p50/p90, <= 1 block close ratio, net profit sum & p50/p90, incumbent take rate.
- Strict DEGENERATE rule: n < 20 marked as DEGENERATE, excluded from cross-segment extrapolation.
- Anti-fabrication & no-24h extrapolation: pure interval sums, no synthetic extrapolations.
- Complete waterfall / filter drop analysis: quantifies how much each filter dropped and missed profit.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def compute_linear_percentile(data: List[float], q: float) -> Optional[float]:
    """Computes linear percentile matching numpy.percentile(data, q, method='linear')."""
    if not data:
        return None
    s = sorted(data)
    n = len(s)
    if n == 1:
        return float(s[0])
    idx = (q / 100.0) * (n - 1)
    i = int(math.floor(idx))
    f = idx - i
    if i >= n - 1:
        return float(s[-1])
    return float(s[i] + f * (s[i + 1] - s[i]))


def build_segment_stats(episodes: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Computes distribution metrics for a single segment of episodes."""
    n = len(episodes)
    is_degenerate = bool(n < 20)
    status = "DEGENERATE" if is_degenerate else "VALID"
    degen_reason = f"n_samples={n} < 20" if is_degenerate else None

    durations = [float(e.get("duration_blocks", 1)) for e in episodes]
    profits = [float(e.get("peak_net_profit_usdg", 0.0)) for e in episodes]
    taken_count = sum(1 for e in episodes if e.get("taken_by_incumbent"))

    dur_p50 = compute_linear_percentile(durations, 50)
    dur_p90 = compute_linear_percentile(durations, 90)
    close_le1_count = sum(1 for d in durations if d <= 1.0)
    close_le1_ratio = (close_le1_count / n) if n > 0 else 0.0

    profit_sum = sum(profits)
    profit_p50 = compute_linear_percentile(profits, 50)
    profit_p90 = compute_linear_percentile(profits, 90)

    take_rate = (taken_count / n) if n > 0 else 0.0

    return {
        "n_samples": n,
        "status": status,
        "is_degenerate": is_degenerate,
        "degenerate_reason": degen_reason,
        "duration_stats": {
            "p50": round(dur_p50, 2) if dur_p50 is not None else None,
            "p90": round(dur_p90, 2) if dur_p90 is not None else None,
            "close_le1_count": close_le1_count,
            "close_le1_ratio": round(close_le1_ratio, 4),
        },
        "net_profit_stats": {
            "total_net_profit_usdg": round(profit_sum, 4),
            "p50": round(profit_p50, 4) if profit_p50 is not None else None,
            "p90": round(profit_p90, 4) if profit_p90 is not None else None,
        },
        "incumbent_stats": {
            "taken_count": taken_count,
            "take_rate": round(take_rate, 4),
        },
    }


def analyze_filter_waterfall(episodes: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Quantifies the funnel drops:
    1. Base population (all theoretical opportunities)
    2. Dropped by Whitelist
    3. Dropped by Tax cache missing
    4. Dropped by Persistence filter (close <= 1 block > 10%)
    5. Dropped by Min effective excess (< 3 bps)
    6. Surviving live-executable opportunities
    """
    total = len(episodes)
    total_profit = sum(float(e.get("peak_net_profit_usdg", 0.0)) for e in episodes)

    not_wl = [e for e in episodes if not e.get("in_whitelist", False)]
    not_tax = [e for e in episodes if not e.get("tax_covered", False)]
    not_persist = [e for e in episodes if not e.get("passed_persistence", True)]
    not_excess = [e for e in episodes if not e.get("passed_min_excess", True)]

    # Combined passing all live filters
    passed_all = [
        e for e in episodes
        if e.get("in_whitelist", False)
        and e.get("tax_covered", False)
        and e.get("passed_persistence", True)
        and e.get("passed_min_excess", True)
    ]

    return {
        "total_population": {
            "count": total,
            "profit_usdg": round(total_profit, 2),
        },
        "filter_drops": {
            "dropped_by_whitelist": {
                "count": len(not_wl),
                "ratio": round(len(not_wl) / total, 4) if total > 0 else 0.0,
                "missed_profit_usdg": round(sum(float(e.get("peak_net_profit_usdg", 0.0)) for e in not_wl), 2),
            },
            "dropped_by_tax_cache": {
                "count": len(not_tax),
                "ratio": round(len(not_tax) / total, 4) if total > 0 else 0.0,
                "missed_profit_usdg": round(sum(float(e.get("peak_net_profit_usdg", 0.0)) for e in not_tax), 2),
            },
            "dropped_by_persistence": {
                "count": len(not_persist),
                "ratio": round(len(not_persist) / total, 4) if total > 0 else 0.0,
                "missed_profit_usdg": round(sum(float(e.get("peak_net_profit_usdg", 0.0)) for e in not_persist), 2),
            },
            "dropped_by_min_excess": {
                "count": len(not_excess),
                "ratio": round(len(not_excess) / total, 4) if total > 0 else 0.0,
                "missed_profit_usdg": round(sum(float(e.get("peak_net_profit_usdg", 0.0)) for e in not_excess), 2),
            },
        },
        "live_executable_survivors": {
            "count": len(passed_all),
            "ratio": round(len(passed_all) / total, 4) if total > 0 else 0.0,
            "retained_profit_usdg": round(sum(float(e.get("peak_net_profit_usdg", 0.0)) for e in passed_all), 2),
        },
    }


def generate_census_report(
    episodes: List[Dict[str, Any]],
    attribution_summary: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], str]:
    """
    Generates structured JSON data and comprehensive Markdown report.
    """
    waterfall = analyze_filter_waterfall(episodes)

    # 32 Segments breakdown
    segments: Dict[str, Dict[str, Any]] = {}
    grouped_episodes: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for ep in episodes:
        t_type = ep.get("opportunity_type", "TWO_LEG")
        wl = "WL" if ep.get("in_whitelist") else "NOWL"
        tax = "TAX" if ep.get("tax_covered") else "NOTAX"
        prs = "PERSIST" if ep.get("passed_persistence") else "NOPERSIST"
        exc = "EXCESS" if ep.get("passed_min_excess") else "NOEXCESS"
        seg_name = f"{t_type}_{wl}_{tax}_{prs}_{exc}"
        grouped_episodes[seg_name].append(ep)

    # Populate all possible combination buckets
    for t_type in ["TWO_LEG", "THREE_LEG"]:
        for wl in ["WL", "NOWL"]:
            for tax in ["TAX", "NOTAX"]:
                for prs in ["PERSIST", "NOPERSIST"]:
                    for exc in ["EXCESS", "NOEXCESS"]:
                        seg_name = f"{t_type}_{wl}_{tax}_{prs}_{exc}"
                        seg_eps = grouped_episodes.get(seg_name, [])
                        segments[seg_name] = build_segment_stats(seg_eps)

    # Macro breakdowns
    two_leg_eps = [e for e in episodes if e.get("opportunity_type") == "TWO_LEG"]
    three_leg_eps = [e for e in episodes if e.get("opportunity_type") == "THREE_LEG"]

    macro_summary = {
        "two_leg_macro": build_segment_stats(two_leg_eps),
        "three_leg_macro": build_segment_stats(three_leg_eps),
    }

    report_json = {
        "schema_version": "chain-census/1.0",
        "total_opportunities": len(episodes),
        "waterfall": waterfall,
        "macro_summary": macro_summary,
        "attribution_summary": attribution_summary or {},
        "segments": segments,
    }

    # Format Markdown
    md_lines: List[str] = [
        "# Robinhood 链全链套利机会普查 P1 离线量化报告",
        "",
        "## 1. 机会全集概览",
        f"- **总识别机会数**: {len(episodes)} 个",
        f"- **两腿循环机会**: {len(two_leg_eps)} 个 (理论净利: {macro_summary['two_leg_macro']['net_profit_stats']['total_net_profit_usdg']} USDG)",
        f"- **三腿循环机会**: {len(three_leg_eps)} 个 (理论净利: {macro_summary['three_leg_macro']['net_profit_stats']['total_net_profit_usdg']} USDG)",
        f"- **两腿持续块数**: p50 = {macro_summary['two_leg_macro']['duration_stats']['p50']} 块, p90 = {macro_summary['two_leg_macro']['duration_stats']['p90']} 块",
        f"- **三腿持续块数**: p50 = {macro_summary['three_leg_macro']['duration_stats']['p50']} 块, p90 = {macro_summary['three_leg_macro']['duration_stats']['p90']} 块",
        "",
        "## 2. 现网过滤器拦截漏斗 (Filter Waterfall)",
        "| 过滤器 | 拦截数量 | 拦截占比 | 拦截错失利润 (USDG) |",
        "| :--- | :--- | :--- | :--- |",
        f"| **全链机会基线** | {waterfall['total_population']['count']} | 100.00% | {waterfall['total_population']['profit_usdg']} |",
        f"| **池子白名单过滤** | {waterfall['filter_drops']['dropped_by_whitelist']['count']} | {waterfall['filter_drops']['dropped_by_whitelist']['ratio']*100:.2f}% | {waterfall['filter_drops']['dropped_by_whitelist']['missed_profit_usdg']} |",
        f"| **代币税缓存覆盖** | {waterfall['filter_drops']['dropped_by_tax_cache']['count']} | {waterfall['filter_drops']['dropped_by_tax_cache']['ratio']*100:.2f}% | {waterfall['filter_drops']['dropped_by_tax_cache']['missed_profit_usdg']} |",
        f"| **币对持久性过滤** | {waterfall['filter_drops']['dropped_by_persistence']['count']} | {waterfall['filter_drops']['dropped_by_persistence']['ratio']*100:.2f}% | {waterfall['filter_drops']['dropped_by_persistence']['missed_profit_usdg']} |",
        f"| **最小超额过滤 (min excess)** | {waterfall['filter_drops']['dropped_by_min_excess']['count']} | {waterfall['filter_drops']['dropped_by_min_excess']['ratio']*100:.2f}% | {waterfall['filter_drops']['dropped_by_min_excess']['missed_profit_usdg']} |",
        f"| **最终现网可执行** | **{waterfall['live_executable_survivors']['count']}** | **{waterfall['live_executable_survivors']['ratio']*100:.2f}%** | **{waterfall['live_executable_survivors']['retained_profit_usdg']}** |",
        "",
        "## 3. 对手（车队）归因分析",
    ]

    if attribution_summary:
        md_lines.extend([
            f"- **对手吃掉机会数**: {attribution_summary.get('matched_episodes', 0)} / {attribution_summary.get('total_episodes', 0)} ({attribution_summary.get('overall_take_percentage', '0%')})",
            f"- **块内位置分布 (Top of Block)**: {attribution_summary.get('in_block_position_stats', {}).get('top_of_block_ratio', 0)*100:.2f}% 在 idx=0 首笔执行",
            "- **顶尖对手合约/发送者 Top 5**:",
        ])
        for invoker, cnt in list(attribution_summary.get("top_invokers", {}).items())[:5]:
            md_lines.append(f"  - `{invoker}`: 吃掉 {cnt} 次")
    else:
        md_lines.append("- *(暂无对手归因数据)*")

    md_lines.extend([
        "",
        "## 4. 关键分段细分统计表 (严格执行 n<20 DEGENERATE 纪律)",
        "| 分段组合 (类型_白名单_税_持久_超额) | 样本数 n | 状态 | 持续 p50 (块) | 持续 p90 (块) | <=1块关闭占比 | 理论净利 (USDG) | 对手吃掉率 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ])

    for s_name, s_data in sorted(segments.items(), key=lambda x: x[1]["n_samples"], reverse=True):
        if s_data["n_samples"] == 0:
            continue
        p50_s = f"{s_data['duration_stats']['p50']}" if s_data['duration_stats']['p50'] is not None else "-"
        p90_s = f"{s_data['duration_stats']['p90']}" if s_data['duration_stats']['p90'] is not None else "-"
        le1_s = f"{s_data['duration_stats']['close_le1_ratio']*100:.1f}%"
        profit_s = f"{s_data['net_profit_stats']['total_net_profit_usdg']}"
        take_s = f"{s_data['incumbent_stats']['take_rate']*100:.1f}%"
        status_tag = f"**{s_data['status']}**" if s_data['is_degenerate'] else "VALID"

        md_lines.append(
            f"| `{s_name}` | {s_data['n_samples']} | {status_tag} | {p50_s} | {p90_s} | {le1_s} | {profit_s} | {take_s} |"
        )

    md_lines.append("\n> **纪律说明**: 遵循反虚构原则，n < 20 的分段一律标记为 DEGENERATE，不在段间横向比较，严禁将有限区间利润外推至 24 小时。\n")

    return report_json, "\n".join(md_lines)


def parse_args():
    parser = argparse.ArgumentParser(description="Generate census summary and stratified report")
    parser.add_argument("--episodes", type=Path, required=True, help="Attributed or replay episodes JSON")
    parser.add_argument("--attribution", type=Path, default=None, help="Attribution summary JSON")
    parser.add_argument("--out-json", type=Path, default=Path("reports/census_report.json"), help="Output report JSON")
    parser.add_argument("--out-md", type=Path, default=Path("reports/census_report.md"), help="Output report Markdown")
    return parser.parse_args()


def main():
    args = parse_args()
    with open(args.episodes, "r", encoding="utf-8") as f:
        ep_data = json.load(f)
    episodes = ep_data.get("episodes", ep_data) if isinstance(ep_data, dict) else ep_data

    attr_summary = None
    if args.attribution and args.attribution.exists():
        with open(args.attribution, "r", encoding="utf-8") as f:
            attr_data = json.load(f)
            attr_summary = attr_data.get("summary", attr_data)
    elif isinstance(ep_data, dict) and "summary" in ep_data:
        attr_summary = ep_data["summary"]

    report_json, report_md = generate_census_report(episodes, attr_summary)

    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(report_json, f, indent=2)

    args.out_md.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out_md, "w", encoding="utf-8") as f:
        f.write(report_md)

    print(f"[✓] Saved JSON report to {args.out_json}")
    print(f"[✓] Saved Markdown report to {args.out_md}")


if __name__ == "__main__":
    main()
