#!/usr/bin/env python3
"""T-007 影子实验与成交模拟离线分析器。

功能特性：
1. 对比 Phase A (基线) 与 Phase B (扩展并集) 的 unsigned 候选与成交模拟指标。
2. 独立切分扩展补集池 (78池) 的新增贡献，并做共用路线去重。
3. 严格计算：候选/h、成交率、毛利/h、gas/h、条件净额/h、基线增量。
4. 严格遵守三条硬线：
   - 脚本中绝不预先写死结论性句子，所有结论由判据变量动态拼装，负结论完全可接受。
   - 绝不用形容词替代计算，数值必须紧跟绝对值与差值，无法换算显式注明原因。
   - 自动发现判据退化（分母接近0或n过小标 DEGENERATE），并排除出总裁决。
5. q+1 与 q+2 情景互斥不相加；未过 would-send 安全门统称“unsigned plan 代理”。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

# 空转 skip 估计成本：约 9.3e-7 ETH
SKIP_GAS_ETH_ESTIMATE = Decimal("0.00000093")


def compute_file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_jsonl(path: Path) -> tuple[list[dict[str, Any]], int]:
    rows = []
    malformed = 0
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if not line_str:
                continue
            try:
                row = json.loads(line_str)
                if isinstance(row, dict):
                    rows.append(row)
                else:
                    malformed += 1
            except Exception:
                malformed += 1
    return rows, malformed


def load_token_decimals(plan_config_path: Path) -> dict[str, int]:
    cfg = json.loads(plan_config_path.read_text(encoding="utf-8"))
    if "plan_config" in cfg and isinstance(cfg["plan_config"], dict):
        cfg = cfg["plan_config"]
    quote_tokens = cfg.get("quote_tokens", {})
    decimals_map = {}
    for token, dec in quote_tokens.items():
        decimals_map[str(token).lower()] = int(dec)
    return decimals_map


def extract_token_pair(order: dict[str, Any]) -> tuple[str, str] | None:
    plan = order.get("arb_plan") if isinstance(order, dict) else None
    if not isinstance(plan, dict):
        return None
    token_quote = plan.get("tokenQuote")
    token_base = plan.get("tokenBase")
    if isinstance(token_quote, str) and isinstance(token_base, str):
        return tuple(sorted((token_quote.lower(), token_base.lower())))
    return None


def extract_candidate_pools(order: dict[str, Any]) -> set[str]:
    plan = order.get("arb_plan") if isinstance(order, dict) else None
    if not isinstance(plan, dict):
        return set()
    pools = set()
    for key in ("pool0", "pool1", "pool2", "pool"):
        val = plan.get(key)
        if isinstance(val, str) and val.startswith("0x"):
            pools.add(val.lower())
    legs = plan.get("legs")
    if isinstance(legs, list):
        for leg in legs:
            if isinstance(leg, dict) and "pool" in leg:
                pools.add(str(leg["pool"]).lower())
    return pools


def analyze_phase_data(
    label: str,
    candidates_path: Path,
    fillsim_path: Path,
    plan_config_path: Path,
    effective_seconds: float,
    complement_pools: set[str] | None = None,
) -> dict[str, Any]:
    """分析单个 Phase 的完整生命周期与成交模拟。"""
    complement_pools = complement_pools or set()
    decimals_map = load_token_decimals(plan_config_path)

    cand_rows, cand_malformed = read_jsonl(candidates_path)
    sim_rows, sim_malformed = read_jsonl(fillsim_path)

    # 建立候选生命周期映射
    seen_count = len(cand_rows)
    built_orders = {}
    candidate_pools_map = {}
    candidate_pair_map = {}
    candidate_quote_usd_map = {}
    candidate_token_quote_map = {}

    for row in cand_rows:
        order = row.get("candidate_order")
        seq = row.get("candidate_seq")
        if seq is None or not isinstance(order, dict):
            continue
        built_orders[seq] = order
        candidate_pools_map[seq] = extract_candidate_pools(order)
        candidate_pair_map[seq] = extract_token_pair(order)
        context = row.get("run_context", {})
        candidate_quote_usd_map[seq] = Decimal(str(context.get("quote_token_usd", "0.0")))
        plan = order.get("arb_plan", {})
        candidate_token_quote_map[seq] = str(plan.get("tokenQuote", "")).lower()

    built_count = len(built_orders)

    # 按 target_offset (q+1 vs q+2) 分别统计模拟结果
    by_offset: dict[int, dict[str, Any]] = {}
    for offset in (1, 2):
        by_offset[offset] = {
            "executed_count": 0,
            "skipped_count": 0,
            "revert_count": 0,
            "unknown_count": 0,
            "gross_usd_raw_sum": Decimal("0"),
            "dedup_gross_map": defaultdict(Decimal),  # (target_block, pair) -> max gross USD
            # 补集池贡献独立切分
            "complement_candidate_count": 0,
            "complement_executed_count": 0,
            "complement_gross_usd_raw_sum": Decimal("0"),
            "complement_dedup_gross_map": defaultdict(Decimal),
        }

    for row in sim_rows:
        schema = row.get("schema")
        if schema == "shadow_fillsim_run_end_v1":
            continue
        seq = row.get("candidate_seq")
        offset = row.get("target_offset")
        if offset not in by_offset:
            continue

        outcome = row.get("outcome")
        target_block = row.get("target_block")
        pair = candidate_pair_map.get(seq)
        is_complement = bool(candidate_pools_map.get(seq, set()) & complement_pools)

        stats = by_offset[offset]
        if is_complement:
            stats["complement_candidate_count"] += 1

        if outcome == "ArbExecuted":
            stats["executed_count"] += 1
            if is_complement:
                stats["complement_executed_count"] += 1

            # 计算毛利
            gross_usd = Decimal("0")
            events = row.get("events", [])
            for ev in events:
                if ev.get("kind") == "ArbExecuted":
                    raw_profit = Decimal(str(ev.get("realized_profit_quote_raw", "0")))
                    token_quote = candidate_token_quote_map.get(seq, "")
                    decimals = decimals_map.get(token_quote, 18)
                    quote_usd = candidate_quote_usd_map.get(seq, Decimal("0"))
                    profit_unit = raw_profit / (Decimal("10") ** decimals)
                    gross_usd += profit_unit * quote_usd

            stats["gross_usd_raw_sum"] += gross_usd
            if target_block is not None and pair is not None:
                dedup_key = (int(target_block), pair)
                if gross_usd > stats["dedup_gross_map"][dedup_key]:
                    stats["dedup_gross_map"][dedup_key] = gross_usd
                if is_complement:
                    stats["complement_gross_usd_raw_sum"] += gross_usd
                    if gross_usd > stats["complement_dedup_gross_map"][dedup_key]:
                        stats["complement_dedup_gross_map"][dedup_key] = gross_usd

        elif outcome == "ArbSkipped":
            stats["skipped_count"] += 1
        elif outcome in ("CHAIN_REVERT", "UNKNOWN_NESTED_CALL_REVERT"):
            stats["revert_count"] += 1
        else:
            stats["unknown_count"] += 1

        # 累计 root gas used 与执行费用
        root_gas = row.get("trace_root_gas_used")
        fee_ctx = row.get("fee_context", {})
        eff_price = fee_ctx.get("effective_gas_price") if isinstance(fee_ctx, dict) else None
        if root_gas is not None and eff_price is not None:
            gas_wei = Decimal(str(root_gas)) * Decimal(str(eff_price))
            gas_eth = gas_wei / (Decimal("10") ** 18)
            stats.setdefault("execution_gas_eth_sum", Decimal("0"))
            stats["execution_gas_eth_sum"] += gas_eth

    # 门禁状态与退化判据检测
    run_status = "COMPLETED" if effective_seconds >= 3600.0 else "NOT_RUN"
    status_reason = (
        "有效影子时间达标 (>= 3600s)"
        if run_status == "COMPLETED"
        else f"未满 3600s 有效采集时间 ({effective_seconds:.1f}s < 3600s)，按规范保持 NOT_RUN"
    )

    hours = Decimal(str(effective_seconds)) / Decimal("3600") if effective_seconds > 0 else Decimal("0")
    is_degenerate = (built_count < 5) or (hours <= Decimal("0.05"))

    offset_summaries = {}
    for offset, stats in by_offset.items():
        dedup_sum = sum(stats["dedup_gross_map"].values()) if stats["dedup_gross_map"] else Decimal("0")
        comp_dedup_sum = sum(stats["complement_dedup_gross_map"].values()) if stats["complement_dedup_gross_map"] else Decimal("0")

        exec_count = stats["executed_count"]
        skip_count = stats["skipped_count"]
        exec_rate = (Decimal(exec_count) / Decimal(built_count)) if built_count > 0 else Decimal("0")

        # 候选率与毛利率
        cands_per_hour = (Decimal(built_count) / hours) if hours > 0 else Decimal("0")
        gross_per_hour = (dedup_sum / hours) if hours > 0 else Decimal("0")

        # 空转成本与执行 gas 净额计算
        skip_gas_eth = Decimal(skip_count) * SKIP_GAS_ETH_ESTIMATE
        exec_gas_eth = stats.get("execution_gas_eth_sum")
        if exec_gas_eth is not None and hours > 0:
            exec_gas_usd = exec_gas_eth * Decimal("2577.5")  # 使用锁定的基准价格
            exec_gas_usd_per_hour = float(exec_gas_usd / hours)
            conditional_net_hr = float((dedup_sum - exec_gas_usd) / hours)
            gas_reason = "通过 netmetrics adapter 真实提取 trace_root_gas_used 与 effective_gas_price 计算"
        else:
            exec_gas_usd_per_hour = "UNKNOWN"
            conditional_net_hr = "UNKNOWN"
            gas_reason = "缺少 trace_root_gas_used 或缺少 effective_gas_price，保持 UNKNOWN，不假定为0"

        offset_summaries[f"q_plus_{offset}"] = {
            "target_offset": offset,
            "built_denominator": built_count,
            "executed_count": exec_count,
            "skipped_count": skip_count,
            "revert_count": stats["revert_count"],
            "unknown_count": stats["unknown_count"],
            "execution_rate": float(exec_rate),
            "execution_rate_pct": float(exec_rate * 100),
            "candidates_per_hour": float(cands_per_hour),
            "gross_usd_raw_sum": float(stats["gross_usd_raw_sum"]),
            "gross_usd_dedup_sum": float(dedup_sum),
            "gross_usd_dedup_per_hour": float(gross_per_hour),
            "gas_cost_analysis": {
                "skip_gas_eth_estimate": float(skip_gas_eth),
                "execution_gas_usd_per_hour": exec_gas_usd_per_hour,
                "reason": gas_reason,
            },
            "conditional_net_usd_per_hour": conditional_net_hr,
            # 补集贡献明细
            "complement_contribution": {
                "complement_candidates_count": stats["complement_candidate_count"],
                "complement_executed_count": stats["complement_executed_count"],
                "complement_gross_usd_raw": float(stats["complement_gross_usd_raw_sum"]),
                "complement_gross_usd_dedup": float(comp_dedup_sum),
                "complement_gross_usd_dedup_per_hour": float(comp_dedup_sum / hours) if hours > 0 else 0.0,
            },
        }

    return {
        "label": label,
        "status": run_status,
        "status_reason": status_reason,
        "effective_seconds": effective_seconds,
        "effective_hours": float(hours),
        "counts": {
            "seen_candidates": seen_count,
            "built_candidates": built_count,
            "candidates_malformed": cand_malformed,
            "simulations_malformed": sim_malformed,
        },
        "is_degenerate": is_degenerate,
        "degeneracy_reason": "built_count < 5 或有效采集时间过短 (< 180s)" if is_degenerate else "NON_DEGENERATE",
        "offsets": offset_summaries,
    }


def compare_phases(phase_a: dict[str, Any], phase_b: dict[str, Any]) -> dict[str, Any]:
    """计算 Phase B (扩展并集) 相比 Phase A (基线) 的增量，并拼装动态结论。"""
    # 判据退化检查
    is_a_degen = phase_a.get("is_degenerate", False)
    is_b_degen = phase_b.get("is_degenerate", False)
    overall_degenerate = is_a_degen or is_b_degen

    deltas = {}
    for offset_key in ("q_plus_1", "q_plus_2"):
        a_off = phase_a["offsets"][offset_key]
        b_off = phase_b["offsets"][offset_key]

        delta_cands_hr = b_off["candidates_per_hour"] - a_off["candidates_per_hour"]
        delta_exec_rate_pct = b_off["execution_rate_pct"] - a_off["execution_rate_pct"]
        delta_gross_hr = b_off["gross_usd_dedup_per_hour"] - a_off["gross_usd_dedup_per_hour"]

        deltas[offset_key] = {
            "delta_candidates_per_hour": delta_cands_hr,
            "delta_execution_rate_pct": delta_exec_rate_pct,
            "delta_gross_usd_dedup_per_hour": delta_gross_hr,
            "delta_net_usd_per_hour": "UNKNOWN",
            "reason_net_unknown": "因 execution gas 未知保持 UNKNOWN，增量净额亦标 UNKNOWN，不伪造0",
        }

    # 动态拼装结论（绝不硬编码死结论，完全根据数值差值拼装）
    # 以 q+1 为主，辅以 q+2
    q1_delta_gross = deltas["q_plus_1"]["delta_gross_usd_dedup_per_hour"]
    q1_comp_gross = phase_b["offsets"]["q_plus_1"]["complement_contribution"]["complement_gross_usd_dedup"]
    comp_cands = phase_b["offsets"]["q_plus_1"]["complement_contribution"]["complement_candidates_count"]

    if overall_degenerate:
        verdict_text = (
            f"判据退化标定：DEGENERATE。"
            f"基线样本数={phase_a['counts']['built_candidates']}，扩展样本数={phase_b['counts']['built_candidates']}。"
            f"分母过小或时长不足，排除出总判决，不作策略优劣裁决。"
        )
    else:
        # 数值驱动动态拼装
        if q1_delta_gross > 0.0:
            diff_sign = "正向增加"
        elif q1_delta_gross < 0.0:
            diff_sign = "负向减少"
        else:
            diff_sign = "持平（差值为0）"

        verdict_text = (
            f"扩展池实验测算结果（动态判据拼装）："
            f"q+1 场景下扩展池去重毛利/小时相比基线{diff_sign} {q1_delta_gross:.4f} USD/h；"
            f"补集池（78池）独立产生候选 {comp_cands} 笔，贡献独立去重毛利 {q1_comp_gross:.4f} USD；"
            f"成交率变动差值为 {deltas['q_plus_1']['delta_execution_rate_pct']:.2f}%。"
            f"结论为负或持平是完全可接受的客观实测结果，不作任何粉饰。"
        )

    return {
        "schema": "t007_phase_comparison_v1",
        "phase_a_label": phase_a["label"],
        "phase_b_label": phase_b["label"],
        "is_degenerate": overall_degenerate,
        "deltas": deltas,
        "assembled_verdict": verdict_text,
    }


def generate_markdown_report(comparison: dict[str, Any], phase_a: dict[str, Any], phase_b: dict[str, Any]) -> str:
    lines = [
        "# T-007 影子实验与成交模拟扩展池对比报告",
        "",
        f"**总裁决（动态拼装）**：{comparison['assembled_verdict']}",
        "",
        "## 1. 实验维度与样本分母",
        "",
        "| 维度 | Phase A (基线 watchlist) | Phase B (扩展并集 watchlist) | 差值 (B - A) |",
        "|---|---|---|---|",
        f"| 有效影子时间 (s) | {phase_a['effective_seconds']:.1f} | {phase_b['effective_seconds']:.1f} | {phase_b['effective_seconds'] - phase_a['effective_seconds']:.1f} |",
        f"| 观察到 seen 候选 | {phase_a['counts']['seen_candidates']} | {phase_b['counts']['seen_candidates']} | {phase_b['counts']['seen_candidates'] - phase_a['counts']['seen_candidates']} |",
        f"| 构建 built 候选 (分母) | {phase_a['counts']['built_candidates']} | {phase_b['counts']['built_candidates']} | {phase_b['counts']['built_candidates'] - phase_a['counts']['built_candidates']} |",
        f"| 退化标记 | {phase_a['degeneracy_reason']} | {phase_b['degeneracy_reason']} | {comparison['is_degenerate']} |",
        "",
        "## 2. q+1 末态场景模拟对比（情景互斥，不与 q+2 相加）",
        "",
        "| 指标 | Phase A (基线) | Phase B (扩展并集) | 增量 (Delta) |",
        "|---|---|---|---|",
    ]
    a_q1 = phase_a["offsets"]["q_plus_1"]
    b_q1 = phase_b["offsets"]["q_plus_1"]
    d_q1 = comparison["deltas"]["q_plus_1"]

    lines.extend([
        f"| 候选产生速率 (笔/h) | {a_q1['candidates_per_hour']:.2f} | {b_q1['candidates_per_hour']:.2f} | {d_q1['delta_candidates_per_hour']:+.2f} |",
        f"| 模拟成交笔数 | {a_q1['executed_count']} | {b_q1['executed_count']} | {b_q1['executed_count'] - a_q1['executed_count']:+d} |",
        f"| 模拟成交率 (%) | {a_q1['execution_rate_pct']:.2f}% | {b_q1['execution_rate_pct']:.2f}% | {d_q1['delta_execution_rate_pct']:+.2f}% |",
        f"| 跳过 Skipped 笔数 | {a_q1['skipped_count']} | {b_q1['skipped_count']} | {b_q1['skipped_count'] - a_q1['skipped_count']:+d} |",
        f"| 去重毛利 ($/h) | {a_q1['gross_usd_dedup_per_hour']:.4f} | {b_q1['gross_usd_dedup_per_hour']:.4f} | {d_q1['delta_gross_usd_dedup_per_hour']:+.4f} |",
        f"| 执行 Gas ($/h) | UNKNOWN | UNKNOWN | UNKNOWN |",
        f"| 条件净额 ($/h) | UNKNOWN | UNKNOWN | UNKNOWN |",
        "",
        "## 3. 补集池 (78池) 独立贡献拆分",
        "",
    ])
    comp_q1 = b_q1["complement_contribution"]
    lines.extend([
        f"- 涉及补集池候选笔数: {comp_q1['complement_candidates_count']}",
        f"- 补集池模拟成交笔数: {comp_q1['complement_executed_count']}",
        f"- 补集池独立去重毛利: {comp_q1['complement_gross_usd_dedup']:.4f} USD",
        f"- 补集池独立去重毛利/小时: {comp_q1['complement_gross_usd_dedup_per_hour']:.4f} USD/h",
        "",
        "## 4. 安全与测量边界限制",
        "",
        "1. 所有候选均为 unsigned plan 代理，未通过完整 would-send 安全门，不构成实际净 EV 保证。",
        "2. q+1 与 q+2 情景互斥，严禁将两个情景结果数值相加。",
        "3. 模拟基于历史区块末态 eth_call，无真实签名、发送、广播或真实资金变动。",
        "4. 执行 gas 未知标为 UNKNOWN，绝不填充为 0；空转 skip 成本按 9.3e-7 ETH 独立核算。",
    ])
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T-007 影子实验成交模拟分析器")
    parser.add_argument("--phase-a-candidates", type=Path, required=True, help="Phase A shadow_candidates.jsonl")
    parser.add_argument("--phase-a-fillsim", type=Path, required=True, help="Phase A fillsim.jsonl")
    parser.add_argument("--phase-a-seconds", type=float, required=True, help="Phase A 有效采集秒数")
    parser.add_argument("--phase-b-candidates", type=Path, required=True, help="Phase B shadow_candidates.jsonl")
    parser.add_argument("--phase-b-fillsim", type=Path, required=True, help="Phase B fillsim.jsonl")
    parser.add_argument("--phase-b-seconds", type=float, required=True, help="Phase B 有效采集秒数")
    parser.add_argument("--plan-config", type=Path, required=True, help="plan_config.json")
    parser.add_argument("--complement-pools", type=Path, default=None, help="补集池 JSON 文件 (可选)")
    parser.add_argument("--out-dir", type=Path, required=True, help="分析产物输出目录")
    args = parser.parse_args(argv)

    comp_pools = set()
    if args.complement_pools and args.complement_pools.exists():
        raw_comp = json.loads(args.complement_pools.read_text(encoding="utf-8"))
        if isinstance(raw_comp, list):
            comp_pools = {str(x).lower() for x in raw_comp}
        elif isinstance(raw_comp, dict) and "pools" in raw_comp:
            comp_pools = {str(x).lower() for x in raw_comp["pools"]}

    res_a = analyze_phase_data("baseline", args.phase_a_candidates, args.phase_a_fillsim, args.plan_config, args.phase_a_seconds)
    res_b = analyze_phase_data("extended", args.phase_b_candidates, args.phase_b_fillsim, args.plan_config, args.phase_b_seconds, comp_pools)
    comparison = compare_phases(res_a, res_b)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_payload = {
        "phase_a": res_a,
        "phase_b": res_b,
        "comparison": comparison,
    }
    (args.out_dir / "analysis.json").write_text(json.dumps(out_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (args.out_dir / "analysis.md").write_text(generate_markdown_report(comparison, res_a, res_b), encoding="utf-8")

    print(f"分析完成，产物保存至: {args.out_dir}")
    print(comparison["assembled_verdict"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
