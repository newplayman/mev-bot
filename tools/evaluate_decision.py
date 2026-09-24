#!/usr/bin/env python3
"""
Evaluate BSC Phase 0 Three-Choice Decision.
Generates reports/BSC_PHASE0_DECISION.json.
Conforms to R13-C, Audit 11, and Audit 2026-09-24 (R14-WP3):
- Three-state output: WORTH_PHASE1, NOT_COMPETITIVE_WITH_FREE_INFRA, INSUFFICIENT_EVIDENCE.
- Separation of missing data / insufficient sample from empirical negative failure.
- E4 mandatory gate participation.
- Strategy separation: mempool, backrun, other.
- Strict anti-falsification enforcement (dynamic conclusions, explicit calculations, degeneracy handling).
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

# Verbatim citations from Charter and Audit 11
CITATIONS = {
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


def compute_file_hash(path: Path) -> Tuple[int, str]:
    content = path.read_bytes()
    return len(content), hashlib.sha256(content).hexdigest()


def format_gate_reasons(gates: List[Dict[str, Any]]) -> str:
    return "; ".join(f"{g.get('name')}: {g.get('diff')}" for g in gates)



def evaluate_decision(
    report_files: Optional[Dict[str, Path]] = None,
    reports_dir: Optional[Path] = None,
    loaded_data_override: Optional[Dict[str, Any]] = None,
    write_output: Optional[bool] = None,
) -> Dict[str, Any]:
    if report_files is None:
        report_files = REPORT_FILES
    target_reports_dir = reports_dir if reports_dir is not None else REPORTS_DIR
    if write_output is None:
        write_output = (loaded_data_override is None)

    input_manifest_entries: List[Dict[str, Any]] = []
    missing_files: List[str] = []
    loaded_data: Dict[str, Any] = {}

    if loaded_data_override is not None:
        loaded_data = dict(loaded_data_override)
        required_keys = ["capability", "latency", "pending", "census"]
        for rk in required_keys:
            if rk not in loaded_data or loaded_data[rk] is None:
                missing_files.append(f"loaded_data[{rk}]")
            else:
                serialized = json.dumps(loaded_data[rk], sort_keys=True).encode("utf-8")
                input_manifest_entries.append({
                    "file": f"in-memory://{rk}",
                    "bytes": len(serialized),
                    "sha256": hashlib.sha256(serialized).hexdigest(),
                })
    else:
        for label, path in report_files.items():
            if not path.exists():
                missing_files.append(str(path))
            else:
                size_b, sha = compute_file_hash(path)
                try:
                    rel_path = str(path.relative_to(ROOT))
                except ValueError:
                    rel_path = str(path)
                input_manifest_entries.append({
                    "file": rel_path,
                    "bytes": size_b,
                    "sha256": sha,
                })
                with open(path, "r", encoding="utf-8") as f:
                    loaded_data[label] = json.load(f)

    if missing_files:
        summary_str = (
            f"Decision concluded as INSUFFICIENT_EVIDENCE: required input report files missing: {missing_files}. "
            f"Cannot perform evaluation without complete input data."
        )
        report = {
            "schema_version": "bsc-phase0-decision/1.0",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "decision": "INSUFFICIENT_EVIDENCE",
            "decision_summary": summary_str,
            "reason": f"Required input report files missing: {missing_files}",
            "required_next_steps": "Run missing measurement probe tools before decision evaluation.",
            "citations": CITATIONS,
            "strategies": {
                "mempool": {
                    "strategy_label": "mempool",
                    "description": "Mempool pre-execution strategies (frontrun, sandwich, pending transaction arb)",
                    "decision": "INSUFFICIENT_EVIDENCE",
                    "decision_summary": f"Mempool strategy aborted as INSUFFICIENT_EVIDENCE: missing input files {missing_files}",
                    "applicable_gates": ["E1_PENDING_MEMPOOL_VISIBILITY", "E2_HISTORICAL_STATE_DEPTH", "E3_WILDCARD_LOG_SPAN", "E4_ACTIVE_INCUMBENTS_OBSERVED"],
                    "gate_results": {},
                },
                "backrun": {
                    "strategy_label": "backrun",
                    "description": "Post-trade backrun strategies (block-level state and cyclic arbitrage on swap events; does not depend on pending mempool visibility)",
                    "decision": "INSUFFICIENT_EVIDENCE",
                    "decision_summary": f"Backrun strategy aborted as INSUFFICIENT_EVIDENCE: missing input files {missing_files}",
                    "applicable_gates": ["E2_HISTORICAL_STATE_DEPTH", "E3_WILDCARD_LOG_SPAN", "E4_ACTIVE_INCUMBENTS_OBSERVED"],
                    "gate_results": {},
                },
                "other": {
                    "strategy_label": "other",
                    "description": "Other observation tracks (liquidation and exploratory DEX events)",
                    "decision": "INSUFFICIENT_EVIDENCE",
                    "decision_summary": f"Other strategy aborted as INSUFFICIENT_EVIDENCE: missing input files {missing_files}",
                    "applicable_gates": [],
                    "gate_results": {},
                },
            },
            "by_strategy": {},
            "evaluation_matrix": {
                "metrics": {},
                "expressions": [],
            },
            "input_manifest": {"inputs": input_manifest_entries},
        }
        report["by_strategy"] = report["strategies"]
        if write_output:
            out_file = target_reports_dir / "BSC_PHASE0_DECISION.json"
            out_file.parent.mkdir(parents=True, exist_ok=True)
            with open(out_file, "w", encoding="utf-8") as f:
                json.dump(report, f, indent=2)
        return report

    cap_data = loaded_data.get("capability")
    lat_data = loaded_data.get("latency")
    pen_data = loaded_data.get("pending")
    cen_data = loaded_data.get("census")

    # 1. Pending visibility metrics (no silent default to 0)
    pen_agg = pen_data.get("aggregate") if isinstance(pen_data, dict) else None
    if pen_agg is None or not isinstance(pen_agg, dict):
        visibility_ratio = None
        total_mined_observed = None
    else:
        visibility_ratio = pen_agg.get("overall_visibility_ratio")
        total_mined_observed = pen_agg.get("total_mined_transactions")

    # 2. Endpoints capability metrics
    endpoints_cap = cap_data.get("endpoints") if isinstance(cap_data, dict) else None
    if endpoints_cap is None or not isinstance(endpoints_cap, dict):
        endpoints_count = None
        ws_supported_count = None
        state_depth_128_supported_any = None
        eip1898_supported_count = None
        max_wildcard_span = None
    else:
        endpoints_count = len(endpoints_cap)
        ws_supported_count = sum(
            1 for ep in endpoints_cap.values()
            if isinstance(ep, dict) and ep.get("websocket_capability", {}).get("pending_subscribe_ok") is True
        )
        eip1898_supported_count = sum(
            1 for ep in endpoints_cap.values()
            if isinstance(ep, dict) and ep.get("eip_1898_supported") is True
        )

        state_depth_entries = [
            ep.get("historical_state_depth", {}).get("head-128", {}).get("supported")
            for ep in endpoints_cap.values()
            if isinstance(ep, dict) and "historical_state_depth" in ep and "head-128" in ep.get("historical_state_depth", {})
        ]
        if not state_depth_entries:
            state_depth_128_supported_any = None
        else:
            state_depth_128_supported_any = any(s is True for s in state_depth_entries)

        wildcard_entries = [
            ep.get("eth_getLogs_capability", {}).get("wildcard", {}).get("max_block_span")
            for ep in endpoints_cap.values()
            if isinstance(ep, dict) and "eth_getLogs_capability" in ep and "wildcard" in ep.get("eth_getLogs_capability", {})
        ]
        if not wildcard_entries:
            max_wildcard_span = None
        else:
            int_spans = [s for s in wildcard_entries if isinstance(s, int)]
            max_wildcard_span = max(int_spans) if int_spans else 0

    # 3. Incumbent census metrics
    obs_window = cen_data.get("observation_window") if isinstance(cen_data, dict) else None
    blocks_observed = obs_window.get("total_consecutive_blocks") if isinstance(obs_window, dict) else None

    categories = cen_data.get("categories") if isinstance(cen_data, dict) else None
    if categories is None or not isinstance(categories, dict):
        cyclic_count = None
        sandwich_count = None
        liq_count = None
        liq_status = None
    else:
        cyclic_info = categories.get("cyclic_arbitrage")
        sandwich_info = categories.get("sandwich")
        liq_info = categories.get("liquidation")

        cyclic_count = cyclic_info.get("event_count") if isinstance(cyclic_info, dict) else None
        sandwich_count = sandwich_info.get("event_count") if isinstance(sandwich_info, dict) else None
        liq_count = liq_info.get("event_count") if isinstance(liq_info, dict) else None
        liq_status = liq_info.get("status") if isinstance(liq_info, dict) else None

    # Gate E1: Pending mempool visibility
    if visibility_ratio is None or total_mined_observed is None:
        e1_status = "MISSING_DATA"
        e1_evaluated_value = False
        e1_sample_sufficient = False
        e1_diff = "无法折算，原因是缺少 pending 可见性或 mined 样本量字段"
        e1_expr = f"visibility_ratio ({visibility_ratio}) >= 0.10 and total_mined_observed ({total_mined_observed}) >= 500"
    elif total_mined_observed < 500:
        e1_status = "INSUFFICIENT_SAMPLE"
        e1_evaluated_value = False
        e1_sample_sufficient = False
        e1_diff = (
            f"mined_sample={total_mined_observed} vs required >= 500 (diff={total_mined_observed - 500:+d}); "
            f"visibility_ratio={visibility_ratio:.4f} vs 0.1000 (diff={visibility_ratio - 0.10:+.4f}), 但样本量未达500门槛标 DEGENERATE"
        )
        e1_expr = f"visibility_ratio ({visibility_ratio:.4f}) >= 0.10 and total_mined_observed ({total_mined_observed}) >= 500"
    else:
        e1_sample_sufficient = True
        diff_v = visibility_ratio - 0.10
        e1_expr = f"visibility_ratio ({visibility_ratio:.4f}) >= 0.10 and total_mined_observed ({total_mined_observed}) >= 500"
        if visibility_ratio >= 0.10:
            e1_status = "PASS"
            e1_evaluated_value = True
            e1_diff = f"visibility_ratio={visibility_ratio:.4f} vs threshold=0.1000 (diff={diff_v:+.4f})"
        else:
            e1_status = "FAIL"
            e1_evaluated_value = False
            e1_diff = f"visibility_ratio={visibility_ratio:.4f} vs threshold=0.1000 (diff={diff_v:+.4f})"

    expr_e1 = {
        "name": "E1_PENDING_MEMPOOL_VISIBILITY",
        "expression": e1_expr,
        "status": e1_status,
        "sample_sufficient": e1_sample_sufficient,
        "evaluated_value": e1_evaluated_value,
        "measured_value": visibility_ratio,
        "threshold": 0.10,
        "diff": e1_diff,
        "sample_size": total_mined_observed,
        "sample_threshold": 500,
        "rationale": "Free public mempool subscription must reveal at least 10% of mined transactions with sample >= 500 mined transactions to be viable for competitive Phase 1 mempool strategies",
    }

    # Gate E2: Historical state depth
    if state_depth_128_supported_any is None or endpoints_count is None:
        e2_status = "MISSING_DATA"
        e2_evaluated_value = False
        e2_sample_sufficient = False
        e2_diff = "无法折算，原因是缺少端点历史状态深度探针数据"
        e2_expr = f"state_depth_128_supported_any ({state_depth_128_supported_any}) == True"
    elif endpoints_count < 2:
        e2_status = "INSUFFICIENT_SAMPLE"
        e2_evaluated_value = False
        e2_sample_sufficient = False
        e2_diff = f"endpoints_count={endpoints_count} vs required >= 2 (diff={endpoints_count - 2:+d}); 样本端点不足标 DEGENERATE"
        e2_expr = f"state_depth_128_supported_any ({state_depth_128_supported_any}) == True and endpoints ({endpoints_count}) >= 2"
    else:
        e2_sample_sufficient = True
        e2_expr = f"state_depth_128_supported_any ({state_depth_128_supported_any}) == True"
        if state_depth_128_supported_any is True:
            e2_status = "PASS"
            e2_evaluated_value = True
            e2_diff = "state_depth_128_supported_any=True vs required True (diff=0)"
        else:
            e2_status = "FAIL"
            e2_evaluated_value = False
            e2_diff = "state_depth_128_supported_any=False vs required True (diff=-1)"

    expr_e2 = {
        "name": "E2_HISTORICAL_STATE_DEPTH",
        "expression": e2_expr,
        "status": e2_status,
        "sample_sufficient": e2_sample_sufficient,
        "evaluated_value": e2_evaluated_value,
        "measured_value": state_depth_128_supported_any,
        "threshold": True,
        "diff": e2_diff,
        "sample_size": endpoints_count,
        "sample_threshold": 2,
        "rationale": "At least one free endpoint must support historical state depth at head-128 without missing trie node errors (minimum 2 endpoints probed)",
    }

    # Gate E3: Wildcard getLogs block span
    if max_wildcard_span is None or endpoints_count is None:
        e3_status = "MISSING_DATA"
        e3_evaluated_value = False
        e3_sample_sufficient = False
        e3_diff = "无法折算，原因是缺少 wildcard getLogs 探针数据"
        e3_expr = f"max_wildcard_span ({max_wildcard_span}) >= 100"
    elif endpoints_count < 2:
        e3_status = "INSUFFICIENT_SAMPLE"
        e3_evaluated_value = False
        e3_sample_sufficient = False
        e3_diff = f"endpoints_count={endpoints_count} vs required >= 2 (diff={endpoints_count - 2:+d}); 样本端点不足标 DEGENERATE"
        e3_expr = f"max_wildcard_span ({max_wildcard_span}) >= 100 and endpoints ({endpoints_count}) >= 2"
    else:
        e3_sample_sufficient = True
        diff_span = max_wildcard_span - 100
        e3_expr = f"max_wildcard_span ({max_wildcard_span}) >= 100"
        if max_wildcard_span >= 100:
            e3_status = "PASS"
            e3_evaluated_value = True
            e3_diff = f"max_wildcard_span={max_wildcard_span} vs required 100 (diff={diff_span:+d})"
        else:
            e3_status = "FAIL"
            e3_evaluated_value = False
            e3_diff = f"max_wildcard_span={max_wildcard_span} vs required 100 (diff={diff_span:+d})"

    expr_e3 = {
        "name": "E3_WILDCARD_LOG_SPAN",
        "expression": e3_expr,
        "status": e3_status,
        "sample_sufficient": e3_sample_sufficient,
        "evaluated_value": e3_evaluated_value,
        "measured_value": max_wildcard_span,
        "threshold": 100,
        "diff": e3_diff,
        "sample_size": endpoints_count,
        "sample_threshold": 2,
        "rationale": "Free endpoints must allow multi-block wildcard log querying (>= 100 blocks) to capture market-wide opportunities without hitting 1-block rate limit bottlenecks (minimum 2 endpoints probed)",
    }

    # Gate E4: Active incumbents observed
    if cyclic_count is None or sandwich_count is None or blocks_observed is None:
        e4_status = "MISSING_DATA"
        e4_evaluated_value = False
        e4_sample_sufficient = False
        e4_diff = "无法折算，原因是缺少在位者抽样普查数据或观察窗口数据"
        e4_expr = f"cyclic_count ({cyclic_count}) >= 5 or sandwich_count ({sandwich_count}) >= 5"
    elif blocks_observed < 100:
        e4_status = "INSUFFICIENT_SAMPLE"
        e4_evaluated_value = False
        e4_sample_sufficient = False
        e4_diff = f"blocks_observed={blocks_observed} vs required >= 100 (diff={blocks_observed - 100:+d}); 抽样窗口不足标 DEGENERATE"
        e4_expr = f"cyclic_count ({cyclic_count}) >= 5 or sandwich_count ({sandwich_count}) >= 5 and blocks ({blocks_observed}) >= 100"
    else:
        e4_sample_sufficient = True
        best_c = max(cyclic_count, sandwich_count)
        diff_c = best_c - 5
        e4_expr = f"cyclic_count ({cyclic_count}) >= 5 or sandwich_count ({sandwich_count}) >= 5"
        if cyclic_count >= 5 or sandwich_count >= 5:
            e4_status = "PASS"
            e4_evaluated_value = True
            e4_diff = f"cyclic_count={cyclic_count} (diff={cyclic_count - 5:+d}), sandwich_count={sandwich_count} (diff={sandwich_count - 5:+d})"
        else:
            e4_status = "FAIL"
            e4_evaluated_value = False
            e4_diff = f"cyclic_count={cyclic_count} (diff={cyclic_count - 5:+d}), sandwich_count={sandwich_count} (diff={sandwich_count - 5:+d})"

    expr_e4 = {
        "name": "E4_ACTIVE_INCUMBENTS_OBSERVED",
        "expression": e4_expr,
        "status": e4_status,
        "sample_sufficient": e4_sample_sufficient,
        "evaluated_value": e4_evaluated_value,
        "measured_value": {"cyclic_count": cyclic_count, "sandwich_count": sandwich_count},
        "threshold": 5,
        "diff": e4_diff,
        "sample_size": blocks_observed,
        "sample_threshold": 100,
        "rationale": "Observation window must verify real-world active MEV activity on BSC DEXes (cyclic_count >= 5 or sandwich_count >= 5 in observation window >= 100 blocks, non-DEGENERATE)",
    }

    # Strategy 1: Mempool
    mempool_gates = [expr_e1, expr_e2, expr_e3, expr_e4]
    m_missing_or_insufficient = [g for g in mempool_gates if g["status"] in ("MISSING_DATA", "INSUFFICIENT_SAMPLE")]
    m_failing = [g for g in mempool_gates if g["status"] == "FAIL"]
    m_passing = [g for g in mempool_gates if g["status"] == "PASS"]

    if m_missing_or_insufficient:
        strat_mempool_decision = "INSUFFICIENT_EVIDENCE"
        strat_mempool_summary = (
            f"Strategy mempool evaluated as INSUFFICIENT_EVIDENCE: insufficient sample or missing data in "
            f"[{format_gate_reasons(m_missing_or_insufficient)}]."
        )
    elif m_failing:
        strat_mempool_decision = "NOT_COMPETITIVE_WITH_FREE_INFRA"
        strat_mempool_summary = (
            f"Strategy mempool concluded as NOT_COMPETITIVE_WITH_FREE_INFRA: measured failures in "
            f"[{format_gate_reasons(m_failing)}]. "
            f"Negative conclusion is an acceptable and expected empirical result without whitewashing."
        )
    else:
        strat_mempool_decision = "WORTH_PHASE1"
        strat_mempool_summary = (
            f"Strategy mempool concluded as WORTH_PHASE1: all applicable criteria satisfied: "
            f"[{format_gate_reasons(m_passing)}]."
        )

    strategy_mempool = {
        "strategy_label": "mempool",
        "description": "Mempool pre-execution strategies (frontrun, sandwich, pending transaction arb)",
        "decision": strat_mempool_decision,
        "decision_summary": strat_mempool_summary,
        "applicable_gates": ["E1_PENDING_MEMPOOL_VISIBILITY", "E2_HISTORICAL_STATE_DEPTH", "E3_WILDCARD_LOG_SPAN", "E4_ACTIVE_INCUMBENTS_OBSERVED"],
        "gate_results": {g["name"]: {"status": g["status"], "diff": g["diff"]} for g in mempool_gates},
    }

    # Strategy 2: Backrun (does NOT depend on pending mempool visibility E1)
    backrun_gates = [expr_e2, expr_e3]
    if cyclic_count is None or blocks_observed is None:
        b_e4_status = "MISSING_DATA"
        b_e4_diff = "无法折算，原因是缺少 cyclic_arbitrage 在位者普查数据"
    elif blocks_observed < 100:
        b_e4_status = "INSUFFICIENT_SAMPLE"
        b_e4_diff = f"blocks_observed={blocks_observed} vs required >= 100 (diff={blocks_observed - 100:+d}); 抽样窗口不足标 DEGENERATE"
    elif cyclic_count >= 5:
        b_e4_status = "PASS"
        b_e4_diff = f"cyclic_count={cyclic_count} vs threshold 5 (diff={cyclic_count - 5:+d})"
    else:
        b_e4_status = "FAIL"
        b_e4_diff = f"cyclic_count={cyclic_count} vs threshold 5 (diff={cyclic_count - 5:+d})"

    b_e4_gate_result = {"name": "E4_CYCLIC_BACKRUN_INCUMBENTS", "status": b_e4_status, "diff": b_e4_diff}
    b_all_gates = backrun_gates + [b_e4_gate_result]
    b_missing_or_insufficient = [g for g in b_all_gates if g["status"] in ("MISSING_DATA", "INSUFFICIENT_SAMPLE")]
    b_failing = [g for g in b_all_gates if g["status"] == "FAIL"]
    b_passing = [g for g in b_all_gates if g["status"] == "PASS"]

    if b_missing_or_insufficient:
        strat_backrun_decision = "INSUFFICIENT_EVIDENCE"
        strat_backrun_summary = (
            f"Strategy backrun evaluated as INSUFFICIENT_EVIDENCE: insufficient sample or missing data in "
            f"[{format_gate_reasons(b_missing_or_insufficient)}]."
        )
    elif b_failing:
        strat_backrun_decision = "NOT_COMPETITIVE_WITH_FREE_INFRA"
        strat_backrun_summary = (
            f"Strategy backrun concluded as NOT_COMPETITIVE_WITH_FREE_INFRA: measured failures in "
            f"[{format_gate_reasons(b_failing)}]. "
            f"Negative conclusion is an acceptable and expected empirical result without whitewashing."
        )
    else:
        strat_backrun_decision = "WORTH_PHASE1"
        strat_backrun_summary = (
            f"Strategy backrun concluded as WORTH_PHASE1: all applicable criteria satisfied: "
            f"[{format_gate_reasons(b_passing)}]."
        )

    strategy_backrun = {
        "strategy_label": "backrun",
        "description": "Post-trade backrun strategies (block-level state and cyclic arbitrage on swap events; does not depend on pending mempool visibility)",
        "decision": strat_backrun_decision,
        "decision_summary": strat_backrun_summary,
        "applicable_gates": ["E2_HISTORICAL_STATE_DEPTH", "E3_WILDCARD_LOG_SPAN", "E4_ACTIVE_INCUMBENTS_OBSERVED"],
        "gate_results": {
            "E2_HISTORICAL_STATE_DEPTH": {"status": expr_e2["status"], "diff": expr_e2["diff"]},
            "E3_WILDCARD_LOG_SPAN": {"status": expr_e3["status"], "diff": expr_e3["diff"]},
            "E4_ACTIVE_INCUMBENTS_OBSERVED": {"status": b_e4_status, "diff": b_e4_diff},
        },
    }

    # Strategy 3: Other (liquidation and exploratory observation track)
    if liq_count is None:
        liq_eval_summary = "无法折算，原因是缺少 liquidation 在位者普查数据"
        strat_other_decision = "INSUFFICIENT_EVIDENCE"
    elif liq_status == "DEGENERATE" or liq_count == 0:
        liq_eval_summary = (
            f"observed_liquidations={liq_count} in window {blocks_observed} blocks; "
            f"status=DEGENERATE (n=0); 无法折算毛利，原因是 Venus liquidation 缺少链上 oracle 估值日志; "
            f"per Anti-Falsification Rule 3 explicitly flagged DEGENERATE and excluded from affirmative decisions"
        )
        strat_other_decision = "INSUFFICIENT_EVIDENCE"
    else:
        liq_eval_summary = f"observed_liquidations={liq_count} in window {blocks_observed} blocks"
        strat_other_decision = "WORTH_PHASE1" if liq_count >= 5 else "NOT_COMPETITIVE_WITH_FREE_INFRA"

    strategy_other = {
        "strategy_label": "other",
        "description": "Other observation tracks (liquidation and exploratory DEX events)",
        "decision": strat_other_decision,
        "decision_summary": f"Strategy other (liquidation) concluded as {strat_other_decision}: {liq_eval_summary}.",
        "applicable_gates": ["LIQUIDATION_CENSUS_OBSERVATION"],
        "gate_results": {
            "LIQUIDATION_CENSUS_OBSERVATION": {
                "status": "DEGENERATE" if (liq_status == "DEGENERATE" or liq_count == 0) else ("PASS" if liq_count and liq_count >= 5 else "FAIL"),
                "diff": liq_eval_summary,
            }
        },
    }

    strategies = {
        "mempool": strategy_mempool,
        "backrun": strategy_backrun,
        "other": strategy_other,
    }

    # Overall Decision Synthesis across all gates E1-E4
    all_expressions = [expr_e1, expr_e2, expr_e3, expr_e4]
    insufficient_gates = [g for g in all_expressions if g["status"] in ("MISSING_DATA", "INSUFFICIENT_SAMPLE")]
    failing_gates = [g for g in all_expressions if g["status"] == "FAIL"]
    passing_gates = [g for g in all_expressions if g["status"] == "PASS"]

    if insufficient_gates:
        overall_decision = "INSUFFICIENT_EVIDENCE"
        overall_summary = (
            f"Overall decision concluded as INSUFFICIENT_EVIDENCE: insufficient sample or missing data in "
            f"[{format_gate_reasons(insufficient_gates)}]."
        )
    elif failing_gates:
        overall_decision = "NOT_COMPETITIVE_WITH_FREE_INFRA"
        overall_summary = (
            f"Overall decision concluded as NOT_COMPETITIVE_WITH_FREE_INFRA: measured failures in "
            f"[{format_gate_reasons(failing_gates)}]. "
            f"Negative conclusion is an acceptable and expected empirical result without whitewashing."
        )
    else:
        overall_decision = "WORTH_PHASE1"
        overall_summary = (
            f"Overall decision concluded as WORTH_PHASE1: all empirical criteria E1-E4 satisfied with complete evidence: "
            f"[{format_gate_reasons(passing_gates)}]."
        )

    report = {
        "schema_version": "bsc-phase0-decision/1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "decision": overall_decision,
        "decision_summary": overall_summary,
        "citations": CITATIONS,
        "strategies": strategies,
        "by_strategy": strategies,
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
            "expressions": all_expressions,
        },
        "input_manifest": {
            "inputs": input_manifest_entries,
        },
    }

    if write_output:
        out_file = target_reports_dir / "BSC_PHASE0_DECISION.json"
        out_file.parent.mkdir(parents=True, exist_ok=True)
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        print(f"\n[+] Decision Evaluation Complete. Conclusion: {overall_decision}. Saved to {out_file}")

    return report


if __name__ == "__main__":
    evaluate_decision()
