#!/usr/bin/env python3
"""
BSC Census Rollup Tool.
Reads streaming census output (arbs, blocks, gaps),
computes hourly and full-period summaries, quantiles, trigger distributions,
builder groupings, concentration (HHI), and tail events.
Adheres strictly to Anti-Fabrication Principles and KISS guidelines.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_block_census import calculate_quantiles, compute_hhi


TRIGGER_TIERS = [
    ("BACKRUN_ADJACENT", "Same-Block Adjacent"),
    ("BACKRUN_NON_ADJACENT", "Same-Block Non-Adjacent"),
    ("CROSS_BLOCK_GAP_1", "Cross-Block (Gap = 1)"),
    ("CROSS_BLOCK_GAP_2_5", "Cross-Block (Gap = 2–5)"),
    ("CROSS_BLOCK_GAP_6_20", "Cross-Block (Gap = 6–20)"),
    ("CROSS_BLOCK_GAP_21_40", "Cross-Block (Gap = 21–40)"),
    ("NOT_FOUND", "Cross-Block Not Found (> 40 blocks)"),
    ("LOOKBACK_TRUNCATED", "Lookback Truncated (Near Window Edge)"),
]


def classify_trigger_tier(arb: Dict[str, Any]) -> str:
    ttype = arb.get("trigger_type", "")
    if ttype == "BACKRUN_ADJACENT":
        return "BACKRUN_ADJACENT"
    if ttype == "BACKRUN_NON_ADJACENT":
        return "BACKRUN_NON_ADJACENT"
    if ttype == "CROSS_BLOCK":
        gap = arb.get("prev_trigger_block_gap") or 0
        if gap == 1:
            return "CROSS_BLOCK_GAP_1"
        elif 2 <= gap <= 5:
            return "CROSS_BLOCK_GAP_2_5"
        elif 6 <= gap <= 20:
            return "CROSS_BLOCK_GAP_6_20"
        elif 21 <= gap <= 40:
            return "CROSS_BLOCK_GAP_21_40"
        else:
            return "NOT_FOUND"
    if ttype == "LOOKBACK_TRUNCATED":
        return "LOOKBACK_TRUNCATED"
    return "NOT_FOUND"


def format_utc_hour(timestamp: int) -> str:
    if timestamp <= 0:
        return "UNKNOWN_HOUR"
    dt = datetime.fromtimestamp(timestamp, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:00:00Z")


def load_jsonl_files(directory: Path, pattern: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    if not directory.exists():
        return records

    for p in sorted(directory.glob(pattern)):
        try:
            with open(p, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        records.append(json.loads(line))
        except Exception as e:
            sys.stderr.write(f"Warning: failed reading {p}: {e}\n")
    return records


def load_gaps(gaps_file: Path) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    if not gaps_file.exists():
        return records
    try:
        with open(gaps_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    records.append(json.loads(line))
    except Exception as e:
        sys.stderr.write(f"Warning: failed reading gaps {gaps_file}: {e}\n")
    return records


def summarize_dataset(
    blocks: List[Dict[str, Any]],
    arbs: List[Dict[str, Any]],
    gap_blocks_count: int,
    tail_threshold: float,
) -> Dict[str, Any]:
    """Computes comprehensive metrics over a given set of blocks and arbs."""
    covered_blocks = len(blocks)
    total_blocks_stream = covered_blocks + gap_blocks_count

    gap_share_pct = (
        round((gap_blocks_count / total_blocks_stream) * 100.0, 2)
        if total_blocks_stream > 0
        else 0.0
    )

    timestamps = [b["block_timestamp"] for b in blocks if b.get("block_timestamp", 0) > 0]
    if timestamps:
        duration_sec = max(timestamps) - min(timestamps)
    else:
        duration_sec = 0

    total_txs = sum(b.get("tx_count", 0) for b in blocks)
    total_arbs = len(arbs)

    priced_arbs = [a for a in arbs if a.get("arb_subclass") == "PRICED_ARB"]
    unpriced_arbs = [a for a in arbs if a.get("arb_subclass") == "UNPRICED_ARB"]
    priced_count = len(priced_arbs)
    unpriced_count = len(unpriced_arbs)

    priced_gross = [float(a["gross_profit_usd"]) for a in priced_arbs if a.get("gross_profit_usd") is not None]
    priced_gas = [float(a["gas_cost_usd"]) for a in priced_arbs if a.get("gas_cost_usd") is not None]
    priced_net = [float(a["net_profit_usd"]) for a in priced_arbs if a.get("net_profit_usd") is not None]
    priced_bribes = [float(a["bribe_ratio"]) for a in priced_arbs if a.get("bribe_ratio") is not None]

    gross_dist = calculate_quantiles(priced_gross)
    gas_dist = calculate_quantiles(priced_gas)
    net_dist = calculate_quantiles(priced_net)
    bribe_dist = calculate_quantiles(priced_bribes)

    is_degenerate = priced_count < 30
    if is_degenerate:
        for dist in (gross_dist, gas_dist, net_dist, bribe_dist):
            dist["status"] = "DEGENERATE"
            dist["reason"] = f"priced_arb_sample_{priced_count}_under_30"

    # Net profit without Top 5 transactions
    sorted_net = sorted(priced_net, reverse=True)
    net_without_top5 = round(sum(sorted_net[5:]), 6) if len(sorted_net) > 5 else 0.0

    # Trigger Breakdown
    trigger_breakdown: Dict[str, Dict[str, Any]] = {}
    for tier_key, tier_label in TRIGGER_TIERS:
        t_arbs = [a for a in arbs if classify_trigger_tier(a) == tier_key]
        p_net_sum = sum(
            float(a["net_profit_usd"]) for a in t_arbs
            if a.get("arb_subclass") == "PRICED_ARB" and a.get("net_profit_usd") is not None
        )
        share_pct = round((len(t_arbs) / total_arbs) * 100.0, 2) if total_arbs > 0 else 0.0
        trigger_breakdown[tier_key] = {
            "label": tier_label,
            "count": len(t_arbs),
            "share_pct": share_pct,
            "priced_net_profit_sum_usd": round(p_net_sum, 6),
        }

    # Builder Breakdown
    builder_counts: Counter[str] = Counter()
    builder_arbs: Counter[str] = Counter()
    builder_net_usd: Dict[str, float] = defaultdict(float)

    for b in blocks:
        bk = b.get("builder_key") or "UNKNOWN"
        builder_counts[bk] += 1

    for a in arbs:
        bk = a.get("builder_key") or "UNKNOWN"
        builder_arbs[bk] += 1
        if a.get("arb_subclass") == "PRICED_ARB" and a.get("net_profit_usd") is not None:
            builder_net_usd[bk] += float(a["net_profit_usd"])

    builder_stats: List[Dict[str, Any]] = []
    for bk, cnt in builder_counts.most_common():
        share = round((cnt / covered_blocks) * 100.0, 2) if covered_blocks > 0 else 0.0
        builder_stats.append({
            "builder_key": bk,
            "blocks_count": cnt,
            "blocks_share_pct": share,
            "arb_count": builder_arbs[bk],
            "priced_net_profit_sum_usd": round(builder_net_usd[bk], 6),
        })

    # tx.to concentration & HHI
    to_counter: Counter[str] = Counter()
    for a in arbs:
        to_addr = a.get("tx_to")
        if to_addr:
            to_counter[to_addr] += 1

    top10_to = []
    for to_addr, cnt in to_counter.most_common(10):
        share_pct = round((cnt / total_arbs) * 100.0, 2) if total_arbs > 0 else 0.0
        top10_to.append({
            "tx_to": to_addr,
            "count": cnt,
            "share_pct": share_pct,
        })

    hhi_to = compute_hhi([float(c) for c in to_counter.values()])

    # Tail events: single tx net profit >= tail_threshold
    tail_events = []
    for a in arbs:
        if a.get("arb_subclass") == "PRICED_ARB":
            net = float(a.get("net_profit_usd") or 0.0)
            if net >= tail_threshold:
                tail_events.append({
                    "block_number": a.get("block_number"),
                    "tx_hash": a.get("tx_hash"),
                    "net_profit_usd": round(net, 6),
                    "gross_profit_usd": round(float(a.get("gross_profit_usd") or 0.0), 6),
                    "gas_cost_usd": a.get("gas_cost_usd"),
                    "builder_key": a.get("builder_key"),
                    "trigger_type": a.get("trigger_type"),
                    "timestamp": a.get("block_timestamp"),
                })

    return {
        "covered_blocks": covered_blocks,
        "gap_blocks": gap_blocks_count,
        "total_blocks_stream": total_blocks_stream,
        "gap_share_pct": gap_share_pct,
        "duration_sec": duration_sec,
        "total_transactions": total_txs,
        "total_arbs": total_arbs,
        "priced_arbs_count": priced_count,
        "unpriced_arbs_count": unpriced_count,
        "gross_profit_dist": gross_dist,
        "gas_cost_dist": gas_dist,
        "net_profit_dist": net_dist,
        "bribe_ratio_dist": bribe_dist,
        "net_profit_without_top5_usd": net_without_top5,
        "trigger_breakdown": trigger_breakdown,
        "builder_stats": builder_stats,
        "top10_tx_to": top10_to,
        "tx_to_hhi": hhi_to,
        "tail_events_count": len(tail_events),
        "tail_events": tail_events,
    }


def generate_rollup_markdown(rollup_data: Dict[str, Any]) -> str:
    """Generates clean Markdown report strictly adhering to anti-fabrication standards."""
    full = rollup_data.get("full_period", {})
    hourly = rollup_data.get("hourly_breakdown", {})

    lines: List[str] = [
        "# BSC Streaming Census Rollup Report",
        "",
        f"- Generated At (UTC): `{rollup_data.get('generated_at_utc')}`",
        f"- Source Directory: `{rollup_data.get('source_dir')}`",
        f"- Tail Event Threshold: `${rollup_data.get('tail_threshold_usd'):.2f}`",
        "",
        "## 1. Full-Period Overall Metrics",
        "",
        "| Metric | Value |",
        "| :--- | :--- |",
        f"| Covered Blocks | {full.get('covered_blocks')} |",
        f"| Gap Blocks | {full.get('gap_blocks')} |",
        f"| Total Blocks in Stream | {full.get('total_blocks_stream')} |",
        f"| Gap Share | {full.get('gap_share_pct')}% |",
        f"| Total Transactions | {full.get('total_transactions')} |",
        f"| Total Arbitrage Events | {full.get('total_arbs')} |",
        f"| PRICED Arbitrages | {full.get('priced_arbs_count')} |",
        f"| UNPRICED Arbitrages | {full.get('unpriced_arbs_count')} |",
        "",
        "## 2. PRICED Arbitrage Profitability & Bribe Ratios",
        "",
        "| Metric | p10 | p50 (Median) | p90 | Max | Sum | Status |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    for label, key in [
        ("Gross Profit ($)", "gross_profit_dist"),
        ("Gas Cost ($)", "gas_cost_dist"),
        ("Net Profit ($)", "net_profit_dist"),
        ("Bribe Ratio", "bribe_ratio_dist"),
    ]:
        d = full.get(key, {})
        p10 = f"{d.get('p10'):.6f}" if d.get("p10") is not None else "N/A"
        p50 = f"{d.get('p50'):.6f}" if d.get("p50") is not None else "N/A"
        p90 = f"{d.get('p90'):.6f}" if d.get("p90") is not None else "N/A"
        mx = f"{d.get('max'):.6f}" if d.get("max") is not None else "N/A"
        sm = f"{d.get('sum'):.6f}" if d.get("sum") is not None else "N/A"
        st = d.get("status", "OK")
        if st == "DEGENERATE":
            st = f"DEGENERATE ({d.get('reason')})"
        lines.append(f"| {label} | {p10} | {p50} | {p90} | {mx} | {sm} | {st} |")

    lines.extend([
        "",
        f"- Net Profit (Excluding Top 5 Outliers): `${full.get('net_profit_without_top5_usd'):.6f}`",
        "",
        "## 3. Trigger Relationships Distribution",
        "",
        "| Trigger Tier | Description | Count | Share (%) | PRICED Net Profit ($) |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ])

    for t_key, t_info in full.get("trigger_breakdown", {}).items():
        lines.append(
            f"| `{t_key}` | {t_info.get('label')} | {t_info.get('count')} | {t_info.get('share_pct')}% | ${t_info.get('priced_net_profit_sum_usd'):.6f} |"
        )

    lines.extend([
        "",
        "## 4. Builder Concentration & Grouping",
        "",
        "| Builder Key (Last Non-System Tx From) | Blocks | Blocks Share (%) | Arbs | PRICED Net Profit ($) |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ])

    for b_item in full.get("builder_stats", [])[:15]:
        lines.append(
            f"| `{b_item.get('builder_key')}` | {b_item.get('blocks_count')} | {b_item.get('blocks_share_pct')}% | {b_item.get('arb_count')} | ${b_item.get('priced_net_profit_sum_usd'):.6f} |"
        )

    lines.extend([
        "",
        "## 5. Contract (tx.to) Concentration & HHI",
        "",
        f"- Overall tx.to HHI: `{full.get('tx_to_hhi')}`",
        "",
        "| Rank | Contract (tx.to) | Count | Share (%) |",
        "| :--- | :--- | :--- | :--- |",
    ])

    for idx, to_item in enumerate(full.get("top10_tx_to", []), start=1):
        lines.append(
            f"| {idx} | `{to_item.get('tx_to')}` | {to_item.get('count')} | {to_item.get('share_pct')}% |"
        )

    lines.extend([
        "",
        "## 6. Tail Events (Net Profit >= Threshold)",
        "",
        f"Total Tail Events: {full.get('tail_events_count')}",
        "",
        "| Block Number | Tx Hash | Net Profit ($) | Gross ($) | Gas ($) | Builder Key | Trigger Type |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ])

    for te in full.get("tail_events", []):
        gas_s = f"${te.get('gas_cost_usd'):.6f}" if te.get("gas_cost_usd") is not None else "N/A"
        lines.append(
            f"| {te.get('block_number')} | `{te.get('tx_hash')}` | ${te.get('net_profit_usd'):.6f} | ${te.get('gross_profit_usd'):.6f} | {gas_s} | `{te.get('builder_key')}` | `{te.get('trigger_type')}` |"
        )

    lines.extend([
        "",
        "## 7. Hourly Breakdown",
        "",
        "| Hour (UTC) | Blocks | Arbs | PRICED | Net Profit Sum ($) | Gaps |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ])

    for hr_key, hr_data in sorted(hourly.items()):
        net_sum = hr_data.get("net_profit_dist", {}).get("sum", 0.0)
        lines.append(
            f"| `{hr_key}` | {hr_data.get('covered_blocks')} | {hr_data.get('total_arbs')} | {hr_data.get('priced_arbs_count')} | ${net_sum:.4f} | {hr_data.get('gap_blocks')} |"
        )

    lines.append("")
    return "\n".join(lines)


def run_rollup(
    dir_path: Path,
    out_json_path: Optional[Path] = None,
    out_md_path: Optional[Path] = None,
    tail_threshold: float = 1.0,
) -> Tuple[Dict[str, Any], str]:
    blocks_dir = dir_path / "blocks"
    arbs_dir = dir_path / "arbs"
    gaps_file = dir_path / "gaps.jsonl"

    all_blocks = load_jsonl_files(blocks_dir, "blocks_*.jsonl*")
    all_arbs = load_jsonl_files(arbs_dir, "arbs_*.jsonl*")
    all_gaps = load_gaps(gaps_file)

    total_gap_count = sum(g.get("count", 0) for g in all_gaps)

    # Full period summary
    full_summary = summarize_dataset(
        blocks=all_blocks,
        arbs=all_arbs,
        gap_blocks_count=total_gap_count,
        tail_threshold=tail_threshold,
    )

    # Group by UTC hour
    hourly_blocks: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    hourly_arbs: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for b in all_blocks:
        ts = b.get("block_timestamp", 0)
        hr_key = format_utc_hour(ts)
        hourly_blocks[hr_key].append(b)

    for a in all_arbs:
        ts = a.get("block_timestamp", 0)
        hr_key = format_utc_hour(ts)
        hourly_arbs[hr_key].append(a)

    all_hours = sorted(set(hourly_blocks.keys()) | set(hourly_arbs.keys()))
    hourly_summaries: Dict[str, Any] = {}

    for hr in all_hours:
        hr_b = hourly_blocks.get(hr, [])
        hr_a = hourly_arbs.get(hr, [])
        hourly_summaries[hr] = summarize_dataset(
            blocks=hr_b,
            arbs=hr_a,
            gap_blocks_count=0,  # gaps are tracked at stream level
            tail_threshold=tail_threshold,
        )

    rollup_data: Dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_dir": str(dir_path),
        "tail_threshold_usd": tail_threshold,
        "full_period": full_summary,
        "hourly_breakdown": hourly_summaries,
    }

    report_md = generate_rollup_markdown(rollup_data)

    if out_json_path:
        out_json_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_json_path, "w", encoding="utf-8") as f:
            json.dump(rollup_data, f, indent=2)

    if out_md_path:
        out_md_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_md_path, "w", encoding="utf-8") as f:
            f.write(report_md)

    return rollup_data, report_md


def main():
    parser = argparse.ArgumentParser(description="BSC Census Rollup Tool")
    parser.add_argument(
        "--dir",
        type=str,
        required=True,
        help="Path to census follow output directory",
    )
    parser.add_argument(
        "--out-json",
        type=str,
        default=None,
        help="Path to output rollup.json (defaults to DIR/rollup.json)",
    )
    parser.add_argument(
        "--out-md",
        type=str,
        default=None,
        help="Path to output rollup.md (defaults to DIR/rollup.md)",
    )
    parser.add_argument(
        "--tail-threshold",
        type=float,
        default=1.0,
        help="Net profit USD threshold for tail events (default: 1.0)",
    )

    args = parser.parse_args()
    dir_path = Path(args.dir).resolve()
    out_json = Path(args.out_json).resolve() if args.out_json else dir_path / "rollup.json"
    out_md = Path(args.out_md).resolve() if args.out_md else dir_path / "rollup.md"

    run_rollup(
        dir_path=dir_path,
        out_json_path=out_json,
        out_md_path=out_md,
        tail_threshold=args.tail_threshold,
    )
    print(f"[ROLLUP] Generated {out_json}")
    print(f"[ROLLUP] Generated {out_md}")


if __name__ == "__main__":
    main()
