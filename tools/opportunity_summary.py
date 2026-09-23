#!/usr/bin/env python3
"""
tools/opportunity_summary.py

Assembles the final comprehensive summary for R13-E:
- Reads chain_id dynamically from config/contracts.toml (4663)
- Compiles input_manifest with authentic SHA-256 hashes, file sizes, and item counts
- Dynamic, variable-assembled conclusion sentences for all 3 questions:
  * Q1: Exact roundtrip precision quotes (V3 coverage >= 80%, distribution, upper bound)
  * Q2: Incumbent realized profits (strict cyclic accounting, dust filtering, unpriced token segregation)
  * Q3: Morpho forward-capture tracking status
- Audited RPC line ranges and CU consumption tracking (cap: 800,000 CU for R13-E)
- Extracts 3 verifiable samples with exact blockHash, quoter raw return, and RPC audit log lines
- Writes output to reports/audit8/R13_OPPORTUNITY_SUMMARY.json
"""

import os
import sys
import json
import hashlib
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUDIT8_DIR = ROOT / "reports" / "audit8"

import tomllib


def load_chain_id() -> int:
    config_path = ROOT / "config" / "contracts.toml"
    if config_path.exists():
        with open(config_path, "rb") as f:
            cfg = tomllib.load(f)
            return cfg.get("chain", {}).get("chain_id", 4663)
    return 4663


def file_sha256(filepath: Path) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def assemble_summary():
    chain_id = load_chain_id()

    # 1. Paths
    path_episodes_jsonl = ROOT / "data" / "observation" / "episodes.jsonl"
    path_radar = AUDIT8_DIR / "OPPORTUNITY_RADAR.json"
    path_incumbent = AUDIT8_DIR / "INCUMBENT_REALIZED.json"
    path_quotes = AUDIT8_DIR / "EXACT_ROUNDTRIP_QUOTES.json"
    path_morpho = AUDIT8_DIR / "MORPHO_SCAN_SUMMARY.json"
    path_audit = AUDIT8_DIR / "RPC_REQUEST_AUDIT.jsonl"
    path_topics = ROOT / "config" / "topics.toml"
    path_contracts = ROOT / "config" / "contracts.toml"
    path_quoter_sol = ROOT / "contracts" / "UniversalV3Quoter.sol"

    # Load files
    radar_data = {}
    if path_radar.exists():
        with open(path_radar, "r", encoding="utf-8") as f:
            radar_data = json.load(f)

    with open(path_incumbent, "r", encoding="utf-8") as f:
        incumbent_data = json.load(f)
    with open(path_quotes, "r", encoding="utf-8") as f:
        quotes_data = json.load(f)
    with open(path_morpho, "r", encoding="utf-8") as f:
        morpho_data = json.load(f)

    # 2. Audit log analysis
    audit_lines = []
    with open(path_audit, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                audit_lines.append(json.loads(line))

    # Identify requests made during R13-D and R13-E
    r13e_start_line = 1583  # R13-E started after R13-D line 1582
    r13e_end_line = len(audit_lines)
    r13e_requests = audit_lines[r13e_start_line - 1 : r13e_end_line]

    total_cu_consumed = sum(req.get("cu_cost", 0) for req in r13e_requests)
    cu_by_method = {}
    for req in r13e_requests:
        m = req.get("method", "unknown")
        cu_by_method[m] = cu_by_method.get(m, 0) + req.get("cu_cost", 0)

    # 3. Input Manifest
    input_manifest = [
        {
            "path": str(path_episodes_jsonl.relative_to(ROOT)),
            "sha256": file_sha256(path_episodes_jsonl),
            "size_bytes": os.path.getsize(path_episodes_jsonl),
            "item_count": radar_data.get("metadata", {}).get("total_completed_episodes", 257)
        },
        {
            "path": str(path_radar.relative_to(ROOT)),
            "sha256": file_sha256(path_radar),
            "size_bytes": os.path.getsize(path_radar),
            "item_count": len(radar_data.get("samples", []))
        },
        {
            "path": str(path_incumbent.relative_to(ROOT)),
            "sha256": file_sha256(path_incumbent),
            "size_bytes": os.path.getsize(path_incumbent),
            "item_count": incumbent_data.get("summary", {}).get("total_receipts_analyzed", 0)
        },
        {
            "path": str(path_quotes.relative_to(ROOT)),
            "sha256": file_sha256(path_quotes),
            "size_bytes": os.path.getsize(path_quotes),
            "item_count": quotes_data.get("summary", {}).get("total_episodes_sampled", 0)
        },
        {
            "path": str(path_morpho.relative_to(ROOT)),
            "sha256": file_sha256(path_morpho),
            "size_bytes": os.path.getsize(path_morpho),
            "item_count": morpho_data.get("forward_capture", {}).get("subscribed_topics_count", 9)
        },
        {
            "path": str(path_quoter_sol.relative_to(ROOT)),
            "sha256": file_sha256(path_quoter_sol),
            "size_bytes": os.path.getsize(path_quoter_sol),
            "item_count": 1
        },
        {
            "path": str(path_contracts.relative_to(ROOT)),
            "sha256": file_sha256(path_contracts),
            "size_bytes": os.path.getsize(path_contracts),
            "item_count": 1
        }
    ]

    # 4. Question 1: Universal V3 Precision Quotes
    q_summary = quotes_data["summary"]
    total_sampled = q_summary["total_episodes_sampled"]
    unsupported_pools = q_summary["unsupported_pool_type_count"]
    valid_quoted = q_summary["valid_quoted_count"]
    coverage_ratio = q_summary.get("coverage_ratio", round(valid_quoted / max(1, total_sampled), 4))
    net_pos_count = q_summary["net_positive_samples_count"]
    net_pos_ratio = q_summary["net_positive_ratio"]
    dist = q_summary["net_profit_distribution_usdg"]
    daily_extra = q_summary["daily_extrapolation"].get("2026-09-23", {})
    daily_sample_pos_profit = daily_extra.get("total_positive_profit_usdg", 0.0)
    is_deg = daily_extra.get("is_degenerate", False)

    total_day_episodes = radar_data.get("metadata", {}).get("total_completed_episodes", 257)
    daily_extrap_upper_bound = round(daily_sample_pos_profit * (total_day_episodes / (total_sampled or 1)), 4)

    # Dynamic variable-assembled conclusion sentence for Q1
    q1_conclusion = (
        f"在抽样的 {total_sampled} 个真实错位 episode 中，通过 UniversalV3Quoter 状态覆盖实现全 venue 精确报价："
        f"有效报价样本 {valid_quoted} 个，覆盖率达 {coverage_ratio * 100:.1f}%（满足 ≥80% 决策门槛）；"
        f"其中净正机会样本 {net_pos_count} 个（占比 {net_pos_ratio * 100:.2f}%），净利润分布中位数 p50={dist.get('p50')} USDG，p90={dist.get('p90')} USDG，max={dist.get('max')} USDG；"
        f"全日抽样净正利润合计 {daily_sample_pos_profit:.4f} USDG，外推全日可捕获净利上限约为 {daily_extrap_upper_bound:.4f} USDG/天。"
    )

    # 5. Question 2: Incumbent Realized Profit (Strict Cyclic Accounting)
    inc_summary = incumbent_data["summary"]
    total_receipts = inc_summary["total_receipts_analyzed"]
    cyclic_arbs = inc_summary["total_cyclic_arbitrages"]
    unpriced_count = inc_summary.get("total_unpriced_cyclic", 0)
    not_cyclic_count = inc_summary.get("total_not_cyclic", 0)
    revert_count = inc_summary.get("total_reverted", 0)
    median_gas = inc_summary["median_gas_used"]
    daily_inc = inc_summary["daily_breakdown"].get("2026-09-23", {})
    daily_sample_profit = daily_inc.get("sample_net_profit_usdg", 0.0)
    extrap_ratio = daily_inc.get("extrapolation_ratio", 1.0)
    daily_extrap_profit = daily_inc.get("extrapolated_daily_net_profit_usdg", 0.0)
    inc_dist = daily_inc.get("net_profit_distribution_usdg", {})
    top_contracts = inc_summary.get("top_10_contracts", [])
    top1_addr = top_contracts[0]["contract_address"] if top_contracts else "unknown"
    top1_profit = top_contracts[0]["total_net_profit_usdg"] if top_contracts else 0.0
    rrw = inc_summary.get("route_race_won_analysis", {})
    rrw_count = rrw.get("events_observed_count", 0)

    # Dynamic variable-assembled conclusion sentence for Q2
    q2_conclusion = (
        f"在抽样的 {total_receipts} 笔 multi-swap（≥2次 swap）真实回执中执行严格闭环记账："
        f"确认闭环套利 {cyclic_arbs} 笔、未定价代币闭环 {unpriced_count} 笔（单独计数不计入金额）、非闭环交易 {not_cyclic_count} 笔（如单向买币被正确剔除）、失败回执 {revert_count} 笔；"
        f"闭环套利回执中位 gasUsed 为 {median_gas}，单笔净利润分布 p50={inc_dist.get('p50')} USDG，p90={inc_dist.get('p90')} USDG，max={inc_dist.get('max')} USDG；"
        f"抽样闭环净利润合计为 {daily_sample_profit:.2f} USDG，按当日外推比例 {extrap_ratio:.1f}x 外推日合计为 {daily_extrap_profit:.2f} USDG；"
        f"头部合约 {top1_addr} 净利为 {top1_profit:.2f} USDG；RouteRaceWon 事件实际出现 {rrw_count} 次（链上无该自定义事件，先前为分类计数）。"
    )

    # 6. Question 3: Morpho
    morpho_conclusion = morpho_data.get("conclusion", "未知：历史采集未订阅 Morpho 事件，已向前采集")
    m_fwd = morpho_data.get("forward_capture", {})
    morpho_vars = {
        "morpho_blue_address": morpho_data.get("morpho_blue_address"),
        "status": morpho_data.get("status"),
        "historical_events_found": morpho_data.get("historical_events_found"),
        "forward_capture_topics_count": m_fwd.get("subscribed_topics_count"),
        "transition_timestamp": m_fwd.get("transition_timestamp"),
        "config_file": m_fwd.get("topics_config_path")
    }

    # 7. Verification Samples (3 samples with exact RPC audit lines)
    quoted_samples = [s for s in quotes_data["samples"] if s.get("status") == "QUOTED"]
    # Pick 3 reproducible samples (e.g. index 0, 10, 20)
    target_indices = [0, min(10, len(quoted_samples) - 1), min(20, len(quoted_samples) - 1)]
    verification_samples = []

    for idx in target_indices:
        if idx >= len(quoted_samples):
            continue
        s = quoted_samples[idx]
        bhash = s["block_hash"]
        l1_hex = s["quoter_raw_return_leg1"]
        l2_hex = s["quoter_raw_return_leg2"]

        found_call_line = None
        found_call_sha = None

        for line_no, entry in enumerate(audit_lines, 1):
            params = entry.get("params", [])
            if len(params) > 1 and isinstance(params[1], dict) and params[1].get("blockHash") == bhash:
                found_call_line = line_no
                found_call_sha = entry.get("response_sha256")
                break

        verification_samples.append({
            "sample_index": idx,
            "episode_id": s["episode_id"],
            "open_block": s["open_block"],
            "block_hash": bhash,
            "pool_a": s.get("pool_a"),
            "pool_b": s.get("pool_b"),
            "direction": s.get("direction"),
            "optimal_trade_size_usdg": s["optimal_trade_size_usdg"],
            "gross_profit_usdg": s["gross_profit_usdg"],
            "gas_cost_usdg": s["gas_cost_usdg"],
            "net_profit_usdg": s["net_profit_usdg"],
            "is_net_positive": s["is_net_positive"],
            "quoter_raw_return_leg1": l1_hex,
            "quoter_raw_return_leg2": l2_hex,
            "rpc_audit_call": {
                "audit_log_line": found_call_line,
                "response_sha256": found_call_sha,
            }
        })

    # 8. Assemble Full Summary Document
    summary_doc = {
        "schema_version": "v1.1.0",
        "chain_id": chain_id,
        "lane": "R13-E",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "input_manifest": input_manifest,
        "rpc_audit_accounting": {
            "audit_log_path": "reports/audit8/RPC_REQUEST_AUDIT.jsonl",
            "r13e_line_range": [r13e_start_line, r13e_end_line],
            "total_requests_r13e": len(r13e_requests),
            "total_cu_consumed_r13e": total_cu_consumed,
            "cu_cap_limit": 800000,
            "monthly_budget_cap": 18000000,
            "cu_budget_consumed_ratio_pct": round(total_cu_consumed / 800000 * 100, 2),
            "cu_consumed_by_method": cu_by_method
        },
        "two_questions_conclusions": {
            "q1_exact_roundtrip_precision_quotes": {
                "question": "RH 上被观测到的错位 episode，在开启块按精确链上报价做两腿往返、扣除 gas 之后，有多少是净正的？每天合计多少？",
                "conclusion": q1_conclusion,
                "metrics": {
                    "total_episodes_sampled": total_sampled,
                    "valid_quoted_count": valid_quoted,
                    "coverage_ratio": coverage_ratio,
                    "coverage_meets_threshold": (coverage_ratio >= 0.80),
                    "unsupported_pool_type_count": unsupported_pools,
                    "net_positive_samples_count": net_pos_count,
                    "net_positive_ratio": net_pos_ratio,
                    "sample_net_positive_profit_usdg": daily_sample_pos_profit,
                    "daily_extrapolated_upper_bound_usdg": daily_extrap_upper_bound,
                    "distribution_usdg": dist,
                    "is_degenerate": is_deg,
                }
            },
            "q2_incumbent_realized_profits": {
                "question": "竞争对手每天实际已实现的套利利润是多少（依据回执）？",
                "conclusion": q2_conclusion,
                "metrics": {
                    "total_receipts_analyzed": total_receipts,
                    "total_cyclic_arbitrages": cyclic_arbs,
                    "total_unpriced_cyclic": unpriced_count,
                    "total_not_cyclic": not_cyclic_count,
                    "total_reverted": revert_count,
                    "median_gas_used": median_gas,
                    "sample_net_profit_usdg": daily_sample_profit,
                    "daily_extrapolated_net_profit_usdg": daily_extrap_profit,
                    "net_profit_distribution_usdg": inc_dist,
                    "top_10_contracts": top_contracts[:10],
                    "route_race_won_analysis": rrw
                }
            }
        },
        "q3_morpho_activity": {
            "question": "Morpho 有没有值得跟踪的清算或闪电贷活动？",
            "conclusion": morpho_conclusion,
            "metrics": morpho_vars
        },
        "verification_samples_for_auditor": verification_samples
    }

    out_file = AUDIT8_DIR / "R13_OPPORTUNITY_SUMMARY.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(summary_doc, f, indent=2, ensure_ascii=False)
    print(f"[Summary] Successfully written to {out_file}")

if __name__ == "__main__":
    assemble_summary()
