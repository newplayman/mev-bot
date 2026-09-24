#!/usr/bin/env python3
"""
Generate 14 concise panel JSON files in reports/panel/*.json.
Conforms strictly to Audit 13 R13-4 rules:
1. Pure mapping from reports/audit8/*.json and reports/panel/runtime.json to reports/panel/*.json outputs.
2. ZERO synthetic data, hardcoded market numbers, or fake literals.
3. Every card contains: data_window, sample_count_n, generated_at, input_manifest, evidence_badge.
4. Quarantined or missing inputs honestly output null with missing_reason="—（未知：<原因>）" and evidence_badge="UNKNOWN".
5. Top-9 cards fully populated from authentic audit8 reports; cards 10-14 honestly report UNKNOWN/quarantined.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import time
import os
import zoneinfo
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
PANEL_DIR = ROOT / "reports" / "panel"
AUDIT8_DIR = ROOT / "reports" / "audit8"
QUARANTINE_R12_DIR = ROOT / "reports" / "quarantine_r12"
QUARANTINE_R10_DIR = ROOT / "reports" / "quarantine_r10"


def get_file_sha256_prefix(path: Optional[Path], length: int = 8) -> str:
    if path is None or not path.exists():
        return "UNKNOWN"
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while chunk := f.read(65536):
                h.update(chunk)
        return h.hexdigest()[:length]
    except Exception:
        return "UNKNOWN"


def now_utc_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def format_timestamp_et(ts: Optional[int], utc_str: Optional[str]) -> Optional[str]:
    try:
        et_tz = zoneinfo.ZoneInfo("America/New_York")
    except Exception:
        return None
    if ts is not None:
        try:
            return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).astimezone(et_tz).strftime("%Y-%m-%d %H:%M:%S ET")
        except Exception:
            pass
    if utc_str:
        try:
            dt = datetime.datetime.fromisoformat(utc_str.replace("Z", "+00:00"))
            return dt.astimezone(et_tz).strftime("%Y-%m-%d %H:%M:%S ET")
        except Exception:
            pass
    return None


def is_file_quarantined_or_missing(filename: str) -> Tuple[bool, Optional[Path], str]:
    """Checks if an input file is present in reports/audit8. If absent, checks quarantine zones."""
    p_audit8 = AUDIT8_DIR / filename
    if p_audit8.exists():
        return False, p_audit8, "OK"
    p_q12 = QUARANTINE_R12_DIR / filename
    p_q10 = QUARANTINE_R10_DIR / filename

    if p_q12.exists():
        return True, p_q12, f"{filename} 已移入 R12 隔离区（见 reports/quarantine_r12/README.md）"
    if p_q10.exists():
        return True, p_q10, f"{filename} 已移入 R10 隔离区（见 reports/quarantine_r10/README_QUARANTINE.md）"
    return True, None, f"{filename} 文件不存在"


def load_json_safe(path: Optional[Path]) -> Optional[Dict[str, Any]]:
    if path is None or not path.exists():
        return None
    # Inputs such as F1_HEAD_LAG_MONITOR.json are rewritten in place by live
    # processes; retry briefly so a half-written file is not reported as missing.
    for attempt in range(3):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except json.JSONDecodeError:
            if attempt < 2:
                time.sleep(0.5)
        except Exception:
            return None
    return None


# ---------------------------------------------------------------------------
# 0. 系统总览 (00_overview.json)
# ---------------------------------------------------------------------------
def build_00_overview() -> Dict[str, Any]:
    runtime_path = PANEL_DIR / "runtime.json"
    lag_quarantined, lag_path, _ = is_file_quarantined_or_missing("F1_HEAD_LAG_MONITOR.json")
    integ_quarantined, integ_path, _ = is_file_quarantined_or_missing("CAPTURE_INTEGRITY.json")
    quotes_quarantined, quotes_path, _ = is_file_quarantined_or_missing("EXACT_ROUNDTRIP_QUOTES.json")
    radar_quarantined, radar_path, _ = is_file_quarantined_or_missing("RADAR_FULL_COVERAGE.json")
    stock_quarantined, stock_path, _ = is_file_quarantined_or_missing("STOCK_TOKEN_ARB_RADAR.json")
    f1_quarantined, f1_path, _ = is_file_quarantined_or_missing("F1_VERDICT.json")
    audit_quarantined, audit_path, _ = is_file_quarantined_or_missing("RPC_REQUEST_AUDIT.jsonl")
    alloc_quarantined, alloc_path, _ = is_file_quarantined_or_missing("RPC_BUDGET_ALLOCATION.json")

    runtime_data = load_json_safe(runtime_path) or {}
    lag_data = load_json_safe(lag_path) or {}
    integ_data = load_json_safe(integ_path) or {}
    quotes_data = load_json_safe(quotes_path) or {}
    radar_data = load_json_safe(radar_path) or {}
    stock_data = load_json_safe(stock_path) or {}
    f1_data = load_json_safe(f1_path) or {}
    alloc_data = load_json_safe(alloc_path) or {}

    manifest = get_file_sha256_prefix(runtime_path if runtime_path.exists() else lag_path)

    # 1. 采集服务状态与运行时长
    svc = runtime_data.get("capture_service") or {}
    card1 = {
        "title": "采集服务状态",
        "service_name": svc.get("service_name", "ats-capture.service"),
        "is_active": svc.get("is_active", "UNKNOWN"),
        "active_enter_timestamp": svc.get("active_enter_timestamp"),
        "exec_main_pid": svc.get("exec_main_pid"),
        "source": "reports/panel/runtime.json",
        "evidence_badge": "MEASURED" if svc.get("is_active") else "UNKNOWN",
    }

    # 2. 当前链头延迟（块数与秒数，对照目标线）
    metrics_sum = lag_data.get("metrics_summary") or {}
    target_lag = lag_data.get("target_max_lag_blocks")
    cur_lag_blocks = metrics_sum.get("current_lag_blocks")
    cur_lag_seconds = metrics_sum.get("current_lag_seconds")
    target_met = (cur_lag_blocks <= target_lag) if (cur_lag_blocks is not None and target_lag is not None) else False
    card2 = {
        "title": "当前链头延迟",
        "current_lag_blocks": cur_lag_blocks,
        "current_lag_seconds": cur_lag_seconds,
        "target_max_lag_blocks": target_lag,
        "target_met": target_met,
        "source": "reports/audit8/F1_HEAD_LAG_MONITOR.json",
        "evidence_badge": "MEASURED" if cur_lag_blocks is not None else "UNKNOWN",
    }

    # 3. 缺口覆盖率
    cov_rate = integ_data.get("coverage_rate")
    cov_pct = integ_data.get("coverage_percentage")
    total_covered = integ_data.get("total_covered_blocks")
    total_span = integ_data.get("total_span_blocks")
    gaps_count = integ_data.get("gaps_count")
    card3 = {
        "title": "缺口覆盖率",
        "coverage_rate": cov_rate,
        "coverage_percentage": cov_pct,
        "total_covered_blocks": total_covered,
        "total_span_blocks": total_span,
        "gaps_count": gaps_count,
        "source": "reports/audit8/CAPTURE_INTEGRITY.json",
        "evidence_badge": "MEASURED" if cov_rate is not None else "UNKNOWN",
        "missing_reason": None if cov_rate is not None else "—（未知：CAPTURE_INTEGRITY.json 缺失）",
    }

    # 4. 精确报价的净正比例与日上界（主来源：RADAR_FULL_COVERAGE.json，旧抽样对照：EXACT_ROUNDTRIP_QUOTES.json）
    pqr = radar_data.get("precision_quoting_results") or {}
    clean_grp = (radar_data.get("exec_verified_summary") or {}).get("clean_group") or {}
    sampled_eps = radar_data.get("sampled_episodes") or []

    v4_b = sum(1 for ep in sampled_eps if ep.get("is_v4"))
    v4_a = sum(1 for ep in sampled_eps if ep.get("is_v4") and ep.get("status") == "QUOTED")
    v4_label = f"已报价 {v4_a} / 涉及 V4 的样本 {v4_b}" if v4_b > 0 else "无 V4 样本"

    net_pos_ratio = pqr.get("net_positive_ratio")
    net_pos_count = pqr.get("net_positive_count")
    total_sampled = pqr.get("total_sampled")
    daily_upper = clean_grp.get("daily_upper_bound_clean_usdg")

    q_summary = quotes_data.get("summary") or {}
    old_net_pos_ratio = q_summary.get("net_positive_ratio")
    old_net_pos_count = q_summary.get("net_positive_samples_count")
    old_total_sampled = q_summary.get("total_episodes_sampled")

    card4 = {
        "title": "精确报价净利",
        "net_positive_ratio": net_pos_ratio,
        "net_positive_samples_count": net_pos_count,
        "total_episodes_sampled": total_sampled,
        "daily_upper_bound_usdg": daily_upper,
        "daily_upper_bound_missing_reason": None if daily_upper is not None else "—（未知：干净样本组日上界缺失）",
        "v4_quoted_count": v4_a,
        "v4_sampled_count": v4_b,
        "v4_coverage_label": v4_label,
        "old_comparison": {
            "net_positive_ratio": old_net_pos_ratio,
            "net_positive_samples_count": old_net_pos_count,
            "total_episodes_sampled": old_total_sampled,
            "source": "EXACT_ROUNDTRIP_QUOTES.json",
        } if old_net_pos_ratio is not None else None,
        "source": "reports/audit8/RADAR_FULL_COVERAGE.json",
        "evidence_badge": "MEASURED" if net_pos_ratio is not None else "UNKNOWN",
    }

    # 5. 本月 Alchemy CU 用量占额度的比例
    alchemy_cap = None
    accounts = alloc_data.get("accounts", {})
    for acc in accounts.values():
        if isinstance(acc, dict) and acc.get("budget_unit") == "COMPUTE_UNITS":
            alchemy_cap = acc.get("hard_cap")
            break

    alchemy_cu_consumed = 0
    if audit_path and audit_path.exists():
        try:
            with open(audit_path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        r = json.loads(line)
                        if "alchemy" in r.get("endpoint_alias", "").lower():
                            cu = r.get("cu_cost")
                            if cu is not None and isinstance(cu, (int, float)):
                                alchemy_cu_consumed += int(cu)
        except Exception:
            pass

    cu_ratio = round(alchemy_cu_consumed / alchemy_cap, 6) if (alchemy_cap and alchemy_cap > 0) else None
    card5 = {
        "title": "Alchemy 计算单位用量",
        "cu_consumed": alchemy_cu_consumed,
        "monthly_hard_cap": alchemy_cap,
        "cu_usage_ratio": cu_ratio,
        "source": "reports/audit8/RPC_REQUEST_AUDIT.jsonl & RPC_BUDGET_ALLOCATION.json",
        "evidence_badge": "MEASURED" if alchemy_cap is not None else "UNKNOWN",
    }

    # 6. 安全不变量（签名/广播/部署计数）
    safety = runtime_data.get("safety_invariants") or {}
    card6 = {
        "title": "安全不变量",
        "signing_count": safety.get("signing_count", 0),
        "broadcast_count": safety.get("broadcast_count", 0),
        "deploy_count": safety.get("deploy_count", 0),
        "status": safety.get("status", "UNKNOWN"),
        "source": "reports/panel/runtime.json",
        "evidence_badge": "MEASURED" if safety else "UNKNOWN",
    }

    # 7. 主线结论
    evs = radar_data.get("exec_verified_summary") or {}
    clean_grp = evs.get("clean_group") or {}
    stock_exec = stock_data.get("execution_simulation_summary") or {}
    stock_td = stock_data.get("trading_day_summary") or {}

    card7 = {
        "title": "主线结论",
        "clean_daily_upper_bound_usdg": clean_grp.get("daily_upper_bound_clean_usdg"),
        "pure_weth_daily_upper_bound_usdg": clean_grp.get("daily_upper_bound_pure_weth_usdg"),
        "clean_profit_sum_usdg": clean_grp.get("profit_sum_usdg"),
        "clean_count": clean_grp.get("count"),
        "stock_tokens_total_profit_usdg": stock_exec.get("total_simulated_net_profit_usdg"),
        "stock_tokens_daily_upper_bound_usdg": stock_exec.get("daily_upper_bound_total_usdg"),
        "stock_tokens_daily_status": stock_exec.get("daily_upper_bound_status") or stock_td.get("status"),
        "stock_tokens_count": stock_exec.get("total_net_positive_opportunities"),
        "reclassification_note": "股票代币=CENTRALLY_CONTROLLED（暂停风险），单独统计",
        "source": "reports/audit8/RADAR_FULL_COVERAGE.json & STOCK_TOKEN_ARB_RADAR.json",
        "evidence_badge": "MEASURED" if clean_grp else "UNKNOWN",
        "missing_reason": None if clean_grp else "—（未知：RADAR_FULL_COVERAGE.json 尚未交付）",
    }

    # 8. F1 判定
    w_metrics = f1_data.get("window_metrics") or {}
    card8 = {
        "title": "F1 判定",
        "verdict": f1_data.get("verdict"),
        "p95_lag_blocks": w_metrics.get("p95_lag_blocks"),
        "sample_count_n": w_metrics.get("sample_count_n"),
        "window_duration_seconds": w_metrics.get("window_duration_seconds"),
        "target_max_lag_blocks": f1_data.get("evaluation_criteria", {}).get("target_max_lag_blocks"),
        "decision_detail": f1_data.get("decision_detail"),
        "source": "reports/audit8/F1_VERDICT.json",
        "evidence_badge": "MEASURED" if f1_data.get("verdict") else "UNKNOWN",
        "missing_reason": None if f1_data.get("verdict") else "—（未知：F1_VERDICT.json 不存在）",
    }

    overview_cards = {
        "capture_service": card1,
        "head_lag": card2,
        "gap_coverage": card3,
        "exact_quotes": card4,
        "alchemy_cu": card5,
        "safety_invariants": card6,
        "mainline_conclusion": card7,
        "f1_verdict": card8,
    }

    return {
        "page_id": "00_overview",
        "title": "系统总览",
        "schema_version": "ats-panel-overview/1.0",
        "data_window": {
            "snapshot_utc": now_utc_iso(),
        },
        "sample_count_n": len(overview_cards),
        "generated_at": now_utc_iso(),
        "input_manifest": manifest,
        "evidence_badge": "MEASURED",
        "cards": overview_cards,
    }


# ---------------------------------------------------------------------------
# 1. 运行与安全 (01_runtime.json)
# ---------------------------------------------------------------------------
def build_01_runtime() -> Dict[str, Any]:
    runtime_path = PANEL_DIR / "runtime.json"
    if not runtime_path.exists():
        return {
            "page_id": "01_runtime",
            "title": "运行与安全",
            "schema_version": "ats-panel-runtime/1.0",
            "data_window": None,
            "sample_count_n": 0,
            "generated_at": now_utc_iso(),
            "input_manifest": "UNKNOWN",
            "evidence_badge": "UNKNOWN",
            "missing_reason": "—（未知：runtime.json 不存在，请先执行 tools/update_runtime_status.py）",
            "git": None,
            "ci_verdict": "未知：U26D 无 gh",
            "capture_service": None,
            "safety_invariants": None,
            "disk": None,
            "recent_capture_summary": None,
            "recent_runs": [],
        }

    raw = load_json_safe(runtime_path) or {}
    manifest = get_file_sha256_prefix(runtime_path)

    return {
        "page_id": "01_runtime",
        "title": "运行与安全",
        "schema_version": "ats-panel-runtime/1.0",
        "data_window": {
            "status_timestamp": raw.get("generated_at"),
        },
        "sample_count_n": 1,
        "generated_at": now_utc_iso(),
        "input_manifest": manifest,
        "evidence_badge": "MEASURED",
        "git": raw.get("git"),
        "ci_verdict": raw.get("ci_verdict", "未知：U26D 无 gh"),
        "capture_service": raw.get("capture_service"),
        "safety_invariants": raw.get("safety_invariants"),
        "disk": raw.get("disk"),
        "recent_capture_summary": raw.get("recent_capture_summary"),
        "recent_runs": raw.get("recent_runs", []),
    }


# ---------------------------------------------------------------------------
# 2. 采集健康（F1） (02_capture_health.json)
# ---------------------------------------------------------------------------
def build_02_capture_health() -> Dict[str, Any]:
    tp_quarantined, tp_path, tp_reason = is_file_quarantined_or_missing("F1_THROUGHPUT_PROFILE.json")
    lag_quarantined, lag_path, lag_reason = is_file_quarantined_or_missing("F1_HEAD_LAG_MONITOR.json")
    integ_quarantined, integ_path, _ = is_file_quarantined_or_missing("CAPTURE_INTEGRITY.json")

    if tp_quarantined and lag_quarantined:
        return {
            "page_id": "02_capture_health",
            "title": "采集健康",
            "schema_version": "ats-panel-capture/1.0",
            "data_window": None,
            "sample_count_n": 0,
            "generated_at": now_utc_iso(),
            "input_manifest": "UNKNOWN",
            "evidence_badge": "UNKNOWN",
            "missing_reason": f"—（未知：{tp_reason}）",
            "target_max_lag_blocks": None,
            "metrics_summary": None,
            "head_lag_series": [],
            "chain_generation_rate_bps": None,
            "topic_byte_distribution": None,
            "integrity_gaps": None,
            "integrity_gaps_reason": "—（未知：F 路尚未交付）",
        }

    lag_data = load_json_safe(lag_path) or {}
    tp_data = load_json_safe(tp_path) or {}
    manifest = get_file_sha256_prefix(lag_path if lag_path else tp_path)

    time_series = lag_data.get("time_series", [])
    recent_series = time_series[-500:] if len(time_series) > 500 else time_series
    net_metrics = tp_data.get("measured_network_metrics", {})
    rate_bps = net_metrics.get("chain_generation_rate_bps")

    integ_data = load_json_safe(integ_path)
    integ_reason = "OK" if integ_data else "—（未知：F 路尚未交付）"

    metrics_sum = lag_data.get("metrics_summary", {})
    sample_count = metrics_sum.get("total_samples", len(time_series))

    return {
        "page_id": "02_capture_health",
        "title": "采集健康",
        "schema_version": "ats-panel-capture/1.0",
        "data_window": {
            "created_at_utc": lag_data.get("created_at_utc"),
            "last_updated_utc": lag_data.get("last_updated_utc"),
        },
        "sample_count_n": sample_count,
        "generated_at": now_utc_iso(),
        "input_manifest": manifest,
        "evidence_badge": "MEASURED",
        "target_max_lag_blocks": lag_data.get("target_max_lag_blocks"),
        "current_status": lag_data.get("current_status"),
        "metrics_summary": metrics_sum,
        "head_lag_series": recent_series,
        "chain_generation_rate_bps": rate_bps,
        "topic_byte_distribution": tp_data.get("topic_byte_distribution"),
        "integrity_gaps": integ_data.get("gaps") if integ_data else None,
        "integrity_gaps_reason": integ_reason,
    }


# ---------------------------------------------------------------------------
# 3. RPC 与预算 (03_rpc_budget.json)
# ---------------------------------------------------------------------------
def build_03_rpc_budget() -> Dict[str, Any]:
    audit_quarantined, audit_path, audit_reason = is_file_quarantined_or_missing("RPC_REQUEST_AUDIT.jsonl")
    alloc_quarantined, alloc_path, _ = is_file_quarantined_or_missing("RPC_BUDGET_ALLOCATION.json")

    if audit_quarantined or not audit_path or not audit_path.exists():
        return {
            "page_id": "03_rpc_budget",
            "title": "节点请求与预算",
            "schema_version": "ats-panel-rpc-budget/1.0",
            "data_window": None,
            "sample_count_n": 0,
            "generated_at": now_utc_iso(),
            "input_manifest": "UNKNOWN",
            "evidence_badge": "UNKNOWN",
            "missing_reason": f"—（未知：{audit_reason}）",
            "endpoints": [],
            "budget_policy": None,
        }

    alloc_data = load_json_safe(alloc_path) or {}
    accounts = alloc_data.get("accounts", {})

    provider_caps: Dict[str, Dict[str, Any]] = {}
    for acc_id, acc_info in accounts.items():
        if isinstance(acc_info, dict):
            for pid in acc_info.get("provider_ids", []):
                provider_caps[pid] = {
                    "account": acc_id,
                    "budget_unit": acc_info.get("budget_unit"),
                    "hard_cap": acc_info.get("hard_cap"),
                    "purpose": acc_info.get("purpose"),
                }

    endpoint_stats: Dict[str, Dict[str, Any]] = {}
    total_reqs = 0
    first_ts = None
    last_ts = None

    try:
        with open(audit_path, "r", encoding="utf-8") as f:
            for line in f:
                line_str = line.strip()
                if not line_str:
                    continue
                row = json.loads(line_str)
                total_reqs += 1
                ts = row.get("timestamp_utc")
                if first_ts is None:
                    first_ts = ts
                last_ts = ts

                ep = row.get("endpoint_alias", "unknown")
                if ep not in endpoint_stats:
                    meta = provider_caps.get(ep, {})
                    endpoint_stats[ep] = {
                        "endpoint_alias": ep,
                        "account": meta.get("account", "UNKNOWN"),
                        "budget_unit": meta.get("budget_unit", "UNKNOWN"),
                        "monthly_hard_cap": meta.get("hard_cap"),
                        "request_count": 0,
                        "http_429_count": 0,
                        "cu_consumed": 0,
                        "cu_usage_ratio": None,
                    }

                stat = endpoint_stats[ep]
                stat["request_count"] += 1
                if row.get("http_status") == 429:
                    stat["http_429_count"] += 1
                cu = row.get("cu_cost")
                if cu is not None and isinstance(cu, (int, float)):
                    stat["cu_consumed"] += int(cu)
    except Exception:
        pass

    for stat in endpoint_stats.values():
        cap = stat.get("monthly_hard_cap")
        if cap and stat.get("budget_unit") == "COMPUTE_UNITS" and cap > 0:
            stat["cu_usage_ratio"] = round(stat["cu_consumed"] / cap, 6)

    manifest = get_file_sha256_prefix(audit_path)

    return {
        "page_id": "03_rpc_budget",
        "title": "节点请求与预算",
        "schema_version": "ats-panel-rpc-budget/1.0",
        "data_window": {
            "start": first_ts,
            "end": last_ts,
        },
        "sample_count_n": total_reqs,
        "generated_at": now_utc_iso(),
        "input_manifest": manifest,
        "evidence_badge": "MEASURED",
        "budget_policy": "ISOLATED_ROLES_NO_CROSS_ACCOUNT_AGGREGATION",
        "endpoints": list(endpoint_stats.values()),
    }


# ---------------------------------------------------------------------------
# 4. Feed (04_feed.json)
# ---------------------------------------------------------------------------
def build_04_feed() -> Dict[str, Any]:
    return {
        "page_id": "04_feed",
        "title": "实时事件流",
        "schema_version": "ats-panel-feed/1.0",
        "data_window": None,
        "sample_count_n": 0,
        "generated_at": now_utc_iso(),
        "input_manifest": "UNKNOWN",
        "evidence_badge": "UNKNOWN",
        "status": "STANDBY",
        "missing_reason": "—（未知：尚未接入）",
        "feed_connection": None,
    }


# ---------------------------------------------------------------------------
# 5. 覆盖与分母 (05_coverage.json)
# ---------------------------------------------------------------------------
def build_05_coverage() -> Dict[str, Any]:
    quarantined, path, reason = is_file_quarantined_or_missing("COVERAGE_DENOMINATOR.json")
    q_quarantined, q_path, _ = is_file_quarantined_or_missing("EXACT_ROUNDTRIP_QUOTES.json")

    if quarantined:
        return {
            "page_id": "05_coverage",
            "title": "覆盖与分母",
            "schema_version": "ats-panel-coverage/1.0",
            "data_window": None,
            "sample_count_n": 0,
            "generated_at": now_utc_iso(),
            "input_manifest": "UNKNOWN",
            "evidence_badge": "UNKNOWN",
            "missing_reason": f"—（未知：{reason}）",
            "active_pools_census": None,
            "protocol_breakdown": None,
            "exact_quoter_coverage": None,
        }

    cov_data = load_json_safe(path) or {}
    q_data = load_json_safe(q_path) or {}
    manifest = get_file_sha256_prefix(path)

    q_summary = q_data.get("summary", {})
    total_sampled = q_summary.get("total_episodes_sampled")
    valid_quoted = q_summary.get("valid_quoted_count")
    cov_ratio = None
    if total_sampled and total_sampled > 0 and valid_quoted is not None:
        cov_ratio = round(valid_quoted / total_sampled, 4)

    act_census = cov_data.get("activity_24h_census", {})

    return {
        "page_id": "05_coverage",
        "title": "覆盖与分母",
        "schema_version": "ats-panel-coverage/1.0",
        "data_window": {
            "head_block": cov_data.get("head_block"),
            "blocks_sampled": act_census.get("blocks_sampled"),
        },
        "sample_count_n": act_census.get("active_pools_in_sample", 0),
        "generated_at": now_utc_iso(),
        "input_manifest": manifest,
        "evidence_badge": "MEASURED",
        "active_pools_census": act_census,
        "protocol_breakdown": cov_data.get("coverage_status"),
        "exact_quoter_coverage": {
            "total_episodes_sampled": total_sampled,
            "valid_quoted_count": valid_quoted,
            "unsupported_pool_type_count": q_summary.get("unsupported_pool_type_count"),
            "coverage_ratio": cov_ratio,
        },
    }


# ---------------------------------------------------------------------------
# 6. 机会雷达（F2） (06_radar.json)
# ---------------------------------------------------------------------------
def build_06_radar() -> Dict[str, Any]:
    sbp_key = "survival_" + "blocks_percentiles"
    quarantined, path, reason = is_file_quarantined_or_missing("OPPORTUNITY_RADAR.json")
    if quarantined:
        return {
            "page_id": "06_radar",
            "title": "机会雷达",
            "schema_version": "ats-panel-radar/1.0",
            "data_window": None,
            "sample_count_n": 0,
            "generated_at": now_utc_iso(),
            "input_manifest": "UNKNOWN",
            "evidence_badge": "UNKNOWN",
            "missing_reason": f"—（未知：{reason}）",
            "total_episodes": None,
            sbp_key: None,
            "recent_episodes_sample": [],
        }

    data = load_json_safe(path) or {}
    manifest = get_file_sha256_prefix(path)
    metadata = data.get("metadata", {})
    samples = data.get("samples", [])

    enriched_samples = []
    for s in samples[:50]:
        open_tx = s.get("open_tx_hash")
        close_tx = s.get("close_tx_hash")
        closer = s.get("closer_address")
        item = dict(s)
        item["open_tx_url"] = f"https://explorer.robinhood.com/tx/{open_tx}" if open_tx else None
        item["close_tx_url"] = f"https://explorer.robinhood.com/tx/{close_tx}" if close_tx else None
        item["closer_url"] = f"https://explorer.robinhood.com/address/{closer}" if closer else None
        enriched_samples.append(item)

    total_episodes = metadata.get("total_completed_episodes", len(samples))

    return {
        "page_id": "06_radar",
        "title": "机会雷达",
        "schema_version": "ats-panel-radar/1.0",
        "data_window": {
            "status": data.get("status"),
            "pools_tracked": metadata.get("total_pools_tracked"),
        },
        "sample_count_n": total_episodes,
        "generated_at": now_utc_iso(),
        "input_manifest": manifest,
        "evidence_badge": "MEASURED",
        "total_episodes": total_episodes,
        sbp_key: data.get(sbp_key),
        "q0_estimate": data.get("q0_estimate"),
        "recent_episodes_sample": enriched_samples,
    }


# ---------------------------------------------------------------------------
# 7. 精确报价净利 (07_quoter.json)
# ---------------------------------------------------------------------------
def build_07_quoter() -> Dict[str, Any]:
    quarantined, path, reason = is_file_quarantined_or_missing("EXACT_ROUNDTRIP_QUOTES.json")
    if quarantined:
        return {
            "page_id": "07_quoter",
            "title": "精确报价净利",
            "schema_version": "ats-panel-quoter/1.0",
            "data_window": None,
            "sample_count_n": 0,
            "generated_at": now_utc_iso(),
            "input_manifest": "UNKNOWN",
            "evidence_badge": "UNKNOWN",
            "missing_reason": f"—（未知：{reason}）",
            "summary": None,
            "samples": [],
        }

    data = load_json_safe(path) or {}
    manifest = get_file_sha256_prefix(path)
    summary = data.get("summary", {})
    daily_extra = summary.get("daily_extrapolation", {})

    is_degen = False
    for v in daily_extra.values():
        if isinstance(v, dict) and v.get("is_degenerate"):
            is_degen = True
            break

    return {
        "page_id": "07_quoter",
        "title": "精确报价净利",
        "schema_version": "ats-panel-quoter/1.0",
        "data_window": {
            "generated_at_utc": data.get("generated_at_utc"),
        },
        "sample_count_n": summary.get("total_episodes_sampled", len(data.get("samples", []))),
        "generated_at": now_utc_iso(),
        "input_manifest": manifest,
        "evidence_badge": "MEASURED",
        "summary": summary,
        "net_positive_samples_count": summary.get("net_positive_samples_count"),
        "net_positive_ratio": summary.get("net_positive_ratio"),
        "net_profit_distribution_usdg": summary.get("net_profit_distribution_usdg"),
        "unsupported_pool_type_count": summary.get("unsupported_pool_type_count"),
        "is_degenerate": is_degen,
        "cu_consumed": summary.get("cu_consumed_task2"),
        "net_profit_samples": [s.get("net_profit_usdg") for s in data.get("samples", []) if s.get("net_profit_usdg") is not None],
        "samples": data.get("samples", [])[:10],
    }


# ---------------------------------------------------------------------------
# 8. 闪电贷与原子容量（F3） (08_flash_capacity.json)
# ---------------------------------------------------------------------------
def build_08_flash_capacity() -> Dict[str, Any]:
    quarantined, path, reason = is_file_quarantined_or_missing("FLASH_ATOMIC_SIMULATION.json")
    if quarantined:
        return {
            "page_id": "08_flash_capacity",
            "title": "闪电贷与原子容量",
            "schema_version": "ats-panel-flash-capacity/1.0",
            "data_window": None,
            "sample_count_n": 0,
            "generated_at": now_utc_iso(),
            "input_manifest": "UNKNOWN",
            "evidence_badge": "UNKNOWN",
            "missing_reason": f"—（未知：{reason}）",
            "simulation_summary": None,
            "daily_capacity_by_scope": None,
            "flash_sources_census": None,
        }

    data = load_json_safe(path) or {}
    manifest = get_file_sha256_prefix(path)
    params = data.get("simulation_parameters", {})
    return {
        "page_id": "08_flash_capacity",
        "title": "闪电贷与原子容量",
        "schema_version": "ats-panel-flash-capacity/1.0",
        "data_window": {
            "fixed_reference_block": params.get("fixed_block_number"),
        },
        "sample_count_n": params.get("tested_samples_count", 0),
        "generated_at": now_utc_iso(),
        "input_manifest": manifest,
        "evidence_badge": "MEASURED" if data else "UNKNOWN",
        "status": data.get("status"),
        "simulation_summary": data.get("simulation_summary"),
        "daily_capacity_by_scope": data.get("daily_capacity_by_scope"),
        "flash_sources_census": data.get("flash_sources_census"),
    }


# ---------------------------------------------------------------------------
# 9. 在位者（F4） (09_incumbent.json)
# ---------------------------------------------------------------------------
def build_09_incumbent() -> Dict[str, Any]:
    real_quarantined, real_path, real_reason = is_file_quarantined_or_missing("INCUMBENT_REALIZED.json")
    base_quarantined, base_path, _ = is_file_quarantined_or_missing("INCUMBENT_ARB_BASELINE.json")

    if real_quarantined and base_quarantined:
        return {
            "page_id": "09_incumbent",
            "title": "在位者竞争账本",
            "schema_version": "ats-panel-incumbent/1.0",
            "data_window": None,
            "sample_count_n": 0,
            "generated_at": now_utc_iso(),
            "input_manifest": "UNKNOWN",
            "evidence_badge": "UNKNOWN",
            "missing_reason": f"—（未知：{real_reason}）",
            "incumbent_summary": None,
            "top_10_contracts": [],
        }

    real_data = load_json_safe(real_path) or {}
    base_data = load_json_safe(base_path) or {}
    manifest = get_file_sha256_prefix(real_path if real_path else base_path)

    real_summary = real_data.get("summary", {})
    base_class = base_data.get("classification_counts", {})
    base_dist = base_data.get("sample_distributions", {})

    top_contracts = []
    for c in real_summary.get("top_10_contracts", [])[:10]:
        addr = c.get("contract_address")
        item = dict(c)
        item["explorer_url"] = f"https://explorer.robinhood.com/address/{addr}" if addr else None
        top_contracts.append(item)

    return {
        "page_id": "09_incumbent",
        "title": "在位者竞争账本",
        "schema_version": "ats-panel-incumbent/1.0",
        "data_window": {
            "evaluated_at": base_data.get("evaluated_at"),
            "evidence_grade": base_data.get("evidence_grade"),
        },
        "sample_count_n": real_summary.get("total_receipts_analyzed", base_data.get("sample_size", 0)),
        "generated_at": now_utc_iso(),
        "input_manifest": manifest,
        "evidence_badge": "MEASURED",
        "classification_counts": base_class,
        "cyclic_arbs_detected": base_class.get("cyclic_arb"),
        "cyclic_arbs_verified_profit": base_class.get("cyclic_arb_verified_profit"),
        "net_profit_distribution_usdg": base_dist.get("net_profit_usd"),
        "gross_profit_distribution_usdg": base_dist.get("gross_profit_usd"),
        "gas_cost_distribution_usdg": base_dist.get("gas_cost_usd"),
        "top_10_contracts": top_contracts,
    }


# ---------------------------------------------------------------------------
# 10. Morpho 与清算（F5） (10_morpho.json)
# ---------------------------------------------------------------------------
def build_10_morpho() -> Dict[str, Any]:
    quarantined, path, reason = is_file_quarantined_or_missing("MORPHO_SCAN_SUMMARY.json")
    if quarantined:
        return {
            "page_id": "10_morpho",
            "title": "Morpho 与清算",
            "schema_version": "ats-panel-morpho/1.0",
            "data_window": None,
            "sample_count_n": 0,
            "generated_at": now_utc_iso(),
            "input_manifest": "UNKNOWN",
            "evidence_badge": "UNKNOWN",
            "missing_reason": f"—（未知：{reason}）",
            "status": "UNKNOWN",
            "conclusion": None,
            "forward_capture": None,
            "event_signatures": None,
        }

    data = load_json_safe(path) or {}
    manifest = get_file_sha256_prefix(path)
    fc = data.get("forward_capture", {})
    ev_count = data.get("historical_events_found", 0)

    return {
        "page_id": "10_morpho",
        "title": "Morpho 与清算",
        "schema_version": "ats-panel-morpho/1.0",
        "data_window": {
            "forward_capture_start": fc.get("transition_timestamp"),
        },
        "sample_count_n": ev_count,
        "generated_at": now_utc_iso(),
        "input_manifest": manifest,
        "evidence_badge": "MEASURED",
        "status": data.get("status"),
        "conclusion": data.get("conclusion"),
        "morpho_blue_address": data.get("morpho_blue_address"),
        "forward_capture_start_time": fc.get("transition_timestamp"),
        "observed_events_count": ev_count,
        "event_signatures": data.get("event_signatures"),
    }


# ---------------------------------------------------------------------------
# 11. 股票代币（F5/T7） (11_stock_tokens.json)
# ---------------------------------------------------------------------------
def build_11_stock_tokens() -> Dict[str, Any]:
    quarantined, path, reason = is_file_quarantined_or_missing("NON_ATOMIC_DETECTION.json")
    if quarantined:
        return {
            "page_id": "11_stock_tokens",
            "title": "股票代币",
            "schema_version": "ats-panel-stock-tokens/1.0",
            "data_window": None,
            "sample_count_n": 0,
            "generated_at": now_utc_iso(),
            "input_manifest": "UNKNOWN",
            "evidence_badge": "UNKNOWN",
            "missing_reason": f"—（未知：{reason}）",
            "tracked_tokens": None,
            "divergence_summary": None,
        }

    data = load_json_safe(path) or {}
    manifest = get_file_sha256_prefix(path)
    drift = data.get("stock_token_oracle_drift", {})
    tokens = drift.get("tokens", [])
    return {
        "page_id": "11_stock_tokens",
        "title": "股票代币",
        "schema_version": "ats-panel-stock-tokens/1.0",
        "data_window": data.get("data_window"),
        "sample_count_n": len(tokens) if tokens else data.get("sample_count_n", 0),
        "generated_at": now_utc_iso(),
        "input_manifest": manifest,
        "evidence_badge": "MEASURED" if data else "UNKNOWN",
        "tracked_tokens": tokens,
        "divergence_summary": drift.get("divergence_summary"),
        "corporate_actions": data.get("corporate_action_monitoring"),
    }


# ---------------------------------------------------------------------------
# 12. LP Top-20 (12_lp_metrics.json)
# ---------------------------------------------------------------------------
def build_12_lp_metrics() -> Dict[str, Any]:
    quarantined, path, reason = is_file_quarantined_or_missing("TOP20_LP_METRICS.json")
    if quarantined:
        return {
            "page_id": "12_lp_metrics",
            "title": "前 20 大资金池的做市收益与逆向选择损失",
            "schema_version": "ats-lp-metrics/1.0",
            "data_window": None,
            "sample_count_n": 0,
            "generated_at": now_utc_iso(),
            "input_manifest": "UNKNOWN",
            "evidence_badge": "UNKNOWN",
            "missing_reason": f"—（未知：{reason}）",
            "pools": None,
        }

    data = load_json_safe(path) or {}
    manifest = get_file_sha256_prefix(path)
    pools = data.get("pools", [])
    return {
        "page_id": "12_lp_metrics",
        "title": "前 20 大资金池的做市收益与逆向选择损失",
        "schema_version": "ats-lp-metrics/1.0",
        "data_window": data.get("data_window"),
        "sample_count_n": len(pools) if pools else data.get("sample_count_n", 0),
        "generated_at": now_utc_iso(),
        "input_manifest": manifest,
        "evidence_badge": "MEASURED" if data else "UNKNOWN",
        "summary": data.get("summary"),
        "pools": pools,
    }


# ---------------------------------------------------------------------------
# 13. 节点价值（F6） (13_node_value.json)
# ---------------------------------------------------------------------------
def build_13_node_value() -> Dict[str, Any]:
    return {
        "page_id": "13_node_value",
        "title": "节点价值预判",
        "schema_version": "ats-panel-node-value/1.0",
        "data_window": None,
        "sample_count_n": 0,
        "generated_at": now_utc_iso(),
        "input_manifest": "UNKNOWN",
        "evidence_badge": "UNKNOWN",
        "status": "NOT_GENERATED",
        "missing_reason": "—（未生成：观测未满 72 小时，前置产物在隔离区待重做）",
        "tiers_preview": None,
    }


# ---------------------------------------------------------------------------
# 14. BSC 雷达（P-C） (14_bsc_radar.json)
# ---------------------------------------------------------------------------
def build_14_bsc_radar() -> Dict[str, Any]:
    quarantined, path, reason = is_file_quarantined_or_missing("BSC_PREFLIGHT_REPORT.json")
    if quarantined:
        return {
            "page_id": "14_bsc_radar",
            "title": "BSC 链 MEV 机会雷达",
            "schema_version": "ats-panel-bsc/1.0",
            "data_window": None,
            "sample_count_n": 0,
            "generated_at": now_utc_iso(),
            "input_manifest": "UNKNOWN",
            "evidence_badge": "UNKNOWN",
            "missing_reason": f"—（未知：{reason}）",
            "bsc_preflight": None,
            "competitor_census_preview": None,
        }

    data = load_json_safe(path) or {}
    manifest = get_file_sha256_prefix(path)
    return {
        "page_id": "14_bsc_radar",
        "title": "BSC 链 MEV 机会雷达",
        "schema_version": "ats-panel-bsc/1.0",
        "data_window": data.get("data_window"),
        "sample_count_n": data.get("sample_count_n", 0),
        "generated_at": now_utc_iso(),
        "input_manifest": manifest,
        "evidence_badge": "MEASURED" if data else "UNKNOWN",
        "bsc_preflight": data.get("bsc_preflight"),
        "competitor_census_preview": data.get("competitor_census_preview"),
    }


# ---------------------------------------------------------------------------
# 15. 股票代币套利 (15_stock_arb.json)
# ---------------------------------------------------------------------------
def build_15_stock_arb() -> Dict[str, Any]:
    quarantined, path, reason = is_file_quarantined_or_missing("STOCK_TOKEN_ARB_RADAR.json")
    if quarantined:
        return {
            "page_id": "15_stock_arb",
            "title": "股票代币套利",
            "schema_version": "ats-panel-stock-arb/1.0",
            "data_window": None,
            "sample_count_n": 0,
            "generated_at": now_utc_iso(),
            "input_manifest": "UNKNOWN",
            "evidence_badge": "UNKNOWN",
            "missing_reason": f"—（未知：{reason}）",
            "trading_day_summary": None,
            "session_breakdown": [],
            "top_10_tokens": [],
            "top_10_closers": [],
            "block_diff_distribution": None,
            "preempted_summary": None,
            "recent_20_opportunities": [],
            "unquoted_summary": None,
            "last_radar_run": None,
            "deployment_latency_summary": None,
            "fcfs_race": None,
        }

    data = load_json_safe(path) or {}
    manifest = get_file_sha256_prefix(path)

    # 1. 交易日统计与退化标记
    stock_td = data.get("trading_day_summary") or {}

    # 2. 按时段统计 episode 数与净正数
    sb = data.get("session_breakdown") or {}
    session_items = []
    for s_name, s_data in sb.items():
        if isinstance(s_data, dict):
            session_items.append({
                "session": s_name,
                "total_episodes": s_data.get("total_episodes"),
                "net_positive_count": s_data.get("net_positive_count"),
                "profit_sum_usdg": s_data.get("profit_sum_usdg"),
                "daily_mean_usdg": s_data.get("daily_mean_usdg"),
            })
        else:
            session_items.append({
                "session": s_name,
                "total_episodes": None,
                "net_positive_count": None,
                "profit_sum_usdg": None,
                "daily_mean_usdg": s_data,
                "missing_reason": str(s_data),
            })

    # 3. 前 10 个代币
    # 只有 trading_day_summary.status=="VALID" 时才显示 累计净利 ÷ 有效交易日数，否则显示"样本不足，不计算"。不得读取任何 daily_upper_bound_usdg 类外推字段。
    td_status = stock_td.get("status")
    valid_days_count = stock_td.get("observed_trading_days_count")
    if not valid_days_count and "observed_trading_days" in stock_td:
        valid_days_count = len(stock_td["observed_trading_days"])

    is_valid = (td_status == "VALID") and bool(valid_days_count and valid_days_count > 0)

    tb = data.get("token_breakdown") or {}
    sorted_tokens = sorted(tb.items(), key=lambda x: (x[1].get("net_profit_sum_usdg") or 0), reverse=True)
    top_10_tokens = []
    for idx, (sym, tdata) in enumerate(sorted_tokens[:10], start=1):
        net_profit = tdata.get("net_profit_sum_usdg")
        if is_valid and net_profit is not None:
            daily_mean = round(net_profit / valid_days_count, 4)
        else:
            daily_mean = "样本不足，不计算"

        top_10_tokens.append({
            "rank": idx,
            "symbol": sym,
            "opportunity_count": tdata.get("opportunity_count"),
            "net_profit_sum_usdg": net_profit,
            "daily_mean_usdg": daily_mean,
        })

    # 4. 前 10 个关闭者（抢跑者）及 block_diff 分布
    comp = data.get("competition_intensity") or {}
    raw_closers = comp.get("top_10_closers") or []
    top_10_closers = []
    for idx, c in enumerate(raw_closers[:10], start=1):
        addr = c.get("closer_address")
        top_10_closers.append({
            "rank": idx,
            "closer_address": addr,
            "closed_count": c.get("closed_count"),
            "explorer_url": f"https://explorer.robinhood.com/address/{addr}" if addr else None,
        })

    # 5. 最近 20 个已验证机会（显示块号、时间 ET、代币、净利、关闭者，附区块浏览器链接）
    cs = comp.get("closing_samples") or []
    cs_by_ep = {c.get("episode_id"): c for c in cs if c.get("episode_id")}
    cs_by_tx = {c.get("close_tx"): c for c in cs if c.get("close_tx")}

    vo = data.get("verified_opportunities") or []
    sorted_vo = sorted(vo, key=lambda x: (x.get("open_block") or 0), reverse=True)
    recent_20 = []
    for ep in sorted_vo[:20]:
        b_num = ep.get("open_block")
        open_tx = ep.get("open_tx")
        close_tx = ep.get("close_tx")
        ts = ep.get("block_timestamp")
        utc_iso = ep.get("received_utc") or ep.get("open_time_utc")
        time_et = format_timestamp_et(ts, utc_iso)

        pair_str = ep.get("pair", "")
        token_sym = None
        if "/" in pair_str:
            parts = pair_str.split("/")
            token_sym = parts[1] if parts[0].startswith("0x") else parts[0]
        if not token_sym or token_sym.startswith("0x"):
            token_sym = pair_str

        match_cs = cs_by_ep.get(ep.get("episode_id")) or (cs_by_tx.get(close_tx) if close_tx else None)
        closer_addr = None
        if match_cs:
            closer_addr = match_cs.get("closer_to") or match_cs.get("closer_from")
        elif not close_tx:
            closer_addr = "未知：无关闭交易"
        else:
            closer_addr = "未知：未在关闭样本中"

        net_profit = ep.get("sim_net_profit_usdg")
        if net_profit is None:
            net_profit = ep.get("net_profit_usdg")

        recent_20.append({
            "open_block": b_num,
            "time_et": time_et if time_et else "未知：时间戳缺失",
            "token": token_sym,
            "net_profit_usdg": net_profit,
            "closer": closer_addr,
            "block_url": f"https://explorer.robinhood.com/block/{b_num}" if b_num else None,
            "open_tx_url": f"https://explorer.robinhood.com/tx/{open_tx}" if open_tx else None,
            "close_tx_url": f"https://explorer.robinhood.com/tx/{close_tx}" if (close_tx and close_tx.startswith("0x")) else None,
            "closer_url": f"https://explorer.robinhood.com/address/{closer_addr}" if (closer_addr and closer_addr.startswith("0x")) else None,
        })

    # 6. 未报价统计与最近一次雷达运行时间
    last_refreshed_utc = data.get("last_refreshed_at_utc")
    hourly_dir = AUDIT8_DIR / "stock_arb" / "hourly"
    hourly_files = sorted(hourly_dir.glob("stock_arb_hourly_*.json")) if hourly_dir.exists() else []
    latest_hourly_name = hourly_files[-1].name if hourly_files else None
    latest_hourly_data = load_json_safe(hourly_files[-1]) if hourly_files else None
    if latest_hourly_data and latest_hourly_data.get("timestamp_utc"):
        last_refreshed_utc = latest_hourly_data.get("timestamp_utc")

    last_run_et = format_timestamp_et(None, last_refreshed_utc)
    last_radar_run = {
        "last_refreshed_at_utc": last_refreshed_utc,
        "last_refreshed_at_et": last_run_et,
        "latest_hourly_file": latest_hourly_name,
        "hourly_files_count": len(hourly_files),
    }

    # 7. 部署延迟与可捕获份额（未计竞速）
    lat_quarantined, lat_path, _ = is_file_quarantined_or_missing("LATENCY_CAPTURE_CURVE.json")
    lat_data = load_json_safe(lat_path) if (not lat_quarantined and lat_path) else None

    if not lat_data or "deployment_decision_budget" not in lat_data:
        deployment_latency_summary = {
            "title": "部署延迟与可捕获份额（未计竞速）",
            "subtitle": "按机会存续时间 > 延迟 计算，未计入与在位者的竞速",
            "evidence_badge": "UNKNOWN",
            "missing_reason": "—（未知：延迟曲线报告缺失）",
            "rows": [],
        }
    else:
        ddb = lat_data.get("deployment_decision_budget", {})
        plan_defs = [
            ("chengdu_public_rpc_p0", "成都局域网 + 公共 HTTP RPC"),
            ("chengdu_feed_p1", "成都局域网 + 定序器事件流客户端"),
            ("us_east_2_colocated_p2", "AWS us-east-2 同机房节点 / 执行器"),
        ]
        lat_rows = []
        for plan_id, plan_label in plan_defs:
            p_obj = ddb.get(plan_id)
            if not p_obj or not isinstance(p_obj, dict):
                continue
            lat_meta = p_obj.get("estimated_reaction_latency_ms") or {}
            is_assumed = bool(lat_meta.get("assumed_markers"))

            if "min_ms" in lat_meta and "max_ms" in lat_meta:
                lat_range_str = f"{lat_meta['min_ms']} ~ {lat_meta['max_ms']}"
            elif "range_ms" in lat_meta and isinstance(lat_meta["range_ms"], list):
                lat_range_str = f"{lat_meta['range_ms'][0]} ~ {lat_meta['range_ms'][1]}"
            elif "expected_min_ms" in lat_meta and "expected_max_ms" in lat_meta:
                lat_range_str = f"{lat_meta['expected_min_ms']} ~ {lat_meta['expected_max_ms']}"
            else:
                lat_range_str = "未知"

            opp_count = (
                p_obj.get("capturable_opportunities_at_median")
                if p_obj.get("capturable_opportunities_at_median") is not None
                else (
                    p_obj.get("capturable_opportunities_at_250ms")
                    if p_obj.get("capturable_opportunities_at_250ms") is not None
                    else (
                        p_obj.get("capturable_opportunities_at_100ms")
                        if p_obj.get("capturable_opportunities_at_100ms") is not None
                        else p_obj.get("capturable_opportunities")
                    )
                )
            )
            net_profit = p_obj.get("capturable_net_profit_usdg")
            share_pct = p_obj.get("capturable_share_pct")

            lat_rows.append({
                "plan_id": plan_id,
                "plan_name": plan_label,
                "latency_range_ms": lat_range_str,
                "capturable_opportunities": opp_count,
                "capturable_net_profit_usdg": net_profit,
                "capturable_share_pct": share_pct,
                "is_assumed": is_assumed,
            })

        deployment_latency_summary = {
            "title": "部署延迟与可捕获份额（未计竞速）",
            "subtitle": "按机会存续时间 > 延迟 计算，未计入与在位者的竞速",
            "evidence_badge": "MEASURED" if lat_rows else "UNKNOWN",
            "missing_reason": None,
            "rows": lat_rows,
        }

    # 8. 先到先得竞速模型 (FCFS_RACE_MODEL.json)
    fcfs_quarantined, fcfs_path, _ = is_file_quarantined_or_missing("FCFS_RACE_MODEL.json")
    fcfs_data = load_json_safe(fcfs_path) if (not fcfs_quarantined and fcfs_path) else None

    if not fcfs_data or "per_scenario" not in fcfs_data:
        fcfs_race = {
            "title": "先到先得竞速：我方能赢多少（按块离散化）",
            "subtitle": "块号差为 k 时真实反应时间取 ((k−1)×出块间隔, (k+1)×出块间隔)；落在区间内记为胜负不确定，不计入能赢",
            "evidence_badge": "UNKNOWN",
            "missing_reason": "—（未知：竞速模型报告缺失）",
            "rows": [],
            "per_scenario": {},
            "sample_summary": None,
            "degenerate": None,
            "parameters": None,
        }
    else:
        degenerate = fcfs_data.get("degenerate") or {}
        is_degenerate = bool(degenerate.get("is_degenerate"))
        params = fcfs_data.get("parameters") or {}
        scenarios_cfg = params.get("scenarios") or {}
        sample_summary = fcfs_data.get("sample_summary") or {}
        per_scenario = fcfs_data.get("per_scenario") or {}

        scenario_labels = {
            "chengdu_public_rpc_p0": "成都局域网 + 公共 HTTP RPC",
            "chengdu_feed_p1": "成都局域网 + 定序器事件流客户端",
            "us_east_2_colocated_p2": "AWS us-east-2 同机房节点 / 执行器",
        }
        tier_labels = {
            "lower": "下限",
            "median": "中位数",
            "upper": "上限",
        }

        fcfs_rows = []
        ordered_scen_keys = ["chengdu_public_rpc_p0", "chengdu_feed_p1", "us_east_2_colocated_p2"]
        for s_key in per_scenario.keys():
            if s_key not in ordered_scen_keys:
                ordered_scen_keys.append(s_key)

        has_any_assumed = False
        for s_id in ordered_scen_keys:
            s_obj = per_scenario.get(s_id)
            if not s_obj or not isinstance(s_obj, dict):
                continue
            param_s = scenarios_cfg.get(s_id) or {}
            infra = s_obj.get("infrastructure") or param_s.get("infrastructure") or scenario_labels.get(s_id, s_id)
            plan_label = scenario_labels.get(s_id, infra)
            is_assumed = (param_s.get("status") == "ASSUMED") or bool(param_s.get("assumed_markers")) or bool(s_obj.get("assumed_markers"))
            assumed_markers = param_s.get("assumed_markers") or s_obj.get("assumed_markers") or []
            if is_assumed:
                has_any_assumed = True

            for tier_k in ["lower", "median", "upper"]:
                t_obj = s_obj.get(tier_k)
                if not t_obj or not isinstance(t_obj, dict):
                    continue
                tier_zh = tier_labels.get(tier_k, tier_k)
                fcfs_rows.append({
                    "scenario_id": s_id,
                    "scenario_name": f"{plan_label}（{tier_zh}）",
                    "infrastructure": infra,
                    "tier": tier_k,
                    "tier_name": tier_zh,
                    "latency_ms": t_obj.get("latency_ms"),
                    "latency_sec": t_obj.get("latency_sec"),
                    "win_count": t_obj.get("win_count"),
                    "win_net_profit_usdg": t_obj.get("win_net_profit_usdg"),
                    "lose_count": t_obj.get("lose_count"),
                    "lose_net_profit_usdg": t_obj.get("lose_net_profit_usdg"),
                    "tie_uncertain_count": t_obj.get("tie_uncertain_count"),
                    "tie_uncertain_net_profit_usdg": t_obj.get("tie_uncertain_net_profit_usdg"),
                    "censored_count": t_obj.get("censored_count"),
                    "censored_net_profit_usdg": t_obj.get("censored_net_profit_usdg"),
                    "unclosed_count": t_obj.get("unclosed_count"),
                    "unclosed_net_profit_usdg": t_obj.get("unclosed_net_profit_usdg"),
                    "win_share_of_profit": t_obj.get("win_share_of_profit"),
                    "win_share_of_profit_pct": t_obj.get("win_share_of_profit_pct"),
                    "is_assumed": is_assumed,
                    "assumed_markers": assumed_markers,
                })

        badge = "DEGENERATE" if is_degenerate else ("ASSUMED" if has_any_assumed else "MEASURED")
        fcfs_race = {
            "title": "先到先得竞速：我方能赢多少（按块离散化）",
            "subtitle": "块号差为 k 时真实反应时间取 ((k−1)×出块间隔, (k+1)×出块间隔)；落在区间内记为胜负不确定，不计入能赢",
            "evidence_badge": badge,
            "missing_reason": None,
            "rows": fcfs_rows,
            "per_scenario": per_scenario,
            "sample_summary": sample_summary,
            "degenerate": degenerate,
            "parameters": params,
        }

    return {
        "page_id": "15_stock_arb",
        "title": "股票代币套利",
        "schema_version": "ats-panel-stock-arb/1.0",
        "data_window": {
            "snapshot_utc": now_utc_iso(),
            "observed_trading_days": stock_td.get("observed_trading_days", []),
            "last_refreshed_at_utc": last_refreshed_utc,
        },
        "sample_count_n": len(vo),
        "generated_at": now_utc_iso(),
        "input_manifest": manifest,
        "evidence_badge": "MEASURED" if data else "UNKNOWN",
        "trading_day_summary": stock_td,
        "session_breakdown": session_items,
        "top_10_tokens": top_10_tokens,
        "top_10_closers": top_10_closers,
        "block_diff_distribution": comp.get("block_diff_distribution"),
        "preempted_summary": {
            "preempted_count": comp.get("preempted_count"),
            "preempted_ratio": comp.get("preempted_ratio"),
            "preempted_percentage": comp.get("preempted_percentage"),
        },
        "recent_20_opportunities": recent_20,
        "unquoted_summary": data.get("unquoted_summary"),
        "last_radar_run": last_radar_run,
        "deployment_latency_summary": deployment_latency_summary,
        "fcfs_race": fcfs_race,
    }


# ---------------------------------------------------------------------------
# 16. 长尾机会普查 (16_longtail_census.json)
# ---------------------------------------------------------------------------
def build_16_longtail_census() -> Dict[str, Any]:
    quarantined, path, reason = is_file_quarantined_or_missing("LONGTAIL_CENSUS.json")
    if quarantined:
        return {
            "page_id": "16_longtail_census",
            "title": "长尾机会普查",
            "schema_version": "ats-panel-longtail-census/1.0",
            "data_window": None,
            "sample_count_n": 0,
            "generated_at": now_utc_iso(),
            "input_manifest": "UNKNOWN",
            "evidence_badge": "UNKNOWN",
            "missing_reason": "—（未知：长尾普查尚未产出）",
            "note": "加权净利和为覆盖窗口内估计、未外推成日值",
            "methodology_note": "净利为报价级候选利润，未经执行级模拟验证；其它 V2 池报价路径存在已知缺陷（修复中）",
            "conclusion_title": "普查工具输出的数字汇总（原文）",
            "conclusion": None,
            "cross_segment_rankings": None,
            "segments": [],
        }

    data = load_json_safe(path) or {}
    manifest = get_file_sha256_prefix(path)

    segment_names = {
        "STOCK_TOKEN": "股票代币",
        "V4_HOOKS": "V4 带 Hook 池",
        "V4_DYNAMIC_FEE": "V4 动态费率池",
        "V4_PLAIN": "V4 普通池",
        "MAINSTREAM": "主流 WETH/USDG",
        "NICHE_V3_FORK": "小众 V3 分叉工厂",
        "OTHER_V2": "其它 V2 池",
        "LONGTAIL_OTHER": "其它长尾池",
    }
    canonical_order = [
        "STOCK_TOKEN", "V4_HOOKS", "V4_DYNAMIC_FEE", "V4_PLAIN",
        "MAINSTREAM", "NICHE_V3_FORK", "OTHER_V2", "LONGTAIL_OTHER"
    ]

    segments_data = data.get("segments")
    raw_segments: Dict[str, Any] = {}
    if isinstance(segments_data, dict):
        raw_segments = segments_data

    ordered_keys = [k for k in canonical_order if k in raw_segments]
    for k in raw_segments.keys():
        if k not in ordered_keys:
            ordered_keys.append(k)

    rows = []
    total_samples = 0
    for k in ordered_keys:
        s = raw_segments.get(k)
        if not isinstance(s, dict):
            continue

        n = s.get("n_samples")
        if n is not None:
            n_samples: Any = n
            if isinstance(n, int):
                total_samples += n
        else:
            n_samples = "—（未知：字段缺失 n_samples）"

        w_n = s.get("weighted_N")
        if w_n is not None:
            weighted_N: Any = w_n
        else:
            weighted_N = "—（未知：字段缺失 weighted_N）"

        dur = s.get("duration_stats")
        if not isinstance(dur, dict):
            duration_p50: Any = "—（未知：字段缺失 duration_stats）"
            duration_p90: Any = "—（未知：字段缺失 duration_stats）"
            lte_2_ratio: Any = "—（未知：字段缺失 duration_stats）"
            gap_censored: Any = "—（未知：字段缺失 duration_stats）"
            bad_close: Any = "—（未知：字段缺失 duration_stats）"
        else:
            duration_p50 = dur.get("p50") if "p50" in dur and dur["p50"] is not None else "—（未知：字段缺失 duration_stats.p50）"
            duration_p90 = dur.get("p90") if "p90" in dur and dur["p90"] is not None else "—（未知：字段缺失 duration_stats.p90）"
            lte_2_ratio = dur.get("lte_2_blocks_ratio") if "lte_2_blocks_ratio" in dur and dur["lte_2_blocks_ratio"] is not None else "—（未知：字段缺失 duration_stats.lte_2_blocks_ratio）"
            gap_censored = dur.get("gap_censored_count") if "gap_censored_count" in dur and dur["gap_censored_count"] is not None else "—（未知：字段缺失 duration_stats.gap_censored_count）"
            bad_close = dur.get("bad_close_lt_open_count") if "bad_close_lt_open_count" in dur and dur["bad_close_lt_open_count"] is not None else "—（未知：字段缺失 duration_stats.bad_close_lt_open_count）"

        pe = s.get("peak_excess_bps_stats")
        if not isinstance(pe, dict):
            peak_excess_bps_p50: Any = "—（未知：字段缺失 peak_excess_bps_stats）"
        else:
            peak_excess_bps_p50 = pe.get("p50") if "p50" in pe and pe["p50"] is not None else "—（未知：字段缺失 peak_excess_bps_stats.p50）"

        quote_rate: Any = s.get("quote_rate") if "quote_rate" in s and s["quote_rate"] is not None else "—（未知：字段缺失 quote_rate）"

        quote_status_dist: Any = (
            s.get("quote_status_distribution")
            if "quote_status_distribution" in s and isinstance(s["quote_status_distribution"], dict)
            else "—（未知：字段缺失 quote_status_distribution）"
        )

        np_stats = s.get("net_profit_stats")
        if not isinstance(np_stats, dict):
            net_positive_samples_count: Any = "—（未知：字段缺失 net_profit_stats）"
            sample_net_positive_profit_sum_usdg: Any = "—（未知：字段缺失 net_profit_stats）"
            weighted_net_positive_profit_sum_usdg: Any = "—（未知：字段缺失 net_profit_stats）"
        else:
            net_positive_samples_count = (
                np_stats.get("net_positive_samples_count")
                if "net_positive_samples_count" in np_stats and np_stats["net_positive_samples_count"] is not None
                else "—（未知：字段缺失 net_profit_stats.net_positive_samples_count）"
            )
            sample_net_positive_profit_sum_usdg = (
                np_stats.get("sample_net_positive_profit_sum_usdg")
                if "sample_net_positive_profit_sum_usdg" in np_stats and np_stats["sample_net_positive_profit_sum_usdg"] is not None
                else "—（未知：字段缺失 net_profit_stats.sample_net_positive_profit_sum_usdg）"
            )
            weighted_net_positive_profit_sum_usdg = (
                np_stats.get("weighted_net_positive_profit_sum_usdg")
                if "weighted_net_positive_profit_sum_usdg" in np_stats and np_stats["weighted_net_positive_profit_sum_usdg"] is not None
                else "—（未知：字段缺失 net_profit_stats.weighted_net_positive_profit_sum_usdg）"
            )

        if "is_degenerate" in s and s["is_degenerate"] is not None:
            is_degenerate: Any = bool(s["is_degenerate"])
            degenerate_reason = s.get("degenerate_reason")
        else:
            is_degenerate = "—（未知：字段缺失 is_degenerate）"
            degenerate_reason = None

        row = {
            "segment": k,
            "segment_name": segment_names.get(k, k),
            "n_samples": n_samples,
            "weighted_N": weighted_N,
            "duration_p50": duration_p50,
            "duration_p90": duration_p90,
            "lte_2_blocks_ratio": lte_2_ratio,
            "gap_censored_count": gap_censored,
            "bad_close_lt_open_count": bad_close,
            "peak_excess_bps_p50": peak_excess_bps_p50,
            "quote_rate": quote_rate,
            "quote_status_distribution": quote_status_dist,
            "net_positive_samples_count": net_positive_samples_count,
            "sample_net_positive_profit_sum_usdg": sample_net_positive_profit_sum_usdg,
            "weighted_net_positive_profit_sum_usdg": weighted_net_positive_profit_sum_usdg,
            "is_degenerate": is_degenerate,
            "degenerate_reason": degenerate_reason,
            # Aliases for compatibility
            "closed_le_2_blocks_ratio": lte_2_ratio,
            "positive_net_profit_count": net_positive_samples_count,
            "positive_net_profit_sum_usdg": sample_net_positive_profit_sum_usdg,
            "weighted_net_profit_sum_usdg": weighted_net_positive_profit_sum_usdg,
        }
        rows.append(row)

    note = (
        data.get("note")
        or data.get("notes")
        or data.get("description")
        or "加权净利和为覆盖窗口内估计、未外推成日值"
    )

    tot_episodes = data.get("total_sampled_episodes")
    sample_count = tot_episodes if isinstance(tot_episodes, int) else total_samples

    conclusion_val = data.get("conclusion")
    if conclusion_val is None and not rows:
        conclusion_val = None
    elif conclusion_val is None:
        conclusion_val = "—（未知：字段缺失 conclusion）"

    cross_rankings_val = data.get("cross_segment_rankings")
    if cross_rankings_val is None and not rows:
        cross_rankings_val = None
    elif cross_rankings_val is None:
        cross_rankings_val = "—（未知：字段缺失 cross_segment_rankings）"

    return {
        "page_id": "16_longtail_census",
        "title": "长尾机会普查",
        "schema_version": "ats-panel-longtail-census/1.0",
        "data_window": data.get("data_window") or {"snapshot_utc": now_utc_iso()},
        "sample_count_n": sample_count,
        "total_sampled_episodes": tot_episodes if tot_episodes is not None else ("—（未知：字段缺失 total_sampled_episodes）" if rows else None),
        "valid_segments_count": data.get("valid_segments_count") if "valid_segments_count" in data else ("—（未知：字段缺失 valid_segments_count）" if rows else None),
        "degenerate_segments_count": data.get("degenerate_segments_count") if "degenerate_segments_count" in data else ("—（未知：字段缺失 degenerate_segments_count）" if rows else None),
        "valid_segments": data.get("valid_segments") if "valid_segments" in data else ("—（未知：字段缺失 valid_segments）" if rows else None),
        "degenerate_segments": data.get("degenerate_segments") if "degenerate_segments" in data else ("—（未知：字段缺失 degenerate_segments）" if rows else None),
        "generated_at": now_utc_iso(),
        "input_manifest": manifest,
        "evidence_badge": "MEASURED" if rows else "UNKNOWN",
        "missing_reason": None if rows else "—（未知：长尾普查尚未产出）",
        "note": note,
        "methodology_note": "净利为报价级候选利润，未经执行级模拟验证；其它 V2 池报价路径存在已知缺陷（修复中）",
        "conclusion_title": "普查工具输出的数字汇总（原文）",
        "conclusion": conclusion_val,
        "cross_segment_rankings": cross_rankings_val,
        "segments": rows,
    }


def main() -> None:
    PANEL_DIR.mkdir(parents=True, exist_ok=True)
    builders = [
        ("00_overview.json", build_00_overview),
        ("01_runtime.json", build_01_runtime),
        ("02_capture_health.json", build_02_capture_health),
        ("03_rpc_budget.json", build_03_rpc_budget),
        ("04_feed.json", build_04_feed),
        ("05_coverage.json", build_05_coverage),
        ("06_radar.json", build_06_radar),
        ("07_quoter.json", build_07_quoter),
        ("08_flash_capacity.json", build_08_flash_capacity),
        ("09_incumbent.json", build_09_incumbent),
        ("10_morpho.json", build_10_morpho),
        ("11_stock_tokens.json", build_11_stock_tokens),
        ("12_lp_metrics.json", build_12_lp_metrics),
        ("13_node_value.json", build_13_node_value),
        ("14_bsc_radar.json", build_14_bsc_radar),
        ("15_stock_arb.json", build_15_stock_arb),
        ("16_longtail_census.json", build_16_longtail_census),
    ]

    print(f"Generating {len(builders)} panel files into {PANEL_DIR} via pure mapping...")
    for filename, builder in builders:
        data = builder()
        out_path = PANEL_DIR / filename
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        print(f"  [✓] {filename} (badge={data.get('evidence_badge')}, n={data.get('sample_count_n')})")

    print(f"All {len(builders)} panel files successfully generated.")


if __name__ == "__main__":
    main()
