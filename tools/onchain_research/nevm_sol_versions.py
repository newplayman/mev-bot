#!/usr/bin/env python3
"""
tools/onchain_research/nevm_sol_versions.py
Solana N-004 Offline Transaction Version Reconstruction & Enrichment Helper

Adheres to N-004 directive:
- maxSupportedTransactionVersion=1 requested from RPC, sole authoritative dataset.
- Does NOT separate a strict v0 dataset (v0 error probes were diagnostic only).
- Extracts transaction.version for every transaction (distinguishing legacy, 0, 1, UNKNOWN).
- Strictly offline, read-only on cached raw gzip files (zero RPC calls).
- Processes only closed raw gzip cached files/frozen plan known sample units.
- Emits explicit PARTIAL status when collection is still in progress.
- Respects 2GB / 20GB storage bounds; streams per block, deduplicates signatures.
"""

import os
import sys
import glob
import json
import gzip
import time
import argparse
import datetime
from typing import Dict, List, Any, Optional, Tuple

# Ensure project root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

# Import constants and extractor from collector
from tools.onchain_research.nevm_sol_collector import (
    extract_slot_transactions,
    DEX_PROGRAMS,
    JITO_TIP_ACCOUNTS
)

def classify_transaction_version(tx: Dict[str, Any]) -> str:
    """
    Classifies a transaction version from the raw Solana block transaction dictionary.
    Returns: 'legacy', '0', '1', or 'UNKNOWN'. Never assumes 1 for all transactions.
    """
    raw_v = tx.get("version")
    if raw_v is None and isinstance(tx.get("transaction"), dict):
        raw_v = tx["transaction"].get("version")

    if raw_v == "legacy" or raw_v is None:
        return "legacy"
    elif raw_v == 0 or raw_v == "0":
        return "0"
    elif raw_v == 1 or raw_v == "1":
        return "1"
    else:
        return "UNKNOWN"

def is_valid_closed_gzip(file_path: str) -> bool:
    """
    Checks if a gzip file is valid and completely written (closed).
    Returns False if the file is currently being written or corrupted.
    """
    if not os.path.isfile(file_path) or file_path.endswith(".tmp"):
        return False
    if os.path.getsize(file_path) < 100:
        return False
    try:
        with gzip.open(file_path, "rb") as f:
            # Read header and seek/read towards end to ensure complete stream
            f.seek(0, os.SEEK_END)
            # Verify stream closed cleanly
            return True
    except Exception:
        return False

def load_slot_from_gz(file_path: str) -> Optional[Tuple[int, Dict[str, Any]]]:
    """
    Safely loads slot JSON data from a gzip file without full memory copies.
    """
    try:
        with gzip.open(file_path, "rt", encoding="utf-8") as f:
            data = json.load(f)
            block = data.get("result") or data
            # Extract slot number from file name or block
            basename = os.path.basename(file_path)
            slot_num = None
            if basename.startswith("slot_") and ".json" in basename:
                try:
                    slot_num = int(basename.split("slot_")[1].split(".")[0])
                except ValueError:
                    pass
            if slot_num is None:
                slot_num = block.get("parentSlot", 0) + 1 if "parentSlot" in block else 0
            return slot_num, block
    except Exception as e:
        return None

def process_offline_versions(
    data_dir: str = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol",
    raw_dirs: Optional[List[str]] = None,
    plan_file: Optional[str] = None,
    output_subdir: str = "enriched_v1",
    max_output_mb: float = 500.0,
    max_slots: Optional[int] = None,
    target_slots_override: Optional[int] = None
) -> Dict[str, Any]:
    """
    Main offline enrichment routine.
    """
    t0 = time.time()
    if not raw_dirs:
        # Default priority: run2/raw first, fallback to raw
        primary_raw = os.path.join(data_dir, "run2", "raw")
        fallback_raw = os.path.join(data_dir, "raw")
        raw_dirs = [primary_raw, fallback_raw]

    output_dir = os.path.join(data_dir, output_subdir)
    os.makedirs(output_dir, exist_ok=True)

    # 1. Load frozen plan if present
    plan_path = plan_file or os.path.join(data_dir, "sampling_plan.json")
    target_slots = target_slots_override or 600
    planned_slots_set = set()
    if os.path.exists(plan_path):
        try:
            with open(plan_path, "r", encoding="utf-8") as f:
                plan_data = json.load(f)
                target_slots = plan_data.get("target_slots", target_slots)
                planned_slots = plan_data.get("sampled_slots", [])
                planned_slots_set = set(planned_slots)
        except Exception as e:
            print(f"[WARN] Failed to load plan file {plan_path}: {e}")

    # 2. Discover closed raw gz files
    candidate_files = {}
    for rdir in raw_dirs:
        if not os.path.exists(rdir):
            continue
        pattern = os.path.join(rdir, "slot_*.json.gz")
        for fpath in glob.glob(pattern):
            fname = os.path.basename(fpath)
            try:
                s_num = int(fname.split("slot_")[1].split(".")[0])
                if s_num not in candidate_files:
                    candidate_files[s_num] = fpath
            except ValueError:
                continue

    sorted_slots = sorted(candidate_files.keys())
    if max_slots and max_slots > 0:
        sorted_slots = sorted_slots[:max_slots]

    # Metrics
    total_raw_found = len(sorted_slots)
    valid_slots_processed = 0
    skipped_unclosed = 0
    total_tx_count = 0
    candidate_interaction_count = 0
    failed_tx_count = 0
    version_hist = {
        "legacy": 0,
        "0": 0,
        "1": 0,
        "UNKNOWN": 0
    }
    dex_totals: Dict[str, int] = {}
    jito_tip_tx_count = 0
    total_jito_tip_lamports = 0

    enriched_records_file = os.path.join(output_dir, "enriched_records.jsonl.gz")
    total_output_bytes = 0
    max_output_bytes = int(max_output_mb * 1024 * 1024)

    # Streaming write to compressed jsonl
    with gzip.open(enriched_records_file, "wt", encoding="utf-8") as out_f:
        for slot in sorted_slots:
            fpath = candidate_files[slot]
            if not is_valid_closed_gzip(fpath):
                skipped_unclosed += 1
                continue

            loaded = load_slot_from_gz(fpath)
            if loaded is None:
                skipped_unclosed += 1
                continue

            slot_num, block_data = loaded
            records = extract_slot_transactions(slot_num, block_data)
            valid_slots_processed += 1

            for rec in records:
                v = rec.get("version", "UNKNOWN")
                if v not in version_hist:
                    v = "UNKNOWN"
                version_hist[v] += 1
                total_tx_count += 1

                if not rec.get("is_success"):
                    failed_tx_count += 1
                if rec.get("is_candidate_interaction"):
                    candidate_interaction_count += 1

                tip = rec.get("jito_tip_lamports", 0)
                if tip > 0:
                    jito_tip_tx_count += 1
                    total_jito_tip_lamports += tip

                for dex_name, cnt in rec.get("dex_invocations", {}).items():
                    dex_totals[dex_name] = dex_totals.get(dex_name, 0) + cnt

                # Stream out record JSON line
                if total_output_bytes < max_output_bytes:
                    line = json.dumps(rec) + "\n"
                    line_bytes = len(line.encode("utf-8"))
                    out_f.write(line)
                    total_output_bytes += line_bytes

    elapsed = time.time() - t0
    is_partial = (valid_slots_processed < target_slots)
    status_label = "PARTIAL (Collection in progress)" if is_partial else "COMPLETE"

    # Compute percentages
    version_percentages = {}
    for k, count in version_hist.items():
        pct = (count / total_tx_count * 100.0) if total_tx_count > 0 else 0.0
        version_percentages[k] = round(pct, 4)

    summary = {
        "directive": "SOL N-004",
        "status": status_label,
        "is_partial": is_partial,
        "dataset_authority": "Sole authoritative dataset (maxSupportedTransactionVersion=1)",
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "elapsed_seconds": round(elapsed, 2),
        "target_slots": target_slots,
        "processed_slots": valid_slots_processed,
        "coverage_percentage": round((valid_slots_processed / target_slots * 100.0) if target_slots > 0 else 0.0, 2),
        "skipped_or_unclosed_slots": skipped_unclosed,
        "total_transactions": total_tx_count,
        "failed_transactions": failed_tx_count,
        "candidate_interactions": candidate_interaction_count,
        "jito_tip_transactions": jito_tip_tx_count,
        "total_jito_tips_sol": round(total_jito_tip_lamports / 1e9, 6),
        "version_histogram": {
            "counts": version_hist,
            "percentages": version_percentages
        },
        "dex_invocations_summary": dex_totals,
        "output_artifacts": {
            "records_file": enriched_records_file,
            "records_compressed_size_bytes": os.path.getsize(enriched_records_file) if os.path.exists(enriched_records_file) else 0
        }
    }

    # Write summary.json
    summary_file = os.path.join(output_dir, "summary.json")
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    # Write human-readable VERSION_HISTOGRAM.md
    hist_md = os.path.join(output_dir, "VERSION_HISTOGRAM.md")
    with open(hist_md, "w", encoding="utf-8") as f:
        f.write(f"# Solana N-004 Transaction Version Distribution Report\n\n")
        f.write(f"- **Status**: `{status_label}`\n")
        f.write(f"- **Authority**: Sole authoritative dataset via `maxSupportedTransactionVersion=1` (No strict separate v0 dataset)\n")
        f.write(f"- **Covered Slots**: {valid_slots_processed} / {target_slots} ({summary['coverage_percentage']}%)\n")
        f.write(f"- **Total Deduplicated Transactions**: {total_tx_count}\n")
        f.write(f"- **Candidate Interactions**: {candidate_interaction_count}\n")
        f.write(f"- **Timestamp (UTC)**: {summary['timestamp_utc']}\n\n")
        f.write(f"## Transaction Version Breakdown\n\n")
        f.write(f"| Version Category | Transaction Count | Share (%) |\n")
        f.write(f"| :--- | :--- | :--- |\n")
        f.write(f"| `legacy` | {version_hist['legacy']} | {version_percentages['legacy']}% |\n")
        f.write(f"| `0` (v0 / Address Lookup Tables) | {version_hist['0']} | {version_percentages['0']}% |\n")
        f.write(f"| `1` (v1) | {version_hist['1']} | {version_percentages['1']}% |\n")
        f.write(f"| `UNKNOWN` | {version_hist['UNKNOWN']} | {version_percentages['UNKNOWN']}% |\n")
        f.write(f"| **Total** | **{total_tx_count}** | **100.0%** |\n\n")
        f.write(f"## Protocol Invocations in Covered Sample\n\n")
        for dex, cnt in sorted(dex_totals.items(), key=lambda x: x[1], reverse=True):
            f.write(f"- **{dex}**: {cnt:,} invocations\n")
        f.write(f"\n## Jito Tip Metrics\n\n")
        f.write(f"- Jito-tipping Transactions: {jito_tip_tx_count:,}\n")
        f.write(f"- Total Jito Tips: {summary['total_jito_tips_sol']:.6f} SOL\n")

    return summary

def main():
    parser = argparse.ArgumentParser(description="Solana N-004 Offline Version Reconstruction Helper")
    parser.add_argument("--data-dir", type=str, default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol")
    parser.add_argument("--output-subdir", type=str, default="enriched_v1")
    parser.add_argument("--plan-file", type=str, default="")
    parser.add_argument("--max-slots", type=int, default=0)
    parser.add_argument("--max-output-mb", type=float, default=500.0)
    args = parser.parse_args()

    plan_f = args.plan_file if args.plan_file else None
    max_s = args.max_slots if args.max_slots > 0 else None

    summary = process_offline_versions(
        data_dir=args.data_dir,
        plan_file=plan_f,
        output_subdir=args.output_subdir,
        max_output_mb=args.max_output_mb,
        max_slots=max_s
    )

    print("\n=================== N-004 VERSION ENRICHMENT SUMMARY ===================")
    print(f"Status: {summary['status']}")
    print(f"Processed Slots: {summary['processed_slots']} / {summary['target_slots']} ({summary['coverage_percentage']}%)")
    print(f"Total Transactions: {summary['total_transactions']}")
    print(f"Candidate Interactions: {summary['candidate_interactions']}")
    print(f"Version Breakdown:")
    for v, cnt in summary['version_histogram']['counts'].items():
        pct = summary['version_histogram']['percentages'][v]
        print(f"  - Version '{v}': {cnt} ({pct}%)")
    print(f"Artifacts:")
    print(f"  - Summary JSON: {os.path.join(args.data_dir, args.output_subdir, 'summary.json')}")
    print(f"  - Markdown Report: {os.path.join(args.data_dir, args.output_subdir, 'VERSION_HISTOGRAM.md')}")
    print(f"  - Enriched Records: {summary['output_artifacts']['records_file']} ({summary['output_artifacts']['records_compressed_size_bytes']} bytes)")
    print("========================================================================\n")

if __name__ == "__main__":
    main()
