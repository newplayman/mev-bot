#!/usr/bin/env python3
"""
XRPL raw data collector and mechanical field extractor for N-002.
Reads ledger data from XRPL JSON-RPC public endpoint (s2.ripple.com),
saves raw responses as gzip, extracts raw fields for later accounting.
No final accounting or attribution decisions are made in this script.
"""

import os
import sys
import json
import time
import gzip
import random
import hashlib
import argparse
import datetime
import urllib.request
import urllib.error

def query_rpc(url, method, params, timeout=30, max_retries=5, initial_backoff=2.0):
    payload = json.dumps({"method": method, "params": params}).encode('utf-8')
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "nevm-xrpl-collector/1.0"
    }
    backoff = initial_backoff
    for attempt in range(max_retries):
        try:
            req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
            start_t = time.time()
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
                latency_ms = (time.time() - start_t) * 1000.0
                return data, resp.status, latency_ms
        except urllib.error.HTTPError as e:
            if e.code == 429:
                print(f"[WARN] HTTP 429 rate limited. Backoff {backoff}s (attempt {attempt+1}/{max_retries})...", file=sys.stderr)
                time.sleep(backoff)
                backoff *= 2.0
            else:
                print(f"[WARN] HTTP Error {e.code}: {e.reason}. Backoff {backoff}s...", file=sys.stderr)
                time.sleep(backoff)
                backoff *= 2.0
        except Exception as e:
            print(f"[WARN] Network error {e}. Backoff {backoff}s...", file=sys.stderr)
            time.sleep(backoff)
            backoff *= 2.0
    return None, None, None

def extract_mechanical_fields(tx, ledger_index, close_time_human):
    """
    Mechanically extract raw fields without attribution judgments.
    """
    meta = tx.get("metaData", tx.get("meta", {}))
    tx_type = tx.get("TransactionType")
    account = tx.get("Account")
    destination = tx.get("Destination")
    fee_drops = tx.get("Fee")
    tx_hash = tx.get("hash")
    seq = tx.get("Sequence")
    result = meta.get("TransactionResult")
    
    # Analyze affected nodes mechanically
    account_root_changes = []
    ripplestate_changes = []
    offers_affected = 0
    amm_affected = 0
    
    affected_nodes = meta.get("AffectedNodes", [])
    for an in affected_nodes:
        action = list(an.keys())[0] # ModifiedNode, CreatedNode, DeletedNode
        node_body = an[action]
        entry_type = node_body.get("LedgerEntryType")
        
        if entry_type == "AccountRoot":
            ff = node_body.get("FinalFields", {})
            pf = node_body.get("PreviousFields", {})
            nf = node_body.get("NewFields", {})
            node_account = ff.get("Account") or nf.get("Account")
            if node_account == account:
                prev_bal = pf.get("Balance")
                final_bal = ff.get("Balance") or nf.get("Balance")
                diff = None
                if prev_bal is not None and final_bal is not None:
                    diff = int(final_bal) - int(prev_bal)
                account_root_changes.append({
                    "action": action,
                    "account": node_account,
                    "prev_balance_drops": prev_bal,
                    "final_balance_drops": final_bal,
                    "balance_diff_drops": diff
                })
        elif entry_type == "RippleState":
            ff = node_body.get("FinalFields", {})
            pf = node_body.get("PreviousFields", {})
            nf = node_body.get("NewFields", {})
            low_limit = ff.get("LowLimit", {}).get("issuer")
            high_limit = ff.get("HighLimit", {}).get("issuer")
            if account in (low_limit, high_limit):
                ripplestate_changes.append({
                    "action": action,
                    "low_limit": ff.get("LowLimit"),
                    "high_limit": ff.get("HighLimit"),
                    "prev_balance": pf.get("Balance"),
                    "final_balance": ff.get("Balance") or nf.get("Balance")
                })
        elif entry_type == "Offer":
            offers_affected += 1
        elif entry_type == "AMM":
            amm_affected += 1

    is_self_payment = (tx_type == "Payment" and account == destination and destination is not None)

    return {
        "ledger_index": ledger_index,
        "close_time_human": close_time_human,
        "hash": tx_hash,
        "TransactionType": tx_type,
        "Account": account,
        "Destination": destination,
        "is_self_payment": is_self_payment,
        "Fee_drops": fee_drops,
        "Sequence": seq,
        "TransactionResult": result,
        "SendMax": tx.get("SendMax"),
        "Amount": tx.get("Amount"),
        "DeliverMax": tx.get("DeliverMax"),
        "DeliveredAmount": meta.get("delivered_amount"),
        "Paths_length": len(tx.get("Paths", [])),
        "offers_affected": offers_affected,
        "amm_affected": amm_affected,
        "account_root_changes": account_root_changes,
        "ripplestate_changes": ripplestate_changes
    }

def main():
    parser = argparse.ArgumentParser(description="XRPL N-002 raw collector")
    parser.add_argument("--rpc-url", default="https://s2.ripple.com:51234/", help="JSON-RPC endpoint")
    parser.add_argument("--data-dir", default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xrpl", help="Output directory")
    parser.add_argument("--hours", type=float, default=24.0, help="Historical window in hours")
    parser.add_argument("--sample-rate", type=float, default=0.05, help="Uniform sampling rate (e.g. 0.05 = 5%%)")
    parser.add_argument("--sample-count", type=int, default=None, help="Explicit sample count override")
    parser.add_argument("--seed", type=int, default=20261010, help="Random seed for deterministic sampling")
    parser.add_argument("--throttle", type=float, default=2.0, help="Sleep seconds between RPC calls (default 2.0s <= 0.5rps)")
    parser.add_argument("--max-ledgers", type=int, default=None, help="Maximum ledgers to process before stopping")
    args = parser.parse_args()

    raw_dir = os.path.join(args.data_dir, "raw_ledgers")
    os.makedirs(raw_dir, exist_ok=True)
    extracted_path = os.path.join(args.data_dir, "extracted_txs.jsonl")
    progress_path = os.path.join(args.data_dir, "collector_progress.json")

    print(f"[{datetime.datetime.now(datetime.timezone.utc).isoformat()}] Collector starting. Endpoint: {args.rpc_url}")
    print(f"Data directory: {args.data_dir}")

    # Step 1: Query validated ledger
    info_bytes, status, lat = query_rpc(args.rpc_url, "server_info", [{}])
    if not info_bytes:
        print("[ERROR] Failed to query server_info. Exiting.", file=sys.stderr)
        sys.exit(1)
    
    info_json = json.loads(info_bytes.decode('utf-8'))
    validated_seq = info_json.get("result", {}).get("info", {}).get("validated_ledger", {}).get("seq")
    if not validated_seq:
        print("[ERROR] Could not find validated_ledger in server_info.", file=sys.stderr)
        sys.exit(1)
    
    # Approx 3.8s per ledger in XRPL. Hours to ledgers:
    total_ledgers_in_window = int((args.hours * 3600) / 3.8)
    start_seq = validated_seq - total_ledgers_in_window
    end_seq = validated_seq
    full_range = list(range(start_seq, end_seq + 1))

    # Deterministic sampling
    rng = random.Random(args.seed)
    if args.sample_count is not None:
        target_count = min(args.sample_count, len(full_range))
    else:
        target_count = max(1, int(len(full_range) * args.sample_rate))
    
    sampled_ledgers = sorted(rng.sample(full_range, target_count))
    if args.max_ledgers:
        sampled_ledgers = sampled_ledgers[:args.max_ledgers]

    print(f"Window: [{start_seq}, {end_seq}] (~{args.hours}h, {len(full_range)} total ledgers)")
    print(f"Sampling: seed={args.seed}, target_count={len(sampled_ledgers)} ({len(sampled_ledgers)/len(full_range)*100:.2f}%)")

    # Record plan metadata
    plan_meta = {
        "start_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "endpoint": args.rpc_url,
        "hours": args.hours,
        "seed": args.seed,
        "window_start_ledger": start_seq,
        "window_end_ledger": end_seq,
        "total_ledgers_in_window": len(full_range),
        "sampled_count": len(sampled_ledgers),
        "sample_rate": len(sampled_ledgers) / len(full_range),
        "throttle_seconds": args.throttle,
        "sampled_ledgers": sampled_ledgers
    }
    with open(progress_path, "w", encoding="utf-8") as f:
        json.dump(plan_meta, f, indent=2)

    extracted_file = open(extracted_path, "a", encoding="utf-8")
    
    processed_count = 0
    total_tx_count = 0
    tec_fail_count = 0
    self_payment_count = 0
    
    try:
        for idx, seq in enumerate(sampled_ledgers):
            gz_path = os.path.join(raw_dir, f"ledger_{seq}.json.gz")
            raw_bytes = None
            
            # Check cache
            if os.path.exists(gz_path):
                with gzip.open(gz_path, "rb") as gz_f:
                    raw_bytes = gz_f.read()
            else:
                time.sleep(args.throttle)
                raw_bytes, status, latency = query_rpc(
                    args.rpc_url, "ledger",
                    [{"ledger_index": seq, "transactions": True, "expand": True}]
                )
                if raw_bytes is None:
                    print(f"[WARN] Failed to fetch ledger {seq}. Skipping.", file=sys.stderr)
                    continue
                with gzip.open(gz_path, "wb") as gz_f:
                    gz_f.write(raw_bytes)

            # Mechanical extraction
            try:
                ledger_data = json.loads(raw_bytes.decode('utf-8'))
                ledger_obj = ledger_data.get("result", {}).get("ledger", {})
                txs = ledger_obj.get("transactions", [])
                close_time_human = ledger_obj.get("close_time_human", "")
                
                for tx in txs:
                    extracted = extract_mechanical_fields(tx, seq, close_time_human)
                    extracted_file.write(json.dumps(extracted, ensure_ascii=False) + "\n")
                    total_tx_count += 1
                    if extracted["is_self_payment"]:
                        self_payment_count += 1
                    if extracted["TransactionResult"] and extracted["TransactionResult"].startswith("tec"):
                        tec_fail_count += 1
            except Exception as e:
                print(f"[ERROR] Failed parsing ledger {seq}: {e}", file=sys.stderr)
            
            processed_count += 1
            if (idx + 1) % 20 == 0 or (idx + 1) == len(sampled_ledgers):
                extracted_file.flush()
                print(f"[{datetime.datetime.now(datetime.timezone.utc).isoformat()}] Progress: {idx+1}/{len(sampled_ledgers)} ledgers | Total txs: {total_tx_count} | Self-payments: {self_payment_count} | TEC fails: {tec_fail_count}")
    finally:
        extracted_file.close()
        plan_meta["completed_utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        plan_meta["processed_ledgers"] = processed_count
        plan_meta["total_tx_count"] = total_tx_count
        plan_meta["self_payment_count"] = self_payment_count
        plan_meta["tec_fail_count"] = tec_fail_count
        with open(progress_path, "w", encoding="utf-8") as f:
            json.dump(plan_meta, f, indent=2)

    print(f"[{datetime.datetime.now(datetime.timezone.utc).isoformat()}] Collector finished. Processed {processed_count} ledgers.")

if __name__ == "__main__":
    main()
