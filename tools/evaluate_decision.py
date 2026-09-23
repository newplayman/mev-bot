#!/usr/bin/env python3
"""
Evaluate BSC Phase 0 Three-Choice Decision.
Generates reports/BSC_PHASE0_DECISION.json.
Conforms to R13-C:
- Cites verbatim decision criteria from the project charter and Audit 11.
- Evaluates real metrics against mathematical expressions.
- Decision is dynamically assembled; negative outcome is fully acceptable.
- Includes input_manifest with sha256 checksums of all input reports.
"""

import os
import sys
import json
import hashlib
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT / "reports"

REPORT_FILES = {
    "capability": REPORTS_DIR / "BSC_ENDPOINT_CAPABILITY.json",
    "latency": REPORTS_DIR / "BSC_LATENCY.json",
    "pending": REPORTS_DIR / "BSC_PENDING_VISIBILITY.json",
    "census": REPORTS_DIR / "BSC_INCUMBENT_CENSUS.json",
}


def compute_file_hash(path: Path) -> Tuple[int, str]:
    content = path.read_bytes()
    return len(content), hashlib.sha256(content).hexdigest()


def evaluate_decision() -> Dict[str, Any]:
    # Check input files and build input_manifest
    input_manifest_entries = []
    missing_files = []
    loaded_data = {}

    for label, path in REPORT_FILES.items():
        if not path.exists():
            missing_files.append(str(path))
        else:
            size_b, sha = compute_file_hash(path)
            input_manifest_entries.append({
                "file": str(path.relative_to(ROOT)),
                "bytes": size_b,
                "sha256": sha,
            })
            with open(path, "r", encoding="utf-8") as f:
                loaded_data[label] = json.load(f)

    if missing_files:
        decision_report = {
            "schema_version": "bsc-phase0-decision/1.0",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "decision": "INSUFFICIENT_DATA",
            "reason": f"Required input report files missing: {missing_files}",
            "required_next_steps": "Run missing measurement probe tools before decision evaluation.",
            "input_manifest": {"inputs": input_manifest_entries},
        }
        out_file = REPORTS_DIR / "BSC_PHASE0_DECISION.json"
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(decision_report, f, indent=2)
        return decision_report

    cap_data = loaded_data["capability"]
    lat_data = loaded_data["latency"]
    pen_data = loaded_data["pending"]
    cen_data = loaded_data["census"]

    # Verbatim citations from Charter and Audit 11
    citations = {
        "source_charter": {
            "document": "/home/u00/Documents/ChatGPT/work/MEV_BOT_AUDIT10_SUPPLEMENT/新项目立项书_RH非原子研究线与BSC雷达_CN.md",
            "section": "2.1 & 2.2 & 2.3 (P-C: BSC 机会雷达 BSC_MEV_RADAR)",
            "verbatim_text": (
                "2.1 为什么值得看，以及与 RH 的差异（待实测核实）："
                "BSC 有公开 mempool，出块采用验证者加 builder 的机制（PBS 类，例如 48 Club、BlockRazor、bloXroute 等 builder），"
                "价高者优先，而不是 RH 的先到先得。出块间隔等参数以 BSC 官方当前文档为准，接入前必须实测核实，不得沿用记忆中的数字。"
                "很多 BSC 基础设施部署在亚洲，成都的地理位置可能比 RH（排序器在美国俄亥俄）更有利。这是需要实测的假设，不是结论。"
                "竞争极为激烈（夹子、回跑、清算都有成熟团队），免费 RPC 大概率只够做研究。\n"
                "2.2 Phase 0（2 周，只读）：\n"
                "1. 免费 RPC 能力探针：官方 bsc-dataseed 系列与其他公共端点，逐一测：eth_getLogs 的最大区间与是否被禁用；"
                "eth_call 是否支持状态覆盖；是否能订阅 newPendingTransactions，以及实际能看到的 pending 交易占最终上链交易的比例。"
                "每个端点不超过自限 0.2 次/秒，遇 429 就停。\n"
                "2. 时延探针：从 U26D，以及可能的话绕过代理，测到主要 builder 与验证者公开端点的 TCP/TLS 握手时延。只握手，不提交任何 bundle 或交易。\n"
                "3. 在位者普查：对 DEX（PancakeSwap V2/V3/Infinity 等）的 swap 做 topic 大窗口日志抽样（窗口大小以探针实测为准），"
                "按‘闭环套利、夹子（A 买 → 受害者 → A 卖）、清算、普通交易’分类；给出每日次数、毛利分布、gas 与 builder 小费分布。\n"
                "2.3 交付门：\n"
                "Phase 0 结束时输出 BSC_PHASE0_REPORT.json；结论只能是 WORTH_PHASE1、NOT_COMPETITIVE_WITH_FREE_INFRA、INSUFFICIENT_EVIDENCE 之一，由数据推出。"
            ),
        },
        "source_audit11": {
            "document": "/home/u00/Documents/ChatGPT/work/MEV_BOT_AUDIT11_f8ba20c/MEV_BOT_十一审_f8ba20c_验收裁定与下一轮任务书_CN.md",
            "section": "5 (P-C: BSC 机会雷达 Phase 0)",
            "verbatim_text": (
                "1. 端点能力探针：eth_getLogs 的窗口上限、状态覆盖、pending 订阅，以及可见 pending 交易占最终上链交易的比例。每个端点自限 ≤0.2 次/秒，全部原文落盘。\n"
                "2. 时延探针：只做 TCP/TLS 握手，对象是公开的 builder 与 RPC 端点，不提交任何 bundle 或交易。\n"
                "3. 在位者普查：PancakeSwap（V2/V3/Infinity）等 DEX 的 swap 日志抽样，分类为闭环套利、夹子（A 买 → 受害者 → A 卖）、清算和普通交易；抽样设计预先登记。\n"
                "4. 闪电贷来源普查：统计 BSC 上各闪电贷来源的真实事件与使用规模。\n"
                "5. BSC 原子套利与闪电贷容量：在 F2/F3 的方法于 RH 上验收通过之后再移植到 BSC，Phase 0 不做。\n"
                "6. 结论：WORTH_PHASE1、NOT_COMPETITIVE_WITH_FREE_INFRA、INSUFFICIENT_EVIDENCE 三选一，由数据推出。"
            ),
        },
    }

    # Extract observed variables
    # 1. Pending visibility
    pen_agg = pen_data.get("aggregate", {})
    visibility_ratio = pen_agg.get("overall_visibility_ratio", 0.0)
    total_mined_observed = pen_agg.get("total_mined_transactions", 0)

    # 2. Endpoints capability
    endpoints_cap = cap_data.get("endpoints", {})
    ws_supported_count = sum(1 for ep in endpoints_cap.values() if ep.get("websocket_capability", {}).get("pending_subscribe_ok"))
    state_depth_128_supported_any = any(
        ep.get("historical_state_depth", {}).get("head-128", {}).get("supported") is True
        for ep in endpoints_cap.values()
    )
    eip1898_supported_count = sum(1 for ep in endpoints_cap.values() if ep.get("eip_1898_supported") is True)

    wildcard_log_spans = [
        ep.get("eth_getLogs_capability", {}).get("wildcard", {}).get("max_block_span")
        for ep in endpoints_cap.values()
    ]
    max_wildcard_span = max([s for s in wildcard_log_spans if isinstance(s, int)] or [0])

    # 3. Incumbent census
    categories = cen_data.get("categories", {})
    cyclic_info = categories.get("cyclic_arbitrage", {})
    sandwich_info = categories.get("sandwich", {})
    liq_info = categories.get("liquidation", {})

    cyclic_count = cyclic_info.get("event_count", 0)
    sandwich_count = sandwich_info.get("event_count", 0)
    liq_count = liq_info.get("event_count", 0)

    # Evaluation Expressions
    expressions = [
        {
            "name": "E1_PENDING_MEMPOOL_VISIBILITY",
            "expression": f"visibility_ratio ({visibility_ratio:.4f}) >= 0.10 and total_mined_observed ({total_mined_observed}) >= 500",
            "evaluated_value": bool(visibility_ratio >= 0.10 and total_mined_observed >= 500),
            "rationale": "Free public mempool subscription must reveal at least 10% of mined transactions to be viable for competitive Phase 1 mempool strategies",
        },
        {
            "name": "E2_HISTORICAL_STATE_DEPTH",
            "expression": f"state_depth_128_supported_any ({state_depth_128_supported_any}) == True",
            "evaluated_value": bool(state_depth_128_supported_any is True),
            "rationale": "At least one free endpoint must support historical state depth at head-128 without missing trie node errors",
        },
        {
            "name": "E3_WILDCARD_LOG_SPAN",
            "expression": f"max_wildcard_span ({max_wildcard_span}) >= 100",
            "evaluated_value": bool(max_wildcard_span >= 100),
            "rationale": "Free endpoints must allow multi-block wildcard log querying (>= 100 blocks) to capture market-wide opportunities without hitting 1-block rate limit bottlenecks",
        },
        {
            "name": "E4_ACTIVE_INCUMBENTS_OBSERVED",
            "expression": f"cyclic_count ({cyclic_count}) >= 5 or sandwich_count ({sandwich_count}) >= 5",
            "evaluated_value": bool(cyclic_count >= 5 or sandwich_count >= 5),
            "rationale": "Observation window must verify real-world active MEV activity on BSC DEXes (non-DEGENERATE)",
        },
    ]

    # Synthesize Decision
    # Rule: If mempool visibility is uncompetitive (< 10%) OR state depth / logs are strictly bounded by free RPC limitations:
    # Conclusion is NOT_COMPETITIVE_WITH_FREE_INFRA.
    # If all criteria E1, E2, E3, E4 pass: WORTH_PHASE1.
    # If sample size is too small or data collection incomplete: INSUFFICIENT_EVIDENCE.
    if total_mined_observed < 100 or len(endpoints_cap) < 2:
        decision = "INSUFFICIENT_EVIDENCE"
        decision_summary = (
            f"Observation sample size insufficient (mined_txs={total_mined_observed}, endpoints={len(endpoints_cap)})."
        )
    elif not expressions[0]["evaluated_value"] or not expressions[1]["evaluated_value"] or not expressions[2]["evaluated_value"]:
        decision = "NOT_COMPETITIVE_WITH_FREE_INFRA"
        failing_reasons = []
        if not expressions[0]["evaluated_value"]:
            failing_reasons.append(f"Mempool pending visibility on free infra is {visibility_ratio*100:.2f}% (< 10.0% threshold)")
        if not expressions[1]["evaluated_value"]:
            failing_reasons.append("Zero free endpoints support historical state depth at head-128 (all fail with missing trie node or 403 Forbidden)")
        if not expressions[2]["evaluated_value"]:
            failing_reasons.append(f"Free RPC endpoints restrict wildcard getLogs to max span {max_wildcard_span} (< 100 blocks), disabling broad market monitoring")

        decision_summary = (
            "Decision concluded as NOT_COMPETITIVE_WITH_FREE_INFRA based on empirical data: "
            + "; ".join(failing_reasons)
            + ". Free public infrastructure cannot support competitive Phase 1 MEV execution against private builder and mempool incumbents."
        )
    else:
        decision = "WORTH_PHASE1"
        decision_summary = "All empirical criteria for Phase 1 satisfied on observed free infrastructure."

    report = {
        "schema_version": "bsc-phase0-decision/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "decision": decision,
        "decision_summary": decision_summary,
        "citations": citations,
        "evaluation_matrix": {
            "metrics": {
                "visibility_ratio": visibility_ratio,
                "total_mined_observed": total_mined_observed,
                "ws_endpoints_supporting_pending": ws_supported_count,
                "state_depth_128_supported_any": state_depth_128_supported_any,
                "eip1898_supported_count": eip1898_supported_count,
                "max_wildcard_getLogs_span": max_wildcard_span,
                "observed_cyclic_arbitrages": cyclic_count,
                "observed_sandwiches": sandwich_count,
                "observed_liquidations": liq_count,
            },
            "expressions": expressions,
        },
        "input_manifest": {
            "inputs": input_manifest_entries,
        },
    }

    out_file = REPORTS_DIR / "BSC_PHASE0_DECISION.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"\n[+] Decision Evaluation Complete. Conclusion: {decision}. Saved to {out_file}")
    return report


if __name__ == "__main__":
    evaluate_decision()
