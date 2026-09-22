#!/usr/bin/env python3
"""
Sync Observation Dashboard (PROTOTYPE):
Reads M0 capture and M1 quote artifacts, builds a prototype dashboard snapshot,
and updates the dashboard_snapshots and scoped_dashboard_snapshots tables in SQLite.

CRITICAL SAFETY POLICY (Audit 8 Section 2.3):
Python prototype products MUST NEVER write to observation or demo database.
All prototype outputs are strictly isolated into data/prototype/ats.sqlite
and tagged PROTOTYPE_NOT_EVIDENCE.
"""

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def sync_dashboard(run_id="continuous-smoke-900s", report_dir=None, db_path=None):
    if report_dir is not None:
        report_dir = Path(report_dir)
    else:
        report_dir = ROOT / f"reports/m0_real_capture/{run_id}"

    capture_summary_file = report_dir / "CAPTURE_SUMMARY.json"
    run_manifest_file = report_dir / "RUN_MANIFEST.json"
    budget_usage_file = report_dir / "BUDGET_USAGE.json"
    m1_quotes_file = report_dir / "M1_QUOTE_SAMPLES.json"

    capture_summary = json.loads(capture_summary_file.read_text()) if capture_summary_file.exists() else None
    run_manifest = json.loads(run_manifest_file.read_text()) if run_manifest_file.exists() else None
    budget_usage = json.loads(budget_usage_file.read_text()) if budget_usage_file.exists() else None
    m1_quotes = json.loads(m1_quotes_file.read_text()) if m1_quotes_file.exists() else None

    # Observed & Target seconds
    if run_manifest and "duration_secs" in run_manifest:
        observed_sec = run_manifest["duration_secs"]
    elif capture_summary and "duration_secs" in capture_summary:
        observed_sec = capture_summary["duration_secs"]
    else:
        observed_sec = None

    target_sec = run_manifest.get("target_seconds") if run_manifest else None

    # Capture metadata
    if capture_summary:
        records = capture_summary.get("records_captured")
        bytes_captured = capture_summary.get("bytes_captured")
        start_b = capture_summary.get("start_block")
        end_b = capture_summary.get("end_block")
        last_durable = capture_summary.get("last_durable_block", end_b)
        last_segment_id = capture_summary.get("last_segment_id", "segment_000000")
        summary_msg = capture_summary.get("message")
        if not summary_msg and records is not None and bytes_captured is not None:
            summary_msg = f"原型采集记录：{records} 条记录，{bytes_captured / (1024*1024):.2f} MB，推进 {max(0, (end_b or 0) - (start_b or 0))} 块。"
    else:
        records = None
        bytes_captured = None
        start_b = None
        end_b = None
        last_durable = None
        last_segment_id = None
        summary_msg = None

    # M1 quote metadata
    if m1_quotes:
        swaps_decoded = m1_quotes.get("total_swaps_decoded", 0)
        spread_evals = m1_quotes.get("same_block_spread_opportunities_evaluated", 0)
    else:
        swaps_decoded = None
        spread_evals = None

    now_ms = int(time.time() * 1000)

    # Providers: NO literal defaults (e.g. latency 78/142)
    if capture_summary and capture_summary.get("providers"):
        providers = capture_summary["providers"]
    else:
        providers = None

    # Quotas: NO literal defaults (e.g. used 494)
    if capture_summary and capture_summary.get("quotas"):
        quotas = capture_summary["quotas"]
    elif budget_usage and "rpc_requests_used" in budget_usage:
        used_count = budget_usage["rpc_requests_used"]
        limit_count = budget_usage.get("rpc_requests_limit", 1000)
        quotas = [
            {
                "account": "rh-free-quota-1",
                "unit": "RPC_REQUEST",
                "cap": str(limit_count),
                "used": str(used_count),
                "reserved": "0",
                "fraction": round(min(1.0, used_count / float(limit_count)), 3) if limit_count else 0.0,
                "status": "PROTOTYPE_RECORDED"
            }
        ]
    else:
        quotas = None

    # Coverage: NO literal defaults (e.g. 403_SWAPS, 60_SWAPS)
    if m1_quotes and "target_pools" in m1_quotes:
        pool_counts = {}
        for s in m1_quotes.get("sample_quotes", []):
            addr = s.get("pool_address", "").lower()
            pool_counts[addr] = pool_counts.get(addr, 0) + 1
        coverage = []
        for p_addr, p_info in m1_quotes["target_pools"].items():
            cnt = pool_counts.get(p_addr.lower(), 0)
            coverage.append({
                "venue": p_info.get("name", p_addr),
                "status": f"IDENTIFIED_{cnt}_SWAPS" if cnt > 0 else "IDENTIFIED_0_SWAPS",
                "catalogued": 1,
                "eligible": 1
            })
    else:
        coverage = None

    # Quality: NO literal default 0.057
    quality = {
        "coverage_fraction": capture_summary.get("coverage_fraction") if capture_summary else None,
        "reason": "FILE_MISSING" if not capture_summary else ("UNMEASURED_PROTOTYPE" if "coverage_fraction" not in capture_summary else None),
        "unknown_fraction": None,
        "clock_uncertainty_ms": None,
        "complete_watermark": last_durable,
        "status": capture_summary.get("coverage_status", "PARTIAL_COVERAGE") if capture_summary else "FILE_MISSING"
    }

    # Funnel: Q=0, E=0, A=0, episodes=0; spread dislocation evals into q0_midprice_dislocation_evals
    funnel = {
        "candidates": swaps_decoded,
        "episodes": 0,
        "Q": 0,
        "E": 0,
        "A": 0,
        "scheduled": 0,
        "q0_midprice_dislocation_evals": spread_evals
    }

    spread_evaluations = m1_quotes.get("spread_evaluations", [])[:10] if m1_quotes else []

    # Build prototype payload
    overview_payload = {
        "schema_version": "ats-dashboard/1.1",
        "data_kind": "PROTOTYPE_NOT_EVIDENCE",
        "status": "PROTOTYPE_NOT_EVIDENCE",
        "run_id": run_id,
        "segment_id": last_segment_id,
        "chain_id": 4663,
        "collector": "Robinhood Mainnet (Chain 4663) · 原型观测 (非证据)",
        "market_ready": False,
        "live_pnl": None,
        "observed_seconds": observed_sec,
        "target_seconds": target_sec,
        "message": summary_msg or ("PROTOTYPE_RECORD: 无有效采集正文" if not capture_summary else "PROTOTYPE_RECORD"),
        "safety": {
            "signing": False,
            "broadcast": False,
            "paid_authorized": False,
            "write_count": 0,
            "count_source": "PROTOTYPE_READONLY"
        },
        "providers": providers,
        "quotas": quotas,
        "coverage": coverage,
        "curves": [],
        "capital": {
            "base_token": "WETH (0x0bd7d308f8e1639fab988df18a8011f41eacad73)",
            "example_capital": "1000 USDG",
            "time_to_flat_ms": None,
            "scheduled_turnover": None,
            "idle_fraction": None,
            "live_pnl": None,
            "status": "PROTOTYPE_UNMODELED"
        },
        "quality": quality,
        "funnel": funnel,
        "q0_midprice_dislocation_evals": spread_evals,
        "spread_evaluations": spread_evaluations,
        "blockers": [
            "全链无过滤采集正在收敛为 WETH/USDG 核心池地址过滤 (M1)",
            "同块池状态 (slot0, liquidity) 初始快照正接入本地 Quoter",
            "真实 L2 Orbit Calldata Gas 扣减模型与原子可组合性检验待计算"
        ]
    }

    raw_json = json.dumps(overview_payload, ensure_ascii=False)

    # Destination DB: Default only to data/prototype/ats.sqlite
    if db_path is None:
        target_db = ROOT / "data/prototype/ats.sqlite"
    else:
        target_db = Path(db_path)

    # Strictly disallow writing prototype data to formal observation or demo DBs
    resolved_posix = target_db.resolve().as_posix()
    forbidden = ("data/demo", "data/observation")
    if any(fb in resolved_posix for fb in forbidden):
        raise ValueError(f"PROTOTYPE_WRITE_PROHIBITED: Prototype products MUST NEVER write to observation or demo database: {target_db}")

    target_db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target_db)
    conn.execute("CREATE TABLE IF NOT EXISTS dashboard_snapshots (id INTEGER PRIMARY KEY, payload_json TEXT NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS scoped_dashboard_snapshots (run_id TEXT, data_kind TEXT, created_at_ms INTEGER, payload_json TEXT, PRIMARY KEY(run_id, data_kind))")

    conn.execute("INSERT INTO dashboard_snapshots(id, payload_json) VALUES(1, ?) ON CONFLICT(id) DO UPDATE SET payload_json=excluded.payload_json", (raw_json,))
    conn.execute("INSERT INTO scoped_dashboard_snapshots(run_id, data_kind, created_at_ms, payload_json) VALUES(?, ?, ?, ?) ON CONFLICT(run_id, data_kind) DO UPDATE SET created_at_ms=excluded.created_at_ms, payload_json=excluded.payload_json",
                 (run_id, "PROTOTYPE_NOT_EVIDENCE", now_ms, raw_json))
    conn.commit()
    conn.close()
    print(f"Synced prototype snapshot to {target_db} (kind=PROTOTYPE_NOT_EVIDENCE)")
    return overview_payload

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sync Prototype Dashboard (WP0 Downgrade)")
    parser.add_argument("--run-id", default="continuous-smoke-900s", help="Run identifier")
    parser.add_argument("--report-dir", default=None, help="Directory containing capture and quote reports")
    parser.add_argument("--db-path", default=None, help="Target SQLite DB (defaults strictly to data/prototype/ats.sqlite)")
    args = parser.parse_args()
    sync_dashboard(run_id=args.run_id, report_dir=args.report_dir, db_path=args.db_path)

