#!/usr/bin/env python3
"""
Standalone tiny streaming summarizer for AVAX SHORT S3.
Streams full_txs.jsonl, computes derived counts, breakdowns, WAVAX subsets,
and outputs summary.json and per-tx subset CSV with dynamic UTC timestamps.
Zero external network calls, bounded memory.
"""
import sys
import os
import json
import csv
import hashlib
import datetime as dt
from pathlib import Path

WAVAX = "0xb31f66aa3c1e785363f0875a1b74e27b85fd66c7"

def sha256_file(filepath):
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()

def main():
    base_dir = Path(__file__).resolve().parent
    s2_dir = base_dir.parent / "S2"
    full_txs_path = s2_dir / "full_txs.jsonl"
    full_summary_path = s2_dir / "full_summary.json"

    if not full_txs_path.exists():
        sys.exit(f"Error: missing input {full_txs_path}")

    # Check S2 hashes
    s2_full_txs_sha256 = sha256_file(full_txs_path)
    s2_full_summary_sha256 = sha256_file(full_summary_path) if full_summary_path.exists() else "UNKNOWN"

    run_start_utc = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    candidates_all = 0
    status_0x1_count = 0
    raw_cyclic_count = 0
    lp_op_all_count = 0
    native_value_all_count = 0
    eligible_count = 0
    excluded_count = 0
    missing_tx_count = 0
    missing_receipt_count = 0

    missing_gas_count = 0
    missing_value_count = 0

    eligible_gas_native_sum = 0.0

    # In raw cyclic set (308)
    cyc_lp_only = 0
    cyc_native_only = 0
    cyc_lp_and_native = 0
    cyc_neither = 0 # 278 preprice eligible

    # Subsets: WAVAX-only
    wavax_cyc_count = 0
    wavax_cyc_gross_native = 0.0
    wavax_cyc_gas_native = 0.0

    wavax_el_count = 0
    wavax_el_gross_native = 0.0
    wavax_el_gas_native = 0.0

    csv_rows = []

    with open(full_txs_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            candidates_all += 1
            row = json.loads(line)

            tx_hash = row.get("tx_hash")
            st = row.get("status")
            if st == "0x1":
                status_0x1_count += 1

            c = bool(row.get("raw_cyclic"))
            lp = bool(row.get("lp_op"))
            val = row.get("tx_value_native")
            has_val = (val != "UNKNOWN" and val is not None and float(val) > 0)
            el = bool(row.get("eligible_before_price_suspect_validation"))
            ex = bool(row.get("excluded_or_unknown"))
            mtx = bool(row.get("missing_tx"))
            mrc = bool(row.get("missing_receipt"))
            gas = row.get("gas_native")
            wg = row.get("wavax_gross_native")

            if gas == "UNKNOWN" or gas is None:
                missing_gas_count += 1
            if val == "UNKNOWN" or val is None:
                missing_value_count += 1

            if c:
                raw_cyclic_count += 1
            if lp:
                lp_op_all_count += 1
            if has_val:
                native_value_all_count += 1
            if el:
                eligible_count += 1
                if isinstance(gas, (int, float)):
                    eligible_gas_native_sum += float(gas)
            if ex:
                excluded_count += 1
            if mtx:
                missing_tx_count += 1
            if mrc:
                missing_receipt_count += 1

            if c:
                if lp and has_val:
                    cyc_lp_and_native += 1
                elif lp:
                    cyc_lp_only += 1
                elif has_val:
                    cyc_native_only += 1
                else:
                    cyc_neither += 1

                if wg != "UNKNOWN" and wg is not None:
                    wavax_cyc_count += 1
                    wavax_cyc_gross_native += float(wg)
                    if isinstance(gas, (int, float)):
                        wavax_cyc_gas_native += float(gas)

            if el:
                if wg != "UNKNOWN" and wg is not None:
                    wavax_el_count += 1
                    wavax_el_gross_native += float(wg)
                    if isinstance(gas, (int, float)):
                        wavax_el_gas_native += float(gas)

            # Collect raw cyclic or eligible transactions for the CSV subset
            if c or el:
                csv_rows.append({
                    "tx_hash": tx_hash,
                    "block_number": row.get("block_number"),
                    "status": st,
                    "raw_cyclic": c,
                    "lp_op": lp,
                    "has_native_value": has_val,
                    "eligible_before_price_validation": el,
                    "candidate_bot_address": "UNKNOWN", # frozen JSON row has no address fields; do not invent
                    "candidate_eoa_address": "UNKNOWN", # frozen JSON row has no address fields; do not invent
                    "gas_native": gas if gas is not None else "UNKNOWN",
                    "tx_value_native": val if val is not None else "UNKNOWN",
                    "wavax_gross_native": wg if wg is not None else "UNKNOWN",
                    "wavax_gross_assumption": row.get("wavax_gross_assumption", "UNKNOWN")
                })

    csv_out_path = base_dir / "cyclic_and_eligible_subset.csv"
    with open(csv_out_path, "w", newline="", encoding="utf-8") as f:
        fieldnames = [
            "tx_hash", "block_number", "status", "raw_cyclic", "lp_op",
            "has_native_value", "eligible_before_price_validation",
            "candidate_bot_address", "candidate_eoa_address",
            "gas_native", "tx_value_native", "wavax_gross_native", "wavax_gross_assumption"
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(csv_rows)

    run_end_utc = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    summary_data = {
        "stage": "SHORT_S3_OFFLINE_SUMMARY",
        "start_time_utc": run_start_utc,
        "end_time_utc": run_end_utc,
        "source_s2_artifacts": {
            "full_summary_sha256": s2_full_summary_sha256,
            "full_txs_sha256": s2_full_txs_sha256
        },
        "all_candidates_count": candidates_all,
        "status_all_0x1": (status_0x1_count == candidates_all),
        "derived_counts": {
            "all_candidates": candidates_all,
            "status_0x1": status_0x1_count,
            "raw_cyclic": raw_cyclic_count,
            "lp_op_in_all_candidates": lp_op_all_count,
            "native_value_in_all_candidates": native_value_all_count,
            "eligible_before_price_suspect_validation": eligible_count,
            "excluded_or_unknown": excluded_count,
            "missing_tx": missing_tx_count,
            "missing_receipt": missing_receipt_count,
            "missing_gas_count": missing_gas_count,
            "missing_tx_value_count": missing_value_count
        },
        "raw_cyclic_breakdown": {
            "raw_cyclic_total": raw_cyclic_count,
            "lp_only": cyc_lp_only,
            "native_only": cyc_native_only,
            "lp_and_native": cyc_lp_and_native,
            "eligible_disjoint": cyc_neither,
            "verification_sum": cyc_lp_only + cyc_native_only + cyc_lp_and_native + cyc_neither
        },
        "address_attribution_audit": {
            "candidate_bot_address": "UNKNOWN (frozen JSON row has no address fields; do not invent)",
            "candidate_eoa_address": "UNKNOWN (frozen JSON row has no address fields; do not invent)"
        },
        "native_gas_totals": {
            "eligible_278_gas_native_sum": round(eligible_gas_native_sum, 8)
        },
        "wavax_only_subsets": {
            "cyclic_wavax_only": {
                "count": wavax_cyc_count,
                "gross_native": round(wavax_cyc_gross_native, 8),
                "gas_native": round(wavax_cyc_gas_native, 8),
                "gross_minus_gas_native": round(wavax_cyc_gross_native - wavax_cyc_gas_native, 8),
                "assumption": "configured_WAVAX_address_and_18_decimals_assumed; cached_onchain_decimals_not_verified"
            },
            "eligible_wavax_only": {
                "count": wavax_el_count,
                "gross_native": round(wavax_el_gross_native, 8),
                "gas_native": round(wavax_el_gas_native, 8),
                "gross_minus_gas_native": round(wavax_el_gross_native - wavax_el_gas_native, 8),
                "assumption": "configured_WAVAX_address_and_18_decimals_assumed; cached_onchain_decimals_not_verified"
            }
        },
        "economic_and_pricing_boundaries": {
            "non_wavax_cyclic_count": raw_cyclic_count - wavax_cyc_count,
            "non_wavax_eligible_count": eligible_count - wavax_el_count,
            "unknown_non_wavax_profits": "UNKNOWN (strictly UNKNOWN, not 0)",
            "native_usd_cash_profit_realized": "UNKNOWN (cannot be called realized cash profit without verified historical execution prices)",
            "all_chain_fully_costed_net": "UNKNOWN",
            "whole_window_usd": "UNKNOWN",
            "our_net_profit": "UNKNOWN"
        },
        "prior_stage3_frozen_proof_reference": {
            "failure_blocks_coverage": "17937/21622 (82.96% PARTIAL)",
            "actor_failure_receipts_count": 506,
            "actor_failure_gas_native": 1.388643,
            "attribution_note": "Stage3 failure fee is a partial cohort; must NOT be subtracted from WAVAX subsets with unproven actor assignment"
        },
        "output_artifacts": {
            "csv_path": str(csv_out_path.name),
            "csv_rows_count": len(csv_rows),
            "csv_sha256": sha256_file(csv_out_path)
        }
    }

    summary_out_path = base_dir / "summary.json"
    with open(summary_out_path, "w", encoding="utf-8") as f:
        json.dump(summary_data, f, indent=2)

    print(f"Summary written to {summary_out_path}")
    print(f"Subset CSV written to {csv_out_path}")
    print(f"Summary SHA256: {sha256_file(summary_out_path)}")
    print(f"CSV SHA256: {summary_data['output_artifacts']['csv_sha256']}")

if __name__ == "__main__":
    main()
