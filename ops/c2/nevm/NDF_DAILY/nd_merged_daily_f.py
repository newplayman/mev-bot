#!/usr/bin/env python3
"""
Standalone streaming merged-daily analyzer for ND-F samples (seg1 + seg2).
Supports local seg1/seg2 paths, date filter (default 2026-10-13), and as-of snapshot cutoff.
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import statistics as st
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


def compute_file_meta(path):
    if not path or not os.path.exists(path):
        return {"path": path, "status": "MISSING_OR_UNKNOWN"}
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            size += len(chunk)
            h.update(chunk)
    st_info = os.stat(path)
    mtime_utc = datetime.datetime.fromtimestamp(st_info.st_mtime, tz=datetime.timezone.utc).isoformat()
    return {
        "path": path,
        "status": "AVAILABLE",
        "size_bytes": size,
        "sha256": h.hexdigest(),
        "mtime_epoch": int(st_info.st_mtime),
        "mtime_utc": mtime_utc,
    }


def quantile(sorted_vals, q):
    if not sorted_vals:
        return None
    idx = min(max(int(q * len(sorted_vals)), 0), len(sorted_vals) - 1)
    return sorted_vals[idx]


def calc_dist(vals):
    if not vals:
        return {
            "count": 0,
            "min": None,
            "p01": None,
            "p05": None,
            "p25": None,
            "median": None,
            "mean": None,
            "p75": None,
            "p95": None,
            "p99": None,
            "max": None,
        }
    s = sorted(vals)
    return {
        "count": len(s),
        "min": s[0],
        "p01": quantile(s, 0.01),
        "p05": quantile(s, 0.05),
        "p25": quantile(s, 0.25),
        "median": st.median(s),
        "mean": st.mean(s),
        "p75": quantile(s, 0.75),
        "p95": quantile(s, 0.95),
        "p99": quantile(s, 0.99),
        "max": s[-1],
    }


def init_counters():
    return {
        "lines_total": 0,
        "malformed_lines": 0,
        "partial_trailing_lines": 0,
        "date_filtered_out": 0,
        "cutoff_filtered_out": 0,
        "records_in_window": 0,
        "duplicate_records": 0,
        "pre_f_excluded_records": 0,
        "error_records": 0,
        "missing_quote_records": 0,
        "measured_records": 0,
        "markets_total": 0,
        "markets_valid_numeric_net_bps": 0,
        "markets_invalid_or_missing_net_bps": 0,
        "markets_stale_true": 0,
        "markets_fresh_valid": 0,
        "markets_positive_net_bps": 0,
        "markets_positive_fresh_net_bps": 0,
        "max_positive_run": 0,
        "max_positive_run_fresh": 0,
        "edges_total": 0,
        "edges_valid_numeric_net_bps": 0,
        "edges_positive_net_bps": 0,
        "edges_positive_gross_bps": 0,
        "first_utc": None,
        "first_start_utc": None,
        "last_utc": None,
        "last_start_utc": None,
        "last_measured_utc": None,
        "first_block": None,
        "last_block": None,
    }


def main():
    ap = argparse.ArgumentParser(description="ND-F streaming merged daily snapshot analyzer")
    ap.add_argument("--seg1", required=True, help="Path to segment 1 samples.jsonl")
    ap.add_argument("--seg2", required=False, default=None, help="Path to segment 2 snapshot jsonl")
    ap.add_argument("--date", default="2026-10-13", help="Target UTC date prefix (YYYY-MM-DD)")
    ap.add_argument("--as-of", default="2026-10-13T07:00:00Z", help="As-of UTC cutoff ISO timestamp")
    ap.add_argument("--out-json", default=None, help="Output SUMMARY.json path")
    args = ap.parse_args()

    cutoff_dt = parse_iso(args.as_of) if args.as_of else None

    seg1_meta = compute_file_meta(args.seg1)
    seg2_meta = compute_file_meta(args.seg2) if args.seg2 else {"path": None, "status": "UNKNOWN"}

    seg_stats = {
        "seg1": init_counters(),
        "seg2": init_counters() if seg2_meta["status"] == "AVAILABLE" else "UNKNOWN",
        "merged": init_counters(),
    }

    seen_keys = set()
    net_bps_all = []
    net_bps_fresh = []
    net_bps_seg = {"seg1": [], "seg2": []}
    edge_net_bps_all = []
    edge_gross_bps_all = []

    provenance_counts = {
        "net_bps_reason": {},
        "quote_provenance": {},
        "venue": {},
        "pool": {},
        "core_market": {},
        "pool_quote_status": {},
    }

    positive_net_examples = []
    positive_gross_examples = []
    top_net_candidates = []  # keep top 3 closest to positive

    current_run = 0
    current_run_fresh = 0

    segments_to_process = [("seg1", args.seg1)]
    if seg2_meta["status"] == "AVAILABLE":
        segments_to_process.append(("seg2", args.seg2))

    for seg_name, seg_path in segments_to_process:
        # Reset positive runs across segment boundary/gap
        current_run = 0
        current_run_fresh = 0
        sc = seg_stats[seg_name]
        mc = seg_stats["merged"]

        with open(seg_path, "rb") as f:
            for raw_line in f:
                sc["lines_total"] += 1
                mc["lines_total"] += 1

                line_str = raw_line.decode("utf-8", errors="replace").strip()
                if not line_str:
                    continue

                try:
                    d = json.loads(line_str)
                except Exception:
                    sc["malformed_lines"] += 1
                    mc["malformed_lines"] += 1
                    if not raw_line.endswith(b"\n"):
                        sc["partial_trailing_lines"] += 1
                        mc["partial_trailing_lines"] += 1
                    current_run = 0
                    current_run_fresh = 0
                    continue

                utc_str = d.get("utc", "")
                start_utc_str = d.get("start_utc", "")

                if args.date and not utc_str.startswith(args.date):
                    sc["date_filtered_out"] += 1
                    mc["date_filtered_out"] += 1
                    continue

                rec_dt = parse_iso(utc_str)
                if cutoff_dt and rec_dt and rec_dt > cutoff_dt:
                    sc["cutoff_filtered_out"] += 1
                    mc["cutoff_filtered_out"] += 1
                    continue

                # In-window record
                sc["records_in_window"] += 1
                mc["records_in_window"] += 1

                for target_c in (sc, mc):
                    if target_c["first_utc"] is None or utc_str < target_c["first_utc"]:
                        target_c["first_utc"] = utc_str
                        target_c["first_start_utc"] = start_utc_str
                    if target_c["last_utc"] is None or utc_str > target_c["last_utc"]:
                        target_c["last_utc"] = utc_str
                        target_c["last_start_utc"] = start_utc_str

                # Deduplication check
                dedup_key = (utc_str, d.get("start_utc"), d.get("block"), d.get("status"))
                if dedup_key in seen_keys:
                    sc["duplicate_records"] += 1
                    mc["duplicate_records"] += 1
                    current_run = 0
                    current_run_fresh = 0
                    continue
                seen_keys.add(dedup_key)

                # Pre-F schema check: must be either status=='ERROR' or have F-schema 'markets' list
                if d.get("status") == "ERROR":
                    sc["error_records"] += 1
                    mc["error_records"] += 1
                    current_run = 0
                    current_run_fresh = 0
                    continue

                markets = d.get("markets")
                if not isinstance(markets, list) or len(markets) == 0:
                    if "pool_quotes" not in d and "markets" not in d:
                        sc["pre_f_excluded_records"] += 1
                        mc["pre_f_excluded_records"] += 1
                    else:
                        sc["missing_quote_records"] += 1
                        mc["missing_quote_records"] += 1
                    current_run = 0
                    current_run_fresh = 0
                    continue

                sc["measured_records"] += 1
                mc["measured_records"] += 1
                blk = d.get("block")
                for target_c in (sc, mc):
                    target_c["last_measured_utc"] = utc_str
                    if isinstance(blk, int):
                        if target_c["first_block"] is None or blk < target_c["first_block"]:
                            target_c["first_block"] = blk
                        if target_c["last_block"] is None or blk > target_c["last_block"]:
                            target_c["last_block"] = blk

                for m in markets:
                    sc["markets_total"] += 1
                    mc["markets_total"] += 1

                    is_stale = bool(m.get("stale", False))
                    if is_stale:
                        sc["markets_stale_true"] += 1
                        mc["markets_stale_true"] += 1

                    cm = str(m.get("core_market") or m.get("asset_id") or "UNKNOWN")
                    provenance_counts["core_market"][cm] = provenance_counts["core_market"].get(cm, 0) + 1

                    reason = str(m.get("net_bps_reason") or "UNKNOWN")
                    provenance_counts["net_bps_reason"][reason] = provenance_counts["net_bps_reason"].get(reason, 0) + 1

                    pq = m.get("pool_quote") or {}
                    pq_st = str(pq.get("status") or "MISSING")
                    provenance_counts["pool_quote_status"][pq_st] = provenance_counts["pool_quote_status"].get(pq_st, 0) + 1

                    quotes_list = pq.get("quotes") if isinstance(pq.get("quotes"), list) else []
                    for q in quotes_list:
                        qp = str(q.get("quote_provenance") or "UNKNOWN")
                        provenance_counts["quote_provenance"][qp] = provenance_counts["quote_provenance"].get(qp, 0) + 1
                        v = str(q.get("venue") or "UNKNOWN")
                        provenance_counts["venue"][v] = provenance_counts["venue"].get(v, 0) + 1
                        pl = str(q.get("pool") or "UNKNOWN")
                        provenance_counts["pool"][pl] = provenance_counts["pool"].get(pl, 0) + 1

                    edges = m.get("executable_edges") if isinstance(m.get("executable_edges"), list) else []
                    for e in edges:
                        sc["edges_total"] += 1
                        mc["edges_total"] += 1
                        enb = e.get("net_bps")
                        egb = e.get("gross_bps")
                        if isinstance(enb, (int, float)) and not isinstance(enb, bool) and math.isfinite(enb):
                            sc["edges_valid_numeric_net_bps"] += 1
                            mc["edges_valid_numeric_net_bps"] += 1
                            edge_net_bps_all.append(float(enb))
                            if enb > 0:
                                sc["edges_positive_net_bps"] += 1
                                mc["edges_positive_net_bps"] += 1
                        if isinstance(egb, (int, float)) and not isinstance(egb, bool) and math.isfinite(egb):
                            edge_gross_bps_all.append(float(egb))
                            if egb > 0:
                                sc["edges_positive_gross_bps"] += 1
                                mc["edges_positive_gross_bps"] += 1
                                positive_gross_examples.append({
                                    "segment": seg_name,
                                    "utc": utc_str,
                                    "block": blk,
                                    "asset_id": cm,
                                    "side": e.get("side"),
                                    "target_quote_units": e.get("target_quote_units"),
                                    "gross_bps": float(egb),
                                    "net_bps": float(enb) if isinstance(enb, (int, float)) else None,
                                    "core_fee_bps_reference": e.get("core_fee_bps_reference"),
                                    "gas_cost_quote_units": e.get("gas_cost_quote_units"),
                                })

                    nb = m.get("net_bps")
                    if isinstance(nb, (int, float)) and not isinstance(nb, bool) and math.isfinite(nb) and pq_st == "MEASURED" and len(quotes_list) > 0:
                        nb_val = float(nb)
                        sc["markets_valid_numeric_net_bps"] += 1
                        mc["markets_valid_numeric_net_bps"] += 1
                        net_bps_all.append(nb_val)
                        net_bps_seg[seg_name].append(nb_val)

                        if not is_stale:
                            sc["markets_fresh_valid"] += 1
                            mc["markets_fresh_valid"] += 1
                            net_bps_fresh.append(nb_val)

                        top_net_candidates.append({
                            "segment": seg_name,
                            "utc": utc_str,
                            "block": blk,
                            "asset_id": cm,
                            "net_bps": nb_val,
                            "stale": is_stale,
                            "age_ms": m.get("age_ms"),
                            "spread_bps": (m.get("depth") or {}).get("spread_bps"),
                        })
                        top_net_candidates.sort(key=lambda x: x["net_bps"], reverse=True)
                        if len(top_net_candidates) > 3:
                            top_net_candidates.pop()

                        if nb_val > 0:
                            sc["markets_positive_net_bps"] += 1
                            mc["markets_positive_net_bps"] += 1
                            current_run += 1
                            sc["max_positive_run"] = max(sc["max_positive_run"], current_run)
                            mc["max_positive_run"] = max(mc["max_positive_run"], current_run)
                            if not is_stale:
                                sc["markets_positive_fresh_net_bps"] += 1
                                mc["markets_positive_fresh_net_bps"] += 1
                                current_run_fresh += 1
                                sc["max_positive_run_fresh"] = max(sc["max_positive_run_fresh"], current_run_fresh)
                                mc["max_positive_run_fresh"] = max(mc["max_positive_run_fresh"], current_run_fresh)
                            else:
                                current_run_fresh = 0
                            if len(positive_net_examples) < 2:
                                positive_net_examples.append({
                                    "segment": seg_name,
                                    "utc": utc_str,
                                    "block": blk,
                                    "asset_id": cm,
                                    "net_bps": nb_val,
                                    "stale": is_stale,
                                    "raw_market": m,
                                })
                        else:
                            current_run = 0
                            current_run_fresh = 0
                    else:
                        sc["markets_invalid_or_missing_net_bps"] += 1
                        mc["markets_invalid_or_missing_net_bps"] += 1
                        current_run = 0
                        current_run_fresh = 0

    fetch_meta = []
    if args.seg2:
        meta_path = os.path.join(os.path.dirname(args.seg2), "seg2_fetch.meta")
        if os.path.isfile(meta_path):
            fetch_meta = open(meta_path).read().split()
    # Gap verification
    s1 = seg_stats["seg1"]
    s2 = seg_stats["seg2"]
    gap_info = {
        "handoff_claim_seg1_end_utc": "2026-10-13T03:02:45Z",
        "handoff_claim_seg2_start_utc": "2026-10-13T03:06:42Z",
        "handoff_claim_gap_seconds": 237.0,
        "observed_seg1_last_record_utc": s1["last_utc"],
        "observed_seg1_last_record_start_utc": s1["last_start_utc"],
        "observed_seg1_last_measured_utc": s1["last_measured_utc"],
        "observed_seg2_first_record_utc": s2["first_utc"] if isinstance(s2, dict) else "UNKNOWN",
        "observed_seg2_first_record_start_utc": s2["first_start_utc"] if isinstance(s2, dict) else "UNKNOWN",
        "actual_gap_record_utc_to_utc_seconds": None,
        "actual_gap_record_utc_to_start_utc_seconds": None,
        "actual_gap_measured_utc_to_measured_utc_seconds": None,
    }
    if isinstance(s2, dict) and s1["last_utc"] and s2["first_utc"]:
        t1_end = parse_iso(s1["last_utc"])
        t1_meas = parse_iso(s1["last_measured_utc"])
        t2_utc = parse_iso(s2["first_utc"])
        t2_start = parse_iso(s2["first_start_utc"])
        if t1_end and t2_utc:
            gap_info["actual_gap_record_utc_to_utc_seconds"] = round((t2_utc - t1_end).total_seconds(), 6)
        if t1_end and t2_start:
            gap_info["actual_gap_record_utc_to_start_utc_seconds"] = round((t2_start - t1_end).total_seconds(), 6)
        if t1_meas and t2_utc:
            gap_info["actual_gap_measured_utc_to_measured_utc_seconds"] = round((t2_utc - t1_meas).total_seconds(), 6)

    mc = seg_stats["merged"]
    rec_denom = mc["records_in_window"]
    val_denom = mc["markets_valid_numeric_net_bps"]
    fresh_denom = mc["markets_fresh_valid"]

    summary = {
        "schema": "ND-F_MERGED_DAILY_SUMMARY_V1",
        "date": args.date,
        "day_completeness": "INCOMPLETE_AS_OF_SNAPSHOT",
        "as_of_cutoff_utc": args.as_of,
        "observed_as_of_last_utc": mc["last_utc"],
        "inputs": {
            "segment1": seg1_meta,
            "segment2": seg2_meta,
            "segment2_remote_source": "u26d:/home/u00/mev-research/nevm/ndf/F2_20261013T030642Z/samples.jsonl",
            "segment2_remote_initial_stat_bytes": int(fetch_meta[1]) if len(fetch_meta) == 4 and fetch_meta[0] == "META" else None,
            "segment2_remote_initial_mtime_epoch": int(fetch_meta[2]) if len(fetch_meta) == 4 and fetch_meta[0] == "META" else None,
            "segment2_snapshot_cap_bytes": 33554432,
        },
        "utc_bounds_and_gap": gap_info,
        "counts_and_denominators": {
            "segment1": s1,
            "segment2": s2,
            "merged": mc,
        },
        "ratios": {
            "positive_over_valid_markets": (mc["markets_positive_net_bps"] / val_denom) if val_denom > 0 else None,
            "positive_over_all_records_in_window": (mc["markets_positive_net_bps"] / rec_denom) if rec_denom > 0 else None,
            "positive_fresh_over_fresh_valid_markets": (mc["markets_positive_fresh_net_bps"] / fresh_denom) if fresh_denom > 0 else None,
            "valid_markets_over_all_records_in_window": (val_denom / rec_denom) if rec_denom > 0 else None,
            "error_records_over_all_records_in_window": (mc["error_records"] / rec_denom) if rec_denom > 0 else None,
            "stale_markets_over_valid_markets": (mc["markets_stale_true"] / val_denom) if val_denom > 0 else None,
        },
        "positive_runs": {
            "max_positive_run_all_valid": mc["max_positive_run"],
            "max_positive_run_fresh_only": mc["max_positive_run_fresh"],
            "reset_policy": "Resets to 0 on invalid/error/missing-quote records, non-positive net_bps (<=0), and across segment boundaries/gaps.",
            "continuity_caveat": "Sampled positive runs reflect discrete poll observations only and do NOT prove continuous profitable duration.",
        },
        "distributions": {
            "market_net_bps_merged_all_valid": calc_dist(net_bps_all),
            "market_net_bps_merged_fresh_only": calc_dist(net_bps_fresh),
            "market_net_bps_segment1": calc_dist(net_bps_seg["seg1"]),
            "market_net_bps_segment2": calc_dist(net_bps_seg["seg2"]) if isinstance(s2, dict) else "UNKNOWN",
            "executable_edge_net_bps_merged": calc_dist(edge_net_bps_all),
            "executable_edge_gross_bps_merged": calc_dist(edge_gross_bps_all),
        },
        "price_and_quote_provenance": provenance_counts,
        "positive_net_bps_examples": positive_net_examples,
        "positive_net_bps_statement": (
            f"NONE: 0 positive net_bps samples observed in {args.date}; valid denominator={val_denom}." if val_denom else "UNKNOWN: no valid numeric market net_bps."
            if len(positive_net_examples) == 0
            else f"Observed {len(positive_net_examples)} positive examples."
        ),
        "closest_to_positive_net_bps_samples": top_net_candidates,
        "positive_gross_bps_negative_net_examples": sorted(positive_gross_examples, key=lambda x: x["gross_bps"], reverse=True)[:3],
        "notes": [
            f"Day {args.date} is an incomplete snapshot ending at {mc['last_utc']}; requested cutoff {args.as_of} is not observed coverage.",
            "No annualized PnL projections or route rejections are made.",
            f"ERROR records={mc['error_records']}, missing quotes={mc['missing_quote_records']}; both retained in total denominator={rec_denom}.",
        ],
    }

    if args.out_json:
        with open(args.out_json, "w", encoding="utf-8") as out_f:
            json.dump(summary, out_f, indent=2, ensure_ascii=False)
            out_f.write("\n")

    dist = summary["distributions"]["market_net_bps_merged_all_valid"]
    pct = lambda n, d: f"{100*n/d:.3f}%" if d else "UNKNOWN"
    fmt = lambda v: f"{v:.2f}" if v is not None else "UNKNOWN"
    print(
        f"ND-F {args.date} (as-of {mc['last_utc']}) | "
        f"records={rec_denom} (seg1={s1['records_in_window']}, seg2={s2['records_in_window'] if isinstance(s2, dict) else 'UNKNOWN'}, err={mc['error_records']}, dup={mc['duplicate_records']}) | "
        f"valid_mkts={val_denom} (fresh={fresh_denom}, stale={mc['markets_stale_true']}) | "
        f"net>0={mc['markets_positive_net_bps']}/{val_denom} ({pct(mc['markets_positive_net_bps'], val_denom)}), {mc['markets_positive_net_bps']}/{rec_denom} rec ({pct(mc['markets_positive_net_bps'], rec_denom)}) maxrun={mc['max_positive_run']} | "
        f"net_bps min/p25/med/p75/p99/max={fmt(dist['min'])}/{fmt(dist['p25'])}/{fmt(dist['median'])}/{fmt(dist['p75'])}/{fmt(dist['p99'])}/{fmt(dist['max'])}"
    )


if __name__ == "__main__":
    main()
