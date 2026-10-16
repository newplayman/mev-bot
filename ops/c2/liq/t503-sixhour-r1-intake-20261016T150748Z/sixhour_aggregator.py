#!/usr/bin/env python3
"""
T498 v3.1d 六小时首报汇总器与人口生成工具
流式有界分析，内存 <= 4GiB，严格只读输入，输出到指定 ROOT。
"""

import os
import sys
import json
import math
import hashlib
import datetime
from pathlib import Path

START_UTC_STR = "2026-10-16T09:59:07.235804+00:00"
START_EPOCH = 1792144747.2357996
START_DT = datetime.datetime.fromisoformat(START_UTC_STR)

CUTOFF_UTC_STR = "2026-10-16T15:59:07.235804+00:00"
CUTOFF_EPOCH = START_EPOCH + 21600.0
CUTOFF_DT = datetime.datetime.fromisoformat(CUTOFF_UTC_STR)


def compute_sha256(filepath):
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def parse_iso_dt(dt_str):
    if not dt_str:
        return None
    try:
        # Standardize 'Z' to '+00:00'
        if dt_str.endswith("Z"):
            dt_str = dt_str[:-1] + "+00:00"
        return datetime.datetime.fromisoformat(dt_str)
    except Exception:
        return None


def calculate_ols_slope(points):
    """
    points: list of (elapsed_s, val)
    returns: slope per minute (slope * 60)
    """
    n = len(points)
    if n < 2:
        return None
    xm = sum(p[0] for p in points) / n
    ym = sum(p[1] for p in points) / n
    den = sum((p[0] - xm) ** 2 for p in points)
    if den == 0:
        return None
    num = sum((p[0] - xm) * (p[1] - ym) for p in points)
    return 60.0 * num / den


def load_tax_allowlist(allowlist_path):
    if not allowlist_path or not Path(allowlist_path).exists():
        return {}
    with open(allowlist_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    token_map = {}
    for tok in data.get("tokens", []):
        addr = tok.get("token_address_lower") or tok.get("token_address", "").lower()
        if addr:
            token_map[addr] = tok
    return token_map


def stream_snapshots(snapshots_path, cutoff_epoch):
    """
    流式读取 snapshots.jsonl，保持有界内存占用。
    返回:
      latest_state: 截止时刻前最后一个有效 snapshot
      rss_series: [(elapsed_s, rss_mib, load1, dt_str)]
    """
    latest_state = None
    rss_series = []
    total_snapshots_read = 0

    if not Path(snapshots_path).exists():
        return None, [], 0

    with open(snapshots_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            total_snapshots_read += 1
            try:
                state = json.loads(line)
            except Exception:
                continue

            # 检查时间戳
            dt_utc = parse_iso_dt(state.get("utc"))
            elapsed_s = state.get("elapsed_s")
            if elapsed_s is None and dt_utc:
                elapsed_s = (dt_utc - START_DT).total_seconds()

            if elapsed_s is not None and elapsed_s > (cutoff_epoch - START_EPOCH) + 10:
                # 超过 cutoff，不纳入
                continue

            latest_state = state
            rss_kb = state.get("rss_kb")
            if rss_kb is not None and elapsed_s is not None:
                rss_series.append((elapsed_s, rss_kb / 1024.0, state.get("load1"), state.get("utc")))

    return latest_state, rss_series, total_snapshots_read


def analyze_errors(errors_path, cutoff_dt):
    """
    流式分析 errors.jsonl，统计 SSH 采样缺口
    """
    ssh_timeouts = 0
    ssh_errors = 0
    other_errors = 0
    error_ranges = []
    current_gap_start = None
    current_gap_end = None
    last_err_dt = None

    if not Path(errors_path).exists():
        return {
            "ssh_timeouts": 0,
            "ssh_errors": 0,
            "other_errors": 0,
            "gap_count": 0,
            "error_ranges": [],
        }

    with open(errors_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            dt = parse_iso_dt(rec.get("utc"))
            if dt and dt > cutoff_dt:
                continue
            err_str = rec.get("error", "")
            if "timed out" in err_str:
                ssh_timeouts += 1
            elif "ssh" in err_str.lower():
                ssh_errors += 1
            else:
                other_errors += 1

            if dt:
                if last_err_dt is None:
                    current_gap_start = dt
                    current_gap_end = dt
                elif (dt - last_err_dt).total_seconds() <= 90:
                    current_gap_end = dt
                else:
                    error_ranges.append({
                        "start": current_gap_start.isoformat(),
                        "end": current_gap_end.isoformat(),
                        "duration_s": (current_gap_end - current_gap_start).total_seconds() + 25
                    })
                    current_gap_start = dt
                    current_gap_end = dt
                last_err_dt = dt

    if current_gap_start and current_gap_end:
        error_ranges.append({
            "start": current_gap_start.isoformat(),
            "end": current_gap_end.isoformat(),
            "duration_s": (current_gap_end - current_gap_start).total_seconds() + 25
        })

    return {
        "ssh_timeouts": ssh_timeouts,
        "ssh_errors": ssh_errors,
        "other_errors": other_errors,
        "gap_count": len(error_ranges),
        "error_ranges": error_ranges,
    }


def stream_would_sends(would_path, cutoff_dt, tax_map):
    """
    流式读取 WOULD-SEND-RESEARCH-ONLY.jsonl
    进行严格窗口筛选与去重，输出人口记录
    去重规则: (block, calldata_sha256)
    """
    raw_records = []
    dedup_seen = set()
    population = []
    rejected_unknown = 0
    outside_window_count = 0

    if not Path(would_path).exists():
        return [], 0, 0, []

    with open(would_path, "r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except Exception:
                rejected_unknown += 1
                continue

            observed_utc = parse_iso_dt(item.get("observed_utc"))
            ev = item.get("event") or {}
            t_wall = parse_iso_dt(ev.get("t_wall"))
            rec_dt = t_wall or observed_utc

            if rec_dt and (rec_dt < START_DT or rec_dt > cutoff_dt):
                outside_window_count += 1
                continue

            ws = ev.get("would_send") or ev.get("stage_a") or {}
            block = ev.get("block")
            block_hash = ev.get("block_hash")
            calldata_sha = ws.get("calldata_sha256")

            if not block or not calldata_sha:
                rejected_unknown += 1
                continue

            dedup_key = f"{block}:{calldata_sha}"
            is_dup = dedup_key in dedup_seen
            if not is_dup:
                dedup_seen.add(dedup_key)

            # 提取财务指标
            gross_wei = int(ws.get("gross_profit_wei") or 0)
            gas_wei = int(ws.get("gas_cost_wei") or 0)
            safety_wei = int(ws.get("safety_margin_wei") or 0)
            net_wei = int(ws.get("estimated_net_profit_wei") or 0)

            # 校验 legs 与税名单
            legs = (ev.get("discovery") or {}).get("legs") or []
            tokens = set()
            for leg in legs:
                if "token_in" in leg:
                    tokens.add(leg["token_in"].lower())
                if "token_out" in leg:
                    tokens.add(leg["token_out"].lower())

            token_tax_checks = []
            is_all_zero_tax = True
            for t in sorted(list(tokens)):
                tax_info = tax_map.get(t)
                if not tax_info:
                    is_all_zero_tax = False
                    token_tax_checks.append({
                        "token": t,
                        "status": "UNKNOWN_NOT_IN_ALLOWLIST",
                        "exact_tax_bps": None
                    })
                else:
                    st = tax_info.get("token_status")
                    exact_b = tax_info.get("exact_tax_bps")
                    in_b = tax_info.get("in_tax_bps")
                    out_b = tax_info.get("out_tax_bps")
                    ok = (st == "ZERO_TAX_OBSERVED" and exact_b == 0 and in_b == 0 and out_b == 0)
                    if not ok:
                        is_all_zero_tax = False
                    token_tax_checks.append({
                        "token": t,
                        "status": st,
                        "exact_tax_bps": exact_b,
                        "in_tax_bps": in_b,
                        "out_tax_bps": out_b,
                        "proofscope": tax_info.get("proofscope")
                    })

            pop_entry = {
                "source_line": line_no,
                "observed_utc": item.get("observed_utc"),
                "t_wall": ev.get("t_wall"),
                "stream": item.get("stream"),
                "block": block,
                "block_hash": block_hash,
                "calldata_sha256": calldata_sha,
                "calldata_bytes": ws.get("calldata_bytes"),
                "signed_tx_sha256": ws.get("signed_tx_sha256"),
                "model_gross_profit_wei": str(gross_wei),
                "model_gas_cost_wei": str(gas_wei),
                "model_safety_margin_wei": str(safety_wei),
                "model_estimated_net_profit_wei": str(net_wei),
                "is_positive_net": (net_wei > 0),
                "legs_count": len(legs),
                "tokens": sorted(list(tokens)),
                "tax_verified_zero_screen": is_all_zero_tax,
                "token_tax_details": token_tax_checks,
                "is_duplicate_in_6h": is_dup,
                "submit_attempts": ws.get("submit_attempts", 0),
                "broadcast_count": ws.get("broadcast_count", 0),
                "shadow_journal_fdatasync_ns": ws.get("shadow_journal_fdatasync_ns"),
                "candidate_to_shadow_end_ns": ws.get("candidate_to_shadow_end_ns"),
                "candidate_key": dedup_key,
            }

            raw_records.append(pop_entry)
            if not is_dup:
                population.append(pop_entry)

    return raw_records, rejected_unknown, outside_window_count, population


def build_report_data(mode, monitor_dir, allowlist_path):
    """
    组装完整的六小时/临时指标数据
    mode: 'partial' or 'cutoff'
    """
    monitor_dir = Path(monitor_dir)
    snapshots_path = monitor_dir / "snapshots.jsonl"
    errors_path = monitor_dir / "errors.jsonl"
    would_path = monitor_dir / "WOULD-SEND-RESEARCH-ONLY.jsonl"
    run_path = monitor_dir / "RUN.json"

    # 读取 RUN.json
    run_meta = {}
    if run_path.exists():
        with open(run_path, "r", encoding="utf-8") as f:
            run_meta = json.load(f)

    # 载入税名单
    tax_map = load_tax_allowlist(allowlist_path)

    # 确定截止时刻
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    if mode == "partial":
        effective_cutoff_dt = now_utc
        effective_cutoff_epoch = now_utc.timestamp()
        report_status = "PARTIAL_UNTIL_CUTOFF"
    else:
        effective_cutoff_dt = CUTOFF_DT
        effective_cutoff_epoch = CUTOFF_EPOCH
        report_status = "FINAL_CUTOFF_6H"

    # 流式解析 snapshots
    latest_state, rss_series, total_snapshots_read = stream_snapshots(snapshots_path, effective_cutoff_epoch)

    # 分析 errors
    error_analysis = analyze_errors(errors_path, effective_cutoff_dt)

    # 流式解析 would_send
    raw_would, rejected_unknown, outside_window, population = stream_would_sends(
        would_path, effective_cutoff_dt, tax_map
    )

    # 汇总计算指标
    if not latest_state:
        return {
            "error": "No valid snapshot found",
            "report_status": "UNKNOWN_ERROR",
            "utc": now_utc.isoformat(),
        }

    elapsed_s = latest_state.get("elapsed_s")
    counts = latest_state.get("counts", {})
    metrics = latest_state.get("metrics", {})

    # 两分母计算
    node_events = counts.get("node_events", 0)
    node_discovery_rows = counts.get("node_discovery_rows", 0)
    node_truncated = counts.get("node_truncated", 0)
    node_deadline_hit = counts.get("node_deadline_hit", 0)
    node_quote_point_cap_hit = counts.get("node_quote_point_cap_hit", 0)
    node_touched_pool_cap_hit = counts.get("node_touched_pool_cap_hit", 0)
    node_candidates_found = counts.get("node_candidates_found", 0)
    node_cycles_tax_blocked = counts.get("node_cycles_tax_blocked", 0)
    node_would_send_research_only = counts.get("node_would_send_research_only", 0)

    # 截断率
    trunc_rate_all_events = (node_truncated / node_events) if node_events > 0 else None
    trunc_rate_discovery = (node_truncated / node_discovery_rows) if node_discovery_rows > 0 else None
    deadline_rate_all_events = (node_deadline_hit / node_events) if node_events > 0 else None
    deadline_rate_discovery = (node_deadline_hit / node_discovery_rows) if node_discovery_rows > 0 else None

    # RSS 斜率分段统计
    pts_all = [(p[0], p[1]) for p in rss_series]
    pts_warmup = [(p[0], p[1]) for p in rss_series if p[0] <= 600]
    pts_post_warmup = [(p[0], p[1]) for p in rss_series if p[0] > 600]
    pts_30_60 = [(p[0], p[1]) for p in rss_series if 1800 <= p[0] <= 3600]
    pts_after_60 = [(p[0], p[1]) for p in rss_series if p[0] > 3600]

    slope_all = calculate_ols_slope(pts_all)
    slope_30_60 = calculate_ols_slope(pts_30_60)
    slope_post_warmup = calculate_ols_slope(pts_post_warmup)
    slope_after_60 = calculate_ols_slope(pts_after_60)

    # slot0_tick 诊断计数
    slot0_tick_counts = {k: v for k, v in counts.items() if "slot0_tick_inconsistent" in k}

    # 财务与人口指标
    pop_unique_count = len(population)
    pop_all_gross_wei = sum(int(p["model_gross_profit_wei"]) for p in population)
    pop_all_gas_wei = sum(int(p["model_gas_cost_wei"]) for p in population)
    pop_all_safety_wei = sum(int(p["model_safety_margin_wei"]) for p in population)
    pop_all_net_wei = sum(int(p["model_estimated_net_profit_wei"]) for p in population)
    pop_positive_net_count = sum(1 for p in population if p["is_positive_net"])
    pop_non_tax_count = sum(1 for p in population if p["tax_verified_zero_screen"])
    pop_tax_violations = sum(1 for p in population if not p["tax_verified_zero_screen"])

    # Fable B 判据判定:
    # 6h >= 3 非税且扣真实gas模型net>0 与截断<50%
    is_6h_reached = (elapsed_s is not None and elapsed_s >= 21540.0)  # 6h - 1min tolerance
    fable_b_duration_ok = is_6h_reached
    fable_b_non_tax_count_ok = (pop_non_tax_count >= 3)
    fable_b_positive_net_ok = (pop_all_net_wei > 0)
    # 截断率指标严谨说明：
    # 若以 discovery_rows 为分母，截断率当前 > 50%；若以 node_events 为分母，截断率约 27%。
    # 按照严格真实发现分母，截断率未达标（<50%未满足）。
    fable_b_trunc_under_50_discovery = (trunc_rate_discovery is not None and trunc_rate_discovery < 0.50)
    fable_b_trunc_under_50_events = (trunc_rate_all_events is not None and trunc_rate_all_events < 0.50)

    fable_b_overall_pass = (
        fable_b_duration_ok and
        fable_b_non_tax_count_ok and
        fable_b_positive_net_ok and
        fable_b_trunc_under_50_discovery
    )

    result = {
        "report_metadata": {
            "mode": mode,
            "report_status": report_status,
            "generated_utc": now_utc.isoformat(),
            "start_utc": START_UTC_STR,
            "cutoff_utc": CUTOFF_UTC_STR,
            "observed_latest_utc": latest_state.get("utc"),
            "observed_elapsed_seconds": elapsed_s,
            "observed_elapsed_hours": (elapsed_s / 3600.0) if elapsed_s else None,
            "run_pid": run_meta.get("pid", 2463797),
            "run_workdir": run_meta.get("workdir"),
            "is_6h_completed": is_6h_reached,
        },
        "operational_invariants": {
            "connections": latest_state.get("connections"),
            "connections_expected_both_1": (
                latest_state.get("connections", {}).get("9642") == 1 and
                latest_state.get("connections", {}).get("8548") == 1
            ),
            "submit_attempts_total": sum(p["submit_attempts"] for p in population),
            "broadcast_count_total": sum(p["broadcast_count"] for p in population),
            "is_submit_zero": (
                sum(p["submit_attempts"] for p in population) == 0 and
                sum(p["broadcast_count"] for p in population) == 0
            ),
            "alive": latest_state.get("alive"),
            "nodews_permanent_stop": latest_state.get("nodews_permanent_stop"),
            "fullexec_unreliable_reasons": latest_state.get("fullexec_unreliable_reasons", []),
        },
        "data_ingestion_guard": {
            "sample_caught_up": latest_state.get("sample_caught_up"),
            "offsets": latest_state.get("offsets"),
            "file_sizes": latest_state.get("file_sizes"),
            "lag_bytes": {
                name: (latest_state.get("file_sizes", {}).get(name, 0) - latest_state.get("offsets", {}).get(name, 0))
                for name in (latest_state.get("file_sizes") or {})
            },
            "ssh_sampling_errors": error_analysis,
        },
        "events_and_discovery_denominators": {
            "denominator_1_all_node_events": node_events,
            "denominator_2_true_discovery_rows": node_discovery_rows,
            "node_candidates_found": node_candidates_found,
            "node_cycles_tax_blocked": node_cycles_tax_blocked,
            "node_would_send_research_only_counter": node_would_send_research_only,
            "node_truncated_count": node_truncated,
            "node_deadline_hit_count": node_deadline_hit,
            "node_quote_point_cap_hit": node_quote_point_cap_hit,
            "node_touched_pool_cap_hit": node_touched_pool_cap_hit,
            "truncation_rate": {
                "basis_discovery_rows": {
                    "numerator": node_truncated,
                    "denominator": node_discovery_rows,
                    "rate_fraction": trunc_rate_discovery,
                    "rate_percent": (trunc_rate_discovery * 100.0) if trunc_rate_discovery is not None else None,
                    "comment": "Strict discovery rows denominator (no dilution)"
                },
                "basis_all_node_events": {
                    "numerator": node_truncated,
                    "denominator": node_events,
                    "rate_fraction": trunc_rate_all_events,
                    "rate_percent": (trunc_rate_all_events * 100.0) if trunc_rate_all_events is not None else None,
                    "comment": "All node events base (for comprehensive reference)"
                }
            },
            "deadline_hit_rate": {
                "basis_discovery_rows": {
                    "rate_fraction": deadline_rate_discovery,
                    "rate_percent": (deadline_rate_discovery * 100.0) if deadline_rate_discovery is not None else None,
                },
                "basis_all_node_events": {
                    "rate_fraction": deadline_rate_all_events,
                    "rate_percent": (deadline_rate_all_events * 100.0) if deadline_rate_all_events is not None else None,
                }
            }
        },
        "memory_and_load_metrics": {
            "current_rss_mib": (latest_state.get("rss_kb", 0) / 1024.0) if latest_state.get("rss_kb") else None,
            "max_rss_mib": (latest_state.get("max_rss_kb", 0) / 1024.0) if latest_state.get("max_rss_kb") else None,
            "current_load1": latest_state.get("load1"),
            "max_load1": latest_state.get("max_load1"),
            "cpu_percent": latest_state.get("cpu_percent"),
            "ols_slopes_mib_per_min": {
                "whole_window": slope_all,
                "warmup_first_10min": calculate_ols_slope(pts_warmup),
                "specified_30_60_window": slope_30_60,
                "post_warmup_all": slope_post_warmup,
                "after_60min_to_now": slope_after_60,
            },
            "total_rss_samples": len(rss_series),
        },
        "latencies_and_quantiles": {
            "histogram_method": "10us lower-bound bins within +/-100ms, 1ms beyond",
            "feed_to_newheads_headlag": metrics.get("feed_to_newheads"),
            "nodestate_batch_rtt": metrics.get("nodestate_batch_rtt"),
            "head_to_batch_done": metrics.get("head_to_batch_done"),
            "nodestate_head_to_end": metrics.get("nodestate_head_to_end"),
            "node_search": metrics.get("node_search"),
            "node_build": metrics.get("node_build"),
            "node_exec_sim": metrics.get("node_exec_sim"),
            "node_candidate_to_shadow_end": metrics.get("node_candidate_to_shadow_end"),
        },
        "slot0_tick_and_poolstate_diagnostics": {
            "slot0_tick_inconsistent_counters": slot0_tick_counts,
            "state_range_incomplete_count": counts.get("node_reason:discovery_unknown:state_range_incomplete", 0),
            "no_dirty_universe_pool_count": counts.get("node_reason:no_dirty_universe_pool_in_receipts", 0),
            "all_quotes_ok_none_profitable_count": counts.get("node_reason:discovery_unknown:all_quotes_ok_but_none_profitable", 0),
            "notes": "Diagnostic occurrences per-path; not summed across duplicate paths"
        },
        "population_and_financial_recount": {
            "raw_would_send_intake_count": len(raw_would),
            "population_unique_count": pop_unique_count,
            "rejected_unknown_count": rejected_unknown,
            "outside_window_count": outside_window,
            "model_gross_profit_wei_total": str(pop_all_gross_wei),
            "model_gas_cost_wei_total": str(pop_all_gas_wei),
            "model_safety_margin_wei_total": str(pop_all_safety_wei),
            "model_estimated_net_profit_wei_total": str(pop_all_net_wei),
            "model_net_eth_total": pop_all_net_wei / 1e18,
            "positive_net_count": pop_positive_net_count,
            "non_tax_verified_count": pop_non_tax_count,
            "tax_violations_count": pop_tax_violations,
            "tax_proofscope_used": "TRANSFER_SCREEN_ZERO_TAX",
            "research_signal_disclaimer": "All figures are research model simulations only; WOULD-SEND submit=0; pending posthoc verification; not realized profit."
        },
        "fable_b_gate_evaluation": {
            "criterion_1_duration_gte_6h": {
                "required": ">= 6 hours (21600s)",
                "observed_seconds": elapsed_s,
                "passed": fable_b_duration_ok,
                "status": "PASS" if fable_b_duration_ok else "PARTIAL_PROGRESS_ONLY"
            },
            "criterion_2_non_tax_would_gte_3": {
                "required": ">= 3 non-tax would-send opportunities",
                "observed": pop_non_tax_count,
                "passed": fable_b_non_tax_count_ok,
                "status": "PASS" if fable_b_non_tax_count_ok else "FAIL"
            },
            "criterion_3_model_net_positive": {
                "required": "Gross - Real Gas Estimate > 0",
                "observed_net_wei": str(pop_all_net_wei),
                "passed": fable_b_positive_net_ok,
                "status": "PASS" if fable_b_positive_net_ok else "FAIL"
            },
            "criterion_4_truncation_under_50pct": {
                "required": "< 50% search truncation",
                "basis_discovery_rows_pct": (trunc_rate_discovery * 100.0) if trunc_rate_discovery is not None else None,
                "basis_all_node_events_pct": (trunc_rate_all_events * 100.0) if trunc_rate_all_events is not None else None,
                "passed_strict_discovery": fable_b_trunc_under_50_discovery,
                "passed_all_events": fable_b_trunc_under_50_events,
                "status": "PASS" if fable_b_trunc_under_50_discovery else "FAIL (Truncation on discovery rows > 50%)"
            },
            "overall_fable_b_qualified": fable_b_overall_pass,
            "verdict_summary": (
                "PASS" if fable_b_overall_pass else
                ("PARTIAL_WINDOW_NOT_FINAL" if mode == "partial" else "FAIL_GATE_CONDITIONS")
            )
        }
    }

    return result, population


def render_markdown_report(data):
    meta = data["report_metadata"]
    invars = data["operational_invariants"]
    guard = data["data_ingestion_guard"]
    ev_disc = data["events_and_discovery_denominators"]
    trunc = ev_disc["truncation_rate"]
    mem = data["memory_and_load_metrics"]
    pop = data["population_and_financial_recount"]
    fb = data["fable_b_gate_evaluation"]
    lat = data["latencies_and_quantiles"]

    md = f"""# T498 v3.1d 六小时首报汇总分析报告

**报告状态**: `{meta['report_status']}`  
**生成时间**: `{meta['generated_utc']}`  
**运行 PID**: `{meta['run_pid']}`  
**运行起始**: `{meta['start_utc']}`  
**首6h右界**: `{meta['cutoff_utc']}`  
**观测最新**: `{meta['observed_latest_utc']}`  
**观测时长**: `{meta['observed_elapsed_seconds']:.2f}s` ({meta['observed_elapsed_hours']:.2f}h)  

---

## 1. 运行不变量与监护健康 (Operational Invariants)
- **端口连接 (9642 / 8548)**: `{invars['connections']}` (各1符合: `{invars['connections_expected_both_1']}`)
- **提交与广播计数**: `submit_attempts={invars['submit_attempts_total']}`, `broadcast_count={invars['broadcast_count_total']}` (0提交确认: `{invars['is_submit_zero']}`)
- **进程存活**: `{invars['alive']}`
- **8548 nodews 永久停标志**: `{invars['nodews_permanent_stop']}`
- **fullexec 不可靠原因**: `{invars['fullexec_unreliable_reasons']}`
- **监护抓取落后检验 (sample_caught_up)**: `{guard['sample_caught_up']}`
  - 文件读取游标落后量: `{guard['lag_bytes']}`
  - SSH 采样缺口统计: 超时 `{guard['ssh_sampling_errors']['ssh_timeouts']}` 次，断续缺口 `{guard['ssh_sampling_errors']['gap_count']}` 处 (与影子节点健康暂停严格区分)

---

## 2. 事件分母与截断率 (严格两分母，禁止挑选掩盖)
- **全部 Node 事件总数 (分母 1)**: `{ev_disc['denominator_1_all_node_events']}`
- **真正 Discovery 搜索行数 (分母 2)**: `{ev_disc['denominator_2_true_discovery_rows']}`
- **截断事件数 (truncated)**: `{ev_disc['node_truncated_count']}`
- **超时事件数 (deadline_hit)**: `{ev_disc['node_deadline_hit_count']}`
- **候选发现总数 (candidates_found)**: `{ev_disc['node_candidates_found']}`
- **搜索税拦环路数 (cycles_tax_blocked)**: `{ev_disc['node_cycles_tax_blocked']}`
- **截断率对比**:
  - **基于真实搜索行数 (分母 2)**: `{trunc['basis_discovery_rows']['rate_percent']:.2f}%` ({trunc['basis_discovery_rows']['numerator']}/{trunc['basis_discovery_rows']['denominator']})
  - **基于全量节点事件 (分母 1)**: `{trunc['basis_all_node_events']['rate_percent']:.2f}%` ({trunc['basis_all_node_events']['numerator']}/{trunc['basis_all_node_events']['denominator']})

---

## 3. 延迟分位数与系统负载
- **Feed 到 NewHeads 延迟 (p50/p90/p99)**: `{lat['feed_to_newheads_headlag']['p50_ms']}ms / {lat['feed_to_newheads_headlag']['p90_ms']}ms / {lat['feed_to_newheads_headlag']['p99_ms']}ms` (n={lat['feed_to_newheads_headlag']['n']})
- **Node Search 延迟 (p50/p90/p99)**: `{lat['node_search']['p50_ms']}ms / {lat['node_search']['p90_ms']}ms / {lat['node_search']['p99_ms']}ms` (n={lat['node_search']['n']})
- **Node Batch RTT (p50/p90/p99)**: `{lat['nodestate_batch_rtt']['p50_ms']}ms / {lat['nodestate_batch_rtt']['p90_ms']}ms / {lat['nodestate_batch_rtt']['p99_ms']}ms` (n={lat['nodestate_batch_rtt']['n']})
- **Exec Sim 延迟 (p50/p90/p99)**: `{lat['node_exec_sim']['p50_ms']}ms / {lat['node_exec_sim']['p90_ms']}ms / {lat['node_exec_sim']['p99_ms']}ms` (n={lat['node_exec_sim']['n']})
- **当前 RSS / 最大 RSS**: `{mem['current_rss_mib']:.2f} MiB / {mem['max_rss_mib']:.2f} MiB`
- **当前 load1 / 最大 load1**: `{mem['current_load1']} / {mem['max_load1']}`
- **OLS RSS 增长斜率 (MiB/min)**:
  - 30-60min 窗口: `{mem['ols_slopes_mib_per_min']['specified_30_60_window']}`
  - 暖机后全窗口 (>10min): `{mem['ols_slopes_mib_per_min']['post_warmup_all']}`
  - 60min 至当前: `{mem['ols_slopes_mib_per_min']['after_60min_to_now']}`

---

## 4. WOULD-SEND 人口与财务模型核算 (免责声明：仅研究模拟，0实收)
- **原始 Intake 记录数**: `{pop['raw_would_send_intake_count']}`
- **6h 窗口去重后独立人口**: `{pop['population_unique_count']}` (拒收/UNKNOWN: `{pop['rejected_unknown_count']}`)
- **TRANSFER_SCREEN 零税检验通过数**: `{pop['non_tax_verified_count']}`
- **模型估算总 Gross**: `{pop['model_gross_profit_wei_total']} wei`
- **模型估算总 Gas Cost**: `{pop['model_gas_cost_wei_total']} wei`
- **模型估算总 Safety Margin**: `{pop['model_safety_margin_wei_total']} wei`
- **模型估算总 Net**: `{pop['model_estimated_net_profit_wei_total']} wei` ({pop['model_net_eth_total']:.6f} ETH)
- **正估净记录数**: `{pop['positive_net_count']} / {pop['population_unique_count']}`

---

## 5. Fable B 门禁判据判定 (Fable B Gate Evaluation)
1. **观察时长 >= 6h (21600s)**: `{fb['criterion_1_duration_gte_6h']['status']}` (当前已测: `{meta['observed_elapsed_seconds']:.1f}s`)
2. **非税 would-send >= 3 笔**: `{fb['criterion_2_non_tax_would_gte_3']['status']}` (已发现: `{pop['non_tax_verified_count']} 笔`)
3. **扣除真实 gas 估算后模型 net > 0**: `{fb['criterion_3_model_net_positive']['status']}` (总净额: `{pop['model_estimated_net_profit_wei_total']} wei`)
4. **搜索截断率 < 50%**: `{fb['criterion_4_truncation_under_50pct']['status']}` (真实搜索基底: `{trunc['basis_discovery_rows']['rate_percent']:.2f}%`)

**综合裁决**: `{fb['verdict_summary']}`  
*(注：生产 tax 仅为 TRANSFER_SCREEN 静态观察准入，并非 swap 证明；所有收益尚待 POSTHOC 链上回放校验，严禁宣称盈利可发)*
"""
    return md


def main():
    import argparse
    parser = argparse.ArgumentParser(description="T498 Six-hour report aggregator")
    parser.add_argument("--mode", choices=["partial", "cutoff"], default="partial", help="Aggregation mode")
    parser.add_argument("--monitor-dir", required=True, help="Directory containing monitor output logs")
    parser.add_argument("--allowlist", required=True, help="Path to observation_allowlist.json")
    parser.add_argument("--out-dir", required=True, help="Output directory for generated reports")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    data, population = build_report_data(args.mode, args.monitor_dir, args.allowlist)
    md_content = render_markdown_report(data)

    prefix = "PARTIAL" if args.mode == "partial" else "SIXHOUR"
    json_path = out_dir / f"{prefix}-REPORT-V31D.json"
    md_path = out_dir / f"{prefix}-REPORT-V31D.md"
    pop_path = out_dir / f"{prefix}-POPULATION.jsonl"
    manifest_path = out_dir / f"{prefix}-POPULATION-MANIFEST.json"

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md_content)

    with open(pop_path, "w", encoding="utf-8") as f:
        for p in population:
            f.write(json.dumps(p) + "\n")

    manifest = {
        "mode": args.mode,
        "population_file": pop_path.name,
        "population_sha256": compute_sha256(pop_path),
        "population_count": len(population),
        "report_file": json_path.name,
        "report_sha256": compute_sha256(json_path),
        "generated_utc": data["report_metadata"]["generated_utc"],
        "dedup_key_schema": "block:calldata_sha256",
        "tax_scope": "TRANSFER_SCREEN_ZERO_TAX",
        "rejected_unknown_count": data["population_and_financial_recount"]["rejected_unknown_count"],
    }
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    print(f"[{args.mode.upper()}] Report generated:")
    print(f"  JSON: {json_path}")
    print(f"  MD:   {md_path}")
    print(f"  POP:  {pop_path} (n={len(population)})")
    print(f"  MAN:  {manifest_path}")


if __name__ == "__main__":
    main()
