#!/usr/bin/env python3
"""
Diagnostic script for ND-F Publish Age & Freshness vs Prequote Freshness.
Processes seg1 and seg2 streaming, matching exact denominators of 2026-10-13 as-of 13:44:20.011235Z.
Zero external calls, read-only offline, memory footprint < 300MB.
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import sys

def parse_iso(ts_str):
    if not ts_str or not isinstance(ts_str, str):
        return None
    s = ts_str.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s)
    except Exception:
        return None

def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def quantile(sorted_arr, q):
    if not sorted_arr:
        return None
    if len(sorted_arr) == 1:
        return sorted_arr[0]
    idx = (len(sorted_arr) - 1) * q
    low = int(math.floor(idx))
    high = int(math.ceil(idx))
    if low == high:
        return sorted_arr[low]
    weight = idx - low
    return sorted_arr[low] * (1.0 - weight) + sorted_arr[high] * weight

def calc_dist(arr):
    if not arr:
        return {
            "count": 0, "min": None, "median": None, "p95": None, "max": None
        }
    s = sorted(arr)
    return {
        "count": len(s),
        "min": float(s[0]),
        "median": float(quantile(s, 0.5)),
        "p95": float(quantile(s, 0.95)),
        "max": float(s[-1]),
    }

def run_diagnostic(seg1_path, seg2_path, cutoff_str="2026-10-13T13:44:20.011235Z", target_date="2026-10-13", threshold_ms=2000.0):
    cutoff_dt = parse_iso(cutoff_str) if cutoff_str else None

    # Verification of input files
    seg1_size = os.path.getsize(seg1_path)
    seg1_sha = sha256_file(seg1_path)
    seg2_size = os.path.getsize(seg2_path)
    seg2_sha = sha256_file(seg2_path)

    # Counters matching old pipeline
    counts = {
        "lines_total": 0,
        "malformed_lines": 0,
        "date_filtered_out": 0,
        "cutoff_filtered_out": 0,
        "records_in_window": 0,
        "duplicate_records": 0,
        "error_records": 0,
        "missing_quote_records": 0,
        "measured_records": 0,
        "markets_total": 0,
        "markets_valid_numeric_net_bps": 0,
    }

    seen_keys = set()

    # Diagnostic arrays / metrics
    prequote_ages_all = []
    capture_ages = []
    publish_ages = []
    block_to_row_delays = []

    # Collector prequote freshness (based on collector's boolean stale flag)
    collector_prequote_fresh_count = 0
    collector_prequote_stale_count = 0

    # Numeric prequote freshness (based on age_ms <= threshold_ms, unknown if missing/invalid/negative skew)
    numeric_prequote_fresh_count = 0
    numeric_prequote_stale_count = 0
    numeric_prequote_unknown_count = 0

    capture_fresh_count = 0
    capture_stale_count = 0
    capture_unknown_count = 0

    publish_fresh_count = 0
    publish_stale_count = 0
    publish_unknown_count = 0

    block_delay_valid_count = 0
    block_delay_unknown_count = 0

    # Net positive candidate tracking
    # Each market net>0 is 1 event (multiple size edges in same poll do NOT count as multiple events)
    all_positive_events = []
    prequote_fresh_positive_events = []
    capture_fresh_positive_events = []
    publish_fresh_positive_events = []

    # Detailed market objects for oldest analysis
    all_market_samples = []

    target_block_sample = None

    for seg_idx, file_path in enumerate([seg1_path, seg2_path], start=1):
        with open(file_path, "rb") as f:
            for raw_line in f:
                counts["lines_total"] += 1
                line_str = raw_line.decode("utf-8", errors="replace").strip()
                if not line_str:
                    continue
                try:
                    d = json.loads(line_str)
                except Exception:
                    counts["malformed_lines"] += 1
                    continue

                utc_str = d.get("utc", "")
                if target_date and not utc_str.startswith(target_date):
                    counts["date_filtered_out"] += 1
                    continue

                rec_dt = parse_iso(utc_str)
                if cutoff_dt and rec_dt and rec_dt > cutoff_dt:
                    counts["cutoff_filtered_out"] += 1
                    continue

                counts["records_in_window"] += 1

                dedup_key = (utc_str, d.get("start_utc"), d.get("block"), d.get("status"))
                if dedup_key in seen_keys:
                    counts["duplicate_records"] += 1
                    continue
                seen_keys.add(dedup_key)

                if d.get("status") == "ERROR":
                    counts["error_records"] += 1
                    continue

                markets = d.get("markets")
                if not isinstance(markets, list) or len(markets) == 0:
                    counts["missing_quote_records"] += 1
                    continue

                counts["measured_records"] += 1
                blk = d.get("block")

                # row.block_timestamp_utc to row.utc delay
                delay_ms = None
                block_ts_str = d.get("block_timestamp_utc")
                blk_dt = parse_iso(block_ts_str) if block_ts_str else None
                if rec_dt and blk_dt:
                    delay_ms = (rec_dt.timestamp() - blk_dt.timestamp()) * 1000.0
                    if delay_ms < -0.01: # severe negative clock skew
                        block_delay_unknown_count += 1
                    else:
                        block_to_row_delays.append(delay_ms)
                        block_delay_valid_count += 1
                else:
                    block_delay_unknown_count += 1

                for m in markets:
                    counts["markets_total"] += 1
                    pq = m.get("pool_quote") or {}
                    pq_st = str(pq.get("status") or "MISSING")
                    quotes_list = pq.get("quotes") if isinstance(pq.get("quotes"), list) else []

                    nb = m.get("net_bps")
                    is_valid_numeric = (
                        isinstance(nb, (int, float))
                        and not isinstance(nb, bool)
                        and math.isfinite(nb)
                        and pq_st == "MEASURED"
                        and len(quotes_list) > 0
                    )
                    if not is_valid_numeric:
                        continue

                    counts["markets_valid_numeric_net_bps"] += 1
                    nb_val = float(nb)

                    # 1. Prequote Age (existing collector stale boolean flag and raw age_ms)
                    collector_stale = bool(m.get("stale", False))
                    if not collector_stale:
                        collector_prequote_fresh_count += 1
                    else:
                        collector_prequote_stale_count += 1

                    pq_age = m.get("age_ms")
                    if isinstance(pq_age, (int, float)) and math.isfinite(pq_age):
                        pq_age_val = float(pq_age)
                        prequote_ages_all.append(pq_age_val)
                        if pq_age_val >= 0.0:
                            if pq_age_val <= threshold_ms:
                                numeric_prequote_fresh_count += 1
                            else:
                                numeric_prequote_stale_count += 1
                        else:
                            # negative skew treated as unknown in strict numeric age evaluation
                            numeric_prequote_unknown_count += 1
                    else:
                        numeric_prequote_unknown_count += 1
                        pq_age_val = None

                    # 2. Capture Age (Core response_time_ms to market.capture_utc)
                    resp_ms = m.get("response_time_ms")
                    cap_str = m.get("capture_utc")
                    cap_dt = parse_iso(cap_str) if cap_str else None

                    if (
                        isinstance(resp_ms, (int, float))
                        and math.isfinite(resp_ms)
                        and cap_dt is not None
                    ):
                        cap_sec = cap_dt.timestamp()
                        resp_sec = float(resp_ms) / 1000.0
                        cap_age_ms = (cap_sec - resp_sec) * 1000.0
                        if cap_age_ms < -0.01: # excessive clock skew
                            capture_unknown_count += 1
                            is_cap_fresh = None
                            cap_age_val = None
                        else:
                            capture_ages.append(cap_age_ms)
                            cap_age_val = cap_age_ms
                            if cap_age_ms <= threshold_ms:
                                capture_fresh_count += 1
                                is_cap_fresh = True
                            else:
                                capture_stale_count += 1
                                is_cap_fresh = False
                    else:
                        capture_unknown_count += 1
                        is_cap_fresh = None
                        cap_age_val = None

                    # 3. Record Publish Age (Core response_time_ms to row.utc)
                    if (
                        isinstance(resp_ms, (int, float))
                        and math.isfinite(resp_ms)
                        and rec_dt is not None
                    ):
                        rec_sec = rec_dt.timestamp()
                        resp_sec = float(resp_ms) / 1000.0
                        pub_age_ms = (rec_sec - resp_sec) * 1000.0
                        if pub_age_ms < -0.01:
                            publish_unknown_count += 1
                            is_pub_fresh = None
                            pub_age_val = None
                        else:
                            publish_ages.append(pub_age_ms)
                            pub_age_val = pub_age_ms
                            if pub_age_ms <= threshold_ms:
                                publish_fresh_count += 1
                                is_pub_fresh = True
                            else:
                                publish_stale_count += 1
                                is_pub_fresh = False
                    else:
                        publish_unknown_count += 1
                        is_pub_fresh = None
                        pub_age_val = None

                    m_info = {
                        "block": blk,
                        "utc": utc_str,
                        "capture_utc": cap_str,
                        "response_time_ms": resp_ms,
                        "net_bps": nb_val,
                        "collector_stale": collector_stale,
                        "prequote_age_ms": pq_age_val,
                        "capture_age_ms": cap_age_val,
                        "publish_age_ms": pub_age_val,
                        "prequote_fresh": not collector_stale,
                        "capture_fresh": is_cap_fresh,
                        "publish_fresh": is_pub_fresh,
                    }
                    all_market_samples.append(m_info)

                    if blk == 48435936:
                        target_block_sample = {
                            "block": blk,
                            "utc": utc_str,
                            "block_timestamp_utc": block_ts_str,
                            "capture_utc": cap_str,
                            "response_time_ms": resp_ms,
                            "net_bps": nb_val,
                            "raw_collector_stale": m.get("stale"),
                            "prequote_age_ms": pq_age,
                            "capture_age_ms": cap_age_val,
                            "capture_age_s": cap_age_val / 1000.0 if cap_age_val is not None else None,
                            "publish_age_ms": pub_age_val,
                            "publish_age_s": pub_age_val / 1000.0 if pub_age_val is not None else None,
                            "block_to_row_delay_ms": delay_ms if 'delay_ms' in locals() else None,
                            "block_to_row_delay_s": (delay_ms / 1000.0) if delay_ms is not None else None,
                        }

                    # Check net positive (>0)
                    if nb_val > 0:
                        all_positive_events.append(m_info)
                        if not collector_stale:
                            prequote_fresh_positive_events.append(m_info)
                        if is_cap_fresh is True:
                            capture_fresh_positive_events.append(m_info)
                        if is_pub_fresh is True:
                            publish_fresh_positive_events.append(m_info)

    # Sort to find oldest 3 by record publish age
    valid_pub_markets = [m for m in all_market_samples if m["publish_age_ms"] is not None]
    valid_pub_markets.sort(key=lambda x: x["publish_age_ms"], reverse=True)
    top_3_oldest_publish = valid_pub_markets[:3]

    valid_denom = counts["markets_valid_numeric_net_bps"]

    results = {
        "diagnostic_schema": "NDF_PUBLISH_AGE_DIAGNOSTIC_V1",
        "created_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "input_files": {
            "seg1": {
                "path": seg1_path,
                "size_bytes": seg1_size,
                "sha256": seg1_sha,
            },
            "seg2": {
                "path": seg2_path,
                "size_bytes": seg2_size,
                "sha256": seg2_sha,
            }
        },
        "parameters": {
            "target_date": target_date,
            "as_of_cutoff_utc": cutoff_str,
            "threshold_ms": threshold_ms,
            "threshold_source": "existing collector freshness threshold (CONFIG_F2.json quote_stale_ms=2000), offline diagnostic reference only"
        },
        "counts_and_denominators": counts,
        "alignment_check": {
            "expected_numeric_markets": 3642,
            "actual_numeric_markets": valid_denom,
            "numeric_match": (valid_denom == 3642),
            "expected_prequote_fresh_markets": 3637,
            "actual_prequote_fresh_markets": collector_prequote_fresh_count,
            "prequote_fresh_match": (collector_prequote_fresh_count == 3637),
        },
        "age_distributions_ms": {
            "prequote_age": calc_dist(prequote_ages_all),
            "capture_age": calc_dist(capture_ages),
            "publish_age": calc_dist(publish_ages),
            "block_to_row_delay": calc_dist(block_to_row_delays),
        },
        "freshness_classification": {
            "collector_prequote": {
                "fresh_count": collector_prequote_fresh_count,
                "stale_count": collector_prequote_stale_count,
                "unknown_count": 0,
                "fresh_ratio_over_valid": (collector_prequote_fresh_count / valid_denom) if valid_denom else None,
                "stale_ratio_over_valid": (collector_prequote_stale_count / valid_denom) if valid_denom else None,
            },
            "numeric_prequote_breakdown": {
                "fresh_count": numeric_prequote_fresh_count,
                "stale_count": numeric_prequote_stale_count,
                "unknown_count": numeric_prequote_unknown_count,
                "note": "Negative raw prequote age_ms records are UNKNOWN in numeric evaluation; cause unproven, collector flag remains separately counted"
            },
            "capture": {
                "fresh_count": capture_fresh_count,
                "stale_count": capture_stale_count,
                "unknown_count": capture_unknown_count,
                "fresh_ratio_over_valid": (capture_fresh_count / valid_denom) if valid_denom else None,
                "stale_ratio_over_valid": (capture_stale_count / valid_denom) if valid_denom else None,
            },
            "record_publish": {
                "fresh_count": publish_fresh_count,
                "stale_count": publish_stale_count,
                "unknown_count": publish_unknown_count,
                "fresh_ratio_over_valid": (publish_fresh_count / valid_denom) if valid_denom else None,
                "stale_ratio_over_valid": (publish_stale_count / valid_denom) if valid_denom else None,
            }
        },
        "positive_events_summary": {
            "total_positive_events": len(all_positive_events),
            "raw_nominal_positive_net_bps": max((x["net_bps"] for x in all_positive_events), default=None),
            "prequote_fresh_positive_count": len(prequote_fresh_positive_events),
            "capture_fresh_positive_count": len(capture_fresh_positive_events),
            "record_publish_fresh_positive_count": len(publish_fresh_positive_events),
            "interpretation_caveat": (
                "Publish-age freshness diagnostic evaluates whether underlying market information was fresh "
                "at the time of record publication. It does NOT imply execution fillability, realizable profit, "
                "causal falsification of route feasibility, nor grounds for strategy termination. "
                "Wire-pinning / raw payload pin remains UNKNOWN as concluded in prior audit."
            )
        },
        "oldest_3_publish_age_examples": top_3_oldest_publish,
        "target_block_48435936": target_block_sample,
    }
    return results

def main():
    parser = argparse.ArgumentParser(description="ND-F Publish Age Diagnostic")
    parser.add_argument("--seg1", default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nd/F_20261012T121754Z/samples.jsonl")
    parser.add_argument("--seg2", default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nd/health_20261013T1345Z/seg2_samples_initial_stat_prefix.jsonl")
    parser.add_argument("--cutoff", default="2026-10-13T13:44:20.011235Z")
    parser.add_argument("--date", default="2026-10-13")
    parser.add_argument("--threshold-ms", type=float, default=2000.0)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    res = run_diagnostic(args.seg1, args.seg2, args.cutoff, args.date, args.threshold_ms)

    out_json = json.dumps(res, indent=2)
    if args.out:
        with open(args.out, "w") as f:
            f.write(out_json)
        print(f"Diagnostic results saved to {args.out}")
    else:
        print(out_json)

    # Validate alignment
    if not res["alignment_check"]["numeric_match"]:
        sys.stderr.write(f"FAIL: Numeric markets denominator mismatch ({res['alignment_check']['actual_numeric_markets']} != 3642)\n")
        sys.exit(1)
    if not res["alignment_check"]["prequote_fresh_match"]:
        sys.stderr.write(f"FAIL: Prequote fresh denominator mismatch ({res['alignment_check']['actual_prequote_fresh_markets']} != 3637)\n")
        sys.exit(1)

    print("ALL CHECKS PASSED.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
