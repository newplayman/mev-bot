#!/usr/bin/env python3
"""Rebuild bounded G024 candidate/receipt diagnostics from immutable raw files.

This deliberately does not infer pool identity or a closed executable route.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

CHAINS = ("arbitrum", "unichain", "ink")
RAW_FILES = ("probe_evidence.json", "all_swap_logs.json", "candidates_manifest.json", "receipts.json")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def hexint(value):
    if value is None:
        return None
    if isinstance(value, int):
        return value
    return int(value, 16) if isinstance(value, str) and value.startswith("0x") else int(value)


def fee_fields(receipt: dict) -> dict:
    """Return exact raw receipt fee components; absent L1 fee remains UNKNOWN."""
    gas_used = hexint(receipt.get("gasUsed"))
    effective = hexint(receipt.get("effectiveGasPrice"))
    l1_raw = receipt.get("l1Fee")
    l1_fee = hexint(l1_raw) if l1_raw is not None else None
    execution_fee = gas_used * effective if gas_used is not None and effective is not None else None
    total_fee = execution_fee + l1_fee if execution_fee is not None and l1_fee is not None else None
    return {
        "gas_used": gas_used,
        "effective_gas_price_wei": effective,
        "execution_fee_wei": execution_fee,
        "l1_fee_wei": l1_fee,
        "total_fee_wei": total_fee,
        "gas_used_for_l1_aux": hexint(receipt.get("gasUsedForL1")),
    }


def replay_chain(data_dir: Path, out_dir: Path, chain: str) -> dict:
    raw = data_dir / chain / "raw"
    result = data_dir / chain / "result"
    manifest = json.loads((raw / "candidates_manifest.json").read_text())
    receipts = json.loads((raw / "receipts.json").read_text())
    logs = json.loads((raw / "all_swap_logs.json").read_text())
    old_diag = json.loads((result / "final_census.json").read_text())
    old_candidates = json.loads((result / "preliminary_cyclic.json").read_text())

    counts = Counter(log.get("transactionHash", "").lower() for log in logs)
    counts.pop("", None)
    all_candidates = sorted(tx for tx, n in counts.items() if n >= 2)
    salt = manifest["salt"]
    selected = sorted(all_candidates, key=lambda tx: hashlib.sha256((tx.lower() + salt).encode()).hexdigest())[:300]
    receipt_keys = {k.lower(): v for k, v in receipts.items()}
    missing_receipts = [tx for tx in selected if tx not in receipt_keys]
    surplus_by_tx = {x["txHash"].lower(): x for x in old_candidates["cyclic_txs"]}
    from_counts, to_counts = Counter(), Counter()
    cases = []
    for tx in selected:
        rc = receipt_keys.get(tx)
        if rc is None:
            cases.append({"tx_hash": tx, "classification": "UNKNOWN_MISSING_RECEIPT", "swap_logs": counts[tx]})
            continue
        sender, recipient = rc.get("from"), rc.get("to")
        if sender:
            from_counts[sender.lower()] += 1
        if recipient:
            to_counts[recipient.lower()] += 1
        prior = surplus_by_tx.get(tx)
        cases.append({
            "tx_hash": tx,
            "from_signer": sender,
            "to_recipient": recipient,
            "block_number": hexint(rc.get("blockNumber")),
            "transaction_index": hexint(rc.get("transactionIndex")),
            "status": hexint(rc.get("status")),
            "swap_log_count": counts[tx],
            "surplus_candidate_tokens": prior.get("pos_tokens") if prior else None,
            "classification": "UNKNOWN_ROUTE_AND_POOL_IDENTITY",
            **fee_fields(rc),
        })
    out_chain = out_dir / chain
    out_chain.mkdir(parents=True, exist_ok=True)
    json_path = out_chain / "cases.json"
    json_path.write_text(json.dumps(cases, indent=2, sort_keys=True) + "\n")
    csv_path = out_chain / "cases.csv"
    cols = ["tx_hash", "from_signer", "to_recipient", "block_number", "transaction_index", "status", "swap_log_count", "surplus_candidate_tokens", "classification", "gas_used", "effective_gas_price_wei", "execution_fee_wei", "l1_fee_wei", "total_fee_wei", "gas_used_for_l1_aux"]
    with csv_path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        for case in cases:
            row = dict(case)
            row["surplus_candidate_tokens"] = json.dumps(row.get("surplus_candidate_tokens"), sort_keys=True)
            writer.writerow(row)
    rank = lambda c: [{"address": a, "tx_count": n, "share_selected": n / len(selected) if selected else None} for a, n in c.most_common()]
    raw_hashes = {name: digest(raw / name) for name in RAW_FILES}
    prior_result_hashes = {
        "preliminary_cyclic.json": digest(result / "preliminary_cyclic.json"),
        "final_census.json": digest(result / "final_census.json"),
    }
    return {
        "chain": chain,
        "window_label_from_original": old_diag.get("window_utc"),
        "raw_swap_log_count": len(logs),
        "observed_block_timestamp_min_max": [min((hexint(x.get("blockTimestamp")) for x in logs if x.get("blockTimestamp")), default=None), max((hexint(x.get("blockTimestamp")) for x in logs if x.get("blockTimestamp")), default=None)],
        "distinct_swap_txs": len(set(counts)),
        "rederived_candidates_ge_2_swap_logs": len(all_candidates),
        "manifest_candidates": manifest["total_candidates"],
        "candidate_set_matches_preserved_manifest": all_candidates == sorted(x.lower() for x in manifest["candidates_all"]),
        "sample_rule": f"sha256(lowercase tx hash + {salt}) ascending, first 300 or all if fewer",
        "selected_count": len(selected),
        "receipt_joined_count": len(selected) - len(missing_receipts),
        "missing_receipt_count": len(missing_receipts),
        "prior_balance_surplus_candidate_count_unverified": len(surplus_by_tx),
        "confirmed_closed_routes": 0,
        "route_classification": "All joined rows UNKNOWN_ROUTE_AND_POOL_IDENTITY; no registry/token metadata/ordered pool-leg validation in preserved raw bundle",
        "signer_from_top5": rank(from_counts)[:5],
        "recipient_to_top5": rank(to_counts)[:5],
        "sampled_reverts": sum(1 for x in cases if x.get("status") == 0),
        "raw_sha256": raw_hashes,
        "prior_result_sha256": prior_result_hashes,
        "cases_json_sha256": digest(json_path),
        "cases_csv_sha256": digest(csv_path),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    args = ap.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    summaries = [replay_chain(args.data_dir, args.out_dir, c) for c in CHAINS]
    manifest = {"generated_utc": datetime.now(timezone.utc).isoformat(), "rpc_calls_this_run": 0, "historical_rpc_attempt_count": "UNKNOWN", "chains": summaries}
    path = args.out_dir / "replay_manifest.json"
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"output": str(args.out_dir), "chains": [{"chain": x["chain"], "selected": x["selected_count"], "joined": x["receipt_joined_count"], "surplus_candidates_unverified": x["prior_balance_surplus_candidate_count_unverified"], "confirmed_closed_routes": 0} for x in summaries], "manifest_sha256": digest(path)}, indent=2))


if __name__ == "__main__":
    main()
