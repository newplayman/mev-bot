#!/usr/bin/env python3
"""
T-007 基线与扩展联合差值观察性报告器 (Observability Reporter)。
负责生成串行非随机时段的观察性分析：
1. 单列新增补集路线贡献与共用 route 归属；
2. 输入支持覆盖；
3. 有效时长 >= 3600s 判据（欠时长严禁判 DONE，判 INSUFFICIENT_DURATION）；
4. 缺 preplan 终态保留总 UNKNOWN 同时提供 built 条件量；
5. 脚本禁止预先写死结论，所有结论句由判据变量拼装并可随数据翻转（负增量真实报告，不粉饰）；
6. 任何比较紧跟数值与差值，做不出换算写无法折算原因；
7. 样本极小显式标 DEGENERATE；未来缺失输入明确标 NOT_RUN。
"""

from __future__ import annotations

import json
import sys
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from typing import Any, Final

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.chain_census.t007_netmetrics_reducer import (
    NetmetricsReducer,
    decimal_or_none,
    extract_route_key,
    money_format,
)


def compute_route_sets(
    baseline_candidates: list[dict[str, Any]],
    expanded_candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    """计算路由集合划分：共用路线、基线独有路线、扩展补集独有路线。"""
    baseline_routes: set[str] = set()
    for row in baseline_candidates:
        if row.get("record") == "plan_built":
            plan = row.get("plan")
            if isinstance(plan, dict):
                baseline_routes.add(extract_route_key(plan))

    expanded_routes: set[str] = set()
    for row in expanded_candidates:
        if row.get("record") == "plan_built":
            plan = row.get("plan")
            if isinstance(plan, dict):
                expanded_routes.add(extract_route_key(plan))

    shared_routes = baseline_routes & expanded_routes
    baseline_only = baseline_routes - expanded_routes
    expanded_complement = expanded_routes - baseline_routes

    return {
        "baseline_route_count": len(baseline_routes),
        "expanded_route_count": len(expanded_routes),
        "shared_route_count": len(shared_routes),
        "baseline_only_count": len(baseline_only),
        "expanded_complement_count": len(expanded_complement),
        "shared_routes": sorted(shared_routes),
        "baseline_only_routes": sorted(baseline_only),
        "expanded_complement_routes": sorted(expanded_complement),
    }


def build_observability_comparison(
    baseline_reduced: dict[str, Any],
    expanded_reduced: dict[str, Any],
    route_partition: dict[str, Any],
) -> dict[str, Any]:
    """生成两组运行的差值比对与判据状态。"""
    b_dur = baseline_reduced.get("duration_criteria", {})
    e_dur = expanded_reduced.get("duration_criteria", {})

    b_sec = decimal_or_none(b_dur.get("effective_seconds")) or Decimal(0)
    e_sec = decimal_or_none(e_dur.get("effective_seconds")) or Decimal(0)

    # 时长判据：两者均必须 >= 3600s
    duration_valid = (b_sec >= Decimal(3600)) and (e_sec >= Decimal(3600))
    duration_fail_reason = None
    if not duration_valid:
        duration_fail_reason = (
            f"有效时长不足3600s: baseline={money_format(b_sec)}s, expanded={money_format(e_sec)}s"
        )

    # 生命周期差异
    b_life = baseline_reduced.get("lifecycle", {})
    e_life = expanded_reduced.get("lifecycle", {})

    # 对缺 preplan 终态的判断
    preplan_unknown_total = (b_life.get("preplan_unknown", 0)) + (e_life.get("preplan_unknown", 0))
    overall_status_due_to_preplan = (
        "UNKNOWN" if preplan_unknown_total > 0 else ("DONE" if duration_valid else "INSUFFICIENT_DURATION")
    )

    # 差值与结论变量（qb+1 与 qb+2 独立比较）
    scenarios_diff: dict[str, Any] = {}
    with localcontext() as ctx:
        ctx.prec = 80
        for offset_name in ("qb+1", "qb+2"):
            b_sc = baseline_reduced.get("scenarios", {}).get(offset_name, {})
            e_sc = expanded_reduced.get("scenarios", {}).get(offset_name, {})

            b_degen = b_sc.get("is_degenerate", True)
            e_degen = e_sc.get("is_degenerate", True)
            scenario_degenerate = b_degen or e_degen

            b_exec = b_sc.get("coverage", {}).get("ArbExecuted", 0)
            e_exec = e_sc.get("coverage", {}).get("ArbExecuted", 0)
            exec_diff = e_exec - b_exec

            b_gas = decimal_or_none(b_sc.get("gas_accounting", {}).get("gas_cost_usd"))
            e_gas = decimal_or_none(e_sc.get("gas_accounting", {}).get("gas_cost_usd"))
            gas_diff_usd = (e_gas - b_gas) if (b_gas is not None and e_gas is not None) else None

            b_gross_lower = decimal_or_none(
                b_sc.get("gross_accounting", {}).get("dedup_bounds_usd", {}).get("strict_lower_bound")
            )
            e_gross_lower = decimal_or_none(
                e_sc.get("gross_accounting", {}).get("dedup_bounds_usd", {}).get("strict_lower_bound")
            )
            gross_lower_diff = (
                (e_gross_lower - b_gross_lower) if (b_gross_lower is not None and e_gross_lower is not None) else None
            )

            b_net_lower = decimal_or_none(
                b_sc.get("net_accounting", {}).get("execution_only_net_usd_dedup_lower")
            )
            e_net_lower = decimal_or_none(
                e_sc.get("net_accounting", {}).get("execution_only_net_usd_dedup_lower")
            )
            net_lower_diff = (
                (e_net_lower - b_net_lower) if (b_net_lower is not None and e_net_lower is not None) else None
            )

            # 动态生成判据变量与结论（无任何固定结论词汇）
            # 允许且真实报告负增量
            if net_lower_diff is not None:
                if net_lower_diff > Decimal(0):
                    trend = "POSITIVE_INCREMENT"
                elif net_lower_diff < Decimal(0):
                    trend = "NEGATIVE_INCREMENT"
                else:
                    trend = "ZERO_INCREMENT"
                net_diff_str = money_format(net_lower_diff)
            else:
                trend = "CANNOT_CALCULATE"
                net_diff_str = "无法折算，原因是缺少目标时点价格或gasPrice/gasUsed数据"

            scenarios_diff[offset_name] = {
                "is_degenerate": scenario_degenerate,
                "executed_count": {
                    "baseline": b_exec,
                    "expanded": e_exec,
                    "diff": exec_diff,
                },
                "gas_cost_usd": {
                    "baseline": money_format(b_gas),
                    "expanded": money_format(e_gas),
                    "diff": money_format(gas_diff_usd),
                },
                "dedup_gross_lower_usd": {
                    "baseline": money_format(b_gross_lower),
                    "expanded": money_format(e_gross_lower),
                    "diff": money_format(gross_lower_diff),
                },
                "execution_only_net_dedup_lower_usd": {
                    "baseline": money_format(b_net_lower),
                    "expanded": money_format(e_net_lower),
                    "diff": net_diff_str,
                },
                "incremental_trend": trend,
            }

    overall_conclusion = {
        "status": overall_status_due_to_preplan,
        "duration_sufficient": duration_valid,
        "duration_fail_reason": duration_fail_reason,
        "preplan_unknown_total": preplan_unknown_total,
        "route_partition_summary": {
            "shared": route_partition["shared_route_count"],
            "baseline_only": route_partition["baseline_only_count"],
            "expanded_complement": route_partition["expanded_complement_count"],
        },
        "scenarios_diff": scenarios_diff,
        "interpretation": (
            "本报告所有数值与差值均为判据动态变量输出；结论为负是预期且正常的结果；"
            "总净额在缺少额外L1费用证据时严格保留UNKNOWN，仅展示execution_only_net差值。"
        ),
    }

    return overall_conclusion


def generate_markdown_observability_report(comparison_data: dict[str, Any]) -> str:
    """生成不包含任何粉饰形容词的纯事实观察性 Markdown 报告。"""
    c = comparison_data
    sc = c["scenarios_diff"]
    rp = c["route_partition_summary"]

    lines = [
        "# T-007 观察性差值报告 (Baseline vs Expanded)",
        "",
        f"- **总体状态判定**: `{c['status']}`",
        f"- **有效时长达标(>=3600s)**: `{c['duration_sufficient']}`"
        + (f" (原因: {c['duration_fail_reason']})" if c["duration_fail_reason"] else ""),
        f"- **未定终态候选 (preplan_unknown)**: `{c['preplan_unknown_total']}` (若 > 0 则总体状态保留 UNKNOWN)",
        "",
        "## 1. 路由集合划分 (Route Partition)",
        f"- 共用路由数 (Shared): `{rp['shared']}`",
        f"- 基线专有路由数 (Baseline-only): `{rp['baseline_only']}`",
        f"- 扩展补集独有路由数 (Expanded-complement): `{rp['expanded_complement']}`",
        "",
        "## 2. 互斥情景差值核算 (qb+1 与 qb+2 独立计算，严禁相加)",
        "",
        "| 情景 | 退化标识(DEGENERATE) | Baseline 执行数 | Expanded 执行数 | 执行数差值 | Baseline 尝试Gas(USD) | Expanded 尝试Gas(USD) | Gas差值(USD) | 严去重净额差值 (execution-only) | 增量趋势判据 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]

    for offset in ("qb+1", "qb+2"):
        s = sc.get(offset, {})
        degen = "DEGENERATE" if s.get("is_degenerate") else "NORMAL"
        ex = s.get("executed_count", {})
        gas = s.get("gas_cost_usd", {})
        net_diff = s.get("execution_only_net_dedup_lower_usd", {}).get("diff")
        trend = s.get("incremental_trend", "UNKNOWN")
        lines.append(
            f"| {offset} | {degen} | {ex.get('baseline')} | {ex.get('expanded')} | {ex.get('diff')} | "
            f"{gas.get('baseline') or 'UNKNOWN'} | {gas.get('expanded') or 'UNKNOWN'} | {gas.get('diff') or '无法折算'} | "
            f"{net_diff} | `{trend}` |"
        )

    lines.extend([
        "",
        "## 3. 判据说明与事实界限",
        "1. 脚本禁止预设结论，以上趋势与差值全部由数据驱动；",
        "2. 当增量趋势为 `NEGATIVE_INCREMENT` 时，表示扩展集合净收益低于基线，属于正常且诚实的数据反映；",
        "3. 因未包含真实 L1/Rollup 提交费，总净额 `total_net` 严格为 `UNKNOWN`，以上净额均为 `execution_only_net`；",
        "4. 未真实发送上链的模拟 gas 消耗严禁称为 `receiptgas`。",
        "",
    ])

    return "\n".join(lines)
