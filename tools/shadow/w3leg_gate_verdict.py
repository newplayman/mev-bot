#!/usr/bin/env python3
"""
tools/shadow/w3leg_gate_verdict.py -- T010W-A4 / T018 统计口径与分母资格独立裁决器

三大反粉饰铁律：
1. 严禁预先写死结论性语句。所有结论句必须由判据变量动态组装，数据翻转结论自动翻转；结论为负是预期且完全可接受的客观结果，绝不粉饰。
2. 严禁用形容词替代计算。任何比较必须附带确切数值与绝对/相对差值（Delta）；无法计算时显式注明原因。
3. 判据退化显式报告并隔离。当有效分母接近 0 或样本量 n < 30 时，显式标记 DEGENERATE 并排除出总裁决。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEGENERATE_SAMPLE_THRESHOLD = 30


@dataclass
class GateVerdictInput:
    total_records: int = 0
    duration_s: float = 0.0
    rejected_unknown_tax: int = 0
    rejected_unknown_gas: int = 0
    rejected_reorg_fork: int = 0
    rejected_insufficient_ticks: int = 0
    rejected_inconsistent_hash: int = 0
    rejected_other: int = 0
    eligible_count: int = 0
    simulated_fills: int = 0
    total_simulated_gross_profit: int = 0
    phase_timing_samples_us: List[int] = field(default_factory=list)


def evaluate_gate_records(records: List[Dict[str, Any]], duration_s: float) -> Dict[str, Any]:
    """
    根据 T010W-A4 / T018 口径，对三腿候选记录进行分母资格清洗与指标计算
    """
    inp = GateVerdictInput(total_records=len(records), duration_s=duration_s)

    for rec in records:
        eligibility = rec.get("eligibility", {})
        is_eligible = eligibility.get("is_eligible", False)
        status_code = eligibility.get("status_code", "UNKNOWN")

        # 检查是否包含合格时间字段
        timing = rec.get("timing_ns", {})
        if timing and "t_ws_receive_ns" in timing and "t_candidate_emit_ns" in timing:
            t_diff_us = (timing["t_candidate_emit_ns"] - timing["t_ws_receive_ns"]) // 1000
            if t_diff_us >= 0:
                inp.phase_timing_samples_us.append(t_diff_us)

        if not is_eligible:
            if status_code == "UNKNOWN_FEE_OR_TAX":
                inp.rejected_unknown_tax += 1
            elif status_code == "UNKNOWN_GAS":
                inp.rejected_unknown_gas += 1
            elif status_code == "REORG_OR_FORK":
                inp.rejected_reorg_fork += 1
            elif status_code == "INSUFFICIENT_TICKS":
                inp.rejected_insufficient_ticks += 1
            elif status_code == "INCONSISTENT_BLOCK_HASH":
                inp.rejected_inconsistent_hash += 1
            else:
                inp.rejected_other += 1
            continue

        # 合格分母
        inp.eligible_count += 1

        # 检查 qb+1 终态模拟成交情况
        qb1 = rec.get("qb1_outcome")
        if qb1 and qb1.get("simulated_fill_result") == "WIN":
            inp.simulated_fills += 1
            try:
                gross_val = int(qb1.get("gross_profit", "0"))
                inp.total_simulated_gross_profit += gross_val
            except Exception:
                pass

    return build_verdict_report(inp)


def build_verdict_report(inp: GateVerdictInput) -> Dict[str, Any]:
    """
    构建符合三大铁律的结构化裁决结果，动态组装所有文字描述
    """
    report: Dict[str, Any] = {
        "raw_counts": {
            "total_records": inp.total_records,
            "duration_s": inp.duration_s,
            "rejected_unknown_tax": inp.rejected_unknown_tax,
            "rejected_unknown_gas": inp.rejected_unknown_gas,
            "rejected_reorg_fork": inp.rejected_reorg_fork,
            "rejected_insufficient_ticks": inp.rejected_insufficient_ticks,
            "rejected_inconsistent_hash": inp.rejected_inconsistent_hash,
            "rejected_other": inp.rejected_other,
            "eligible_count": inp.eligible_count,
            "simulated_fills": inp.simulated_fills,
            "total_simulated_gross_profit": inp.total_simulated_gross_profit,
        },
        "degeneracy": {},
        "metrics": {},
        "verdict_sentences": [],
    }

    # 1. 判据退化检测
    is_time_degenerate = inp.duration_s <= 0.0
    is_denominator_degenerate = inp.eligible_count < DEGENERATE_SAMPLE_THRESHOLD
    is_zero_denominator = inp.eligible_count == 0

    report["degeneracy"] = {
        "is_time_degenerate": is_time_degenerate,
        "is_denominator_degenerate": is_denominator_degenerate,
        "is_zero_denominator": is_zero_denominator,
        "sample_threshold": DEGENERATE_SAMPLE_THRESHOLD,
    }

    # 2. 速率计算 (candidates/h)
    if is_time_degenerate:
        candidates_per_hour = None
        rate_sentence = f"运行时间异常退化（DEGENERATE）：实测 duration_s={inp.duration_s} <= 0，无法计算每小时候选速率。"
    else:
        hours = inp.duration_s / 3600.0
        candidates_per_hour = inp.eligible_count / hours
        rate_sentence = (
            f"有效候选生成速率：在实测运行 {inp.duration_s:.2f} 秒（{hours:.4f} 小时）内，"
            f"产出有效候选 {inp.eligible_count} 笔，折合速率为 {candidates_per_hour:.2f} candidates/h。"
        )
    report["metrics"]["candidates_per_hour"] = candidates_per_hour
    report["verdict_sentences"].append(rate_sentence)

    # 3. 成交率计算 (fill_rate)
    if is_zero_denominator:
        fill_rate = None
        fill_sentence = (
            f"成交率分母退化（DEGENERATE）：合格候选分母为 0（因剔除 "
            f"税率未知={inp.rejected_unknown_tax}、gas未知={inp.rejected_unknown_gas}、"
            f"分叉孤块={inp.rejected_reorg_fork}、ticks不足={inp.rejected_insufficient_ticks}、"
            f"跨hash={inp.rejected_inconsistent_hash}），无法计算 qb+1 终态模拟成交率。"
        )
    elif is_denominator_degenerate:
        fill_rate = inp.simulated_fills / inp.eligible_count
        delta_to_target = fill_rate - 0.20  # 假设基准比较线 20%
        comparison_str = "高于基准" if delta_to_target >= 0 else "低于基准"
        fill_sentence = (
            f"样本量不足退化（DEGENERATE）：合格样本数 n={inp.eligible_count} < 统计阈值 {DEGENERATE_SAMPLE_THRESHOLD}。"
            f"样本内模拟成交 {inp.simulated_fills} 笔，成交比率计算值为 {fill_rate * 100:.2f}% "
            f"（{comparison_str} 20.00% 差值 {abs(delta_to_target) * 100:+.2f}%），"
            f"按纪律标记 DEGENERATE 并排除出总判。"
        )
    else:
        fill_rate = inp.simulated_fills / inp.eligible_count
        delta_to_target = fill_rate - 0.20
        comparison_str = "达到或超过" if delta_to_target >= 0 else "低于"
        fill_sentence = (
            f"qb+1 终态模拟成交率：合格分母 n={inp.eligible_count}，模拟成交 {inp.simulated_fills} 笔，"
            f"实测成交率为 {fill_rate * 100:.2f}%，较基准 20.00% {comparison_str} 差值 {abs(delta_to_target) * 100:+.2f}%。"
        )
    report["metrics"]["simulated_fill_rate"] = fill_rate
    report["verdict_sentences"].append(fill_sentence)

    # 4. 毛利速率计算 (gross/h)
    if is_time_degenerate:
        gross_per_hour = None
        gross_sentence = f"毛利统计退化（DEGENERATE）：实测 duration_s={inp.duration_s} <= 0，无法计算每小时毛利。"
    else:
        hours = inp.duration_s / 3600.0
        gross_per_hour = inp.total_simulated_gross_profit / hours
        gross_sentence = (
            f"qb+1 模拟每小时总毛利：累计模拟成交毛利为 {inp.total_simulated_gross_profit} wei，"
            f"折合速率为 {gross_per_hour:.2f} wei/h（注意：此为基于本地终态重算的模拟值，绝非对手链上实际获利）。"
        )
    report["metrics"]["simulated_gross_per_hour"] = gross_per_hour
    report["verdict_sentences"].append(gross_sentence)

    # 5. 时延分布统计
    if inp.phase_timing_samples_us:
        sorted_samples = sorted(inp.phase_timing_samples_us)
        n = len(sorted_samples)
        p50 = sorted_samples[int(n * 0.50)]
        p99 = sorted_samples[min(int(n * 0.99), n - 1)]
        min_v = sorted_samples[0]
        max_v = sorted_samples[-1]
        report["metrics"]["latency_us"] = {
            "p50": p50,
            "p99": p99,
            "min": min_v,
            "max": max_v,
            "sample_count": n,
        }
        timing_sentence = (
            f"端到端处理耗时（WS接收至候选发出）：采样数 n={n}，"
            f"p50={p50} us，p99={p99} us，min={min_v} us，max={max_v} us。"
        )
        report["verdict_sentences"].append(timing_sentence)

    return report


def render_markdown_summary(report: Dict[str, Any]) -> str:
    """渲染无形容词替代计算、附带差值与退化说明的 Markdown 报告"""
    lines = [
        "## T010W-A4 数据闸门分母清洗与指标独立裁决",
        "",
        "### 1. 样本分布与分母清洗守恒",
        "",
        "| 分类项 | 数量 (Count) | 占比 (Ratio) | 排除/纳入状态 |",
        "| :--- | :--- | :--- | :--- |",
    ]
    raw = report["raw_counts"]
    total = max(1, raw["total_records"])

    items = [
        ("未知转移税 (UNKNOWN_FEE_OR_TAX)", raw["rejected_unknown_tax"], "EXCLUDED"),
        ("未知Gas成本 (UNKNOWN_GAS)", raw["rejected_unknown_gas"], "EXCLUDED"),
        ("分叉孤块重组 (REORG_OR_FORK)", raw["rejected_reorg_fork"], "EXCLUDED"),
        ("Tick覆盖不足 (INSUFFICIENT_TICKS)", raw["rejected_insufficient_ticks"], "EXCLUDED"),
        ("三池跨Hash混用 (INCONSISTENT_BLOCK_HASH)", raw["rejected_inconsistent_hash"], "EXCLUDED"),
        ("其他原因排除 (OTHER)", raw["rejected_other"], "EXCLUDED"),
        ("合格有效分母 (ELIGIBLE_DENOMINATOR)", raw["eligible_count"], "INCLUDED"),
    ]

    for label, count, st in items:
        pct = (count / total) * 100.0
        lines.append(f"| {label} | {count} | {pct:.2f}% | **{st}** |")

    lines.extend([
        f"| **总处理候选记录数** | **{raw['total_records']}** | 100.00% | - |",
        "",
        "### 2. 宏观指标与退化状态",
        "",
    ])

    for sentence in report["verdict_sentences"]:
        lines.append(f"- {sentence}")

    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="T010W-A4 / T018 Gate Verdict Evaluator")
    parser.add_argument("--input", "-i", type=str, required=True, help="Path to candidates jsonl file")
    parser.add_argument("--duration", "-d", type=float, default=1800.0, help="Observation duration in seconds")
    parser.add_argument("--out", "-o", type=str, default="", help="Optional output json file")
    args = parser.parse_args()

    in_path = Path(args.input)
    if not in_path.exists():
        print(f"Error: input file {in_path} does not exist", file=sys.stderr)
        sys.exit(1)

    records = []
    with open(in_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))

    rep = evaluate_gate_records(records, args.duration)
    md = render_markdown_summary(rep)
    print(md)

    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        with open(out_p, "w", encoding="utf-8") as f:
            json.dump(rep, f, indent=2, ensure_ascii=False)
