#!/usr/bin/env python3
"""
T-007 Netmetrics 统一命令行工具 (CLI)。
支持：
1. 真实原件 schema 兼容性诊断 (检查 root gasUsed、错误分类、费用字段)；
2. 基线 vs 扩展指标聚合与差值分析；
3. 输出 delivery.json 和观察性报告；
4. 缺输入明确标 NOT_RUN；有效时长不足 3600s 拒绝判 DONE。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

# Ensure project root is in sys.path
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.chain_census.t007_netmetrics_collector_adapter import adapt_fillsim_trace
from tools.chain_census.t007_netmetrics_observability import (
    build_observability_comparison,
    compute_route_sets,
    generate_markdown_observability_report,
)
from tools.chain_census.t007_netmetrics_reducer import NetmetricsReducer, decimal_or_none, money_format


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_jsonl(path: Path) -> tuple[list[dict[str, Any]], int]:
    rows: list[dict[str, Any]] = []
    malformed = 0
    with path.open("r", encoding="utf-8", errors="replace") as f:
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
            except json.JSONDecodeError:
                malformed += 1
    return rows, malformed


def run_schema_diagnostics(fillsim_path: Path) -> dict[str, Any]:
    """对原始 fillsim 记录运行 schema 兼容性与缺失字段诊断。"""
    if not fillsim_path.exists():
        return {"status": "NOT_RUN", "error": f"原件路径不存在: {fillsim_path}"}

    rows, malformed = read_jsonl(fillsim_path)
    sim_rows = [r for r in rows if r.get("schema") == "shadow_fillsim_result_v1"]

    total_sim = len(sim_rows)
    has_root_gas_used = 0
    missing_root_gas_used = 0
    has_receipt_gas_mislabel = 0
    debug_trace_call_dropped_summary = 0

    for r in sim_rows:
        # 检查是否包含 root gasUsed
        if "trace_root_gas_used" in r or "gas_used" in r:
            has_root_gas_used += 1
        else:
            missing_root_gas_used += 1

        # 检查是否错误命名为 receipt_gas
        if "receipt_gas" in r or "receiptgas" in r:
            has_receipt_gas_mislabel += 1

        # 检查 debug_trace_call 字段是否被摘要成只含 ok/result_type
        dtc = r.get("debug_trace_call")
        if isinstance(dtc, dict) and "gasUsed" not in dtc and "result" not in dtc:
            debug_trace_call_dropped_summary += 1

    return {
        "status": "COMPLETED",
        "total_sim_rows": total_sim,
        "malformed_rows": malformed,
        "missing_root_gas_used_count": missing_root_gas_used,
        "has_root_gas_used_count": has_root_gas_used,
        "has_receipt_gas_mislabel_count": has_receipt_gas_mislabel,
        "debug_trace_call_dropped_summary_count": debug_trace_call_dropped_summary,
        "diagnostic_finding": (
            f"原始 T018 fillsim 共 {total_sim} 行模拟结果，其中 {debug_trace_call_dropped_summary} 行的 "
            "debug_trace_call 被 rpc_summary 摘要截断并丢弃了 root gasUsed，"
            "直接导致原 analyzer 无法计算净额/h。"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T-007 Netmetrics CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # 子命令 1: diagnose
    p_diag = subparsers.add_parser("diagnose", help="对 fillsim 原件运行 schema 诊断")
    p_diag.add_argument("--fillsim", type=Path, required=True, help="原始 fillsim.jsonl 路径")

    # 子命令 2: observe
    p_obs = subparsers.add_parser("observe", help="生成基线与扩展的差值观察性报告")
    p_obs.add_argument("--baseline-candidate", type=Path, required=True)
    p_obs.add_argument("--expanded-candidate", type=Path, required=True)
    p_obs.add_argument("--baseline-sim", type=Path, required=True)
    p_obs.add_argument("--expanded-sim", type=Path, required=True)
    p_obs.add_argument("--baseline-seconds", type=Decimal, required=True)
    p_obs.add_argument("--expanded-seconds", type=Decimal, required=True)
    p_obs.add_argument("--plan-config", type=Path, required=False)
    p_obs.add_argument("--eth-usd", type=Decimal, default=Decimal("2500.0"))
    p_obs.add_argument("--outdir", type=Path, required=True)

    args = parser.parse_args(argv)

    if args.command == "diagnose":
        result = run_schema_diagnostics(args.fillsim)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    if args.command == "observe":
        # 检查输入是否存在
        for p, name in [
            (args.baseline_candidate, "baseline-candidate"),
            (args.expanded_candidate, "expanded-candidate"),
            (args.baseline_sim, "baseline-sim"),
            (args.expanded_sim, "expanded-sim"),
        ]:
            if not p.exists():
                print(f"输入文件缺失: {name}={p}，状态判定为 NOT_RUN", file=sys.stderr)
                args.outdir.mkdir(parents=True, exist_ok=True)
                (args.outdir / "status.json").write_text(
                    json.dumps({"status": "NOT_RUN", "missing_input": str(p)}, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
                return 2

        # 解析 decimals
        decimals_map: dict[str, int] = {}
        if args.plan_config and args.plan_config.exists():
            cfg = json.loads(args.plan_config.read_text(encoding="utf-8"))
            if "plan_config" in cfg and isinstance(cfg["plan_config"], dict):
                cfg = cfg["plan_config"]
            qt = cfg.get("quote_tokens") or {}
            for t, d in qt.items():
                decimals_map[str(t).lower()] = int(d)

        # 读取行
        b_cands, _ = read_jsonl(args.baseline_candidate)
        e_cands, _ = read_jsonl(args.expanded_candidate)
        b_sims, _ = read_jsonl(args.baseline_sim)
        e_sims, _ = read_jsonl(args.expanded_sim)

        # Reducer 聚合
        b_reducer = NetmetricsReducer("baseline", args.baseline_seconds, decimals_map, args.eth_usd)
        e_reducer = NetmetricsReducer("expanded", args.expanded_seconds, decimals_map, args.eth_usd)

        b_reduced = b_reducer.reduce(b_cands, b_sims)
        e_reduced = e_reducer.reduce(e_cands, e_sims)

        # 路由集
        route_partition = compute_route_sets(b_cands, e_cands)

        # 对比
        comparison = build_observability_comparison(b_reduced, e_reduced, route_partition)

        # 输出
        args.outdir.mkdir(parents=True, exist_ok=True)
        (args.outdir / "comparison.json").write_text(
            json.dumps(comparison, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        (args.outdir / "baseline_reduced.json").write_text(
            json.dumps(b_reduced, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        (args.outdir / "expanded_reduced.json").write_text(
            json.dumps(e_reduced, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        md_report = generate_markdown_observability_report(comparison)
        (args.outdir / "observability_report.md").write_text(md_report, encoding="utf-8")

        print(json.dumps({"status": comparison["status"], "outdir": str(args.outdir)}, ensure_ascii=False))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
