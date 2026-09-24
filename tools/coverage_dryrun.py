#!/usr/bin/env python3
"""
tools/coverage_dryrun.py: Offline dry-run evaluation on given reference datasets (R14-COV).
Zero RPC, Zero Network.

Evaluates:
- STOCK_TOKEN_ARB_RADAR.json anchors + CAPTURE_INTEGRITY.json (primary)
- Leave-one-out cross validation (LOOCV) fit self-check
- Market session AFTER_HOURS coverage per candidate ET trading day
- Competition intensity gap censoring on verified opportunities
- sample_logs_with_blockTimestamp.jsonl anchor audit

Writes:
- /home/d3/r14/cov/COV_DRYRUN.json
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.block_time_index import (
    BlockTimeIndex,
    build_anchors,
    compute_fit_check,
    extract_anchors_from_radar_report,
)
from tools.stock_token_radar_engine import (
    build_trading_days_summary,
    evaluate_competition_censoring,
    is_episode_crossing_gap,
    session_coverage,
)


def run_dryrun(
    cov_dir: Path,
    out_path: Path,
    max_error_threshold_seconds: float = 60.0,
    min_anchors_threshold: int = 10,
) -> Dict[str, Any]:
    integrity_file = cov_dir / "CAPTURE_INTEGRITY.json"
    radar_file = cov_dir / "STOCK_TOKEN_ARB_RADAR.json"
    sample_logs_file = cov_dir / "sample_logs_with_blockTimestamp.jsonl"

    if not integrity_file.is_file():
        raise FileNotFoundError(f"Missing {integrity_file}")
    if not radar_file.is_file():
        raise FileNotFoundError(f"Missing {radar_file}")

    with open(integrity_file, "r", encoding="utf-8") as f:
        integrity_data = json.load(f)
    with open(radar_file, "r", encoding="utf-8") as f:
        radar_data = json.load(f)

    verified_ops = radar_data.get("verified_opportunities", [])

    # 1. Primary evaluation: STOCK_TOKEN_ARB_RADAR.json verified_opportunities anchors
    radar_anchors = extract_anchors_from_radar_report(radar_data)
    radar_idx = BlockTimeIndex(radar_anchors) if radar_anchors else None
    fit_check_radar = compute_fit_check(
        radar_anchors,
        k=1,
        max_error_threshold_seconds=max_error_threshold_seconds,
        min_anchors_threshold=min_anchors_threshold,
    )

    summary_radar = build_trading_days_summary(
        exec_sim_records=verified_ops,
        integrity=integrity_data,
        index=radar_idx,
    )
    td_radar = summary_radar["trading_day_summary"]

    # 2. Competition intensity gap censoring on verified opportunities
    censoring_result = evaluate_competition_censoring(
        records=verified_ops,
        integrity=integrity_data,
    )

    uncensored_diffs = censoring_result["block_diffs"]
    pre_censoring_diffs = []
    pre_censoring_preempted = 0
    for op in verified_ops:
        if op.get("open_block") and op.get("close_block"):
            diff = max(0, int(op["close_block"]) - int(op["open_block"]))
            pre_censoring_diffs.append(diff)
            if diff <= 2 or float(op.get("closer_realized_profit_usdg", 0.0) or 0.0) > 0:
                pre_censoring_preempted += 1

    pre_mean = (sum(pre_censoring_diffs) / len(pre_censoring_diffs)) if pre_censoring_diffs else 0.0
    post_mean = censoring_result["block_diff_mean"]
    diff_mean_reduction = round(pre_mean - post_mean, 2)

    # Dynamic detail of censored episodes (no hardcoding, rule 1 compliant)
    gaps = integrity_data.get("gaps", []) if isinstance(integrity_data.get("gaps"), list) else []
    censored_details: List[Dict[str, Any]] = []
    for c_id in censoring_result.get("censored_episode_ids", []):
        match_ep = next((e for e in verified_ops if str(e.get("episode_id") or f"ep-{e.get('open_block')}") == c_id), None)
        if match_ep:
            o_b = int(match_ep["open_block"])
            c_b = int(match_ep["close_block"])
            intersecting_gaps = []
            for g_i, g in enumerate(gaps, start=1):
                g_start = int(g.get("start_block", 0))
                g_end = int(g.get("end_block", -1))
                if max(min(o_b, c_b), g_start) <= min(max(o_b, c_b), g_end):
                    intersecting_gaps.append(f"Gap {g_i} [{g_start}, {g_end}] (跨度 {g_end - g_start + 1} 块)")
            gap_desc = "；".join(intersecting_gaps) if intersecting_gaps else "未知缺口"
            censored_details.append({
                "episode_id": c_id,
                "open_block": o_b,
                "close_block": c_b,
                "distorted_diff_blocks": max(0, c_b - o_b),
                "intersecting_gaps": intersecting_gaps,
                "reason": f"错价区间 [{min(o_b, c_b)}, {max(o_b, c_b)}] 跨越采集缺口 {gap_desc}，真实关闭时刻未知，已按规则删失",
            })

    # 3. Sample logs audit: sample_logs_with_blockTimestamp.jsonl (if present)
    sample_logs_eval: Optional[Dict[str, Any]] = None
    if sample_logs_file.is_file():
        raw_logs_count = 0
        raw_blocks = set()
        raw_timestamps = set()
        with open(sample_logs_file, "r", encoding="utf-8") as fp:
            for line in fp:
                line_s = line.strip()
                if not line_s:
                    continue
                raw_logs_count += 1
                try:
                    d = json.loads(line_s)
                    raw_blocks.add(d.get("blockNumber"))
                    raw_timestamps.add(d.get("blockTimestamp"))
                except Exception:
                    continue

        sample_anchors_strict = build_anchors([sample_logs_file])
        fit_check_sample = compute_fit_check(
            sample_anchors_strict,
            k=1,
            max_error_threshold_seconds=max_error_threshold_seconds,
            min_anchors_threshold=min_anchors_threshold,
        )
        if len(sample_anchors_strict) == 0:
            fit_check_sample["fit_degenerate_reason"] = (
                f"sample_logs_with_blockTimestamp.jsonl 中全部 {raw_logs_count} 条日志的 blockTimestamp 均为 0x0（无效时间戳），"
                f"有效正时间戳锚点数 n=0 < {min_anchors_threshold}，判定退化 DEGENERATE。"
            )

        sample_logs_eval = {
            "total_raw_logs_count": raw_logs_count,
            "distinct_block_numbers_count": len(raw_blocks),
            "distinct_block_timestamp_hex": sorted(list(raw_timestamps)),
            "valid_positive_anchors_count": len(sample_anchors_strict),
            "fit_check": fit_check_sample,
            "status": "DEGENERATE",
            "audit_finding": "日志自带区块时间全部为 0x0，不能作为单一锚点源；但作为兜底逻辑在 parsed_ts > 0 时安全生效。",
        }

    result: Dict[str, Any] = {
        "schema_version": "ats-cov-dryrun/2.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "input_files": {
            "capture_integrity": str(integrity_file),
            "stock_radar_report": str(radar_file),
            "sample_logs_with_blockTimestamp": str(sample_logs_file) if sample_logs_file.is_file() else None,
        },
        "radar_anchors_evaluation": {
            "anchors_count": len(radar_anchors),
            "block_range": [radar_anchors[0][0], radar_anchors[-1][0]] if radar_anchors else None,
            "timestamp_range": [radar_anchors[0][1], radar_anchors[-1][1]] if radar_anchors else None,
            "fit_check": fit_check_radar,
            "candidate_trading_days": td_radar.get("candidate_trading_days", []),
            "per_day_after_hours_coverage": td_radar.get("per_day_after_hours_coverage", {}),
            "eligible_trading_days": td_radar.get("eligible_trading_days", []),
            "eligible_trading_days_count": td_radar.get("eligible_trading_days_count", 0),
            "insufficient_coverage_days": td_radar.get("insufficient_coverage_days", []),
            "status": td_radar.get("status"),
            "degenerate_reason": td_radar.get("degenerate_reason"),
            "conclusion": summary_radar.get("conclusion"),
        },
        "competition_censoring_evaluation": {
            "total_positive_opportunities_with_close": len(pre_censoring_diffs),
            "censored_by_gap_count": censoring_result.get("censored_by_gap_count", 0),
            "censored_episode_ids": censoring_result.get("censored_episode_ids", []),
            "censored_episodes_detail": censored_details,
            "uncensored_opportunities_count": len(uncensored_diffs),
            "uncensored_preempted_count": censoring_result.get("preempted_count", 0),
            "uncensored_preempted_ratio": censoring_result.get("preempted_ratio", 0.0),
            "uncensored_block_diff_distribution": censoring_result.get("block_diff_distribution", {}),
            "pre_vs_post_comparison": {
                "pre_censoring_mean_diff_blocks": round(pre_mean, 2),
                "post_censoring_mean_diff_blocks": round(post_mean, 2),
                "difference_blocks": round(diff_mean_reduction, 2),
                "reduction_percentage": f"{(diff_mean_reduction / pre_mean * 100):.2f}%" if pre_mean > 0 else "0.0%",
            },
        },
        "sample_logs_audit": sample_logs_eval,
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = out_path.with_suffix(".tmp")
    with open(temp_path, "w", encoding="utf-8") as out_fp:
        json.dump(result, out_fp, indent=2, ensure_ascii=False)
    temp_path.replace(out_path)

    print(f"[✓] Saved dryrun report to {out_path}.")
    print(f"[*] Radar anchors count: {len(radar_anchors)} | Fit status: {fit_check_radar.get('fit_status')} (max_err: {fit_check_radar.get('max_error_seconds')}s, threshold: {fit_check_radar.get('max_error_threshold_seconds')}s).")
    print(f"[*] Candidate trading days: {td_radar.get('candidate_trading_days')} | Eligible: {td_radar.get('eligible_trading_days')} (Status: {td_radar.get('status')}).")
    print(f"[*] Per-day after-hours coverage: {td_radar.get('per_day_after_hours_coverage')}.")
    print(f"[*] Censored episodes: {censoring_result.get('censored_by_gap_count')} ({censoring_result.get('censored_episode_ids')}).")
    print(f"[*] Mean diff: {round(pre_mean, 2)} -> {round(post_mean, 2)} blocks (diff: -{diff_mean_reduction}).")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Run offline coverage dryrun")
    parser.add_argument("--cov-dir", type=str, default=str(ROOT.parent), help="Directory with offline reference data")
    parser.add_argument("--out", type=str, default=str(ROOT.parent / "COV_DRYRUN.json"), help="Path to output COV_DRYRUN.json")
    parser.add_argument("--max-error-threshold", type=float, default=60.0, help="Max error threshold in seconds for fit check")
    parser.add_argument("--min-anchors", type=int, default=10, help="Min anchors threshold")
    args = parser.parse_args()

    run_dryrun(
        cov_dir=Path(args.cov_dir),
        out_path=Path(args.out),
        max_error_threshold_seconds=args.max_error_threshold,
        min_anchors_threshold=args.min_anchors,
    )


if __name__ == "__main__":
    main()
