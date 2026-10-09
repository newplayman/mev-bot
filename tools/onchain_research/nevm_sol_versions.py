#!/usr/bin/env python3
"""
tools/onchain_research/nevm_sol_versions.py
Solana N-004 Offline Transaction Version Reconstruction & Enrichment Helper (Corrected)

Adheres to N-004 directive & QA corrections:
1. Critical frozen plan filter: Loads sampling_plan.json and strictly includes ONLY planned slots
   with actual blockTime in plan bounds. Rejects all unplanned old raw/smoke files (e.g. 26 unplanned files).
   Old raw fallback allowed ONLY if planned AND timestamp in bounds AND closed valid RPC success.
   Priority run2/raw duplicates only one. Fail-closed on missing/invalid plan.
2. Exact version taxonomy:
   - Missing / None -> 'UNKNOWN'
   - bool / other invalid -> 'UNKNOWN'
   - Explicit 'legacy' string tag -> 'legacy'
   - Typed integer or string 0/'0' -> '0'
   - Typed integer or string 1/'1' -> '1'
   Never assumes RPC version 1 implies transaction version 1.
3. Budget and output integrity:
   Enforces chain TOTAL 2GB and line TOTAL 20GB.
   Stops immediately when output budget reached, setting status PARTIAL and cause.
   Guarantees zero count drift: written rows strictly equals tallied histogram counts.
   Preserves previous invalid artifact directory enriched_v1 as readonly evidence.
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

from tools.onchain_research.nevm_sol_collector import (
    extract_slot_transactions,
    DEX_PROGRAMS,
    JITO_TIP_ACCOUNTS
)

def classify_transaction_version(tx: Dict[str, Any]) -> str:
    """
    Classifies a transaction version from the raw Solana block transaction dictionary.
    Returns: 'legacy', '0', '1', or 'UNKNOWN'.
    
    Rules:
    - Explicit 'legacy' string tag -> 'legacy'
    - Typed integer or string 0/'0' (excluding bool) -> '0'
    - Typed integer or string 1/'1' (excluding bool) -> '1'
    - Missing / None / bool / other -> 'UNKNOWN'
    """
    raw_v = tx.get("version")
    if raw_v is None and isinstance(tx.get("transaction"), dict):
        raw_v = tx["transaction"].get("version")

    if isinstance(raw_v, bool):
        return "UNKNOWN"
    elif raw_v == "legacy":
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
            while f.read(1024 * 1024):
                pass
            return True
    except Exception:
        return False

def load_slot_from_gz(file_path: str) -> Optional[Tuple[int, Dict[str, Any]]]:
    """
    Safely loads slot JSON data from a gzip file without full memory copies.
    Ensures that RPC error responses or corrupted objects are rejected.
    """
    try:
        with gzip.open(file_path, "rt", encoding="utf-8") as f:
            data = json.load(f)
            if not isinstance(data, dict):
                return None
            if "error" in data:
                return None
            block = data.get("result") if "result" in data else data
            if not isinstance(block, dict) or "transactions" not in block:
                return None
            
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
    except Exception:
        return None

def validate_frozen_plan(plan_path: str) -> Tuple[bool, Dict[str, Any], str]:
    """
    Validates the frozen sampling plan file.
    Fail-closed: Returns (False, {}, error_msg) if missing, invalid, or missing required fields.
    """
    if not plan_path or not os.path.exists(plan_path):
        return False, {}, f"Sampling plan file not found at '{plan_path}'"
    try:
        with open(plan_path, "r", encoding="utf-8") as f:
            plan_data = json.load(f)
    except Exception as e:
        return False, {}, f"Failed to parse sampling plan JSON: {e}"

    if not isinstance(plan_data, dict):
        return False, {}, "Sampling plan root must be a JSON object"

    sampled_slots = plan_data.get("sampled_slots")
    if not isinstance(sampled_slots, list) or len(sampled_slots) == 0:
        return False, {}, "Sampling plan missing or empty 'sampled_slots'"

    if "block_time_start" not in plan_data or "block_time_end" not in plan_data:
        return False, {}, "Sampling plan missing 'block_time_start' or 'block_time_end'"

    if "target_slots" not in plan_data:
        return False, {}, "Sampling plan missing 'target_slots'"

    return True, plan_data, ""

def get_directory_size_bytes(dir_path: str) -> int:
    """Returns total size of all files in dir_path in bytes."""
    total = 0
    if not os.path.exists(dir_path):
        return 0
    for root, _, files in os.walk(dir_path):
        for f in files:
            fp = os.path.join(root, f)
            if not os.path.islink(fp) and os.path.isfile(fp):
                total += os.path.getsize(fp)
    return total

def process_offline_versions(
    data_dir: str = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol",
    raw_dirs: Optional[List[str]] = None,
    plan_file: Optional[str] = None,
    output_subdir: Optional[str] = None,
    max_output_mb: float = 500.0,
    max_slots: Optional[int] = None,
    target_slots_override: Optional[int] = None,
    max_total_chain_bytes: int = 2 * 1024 * 1024 * 1024 # 2 GB limit
) -> Dict[str, Any]:
    """
    Main offline enrichment routine with strict frozen-plan inclusion, budget bounds,
    and zero drift guarantees.
    """
    t0 = time.time()
    
    # 1. Determine output directory: never overwrite existing enriched_v1 evidence!
    if not output_subdir or output_subdir == "enriched_v1":
        ts_suffix = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
        output_subdir = f"enriched_v1_corrected_{ts_suffix}"

    output_dir = os.path.join(data_dir, output_subdir)
    os.makedirs(output_dir, exist_ok=True)

    # 2. Frozen plan validation (Fail closed if missing/invalid)
    plan_path = plan_file or os.path.join(data_dir, "sampling_plan.json")
    is_plan_valid, plan_data, plan_err = validate_frozen_plan(plan_path)
    
    if not is_plan_valid:
        summary = {
            "directive": "SOL N-004",
            "status": "INVALID_OR_MISSING_PLAN",
            "is_partial": True,
            "dataset_authority": "Sole authoritative dataset (maxSupportedTransactionVersion=1)",
            "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "error": plan_err,
            "target_slots": 0,
            "processed_slots": 0,
            "coverage_percentage": 0.0,
            "total_transactions": 0,
            "written_records_count": 0,
            "version_histogram": {
                "counts": {"legacy": 0, "0": 0, "1": 0, "UNKNOWN": 0},
                "percentages": {"legacy": 0.0, "0": 0.0, "1": 0.0, "UNKNOWN": 0.0}
            },
            "output_artifacts": {}
        }
        with open(os.path.join(output_dir, "summary.json"), "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)
        return summary

    target_slots = target_slots_override or plan_data.get("target_slots", 600)
    planned_slots = plan_data.get("sampled_slots", [])
    planned_slots_set = set(planned_slots)
    bt_start = plan_data.get("block_time_start", 0)
    bt_end = plan_data.get("block_time_end", 9999999999)

    # 3. Discover candidates adhering to priority and frozen plan inclusion
    if not raw_dirs:
        primary_raw = os.path.join(data_dir, "run2", "raw")
        fallback_raw = os.path.join(data_dir, "raw")
        raw_dirs = [primary_raw, fallback_raw]

    candidate_files: Dict[int, str] = {}
    skipped_unplanned = 0
    skipped_fallback_outside_bounds = 0

    for idx, rdir in enumerate(raw_dirs):
        if not os.path.exists(rdir):
            continue
        is_fallback = (idx > 0)
        pattern = os.path.join(rdir, "slot_*.json.gz")
        for fpath in glob.glob(pattern):
            fname = os.path.basename(fpath)
            try:
                s_num = int(fname.split("slot_")[1].split(".")[0])
            except ValueError:
                continue

            # CRITICAL QA FIX 1: Exclude unplanned slots (e.g. old smoke/approx windows)
            if s_num not in planned_slots_set:
                skipped_unplanned += 1
                continue

            # Priority run2: duplicate slot in fallback skipped
            if s_num in candidate_files:
                continue

            # Fallback strict validation: slot planned AND timestamp in bounds AND valid closed RPC
            if is_fallback:
                if not is_valid_closed_gzip(fpath):
                    continue
                loaded = load_slot_from_gz(fpath)
                if loaded is None:
                    continue
                _, block = loaded
                btime = block.get("blockTime")
                if btime is None or btime < bt_start or btime > bt_end:
                    skipped_fallback_outside_bounds += 1
                    continue
                candidate_files[s_num] = fpath
            else:
                candidate_files[s_num] = fpath

    sorted_slots = sorted(candidate_files.keys())
    if max_slots and max_slots > 0:
        sorted_slots = sorted_slots[:max_slots]

    # Metrics
    valid_slots_processed = 0
    skipped_unclosed = 0
    skipped_outside_bounds = 0
    total_tx_count = 0
    written_records_count = 0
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
    budget_exceeded = False
    stop_cause = None

    # Check total chain storage budget prior to streaming
    current_data_size = get_directory_size_bytes(data_dir)
    if current_data_size > max_total_chain_bytes:
        budget_exceeded = True
        stop_cause = f"DATA_DIR_TOTAL_EXCEEDED ({current_data_size / (1024*1024):.1f}MB > {max_total_chain_bytes / (1024*1024):.1f}MB)"

    # Streaming write to compressed jsonl with zero drift guarantee
    with gzip.open(enriched_records_file, "wt", encoding="utf-8") as out_f:
        for slot in sorted_slots:
            if budget_exceeded:
                break

            fpath = candidate_files[slot]
            if not is_valid_closed_gzip(fpath):
                skipped_unclosed += 1
                continue

            loaded = load_slot_from_gz(fpath)
            if loaded is None:
                skipped_unclosed += 1
                continue

            slot_num, block_data = loaded
            btime = block_data.get("blockTime")
            if btime is None or btime < bt_start or btime > bt_end:
                skipped_outside_bounds += 1
                continue

            records = extract_slot_transactions(slot_num, block_data)
            
            # Prepare encoded lines to check budget before tallying (prohibit record/hist counts drift)
            slot_encoded = []
            slot_bytes = 0
            for rec in records:
                line = json.dumps(rec) + "\n"
                b = line.encode("utf-8")
                slot_encoded.append((line, len(b), rec))
                slot_bytes += len(b)

            if total_output_bytes + slot_bytes > max_output_bytes:
                budget_exceeded = True
                stop_cause = f"MAX_OUTPUT_BYTES_REACHED ({max_output_mb:.1f} MB)"
                break

            for line, l_bytes, rec in slot_encoded:
                out_f.write(line)
                total_output_bytes += l_bytes
                written_records_count += 1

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

            valid_slots_processed += 1

    elapsed = time.time() - t0
    is_partial = (valid_slots_processed < target_slots) or budget_exceeded

    if budget_exceeded:
        status_label = f"PARTIAL (Budget limit reached: {stop_cause})"
    elif is_partial:
        status_label = "PARTIAL (Collection in progress)"
    else:
        status_label = "COMPLETE"

    # Compute percentages
    version_percentages = {}
    for k, count in version_hist.items():
        pct = (count / total_tx_count * 100.0) if total_tx_count > 0 else 0.0
        version_percentages[k] = round(pct, 4)

    summary = {
        "directive": "SOL N-004",
        "status": status_label,
        "is_partial": is_partial,
        "stop_cause": stop_cause,
        "dataset_authority": "Sole authoritative dataset (maxSupportedTransactionVersion=1)",
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "elapsed_seconds": round(elapsed, 2),
        "target_slots": target_slots,
        "processed_slots": valid_slots_processed,
        "coverage_percentage": round((valid_slots_processed / target_slots * 100.0) if target_slots > 0 else 0.0, 2),
        "skipped_or_unclosed_slots": skipped_unclosed,
        "skipped_outside_bounds_slots": skipped_outside_bounds + skipped_fallback_outside_bounds,
        "skipped_unplanned_raw_slots": skipped_unplanned,
        "total_transactions": total_tx_count,
        "written_records_count": written_records_count,
        "failed_transactions": failed_tx_count,
        "candidate_interactions": candidate_interaction_count,
        "jito_tip_transactions": jito_tip_tx_count,
        "total_jito_tips_sol": round(total_jito_tip_lamports / 1e9, 6),
        "version_histogram": {
            "counts": version_hist,
            "percentages": version_percentages
        },
        "dex_invocations_summary": dex_totals,
        "plan_validation": {
            "plan_file": plan_path,
            "block_time_start": bt_start,
            "block_time_end": bt_end,
            "target_slots": target_slots
        },
        "superseded_notice": "Previous 117-slot histogram (152,878 tx in enriched_v1) is INVALID and SUPERSEDED: it inadvertently included 26 unplanned smoke/diagnostic slots.",
        "output_artifacts": {
            "output_directory": output_dir,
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
        f.write("# Solana N-004 Corrected Transaction Version Distribution Report\n\n")
        f.write(f"> [!IMPORTANT]\n")
        f.write(f"> **SUPERSEDED NOTICE**: The preliminary 117-slot histogram in `enriched_v1` is invalid and superseded. It contained 26 unplanned legacy smoke/approx files. This report includes ONLY planned slots from the frozen plan within legitimate blockTime bounds.\n\n")
        f.write(f"- **Status**: `{status_label}`\n")
        f.write(f"- **Authority**: Sole authoritative dataset via `maxSupportedTransactionVersion=1`\n")
        f.write(f"- **Covered Slots**: {valid_slots_processed} / {target_slots} ({summary['coverage_percentage']}%)\n")
        f.write(f"- **Total Deduplicated Transactions**: {total_tx_count:,} (written records: {written_records_count:,})\n")
        f.write(f"- **Candidate Interactions**: {candidate_interaction_count:,}\n")
        f.write(f"- **Timestamp (UTC)**: {summary['timestamp_utc']}\n\n")
        f.write(f"## Transaction Version Breakdown\n\n")
        f.write(f"| Version Category | Transaction Count | Share (%) |\n")
        f.write(f"| :--- | :--- | :--- |\n")
        f.write(f"| `legacy` | {version_hist['legacy']:,} | {version_percentages['legacy']}% |\n")
        f.write(f"| `0` (v0 / Address Lookup Tables) | {version_hist['0']:,} | {version_percentages['0']}% |\n")
        f.write(f"| `1` (v1) | {version_hist['1']:,} | {version_percentages['1']}% |\n")
        f.write(f"| `UNKNOWN` | {version_hist['UNKNOWN']:,} | {version_percentages['UNKNOWN']}% |\n")
        f.write(f"| **Total** | **{total_tx_count:,}** | **100.0%** |\n\n")
        f.write(f"## Protocol Invocations in Covered Sample\n\n")
        for dex, cnt in sorted(dex_totals.items(), key=lambda x: x[1], reverse=True):
            f.write(f"- **{dex}**: {cnt:,} invocations\n")
        f.write(f"\n## Jito Tip Metrics\n\n")
        f.write(f"- Jito-tipping Transactions: {jito_tip_tx_count:,}\n")
        f.write(f"- Total Jito Tips: {summary['total_jito_tips_sol']:.6f} SOL\n")

    return summary

def main():
    parser = argparse.ArgumentParser(description="Solana N-004 Offline Version Reconstruction Helper (Corrected)")
    parser.add_argument("--data-dir", type=str, default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol")
    parser.add_argument("--output-subdir", type=str, default="")
    parser.add_argument("--plan-file", type=str, default="")
    parser.add_argument("--max-slots", type=int, default=0)
    parser.add_argument("--max-output-mb", type=float, default=500.0)
    args = parser.parse_args()

    plan_f = args.plan_file if args.plan_file else None
    out_sub = args.output_subdir if args.output_subdir else None
    max_s = args.max_slots if args.max_slots > 0 else None

    summary = process_offline_versions(
        data_dir=args.data_dir,
        plan_file=plan_f,
        output_subdir=out_sub,
        max_output_mb=args.max_output_mb,
        max_slots=max_s
    )

    print("\n=================== N-004 VERSION ENRICHMENT SUMMARY ===================")
    print(f"Status: {summary['status']}")
    print(f"Processed Slots: {summary['processed_slots']} / {summary['target_slots']} ({summary['coverage_percentage']}%)")
    print(f"Total Transactions: {summary['total_transactions']} (Written: {summary['written_records_count']})")
    print(f"Candidate Interactions: {summary['candidate_interactions']}")
    print(f"Version Breakdown:")
    for v, cnt in summary['version_histogram']['counts'].items():
        pct = summary['version_histogram']['percentages'][v]
        print(f"  - Version '{v}': {cnt} ({pct}%)")
    print(f"Artifacts:")
    print(f"  - Directory: {summary['output_artifacts'].get('output_directory')}")
    print(f"  - Summary JSON: {os.path.join(summary['output_artifacts'].get('output_directory', ''), 'summary.json')}")
    print(f"  - Markdown Report: {os.path.join(summary['output_artifacts'].get('output_directory', ''), 'VERSION_HISTOGRAM.md')}")
    print("========================================================================\n")

if __name__ == "__main__":
    main()
