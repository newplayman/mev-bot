#!/usr/bin/env python3
"""
F1 Throughput Profiler & Request Bottleneck Diagnostics (R13 Remediated)
Enforces Audit 13 Task R13-B & COMMON_RULES:
1. Dynamic topic loading strictly from config/topics.toml (no hardcoded topic literals).
2. Pure offline calculation of chain speed, intervals, window spans, and halving events.
3. No hardcoded judgment sentences or synthetic baseline figures (no 10.0, 4.0, 125, 75, STABLE_...).
4. Emits detailed per-request records to reports/audit8/F1_THROUGHPUT_REQUESTS.jsonl.
5. Emits empirical profile to reports/audit8/F1_THROUGHPUT_PROFILE.json with input manifests (path & sha256).
"""

import os
import sys
import json
import hashlib
import re
import argparse
from pathlib import Path
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Tuple

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TOPICS_PATH = ROOT / "config" / "topics.toml"
DEFAULT_PRIMARY_RAW_DIR = ROOT / "data" / "raw_capture"
DEFAULT_FALLBACK_RAW_DIR = Path("/home/u00/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1/data/raw_capture")
DEFAULT_REQUESTS_LOG = ROOT / "reports" / "audit8" / "F1_THROUGHPUT_REQUESTS.jsonl"
DEFAULT_PROFILE_OUTPUT = ROOT / "reports" / "audit8" / "F1_THROUGHPUT_PROFILE.json"
DEFAULT_LAG_MONITOR = ROOT / "reports" / "audit8" / "F1_HEAD_LAG_MONITOR.json"
DEFAULT_FALLBACK_LAG = Path("/home/u00/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1/reports/audit8/F1_HEAD_LAG_MONITOR.json")


def compute_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return "0x" + h.hexdigest()


def load_topics_config(topics_path: Path) -> Tuple[Dict[str, str], Dict[str, List[str]]]:
    """
    Loads config/topics.toml and maps each topic hash (lowercase) to its category.
    Returns:
      topic_to_category: { '0x...': 'swaps', ... }
      categories: { 'swaps': ['univ3_swap', ...], ... }
    """
    if not topics_path.exists():
        raise FileNotFoundError(f"Topics config not found at: {topics_path}")

    with open(topics_path, "rb") as f:
        data = tomllib.load(f)

    topic_to_category: Dict[str, str] = {}
    categories: Dict[str, List[str]] = {}

    for cat_name, entries in data.items():
        if not isinstance(entries, dict):
            continue
        categories[cat_name] = []
        for key_name, topic_hex in entries.items():
            if isinstance(topic_hex, str) and topic_hex.startswith("0x"):
                norm_hex = topic_hex.strip().lower()
                topic_to_category[norm_hex] = cat_name
                categories[cat_name].append(key_name)

    return topic_to_category, categories


def parse_block_span_from_summary(summary: Any) -> Optional[int]:
    """
    Extracts block span from params_summary.
    Examples:
      - [fromBlock=0x434e502, toBlock=0x434e572] -> 0x434e572 - 0x434e502 + 1
      - blocks: 70480581..70481080 (500) -> 500
    """
    if not summary:
        return None
    s = str(summary)

    # Check hex format: fromBlock=0x..., toBlock=0x...
    m_hex = re.findall(r"fromBlock=(0x[0-9a-fA-F]+),\s*toBlock=(0x[0-9a-fA-F]+)", s)
    if m_hex:
        try:
            start_b = int(m_hex[0][0], 16)
            end_b = int(m_hex[0][1], 16)
            if end_b >= start_b:
                return end_b - start_b + 1
        except Exception:
            pass

    # Check decimal range in parentheses: (500)
    m_paren = re.findall(r"\((\d+)\)", s)
    if m_paren:
        try:
            return int(m_paren[-1])
        except Exception:
            pass

    # Check range syntax: 70480581..70481080
    m_range = re.findall(r"(\d+)\.\.(\d+)", s)
    if m_range:
        try:
            b1 = int(m_range[0][0])
            b2 = int(m_range[0][1])
            if b2 >= b1:
                return b2 - b1 + 1
        except Exception:
            pass

    return None


def run_diagnostics(
    data_dir: Optional[Path] = None,
    topics_file: Optional[Path] = None,
    output_profile: Optional[Path] = None,
    output_requests: Optional[Path] = None,
    lag_file: Optional[Path] = None,
) -> Dict[str, Any]:
    topics_p = topics_file or DEFAULT_TOPICS_PATH
    out_prof = output_profile or DEFAULT_PROFILE_OUTPUT
    out_reqs = output_requests or DEFAULT_REQUESTS_LOG

    # Resolve data dir
    if data_dir and data_dir.exists():
        raw_capture_dir = data_dir
    elif DEFAULT_PRIMARY_RAW_DIR.exists():
        raw_capture_dir = DEFAULT_PRIMARY_RAW_DIR
    elif DEFAULT_FALLBACK_RAW_DIR.exists():
        raw_capture_dir = DEFAULT_FALLBACK_RAW_DIR
    else:
        raw_capture_dir = DEFAULT_PRIMARY_RAW_DIR

    print(f"[*] Loading topic configurations from: {topics_p}")
    topic_to_category, categories_map = load_topics_config(topics_p)
    print(f"[*] Loaded {len(topic_to_category)} topic signatures across {list(categories_map.keys())}")

    # Discover target runs
    # Default to scanning w0013 and w0014 representing the live capture phase, or all available overnight runs
    target_runs = ["overnight-w0013", "overnight-w0014"]
    segment_files: List[Path] = []
    for r in target_runs:
        r_dir = raw_capture_dir / r
        if r_dir.exists():
            segment_files.extend(sorted(r_dir.glob("segment_*.jsonl")))

    if not segment_files and raw_capture_dir.exists():
        segment_files = sorted(raw_capture_dir.glob("overnight-*/segment_*.jsonl"))

    print(f"[*] Found {len(segment_files)} capture segment files in {raw_capture_dir}")

    input_manifest: List[Dict[str, Any]] = []
    for fpath in segment_files:
        sha = compute_sha256(fpath)
        sz = fpath.stat().st_size
        input_manifest.append({
            "path": str(fpath),
            "file_name": fpath.name,
            "run_id": fpath.parent.name,
            "size_bytes": sz,
            "sha256": sha
        })

    # Prepare request detail sink
    out_reqs.parent.mkdir(parents=True, exist_ok=True)
    reqs_sink = open(out_reqs, "w", encoding="utf-8")

    total_records = 0
    total_bytes = 0
    method_counts: Dict[str, int] = {}
    http_status_counts: Dict[str, int] = {}

    topic_bytes: Dict[str, int] = {cat: 0 for cat in categories_map.keys()}
    topic_bytes["other_topics"] = 0

    response_bytes_list: List[int] = []
    log_spans: List[int] = []
    logs_counts_list: List[int] = []
    observed_blocks: List[int] = []

    # Measurement data structures
    block_number_samples: List[Tuple[datetime, int]] = []
    all_request_timestamps: List[datetime] = []
    get_logs_spans: List[int] = []

    first_record_utc: Optional[str] = None
    last_record_utc: Optional[str] = None

    for fpath in segment_files:
        run_name = fpath.parent.name
        seg_name = fpath.name
        f_size = fpath.stat().st_size
        total_bytes += f_size

        with open(fpath, "r", encoding="utf-8") as sf:
            for line in sf:
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue

                total_records += 1
                ts_str = rec.get("received_utc")
                if not first_record_utc:
                    first_record_utc = ts_str
                last_record_utc = ts_str

                method = rec.get("method") or rec.get("payload_type") or "unknown"
                method_counts[method] = method_counts.get(method, 0) + 1

                http_st = rec.get("http_status")
                st_key = str(http_st) if http_st is not None else "unknown"
                http_status_counts[st_key] = http_status_counts.get(st_key, 0) + 1

                req_id = rec.get("request_id")
                b_len = rec.get("byte_length", 0)
                err_code = rec.get("error_code")
                summary = rec.get("params_summary")

                # Parse span
                b_span = parse_block_span_from_summary(summary)

                # Write per-request detail line
                req_detail = {
                    "run_id": run_name,
                    "segment": seg_name,
                    "request_id": req_id,
                    "method": method,
                    "block_span": b_span,
                    "byte_length": b_len,
                    "received_utc": ts_str,
                    "http_status": http_st,
                    "error_code": err_code,
                }
                reqs_sink.write(json.dumps(req_detail) + "\n")

                # Parse timestamps for interval calculation
                if ts_str:
                    try:
                        clean_ts = ts_str.replace("Z", "+00:00")
                        dt = datetime.fromisoformat(clean_ts)
                        all_request_timestamps.append(dt)
                    except Exception:
                        pass

                # Parse method specifics
                if method == "eth_blockNumber":
                    res_val = rec.get("payload_json", {}).get("result")
                    if isinstance(res_val, str) and res_val.startswith("0x") and ts_str:
                        try:
                            bn = int(res_val, 16)
                            clean_ts = ts_str.replace("Z", "+00:00")
                            dt = datetime.fromisoformat(clean_ts)
                            block_number_samples.append((dt, bn))
                        except Exception:
                            pass

                elif method == "eth_getLogs":
                    response_bytes_list.append(b_len)
                    if b_span is not None:
                        get_logs_spans.append(b_span)
                        log_spans.append(b_span)

                    res_obj = rec.get("payload_json", {})
                    logs_list = res_obj.get("result", [])
                    if isinstance(logs_list, list):
                        logs_counts_list.append(len(logs_list))
                        for log in logs_list:
                            raw_len = len(json.dumps(log))
                            topics = [t.lower() for t in log.get("topics", []) if isinstance(t, str)]
                            if not topics:
                                topic_bytes["other_topics"] += raw_len
                                continue

                            topic0 = topics[0]
                            cat = topic_to_category.get(topic0)
                            if cat and cat in topic_bytes:
                                topic_bytes[cat] += raw_len
                            else:
                                topic_bytes["other_topics"] += raw_len

                            b_hex = log.get("blockNumber")
                            if b_hex and isinstance(b_hex, str):
                                try:
                                    observed_blocks.append(int(b_hex, 16))
                                except Exception:
                                    pass

    reqs_sink.close()
    print(f"[+] Written {total_records} request records to: {out_reqs}")

    # 1. Chain speed calculation from adjacent eth_blockNumber measurements
    chain_speed_bps: Optional[float] = None
    chain_speed_details: Dict[str, Any] = {}
    if len(block_number_samples) >= 2:
        speed_samples: List[float] = []
        for i in range(1, len(block_number_samples)):
            dt_prev, bn_prev = block_number_samples[i - 1]
            dt_curr, bn_curr = block_number_samples[i]
            time_diff = (dt_curr - dt_prev).total_seconds()
            block_diff = bn_curr - bn_prev
            if time_diff > 0 and block_diff >= 0:
                speed_samples.append(block_diff / time_diff)

        if speed_samples:
            speed_samples.sort()
            chain_speed_bps = round(sum(speed_samples) / len(speed_samples), 4)
            n_sp = len(speed_samples)
            chain_speed_details = {
                "sample_count": n_sp,
                "mean_bps": chain_speed_bps,
                "min_bps": round(min(speed_samples), 4),
                "p50_bps": round(speed_samples[int(0.50 * n_sp)], 4),
                "max_bps": round(max(speed_samples), 4),
            }
        else:
            chain_speed_details = {"reason": "Non-positive time intervals between blockNumber calls"}
    else:
        chain_speed_details = {"reason": "Fewer than 2 eth_blockNumber samples found in segments"}

    # 2. Request intervals calculation from adjacent request timestamps
    request_interval_details: Dict[str, Any] = {}
    if len(all_request_timestamps) >= 2:
        intervals: List[float] = []
        for i in range(1, len(all_request_timestamps)):
            diff = (all_request_timestamps[i] - all_request_timestamps[i - 1]).total_seconds()
            if diff >= 0:
                intervals.append(diff)
        if intervals:
            intervals.sort()
            n_int = len(intervals)
            request_interval_details = {
                "sample_count": n_int,
                "min_seconds": round(min(intervals), 4),
                "p50_seconds": round(intervals[int(0.50 * n_int)], 4),
                "p95_seconds": round(intervals[int(0.95 * n_int)], 4),
                "max_seconds": round(max(intervals), 4),
                "mean_seconds": round(sum(intervals) / n_int, 4),
            }
        else:
            request_interval_details = {"reason": "No valid non-negative intervals computed"}
    else:
        request_interval_details = {"reason": "Fewer than 2 timestamped records found"}

    # 3. Adaptive halving events detection
    # A halving occurs when span drops by 50% or more compared to immediate prior span
    halving_events = 0
    halving_transitions: List[Dict[str, Any]] = []
    for i in range(1, len(get_logs_spans)):
        prev_s = get_logs_spans[i - 1]
        curr_s = get_logs_spans[i]
        if prev_s >= 200 and curr_s <= (prev_s // 2):
            halving_events += 1
            halving_transitions.append({
                "from_span": prev_s,
                "to_span": curr_s,
                "ratio": round(curr_s / prev_s, 3),
            })

    # Topic bytes percentages
    total_topic_bytes = sum(topic_bytes.values())
    topic_percentages: Dict[str, float] = {}
    for cat, b in topic_bytes.items():
        topic_percentages[cat] = round((b / max(1, total_topic_bytes)) * 100.0, 3)

    # Block span stats
    observed_blocks.sort()
    start_block = observed_blocks[0] if observed_blocks else None
    end_block = observed_blocks[-1] if observed_blocks else None
    block_coverage = (end_block - start_block + 1) if (start_block and end_block) else None

    # Response bytes stats
    avg_resp_kb = (sum(response_bytes_list) / max(1, len(response_bytes_list))) / 1024.0 if response_bytes_list else None
    max_resp_mb = (max(response_bytes_list) / (1024.0 * 1024.0)) if response_bytes_list else None
    avg_logs = (sum(logs_counts_list) / max(1, len(logs_counts_list))) if logs_counts_list else None

    # Load head lag monitor empirical summary if available
    lag_summary: Dict[str, Any] = {}
    resolved_lag = lag_file if (lag_file and lag_file.exists()) else (
        DEFAULT_LAG_MONITOR if DEFAULT_LAG_MONITOR.exists() else (
            DEFAULT_FALLBACK_LAG if DEFAULT_FALLBACK_LAG.exists() else None
        )
    )
    if resolved_lag and resolved_lag.exists():
        try:
            with open(resolved_lag, "r", encoding="utf-8") as lf:
                lag_raw = json.load(lf)
                ts_data = lag_raw.get("time_series", [])
                valid_lags = [x["lag_blocks"] for x in ts_data if x.get("lag_blocks") is not None]
                if valid_lags:
                    valid_lags.sort()
                    n_l = len(valid_lags)
                    lag_summary = {
                        "source_file": str(resolved_lag),
                        "sha256": compute_sha256(resolved_lag),
                        "sample_count": n_l,
                        "min_lag_blocks": min(valid_lags),
                        "p50_lag_blocks": valid_lags[int(0.50 * n_l)],
                        "p95_lag_blocks": valid_lags[int(0.95 * n_l)],
                        "max_lag_blocks": max(valid_lags),
                    }
        except Exception as e:
            lag_summary = {"error": str(e)}

    # Construct Profile strictly WITHOUT hardcoded judgments or synthetic claims
    profile_data: Dict[str, Any] = {
        "schema_version": "ats-throughput-profile/2.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "input_manifest": input_manifest,
        "topics_manifest": {
            "source_file": str(topics_p),
            "sha256": compute_sha256(topics_p),
            "categories_loaded": {cat: len(keys) for cat, keys in categories_map.items()}
        },
        "per_request_profile": {
            "total_records_analyzed": total_records,
            "total_payload_bytes": total_bytes,
            "calls_by_method": method_counts,
            "http_status_codes": http_status_counts,
            "requests_log_file": str(out_reqs),
            "block_window_sizing": {
                "observed_spans_count": len(get_logs_spans),
                "min_span_blocks": min(get_logs_spans) if get_logs_spans else None,
                "mean_span_blocks": round(sum(get_logs_spans) / len(get_logs_spans), 2) if get_logs_spans else None,
                "max_span_blocks": max(get_logs_spans) if get_logs_spans else None,
                "adaptive_halving_events_count": halving_events,
                "adaptive_halving_transitions": halving_transitions,
            },
            "payload_metrics": {
                "average_response_kb": round(avg_resp_kb, 2) if avg_resp_kb is not None else None,
                "max_response_mb": round(max_resp_mb, 4) if max_resp_mb is not None else None,
                "average_logs_per_request": round(avg_logs, 2) if avg_logs is not None else None,
            },
        },
        "topic_byte_distribution": {
            "bytes_by_category": topic_bytes,
            "percentage_by_category": topic_percentages,
            "total_attributed_bytes": total_topic_bytes,
        },
        "measured_network_metrics": {
            "chain_generation_rate_bps": chain_speed_details,
            "request_intervals_seconds": request_interval_details,
            "block_range_observed": {
                "start_block": start_block,
                "end_block": end_block,
                "block_coverage": block_coverage,
            },
        },
        "observed_head_lag_metrics": lag_summary if lag_summary else None,
    }

    out_prof.parent.mkdir(parents=True, exist_ok=True)
    with open(out_prof, "w", encoding="utf-8") as f:
        json.dump(profile_data, f, indent=2)

    print(f"\n[+] Empirical F1 Throughput Profile written to: {out_prof}")
    print(f"    - Records: {total_records} across {len(segment_files)} segments")
    print(f"    - Chain Speed (bps): {chain_speed_bps} (samples={chain_speed_details.get('sample_count', 0)})")
    print(f"    - Interval p50: {request_interval_details.get('p50_seconds')}s, p95: {request_interval_details.get('p95_seconds')}s")
    print(f"    - Adaptive Halvings Observed: {halving_events}")
    print(f"    - Swaps Bytes: {topic_percentages.get('swaps', 0)}%, Liquidity: {topic_percentages.get('liquidity', 0)}%")
    return profile_data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Empirical F1 Throughput Profiler")
    parser.add_argument("--data-dir", type=Path, default=None, help="Path to raw capture data directory")
    parser.add_argument("--topics", type=Path, default=None, help="Path to config/topics.toml")
    parser.add_argument("--output-profile", type=Path, default=None, help="Output path for profile JSON")
    parser.add_argument("--output-requests", type=Path, default=None, help="Output path for requests jsonl")
    parser.add_argument("--lag-file", type=Path, default=None, help="Path to F1_HEAD_LAG_MONITOR.json")
    args = parser.parse_args()

    run_diagnostics(
        data_dir=args.data_dir,
        topics_file=args.topics,
        output_profile=args.output_profile,
        output_requests=args.output_requests,
        lag_file=args.lag_file,
    )
