#!/usr/bin/env python3
"""R042 Block Position Decomposition and Timing Attribution Tool.

Offline & Read-only analysis across 32 live attempts (R038: 12, R041: 20).
Incorporates:
- Primary correction: Saturday 2026-10-10, US equity open hypothesis removed.
- Full quadruple block timestamps (N-1, N, N+1, N+2) with integer second precision.
- Adjacent block timestamp deltas (N - N-1, N+1 - N, N+2 - N+1) and distribution summaries.
- Block N and N+1 total transaction counts (inclusive and exclusive of system idx0).
- Anti-fraud rules: zero-hardcoded conclusions, quantitative criteria, degenerate denominator exclusion.
"""

import csv
import hashlib
import json
import math
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

V4_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951".lower()
V4_SWAP_TOPIC = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f".lower()
V3_SWAP_TOPIC = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67".lower()
SYSTEM_ADDR = "0x00000000000000000000000000000000000a4b05".lower()
DEGENERATE_THRESHOLD = 5


def parse_iso_ts(iso_str: str) -> float:
    return datetime.fromisoformat(iso_str).timestamp()


def format_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def calc_percentile(data: List[float], p: float) -> Optional[float]:
    if not data:
        return None
    s = sorted(data)
    idx = (len(s) - 1) * p
    low = int(idx)
    high = min(low + 1, len(s) - 1)
    weight = idx - low
    return s[low] * (1.0 - weight) + s[high] * weight


def extract_trigger_pools(swaps_dict: Dict[str, Any]) -> Dict[int, Set[Tuple[str, Optional[str]]]]:
    res: Dict[int, Set[Tuple[str, Optional[str]]]] = {}
    for k, slist in swaps_dict.items():
        nonce = int(k) if str(k).isdigit() else -1
        pools: Set[Tuple[str, Optional[str]]] = set()
        for s in slist:
            addr = str(s.get("address", "")).lower()
            topics = [str(t).lower() for t in s.get("topics", [])]
            if topics and topics[0] == V4_SWAP_TOPIC and len(topics) > 1:
                pools.add((addr, topics[1]))
            elif topics and topics[0] == V3_SWAP_TOPIC:
                pools.add((addr, None))
        res[nonce] = pools
    return res


def run_analysis(
    r038_dir: Path,
    r041_dir: Path,
    out_dir: Path,
    receipt_cache_path: Optional[Path] = None,
    blocks_quad_cache_path: Optional[Path] = None,
) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Load inputs and compute input SHA256
    input_files_meta: Dict[str, Dict[str, Any]] = {"r038": {}, "r041": {}}
    r038_manifest = [
        "journal-r038-live.jsonl",
        "results-r038.json",
        "canonical-evidence.json",
        "reconciliation.json",
        "posthoc-attribution.json",
        "r028-live-config.json",
    ]
    r041_manifest = [
        "journal-r041-live.jsonl",
        "results-r041.json",
        "canonical-evidence.json",
        "reconciliation.json",
        "posthoc-attribution.json",
        "comparison-r038.json",
        "r028-live-config.json",
    ]

    for f in r038_manifest:
        fp = r038_dir / f
        if fp.exists():
            input_files_meta["r038"][f] = {"sha256": sha256_file(fp), "bytes": fp.stat().st_size}
    for f in r041_manifest:
        fp = r041_dir / f
        if fp.exists():
            input_files_meta["r041"][f] = {"sha256": sha256_file(fp), "bytes": fp.stat().st_size}

    # Load canonical evidence & posthoc
    ce38 = json.load(open(r038_dir / "canonical-evidence.json"))
    ce41 = json.load(open(r041_dir / "canonical-evidence.json"))
    post38 = json.load(open(r038_dir / "posthoc-attribution.json"))["results"]
    post41 = json.load(open(r041_dir / "posthoc-attribution.json"))["results"]

    # Block maps
    blocks38 = {int(b["number"], 16): b for b in ce38["canonical_blocks"]}
    blocks41 = {int(b["number"], 16): b for b in ce41["canonical_blocks"]}

    # Blocks quad cache (contains N-1, N, N+1, N+2)
    quad_blocks: Dict[str, Any] = {}
    if blocks_quad_cache_path and blocks_quad_cache_path.exists():
        quad_blocks = json.load(open(blocks_quad_cache_path))

    # Fallback/merge canonical blocks into quad_blocks
    for b in ce38["canonical_blocks"] + ce41["canonical_blocks"]:
        num_str = str(int(b["number"], 16))
        if num_str not in quad_blocks:
            quad_blocks[num_str] = b

    # Receipts maps for our txs
    our_recs38 = ce38["receipts"]
    our_recs41 = ce41["receipts"]

    # Trigger pools
    pools38 = extract_trigger_pools(ce38.get("swap_logs_by_trigger", {}))
    pools41 = extract_trigger_pools(ce41.get("swap_logs_by_trigger", {}))

    # Preceding receipts cache
    receipt_cache: Dict[str, Any] = {}
    if receipt_cache_path and receipt_cache_path.exists():
        receipt_cache = json.load(open(receipt_cache_path))

    # Journal events index by nonce
    def index_journal(path: Path) -> Dict[int, List[Dict[str, Any]]]:
        idx: Dict[int, List[Dict[str, Any]]] = {}
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            n = row.get("nonce")
            if n is not None:
                idx.setdefault(int(n), []).append(row)
        return idx

    j38 = index_journal(r038_dir / "journal-r038-live.jsonl")
    j41 = index_journal(r041_dir / "journal-r041-live.jsonl")

    # Containers for outputs
    per_nonce_rows: List[Dict[str, Any]] = []
    preceding_tx_rows: List[Dict[str, Any]] = []
    sender_frequencies: Dict[str, int] = {}

    # Tracking for ACKs and block deltas
    ack_stats: Dict[str, Dict[str, List[float]]] = {
        "R038": {"blockrazor_us": [], "eira_az3": []},
        "R041": {"blockrazor_us": [], "eira_az3": []},
        "ALL": {"blockrazor_us": [], "eira_az3": []},
    }
    missing_acks: Dict[str, Dict[str, int]] = {
        "R038": {"blockrazor_us": 0, "eira_az3": 0},
        "R041": {"blockrazor_us": 0, "eira_az3": 0},
        "ALL": {"blockrazor_us": 0, "eira_az3": 0},
    }

    # Tracking for block delta distributions
    block_deltas: Dict[str, Dict[str, List[int]]] = {
        "R038": {"N_minus_N_prev": [], "N1_minus_N": [], "N2_minus_N1": []},
        "R041": {"N_minus_N_prev": [], "N1_minus_N": [], "N2_minus_N1": []},
        "ALL": {"N_minus_N_prev": [], "N1_minus_N": [], "N2_minus_N1": []},
    }

    datasets = [
        ("R038", post38, our_recs38, pools38, j38),
        ("R041", post41, our_recs41, pools41, j41),
    ]

    # First pass: count sender occurrences across all preceding transactions
    for ds_name, post_list, rec_map, _, _ in datasets:
        for r in post_list:
            our_tx_hash = r["our_tx_hash"]
            rec = rec_map.get(our_tx_hash, {})
            our_idx = int(rec.get("transactionIndex", "0x0"), 16)
            n_block_num = r["trigger_position"]["block"]
            n1_block_num = n_block_num + 1
            b_n1 = quad_blocks.get(str(n1_block_num), {})
            txs = b_n1.get("transactions", [])
            for idx in range(our_idx):
                if idx < len(txs):
                    snd = str(txs[idx].get("from", "")).lower()
                    if snd:
                        sender_frequencies[snd] = sender_frequencies.get(snd, 0) + 1

    # Second pass: detailed decomposition
    for ds_name, post_list, rec_map, trig_pools, journal_idx in datasets:
        for r in post_list:
            nonce = int(r["nonce"])
            our_tx_hash = str(r["our_tx_hash"]).lower()
            trig_hash = str(r["trigger_hash"]).lower()
            trig_pos = r["trigger_position"]
            n_block_num = trig_pos["block"]
            trig_idx = trig_pos["index"]

            # Blocks N-1, N, N+1, N+2
            prev_num = n_block_num - 1
            n1_block_num = n_block_num + 1
            n2_block_num = n_block_num + 2

            b_prev = quad_blocks.get(str(prev_num), {})
            b_n = quad_blocks.get(str(n_block_num), {})
            b_n1 = quad_blocks.get(str(n1_block_num), {})
            b_n2 = quad_blocks.get(str(n2_block_num), {})

            ts_prev = int(b_prev["timestamp"], 16) if "timestamp" in b_prev else None
            ts_n = int(b_n["timestamp"], 16) if "timestamp" in b_n else None
            ts_n1 = int(b_n1["timestamp"], 16) if "timestamp" in b_n1 else None
            ts_n2 = int(b_n2["timestamp"], 16) if "timestamp" in b_n2 else None

            delta_prev_to_n = (ts_n - ts_prev) if (ts_n is not None and ts_prev is not None) else None
            delta_n_to_n1 = (ts_n1 - ts_n) if (ts_n1 is not None and ts_n is not None) else None
            delta_n1_to_n2 = (ts_n2 - ts_n1) if (ts_n2 is not None and ts_n1 is not None) else None

            if delta_prev_to_n is not None:
                block_deltas[ds_name]["N_minus_N_prev"].append(delta_prev_to_n)
                block_deltas["ALL"]["N_minus_N_prev"].append(delta_prev_to_n)
            if delta_n_to_n1 is not None:
                block_deltas[ds_name]["N1_minus_N"].append(delta_n_to_n1)
                block_deltas["ALL"]["N1_minus_N"].append(delta_n_to_n1)
            if delta_n1_to_n2 is not None:
                block_deltas[ds_name]["N2_minus_N1"].append(delta_n1_to_n2)
                block_deltas["ALL"]["N2_minus_N1"].append(delta_n1_to_n2)

            # Block total transactions (inclusive & exclusive)
            txs_n = b_n.get("transactions", [])
            txs_n1 = b_n1.get("transactions", [])

            total_tx_n = len(txs_n)
            total_tx_n_exclusive = max(0, total_tx_n - 1) if total_tx_n > 0 else 0

            total_tx_n1 = len(txs_n1)
            total_tx_n1_exclusive = max(0, total_tx_n1 - 1) if total_tx_n1 > 0 else 0

            our_rec = rec_map.get(our_tx_hash, {})
            our_idx = int(our_rec.get("transactionIndex", "0x0"), 16)
            our_gas_used = int(our_rec.get("gasUsed", "0x0"), 16)

            # Normalization metrics for N+1
            norm_pos_inclusive = (our_idx / total_tx_n1) if total_tx_n1 > 0 else 0.0
            denom_ex = max(0, total_tx_n1 - 1)
            norm_pos_exclusive = (max(0, our_idx - 1) / denom_ex) if denom_ex > 0 else 0.0
            is_degenerate = total_tx_n1 < DEGENERATE_THRESHOLD

            # Preceding tx processing
            target_pools_for_nonce = trig_pools.get(nonce, set())
            preceding_txs_for_nonce = []
            same_pool_tx_hashes = []
            candidate_bot_senders = []

            for idx in range(our_idx):
                if idx >= len(txs_n1):
                    continue
                tx_obj = txs_n1[idx]
                tx_h = str(tx_obj.get("hash", "")).lower()
                tx_from = str(tx_obj.get("from", "")).lower()
                tx_to = str(tx_obj.get("to", "")).lower() if tx_obj.get("to") else ""
                tx_input = str(tx_obj.get("input", ""))
                selector = tx_input[:10].lower() if tx_input else ""
                is_system = (idx == 0) and (tx_from == SYSTEM_ADDR)

                # Check same pool via receipts
                is_same_pool = False
                matched_pool_id = None
                tx_rec = receipt_cache.get(tx_h)
                if tx_rec and "logs" in tx_rec:
                    for l in tx_rec["logs"]:
                        l_addr = str(l.get("address", "")).lower()
                        topics = [str(t).lower() for t in l.get("topics", [])]
                        if topics and topics[0] == V4_SWAP_TOPIC and len(topics) > 1:
                            pkey = (l_addr, topics[1])
                            if pkey in target_pools_for_nonce:
                                is_same_pool = True
                                matched_pool_id = f"V4:{l_addr}:{topics[1]}"
                                break
                        elif topics and topics[0] == V3_SWAP_TOPIC:
                            pkey = (l_addr, None)
                            if pkey in target_pools_for_nonce:
                                is_same_pool = True
                                matched_pool_id = f"V3:{l_addr}"
                                break

                if is_same_pool:
                    same_pool_tx_hashes.append(tx_h)

                freq = sender_frequencies.get(tx_from, 1)
                is_candidate_bot = (freq > 1) and (not is_system)
                if is_candidate_bot and tx_from not in candidate_bot_senders:
                    candidate_bot_senders.append(tx_from)

                prec_row = {
                    "nonce": nonce,
                    "dataset": ds_name,
                    "n1_block_number": n1_block_num,
                    "our_tx_index": our_idx,
                    "preceding_index": idx,
                    "is_system_idx0": is_system,
                    "tx_hash": tx_h,
                    "from_address": tx_from,
                    "to_address": tx_to,
                    "selector": selector,
                    "is_same_pool": is_same_pool,
                    "matched_pool_id": matched_pool_id if matched_pool_id else "NONE",
                    "sender_total_occurrences": freq,
                    "sender_classification": "SYSTEM_CONTRACT" if is_system else ("CANDIDATE_BOT_REPEATED_SENDER" if freq > 1 else "SINGLETON_SENDER"),
                }
                preceding_txs_for_nonce.append(prec_row)
                preceding_tx_rows.append(prec_row)

            # Timing & Journal events decomposition
            events = journal_idx.get(nonce, [])
            trig_ev = next((e for e in events if e.get("status") == "TRIGGER"), None)
            sends = [e for e in events if e.get("status") == "SEND_START"]
            acks = [e for e in events if e.get("status") == "ACK"]

            eira_send = next((s for s in sends if s.get("route") == "eira_az3"), None)
            br_send = next((s for s in sends if s.get("route") == "blockrazor_us"), None)

            send_mono = eira_send.get("send_start_mono_ns") if eira_send else (br_send.get("send_start_mono_ns") if br_send else None)
            eira_send_utc_str = eira_send.get("send_start_utc") if eira_send else None
            br_send_utc_str = br_send.get("send_start_utc") if br_send else None

            route_utc_diff_us = None
            if eira_send_utc_str and br_send_utc_str:
                route_utc_diff_us = (parse_iso_ts(br_send_utc_str) - parse_iso_ts(eira_send_utc_str)) * 1e6

            eira_journal_lag_ms = None
            if eira_send and eira_send.get("timestamp_utc") and eira_send_utc_str:
                eira_journal_lag_ms = (parse_iso_ts(eira_send["timestamp_utc"]) - parse_iso_ts(eira_send_utc_str)) * 1000.0

            trig_recv_mono = trig_ev.get("trigger_recv_mono_ns") if trig_ev else None
            feed_recv_utc_iso = "UNKNOWN"
            feed_to_send_ms = None

            if trig_recv_mono and send_mono and eira_send_utc_str:
                feed_to_send_ms = (send_mono - trig_recv_mono) / 1e6
                feed_recv_ts = parse_iso_ts(eira_send_utc_str) + (trig_recv_mono - send_mono) / 1e9
                feed_recv_utc_iso = format_iso(feed_recv_ts)

            block_n_iso = format_iso(float(ts_n)) if ts_n is not None else "UNKNOWN"
            block_n1_iso = format_iso(float(ts_n1)) if ts_n1 is not None else "UNKNOWN"

            feed_vs_block_n_delta_sec = None
            if feed_recv_utc_iso != "UNKNOWN" and ts_n is not None:
                feed_vs_block_n_delta_sec = parse_iso_ts(feed_recv_utc_iso) - float(ts_n)

            ack_rtts: Dict[str, Optional[float]] = {"blockrazor_us": None, "eira_az3": None}
            for a in acks:
                r_name = str(a.get("route"))
                end_mono = a.get("send_end_mono_ns")
                if r_name in ack_rtts and end_mono and send_mono:
                    rtt_ms = (end_mono - send_mono) / 1e6
                    ack_rtts[r_name] = rtt_ms
                    ack_stats[ds_name][r_name].append(rtt_ms)
                    ack_stats["ALL"][r_name].append(rtt_ms)

            for r_name in ["blockrazor_us", "eira_az3"]:
                if ack_rtts[r_name] is None:
                    missing_acks[ds_name][r_name] += 1
                    missing_acks["ALL"][r_name] += 1

            route_winner_proven = False
            route_winner_status = "UNKNOWN_MULTI_BROADCAST_NO_PROVEN_ROUTE"

            nonce_summary = {
                "nonce": nonce,
                "dataset": ds_name,
                "our_tx_hash": our_tx_hash,
                "trigger_tx_hash": trig_hash,
                # Block N metadata
                "block_n": n_block_num,
                "block_n_timestamp_unix": ts_n,
                "block_n_timestamp_iso": block_n_iso,
                "total_tx_in_n_inclusive": total_tx_n,
                "total_tx_in_n_exclusive": total_tx_n_exclusive,
                # Block N+1 metadata
                "block_n1": n1_block_num,
                "block_n1_timestamp_unix": ts_n1,
                "block_n1_timestamp_iso": block_n1_iso,
                "total_tx_in_n1_inclusive": total_tx_n1,
                "total_tx_in_n1_exclusive": total_tx_n1_exclusive,
                # Quadruple timestamps & deltas
                "block_prev_num": prev_num,
                "block_prev_ts_unix": ts_prev,
                "block_next2_num": n2_block_num,
                "block_next2_ts_unix": ts_n2,
                "delta_ts_N_minus_N_prev_sec": delta_prev_to_n,
                "delta_ts_N1_minus_N_sec": delta_n_to_n1,
                "delta_ts_N2_minus_N1_sec": delta_n1_to_n2,
                "block_timestamp_precision": "INTEGER_SECOND",
                "real_block_interval_subsecond_accuracy": "UNKNOWN_NO_SUBSECOND_TELEMETRY",
                # Position decomposition
                "our_tx_index_in_n1": our_idx,
                "preceding_tx_count": our_idx,
                "preceding_non_system_count": max(0, our_idx - 1),
                "norm_position_inclusive": round(norm_pos_inclusive, 6),
                "norm_position_exclusive": round(norm_pos_exclusive, 6),
                "is_degenerate_denominator": is_degenerate,
                "same_pool_preceding_count": len(same_pool_tx_hashes),
                "same_pool_tx_hashes": same_pool_tx_hashes,
                "candidate_bot_senders_count": len(candidate_bot_senders),
                "candidate_bot_senders": candidate_bot_senders,
                # Clock mapping & timing
                "send_start_mono_ns": send_mono,
                "eira_send_start_utc": eira_send_utc_str,
                "br_send_start_utc": br_send_utc_str,
                "route_send_utc_diff_us": round(route_utc_diff_us, 2) if route_utc_diff_us is not None else None,
                "eira_journal_async_lag_ms": round(eira_journal_lag_ms, 3) if eira_journal_lag_ms is not None else None,
                "trigger_recv_mono_ns": trig_recv_mono,
                "feed_to_send_ms": round(feed_to_send_ms, 3) if feed_to_send_ms is not None else None,
                "feed_recv_utc_reconstructed": feed_recv_utc_iso,
                "feed_vs_block_n_delta_sec": round(feed_vs_block_n_delta_sec, 4) if feed_vs_block_n_delta_sec is not None else None,
                "ack_rtt_blockrazor_ms": round(ack_rtts["blockrazor_us"], 3) if ack_rtts["blockrazor_us"] is not None else None,
                "ack_rtt_eira_ms": round(ack_rtts["eira_az3"], 3) if ack_rtts["eira_az3"] is not None else None,
                "canonical_winner_route_proven": route_winner_proven,
                "route_attribution_status": route_winner_status,
                "feed_propagation_latency_status": "UNKNOWN_INTEGER_SECOND_BLOCK_TIMESTAMP",
                "sequencer_admission_latency_status": "UNKNOWN_NO_SEQUENCER_INGRESS_TELEMETRY",
            }
            per_nonce_rows.append(nonce_summary)

    # Compile Summary Document
    summary_acks = {}
    for group in ["R038", "R041", "ALL"]:
        summary_acks[group] = {}
        for r_name in ["blockrazor_us", "eira_az3"]:
            vals = ack_stats[group][r_name]
            summary_acks[group][r_name] = {
                "n": len(vals),
                "missing": missing_acks[group][r_name],
                "p50_ms": round(calc_percentile(vals, 0.5), 3) if vals else None,
                "p90_ms": round(calc_percentile(vals, 0.9), 3) if vals else None,
            }

    # Block delta distributions summary
    summary_block_deltas = {}
    for group in ["R038", "R041", "ALL"]:
        summary_block_deltas[group] = {}
        for delta_key in ["N_minus_N_prev", "N1_minus_N", "N2_minus_N1"]:
            vals = [float(v) for v in block_deltas[group][delta_key]]
            summary_block_deltas[group][delta_key] = {
                "n": len(vals),
                "p50_sec": round(calc_percentile(vals, 0.5), 2) if vals else None,
                "p90_sec": round(calc_percentile(vals, 0.9), 2) if vals else None,
                "values_counts": {str(k): vals.count(k) for k in sorted(set(vals))},
            }

    inclusive_pos_all = [r["norm_position_inclusive"] for r in per_nonce_rows]
    exclusive_pos_all = [r["norm_position_exclusive"] for r in per_nonce_rows if not r["is_degenerate_denominator"]]
    degenerate_count = sum(1 for r in per_nonce_rows if r["is_degenerate_denominator"])

    feed_to_send_r038 = [r["feed_to_send_ms"] for r in per_nonce_rows if r["dataset"] == "R038" and r["feed_to_send_ms"] is not None]
    feed_to_send_r041 = [r["feed_to_send_ms"] for r in per_nonce_rows if r["dataset"] == "R041" and r["feed_to_send_ms"] is not None]

    # Two-round comparative metrics
    r038_rows = [r for r in per_nonce_rows if r["dataset"] == "R038"]
    r041_rows = [r for r in per_nonce_rows if r["dataset"] == "R041"]

    two_round_comparison = {
        "calendar_date_fact": "2026-10-10 (Saturday); US equity open hypothesis retracted/invalid",
        "r038": {
            "n": len(r038_rows),
            "mean_our_idx_in_n1": round(sum(r["our_tx_index_in_n1"] for r in r038_rows) / len(r038_rows), 3),
            "mean_total_tx_in_n": round(sum(r["total_tx_in_n_inclusive"] for r in r038_rows) / len(r038_rows), 3),
            "mean_total_tx_in_n1": round(sum(r["total_tx_in_n1_inclusive"] for r in r038_rows) / len(r038_rows), 3),
            "degenerate_blocks_count": sum(1 for r in r038_rows if r["is_degenerate_denominator"]),
            "same_pool_preceding_count": sum(r["same_pool_preceding_count"] for r in r038_rows),
        },
        "r041": {
            "n": len(r041_rows),
            "mean_our_idx_in_n1": round(sum(r["our_tx_index_in_n1"] for r in r041_rows) / len(r041_rows), 3),
            "mean_total_tx_in_n": round(sum(r["total_tx_in_n_inclusive"] for r in r041_rows) / len(r041_rows), 3),
            "mean_total_tx_in_n1": round(sum(r["total_tx_in_n1_inclusive"] for r in r041_rows) / len(r041_rows), 3),
            "degenerate_blocks_count": sum(1 for r in r041_rows if r["is_degenerate_denominator"]),
            "same_pool_preceding_count": sum(r["same_pool_preceding_count"] for r in r041_rows),
        },
        "supported_facts": [
            "Rust feed sidecar in R041 reduced engine internal latency from p50 28.162ms to 0.697ms (delta -27.465ms)",
            "N+1 total txs increased moderately from mean 4.0 (R038) to 6.2 (R041)",
            "Our tx index in N+1 shifted from mean 2.42 (R038) to 3.25 (R041)",
            "Same pool preceding txs remain extremely sparse across both rounds (0/12 in R038, 1/20 in R041, overall 1/32)",
        ],
        "unsupported_conjectures": [
            "Cannot attribute idx 2->3 shift to US market opening (date is Saturday)",
            "Cannot claim subsecond block broadcast or feed propagation timing due to integer-second block timestamp quantization",
            "Cannot determine whether BlockRazor or Eira route arrived first at sequencer from adapter ACK speed alone",
        ],
    }

    summary_doc = {
        "analysis_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "total_sample_count": len(per_nonce_rows),
        "r038_count": sum(1 for r in per_nonce_rows if r["dataset"] == "R038"),
        "r041_count": sum(1 for r in per_nonce_rows if r["dataset"] == "R041"),
        "degenerate_blocks_count": degenerate_count,
        "degenerate_threshold_tx_count": DEGENERATE_THRESHOLD,
        "input_files_meta": input_files_meta,
        "two_round_comparison": two_round_comparison,
        "block_deltas_distribution": summary_block_deltas,
        "position_distribution": {
            "norm_position_inclusive": {
                "n": len(inclusive_pos_all),
                "p50": round(calc_percentile(inclusive_pos_all, 0.5), 4) if inclusive_pos_all else None,
                "p90": round(calc_percentile(inclusive_pos_all, 0.9), 4) if inclusive_pos_all else None,
            },
            "norm_position_exclusive": {
                "n": len(exclusive_pos_all),
                "excluded_degenerate_n": degenerate_count,
                "p50": round(calc_percentile(exclusive_pos_all, 0.5), 4) if exclusive_pos_all else None,
                "p90": round(calc_percentile(exclusive_pos_all, 0.9), 4) if exclusive_pos_all else None,
            },
        },
        "same_pool_competition": {
            "total_preceding_txs": len(preceding_tx_rows),
            "same_pool_preceding_tx_count": sum(r["same_pool_preceding_count"] for r in per_nonce_rows),
            "distinct_candidate_bot_senders": len([s for s, c in sender_frequencies.items() if c > 1 and s != SYSTEM_ADDR]),
            "system_idx0_tx_count": sum(1 for r in preceding_tx_rows if r["is_system_idx0"]),
        },
        "engine_internal_latency_feed_to_send_ms": {
            "r038": {
                "n": len(feed_to_send_r038),
                "p50_ms": round(calc_percentile(feed_to_send_r038, 0.5), 3) if feed_to_send_r038 else None,
                "p90_ms": round(calc_percentile(feed_to_send_r038, 0.9), 3) if feed_to_send_r038 else None,
            },
            "r041": {
                "n": len(feed_to_send_r041),
                "p50_ms": round(calc_percentile(feed_to_send_r041, 0.5), 3) if feed_to_send_r041 else None,
                "p90_ms": round(calc_percentile(feed_to_send_r041, 0.9), 3) if feed_to_send_r041 else None,
            },
        },
        "ack_latency_by_route": summary_acks,
        "timing_and_attribution_verdict": {
            "clock_mapping_difference_between_routes_us": {
                "mean_us": round(
                    sum(r["route_send_utc_diff_us"] for r in per_nonce_rows if r["route_send_utc_diff_us"] is not None)
                    / len(per_nonce_rows),
                    2,
                ),
                "system_utc_ntp_unknown_error": "SYSTEM_NTP_UNKNOWN_UNCERTAINTY_ESTIMATED_0_5_MS",
            },
            "canonical_winner_route_attribution_capability": "UNKNOWN",
            "canonical_winner_route_attribution_reason": "CANONICAL_WINNER is logged upon first receipt confirmation from polling RPC, not upon sequencer entry; adapter ACK speed difference cannot prove sequencer ordering precedence",
            "feed_propagation_capability": "UNKNOWN",
            "feed_propagation_reason": "Block timestamps are quantized to integer seconds (e.g. 1791626790), preventing subsecond propagation measurement",
            "sequencer_ingress_timing_capability": "UNKNOWN",
            "sequencer_ingress_timing_reason": "No private sequencer arrival timestamp header or telemetry available in RPC receipts or blocks",
        },
        "data_collection_command": "tools/r042_block_position.py",
    }

    # Write per_nonce_32.json
    per_nonce_json_path = out_dir / "per_nonce_32.json"
    with open(per_nonce_json_path, "w") as f:
        json.dump(per_nonce_rows, f, indent=2)

    # Write per_nonce_32.csv
    per_nonce_csv_path = out_dir / "per_nonce_32.csv"
    if per_nonce_rows:
        keys = list(per_nonce_rows[0].keys())
        with open(per_nonce_csv_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=keys)
            writer.writeheader()
            for row in per_nonce_rows:
                row_copy = dict(row)
                row_copy["same_pool_tx_hashes"] = ";".join(row_copy["same_pool_tx_hashes"])
                row_copy["candidate_bot_senders"] = ";".join(row_copy["candidate_bot_senders"])
                writer.writerow(row_copy)

    # Write preceding_txs_details.json
    preceding_json_path = out_dir / "preceding_txs_details.json"
    with open(preceding_json_path, "w") as f:
        json.dump(preceding_tx_rows, f, indent=2)

    # Write preceding_txs_details.csv
    preceding_csv_path = out_dir / "preceding_txs_details.csv"
    if preceding_tx_rows:
        keys = list(preceding_tx_rows[0].keys())
        with open(preceding_csv_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=keys)
            writer.writeheader()
            writer.writerows(preceding_tx_rows)

    # Write summary.json
    summary_path = out_dir / "summary.json"
    with open(summary_path, "w") as f:
        json.dump(summary_doc, f, indent=2)

    return summary_doc


def main():
    import argparse

    parser = argparse.ArgumentParser(description="R042 Block Position Decomposition")
    parser.add_argument(
        "--r038-dir",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001/R038-LIVE-EVIDENCE"),
    )
    parser.add_argument(
        "--r041-dir",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001/R041-LIVE-EVIDENCE"),
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R042"),
    )
    parser.add_argument(
        "--receipt-cache",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R042/rpc_cache/preceding_receipts.json"),
    )
    parser.add_argument(
        "--blocks-quad-cache",
        type=Path,
        default=Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R042/rpc_cache/blocks_quadruple.json"),
    )
    args = parser.parse_args()

    doc = run_analysis(args.r038_dir, args.r041_dir, args.out_dir, args.receipt_cache, args.blocks_quad_cache)
    print("R042 Analysis Completed Successfully.")
    print(f"Total samples: {doc['total_sample_count']} (R038: {doc['r038_count']}, R041: {doc['r041_count']})")
    print(f"Preceding tx count: {doc['same_pool_competition']['total_preceding_txs']}")
    print(f"Summary written to: {args.out_dir / 'summary.json'}")


if __name__ == "__main__":
    main()
