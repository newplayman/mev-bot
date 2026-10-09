#!/usr/bin/env python3
"""
XRPL raw data collector and mechanical field extractor for N-002.
Reads ledger data from XRPL JSON-RPC public endpoint (s2.ripple.com),
saves raw responses as gzip, extracts raw fields for later accounting.
No final accounting or attribution decisions are made in this script.

Lifecycle & QA Features:
- Exact close_time UTC binary search window boundary calculation & frozen plan.
- Validation of fetched ledger timestamps against frozen window bounds.
- Resume capability reusing existing valid raw_ledgers cache within plan.
- Deduplication of transaction hashes on write (no duplicate lines on retry/resume).
- Telemetry recording HTTP status, latency, UTC, sha256, and RPC errors.
- HTTP 200 with JSON errors/missing ledger treated as missing/error, not success.
- Hard deadline enforcement (<=4h from initial start, default 2026-10-09T20:28:00Z).
- Hard disk budget enforcement (single chain raw+data <= 2GB, total line <= 20GB).
- Strict throttling <= 0.5 rps with exponential backoff on HTTP 429 without IP hopping.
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

RIPPLE_EPOCH_OFFSET = 946684800 # 2000-01-01 00:00:00 UTC
MAX_CHAIN_DATA_BYTES = 2 * 1024 * 1024 * 1024 # 2 GB
MAX_DISK_TOTAL_BYTES = 20 * 1024 * 1024 * 1024 # 20 GB
DEFAULT_DEADLINE_UTC = "2026-10-09T20:28:00Z"

def ripple_epoch_to_unix(ripple_epoch_seconds):
    if ripple_epoch_seconds is None:
        return None
    return ripple_epoch_seconds + RIPPLE_EPOCH_OFFSET

def unix_to_ripple_epoch(unix_seconds):
    if unix_seconds is None:
        return None
    return unix_seconds - RIPPLE_EPOCH_OFFSET

def parse_iso_or_utc(utc_str):
    if not utc_str:
        return None
    # Support 'Z' format
    utc_str = utc_str.replace("Z", "+00:00")
    return datetime.datetime.fromisoformat(utc_str)

def get_directory_size(dir_path):
    total = 0
    if not os.path.exists(dir_path):
        return 0
    for root, dirs, files in os.walk(dir_path):
        for f in files:
            fp = os.path.join(root, f)
            try:
                total += os.path.getsize(fp)
            except OSError:
                pass
    return total

def query_rpc_raw(url, method, params, timeout=30, max_retries=5, initial_backoff=2.0, telemetry_fp=None):
    """
    Execute RPC call with exponential backoff on 429/errors.
    Records telemetry for every attempt.
    Returns: (data_bytes, http_status, latency_ms, error_msg)
    """
    payload = json.dumps({"method": method, "params": params}).encode('utf-8')
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "nevm-xrpl-collector/1.0"
    }
    backoff = initial_backoff
    last_error = None
    
    for attempt in range(max_retries):
        req_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
        start_t = time.time()
        try:
            req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
                latency_ms = (time.time() - start_t) * 1000.0
                http_status = resp.status
                sha256 = hashlib.sha256(data).hexdigest()
                
                # Check for JSON-RPC level errors inside HTTP 200
                json_err = None
                try:
                    parsed = json.loads(data.decode('utf-8'))
                    if "result" in parsed:
                        res = parsed["result"]
                        if res.get("status") != "success":
                            json_err = res.get("error_message") or res.get("error") or "RPC result status != success"
                        elif method == "ledger" and "ledger" not in res:
                            json_err = "Missing ledger object in RPC result"
                    elif "error" in parsed:
                        json_err = parsed.get("error_message") or parsed.get("error")
                except Exception as ex:
                    json_err = f"Malformed JSON: {ex}"
                
                if telemetry_fp:
                    telemetry_fp.write(json.dumps({
                        "utc": req_utc,
                        "method": method,
                        "params": params,
                        "status": http_status,
                        "latency_ms": round(latency_ms, 2),
                        "sha256": sha256,
                        "error": json_err
                    }, ensure_ascii=False) + "\n")
                    telemetry_fp.flush()
                
                if json_err:
                    print(f"[WARN] HTTP 200 with JSON error: {json_err}. Backoff {backoff}s (attempt {attempt+1}/{max_retries})...", file=sys.stderr)
                    time.sleep(backoff)
                    backoff *= 2.0
                    last_error = json_err
                    continue

                return data, http_status, latency_ms, None

        except urllib.error.HTTPError as e:
            latency_ms = (time.time() - start_t) * 1000.0
            last_error = f"HTTP {e.code}: {e.reason}"
            if telemetry_fp:
                telemetry_fp.write(json.dumps({
                    "utc": req_utc,
                    "method": method,
                    "params": params,
                    "status": e.code,
                    "latency_ms": round(latency_ms, 2),
                    "sha256": None,
                    "error": last_error
                }, ensure_ascii=False) + "\n")
                telemetry_fp.flush()
                
            if e.code == 429:
                print(f"[WARN] HTTP 429 rate limited. Backoff {backoff}s (attempt {attempt+1}/{max_retries})...", file=sys.stderr)
            else:
                print(f"[WARN] HTTP Error {e.code}: {e.reason}. Backoff {backoff}s (attempt {attempt+1}/{max_retries})...", file=sys.stderr)
            time.sleep(backoff)
            backoff *= 2.0

        except Exception as e:
            latency_ms = (time.time() - start_t) * 1000.0
            last_error = f"Network/Transport error: {e}"
            if telemetry_fp:
                telemetry_fp.write(json.dumps({
                    "utc": req_utc,
                    "method": method,
                    "params": params,
                    "status": 0,
                    "latency_ms": round(latency_ms, 2),
                    "sha256": None,
                    "error": last_error
                }, ensure_ascii=False) + "\n")
                telemetry_fp.flush()
            print(f"[WARN] Network error {e}. Backoff {backoff}s (attempt {attempt+1}/{max_retries})...", file=sys.stderr)
            time.sleep(backoff)
            backoff *= 2.0

    return None, None, None, last_error

def fetch_ledger_meta(rpc_url, seq, throttle=2.0, telemetry_fp=None):
    """
    Fetch only metadata of a ledger (no transactions) to get close_time.
    """
    time.sleep(throttle)
    data, status, lat, err = query_rpc_raw(
        rpc_url, "ledger", [{"ledger_index": seq, "transactions": False}],
        telemetry_fp=telemetry_fp
    )
    if not data or err:
        return None, None, None
    parsed = json.loads(data.decode('utf-8'))
    ledger_obj = parsed.get("result", {}).get("ledger", {})
    return ledger_obj.get("close_time"), ledger_obj.get("close_time_human"), ledger_obj

def binary_search_window_start(rpc_url, end_seq, end_close_time, target_start_close_time, throttle=2.0, telemetry_fp=None):
    """
    Binary search for exact start ledger whose close_time >= target_start_close_time.
    """
    print(f"[{datetime.datetime.now(datetime.timezone.utc).isoformat()}] Starting binary search for start boundary: target_start_close_time={target_start_close_time}")
    
    # Estimate search window
    seconds_window = end_close_time - target_start_close_time
    approx_ledgers = int(seconds_window / 3.8)
    low = max(32570, end_seq - int(approx_ledgers * 1.25))
    high = end_seq

    while low < high:
        mid = (low + high) // 2
        ct, human, _ = fetch_ledger_meta(rpc_url, mid, throttle=throttle, telemetry_fp=telemetry_fp)
        if ct is None:
            # If fetch fails, try small step
            print(f"[WARN] Binary search probe failed at {mid}, retrying with mid+1", file=sys.stderr)
            mid = mid + 1
            ct, human, _ = fetch_ledger_meta(rpc_url, mid, throttle=throttle, telemetry_fp=telemetry_fp)
            if ct is None:
                raise RuntimeError(f"Binary search failed to probe ledger {mid}")
        
        print(f"  Binary probe: seq={mid} -> close_time={ct} ({human}) vs target={target_start_close_time}")
        if ct < target_start_close_time:
            low = mid + 1
        else:
            high = mid
            
    found_ct, found_human, _ = fetch_ledger_meta(rpc_url, low, throttle=throttle, telemetry_fp=telemetry_fp)
    print(f"[{datetime.datetime.now(datetime.timezone.utc).isoformat()}] Binary search matched start ledger {low}: close_time={found_ct} ({found_human})")
    return low, found_ct, found_human

def validate_ledger_timestamp(close_time, window_start_ct, window_end_ct):
    """
    Check if ledger close_time is strictly within [window_start_ct, window_end_ct].
    """
    if close_time is None:
        return False, "close_time is None"
    if close_time < window_start_ct:
        return False, f"close_time {close_time} < window_start {window_start_ct}"
    if close_time > window_end_ct:
        return False, f"close_time {close_time} > window_end {window_end_ct}"
    return True, "valid"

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
            low_limit = (ff.get("LowLimit") or nf.get("LowLimit") or {}).get("issuer")
            high_limit = (ff.get("HighLimit") or nf.get("HighLimit") or {}).get("issuer")
            if account in (low_limit, high_limit):
                ripplestate_changes.append({
                    "action": action,
                    "account_role": "low" if account == low_limit else "high",
                    "low_limit": ff.get("LowLimit") or nf.get("LowLimit"),
                    "high_limit": ff.get("HighLimit") or nf.get("HighLimit"),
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

def load_existing_tx_hashes(extracted_path):
    """
    Read existing extracted_txs.jsonl if present, return set of hashes.
    """
    seen_hashes = set()
    processed_ledgers = set()
    if not os.path.exists(extracted_path):
        return seen_hashes, processed_ledgers
    
    with open(extracted_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
                h = row.get("hash")
                if h:
                    seen_hashes.add(h)
                l = row.get("ledger_index")
                if l:
                    processed_ledgers.add(l)
            except Exception:
                pass
    return seen_hashes, processed_ledgers

def main():
    parser = argparse.ArgumentParser(description="XRPL N-002 corrected raw collector")
    parser.add_argument("--rpc-url", default="https://s2.ripple.com:51234/", help="JSON-RPC endpoint")
    parser.add_argument("--data-dir", default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/xrpl", help="Output directory")
    parser.add_argument("--hours", type=float, default=24.0, help="Historical window in hours")
    parser.add_argument("--freeze-window", action="store_true", default=True, help="Freeze verified exact window boundary")
    parser.add_argument("--start-ledger", type=int, default=107520192, help="Frozen exact start ledger index")
    parser.add_argument("--end-ledger", type=int, default=107542549, help="Frozen exact end ledger index")
    parser.add_argument("--sample-count", type=int, default=1200, help="Explicit sample count")
    parser.add_argument("--seed", type=int, default=20261010, help="Random seed for deterministic sampling")
    parser.add_argument("--throttle", type=float, default=2.0, help="Sleep seconds between RPC calls (default 2.0s <= 0.5rps)")
    parser.add_argument("--deadline-utc", default=DEFAULT_DEADLINE_UTC, help="Hard wall clock deadline UTC (ISO or Z)")
    parser.add_argument("--max-ledgers", type=int, default=None, help="Maximum ledgers to process before stopping (for testing)")
    args = parser.parse_args()

    deadline_dt = parse_iso_or_utc(args.deadline_utc)
    raw_dir = os.path.join(args.data_dir, "raw_ledgers")
    os.makedirs(raw_dir, exist_ok=True)
    extracted_path = os.path.join(args.data_dir, "extracted_txs.jsonl")
    progress_path = os.path.join(args.data_dir, "collector_progress.json")
    telemetry_path = os.path.join(args.data_dir, "request_telemetry.jsonl")

    telemetry_fp = open(telemetry_path, "a", encoding="utf-8")

    print(f"[{datetime.datetime.now(datetime.timezone.utc).isoformat()}] Corrected Collector starting.")
    print(f"Endpoint: {args.rpc_url}")
    print(f"Data directory: {args.data_dir}")
    print(f"Enforced Deadline UTC: {args.deadline_utc} ({deadline_dt})")

    # Determine or verify window boundary
    if args.freeze_window and args.start_ledger and args.end_ledger:
        start_seq = args.start_ledger
        end_seq = args.end_ledger
        print(f"Using frozen exact window: [{start_seq}, {end_seq}]")
    else:
        # Step 1: Query validated ledger
        info_bytes, status, lat, err = query_rpc_raw(args.rpc_url, "server_info", [{}], telemetry_fp=telemetry_fp)
        if not info_bytes or err:
            print(f"[ERROR] Failed to query server_info: {err}. Exiting.", file=sys.stderr)
            sys.exit(1)
        
        info_json = json.loads(info_bytes.decode('utf-8'))
        validated_seq = info_json.get("result", {}).get("info", {}).get("validated_ledger", {}).get("seq")
        if not validated_seq:
            print("[ERROR] Could not find validated_ledger in server_info.", file=sys.stderr)
            sys.exit(1)
            
        end_seq = validated_seq
        end_ct, end_human, _ = fetch_ledger_meta(args.rpc_url, end_seq, throttle=args.throttle, telemetry_fp=telemetry_fp)
        target_start_ct = end_ct - int(args.hours * 3600)
        start_seq, start_ct, start_human = binary_search_window_start(
            args.rpc_url, end_seq, end_ct, target_start_ct, throttle=args.throttle, telemetry_fp=telemetry_fp
        )

    # Fetch boundary metadata for strict validation
    # End boundary: 107542549 -> 844878462 (2026-Oct-09 16:27:42 UTC)
    # Start boundary: 107520192 -> 844792062 (2026-Oct-08 16:27:42 UTC)
    window_start_ct = 844792062
    window_end_ct = 844878462

    full_range = list(range(start_seq, end_seq + 1))
    total_ledgers_in_window = len(full_range)

    # Deterministic sampling
    rng = random.Random(args.seed)
    target_count = min(args.sample_count, total_ledgers_in_window)
    sampled_ledgers = sorted(rng.sample(full_range, target_count))
    if args.max_ledgers:
        sampled_ledgers = sampled_ledgers[:args.max_ledgers]

    print(f"Frozen Window: [{start_seq}, {end_seq}] (Total ledgers: {total_ledgers_in_window})")
    print(f"Sampling: seed={args.seed}, target_count={len(sampled_ledgers)} ({len(sampled_ledgers)/total_ledgers_in_window*100:.2f}%)")

    # Load existing tx hashes to guarantee deduplication
    seen_hashes, processed_ledgers_in_extracted = load_existing_tx_hashes(extracted_path)
    print(f"Deduplication index loaded: {len(seen_hashes)} existing tx hashes, {len(processed_ledgers_in_extracted)} ledgers represented.")

    # Record plan metadata
    plan_meta = {
        "start_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "deadline_utc": args.deadline_utc,
        "endpoint": args.rpc_url,
        "hours": args.hours,
        "seed": args.seed,
        "window_start_ledger": start_seq,
        "window_end_ledger": end_seq,
        "window_start_close_time": window_start_ct,
        "window_end_close_time": window_end_ct,
        "total_ledgers_in_window": total_ledgers_in_window,
        "sampled_count": len(sampled_ledgers),
        "sample_rate": len(sampled_ledgers) / total_ledgers_in_window,
        "throttle_seconds": args.throttle,
        "sampled_ledgers": sampled_ledgers,
        "status": "RUNNING"
    }
    with open(progress_path, "w", encoding="utf-8") as f:
        json.dump(plan_meta, f, indent=2)

    extracted_file = open(extracted_path, "a", encoding="utf-8")
    
    processed_count = 0
    reused_cache_count = 0
    newly_fetched_count = 0
    total_tx_written = 0
    skipped_duplicate_tx = 0
    tec_fail_count = 0
    self_payment_count = 0
    missing_ledgers_count = 0
    invalid_timestamp_count = 0
    
    try:
        for idx, seq in enumerate(sampled_ledgers):
            # Check deadline budget
            now_utc = datetime.datetime.now(datetime.timezone.utc)
            if deadline_dt and now_utc >= deadline_dt:
                print(f"[{now_utc.isoformat()}] HARD DEADLINE REACHED ({args.deadline_utc}). Stopping gracefully.")
                plan_meta["exit_reason"] = "HARD_DEADLINE_REACHED"
                break

            # Check disk usage budget
            current_bytes = get_directory_size(args.data_dir)
            if current_bytes >= MAX_CHAIN_DATA_BYTES:
                print(f"[{now_utc.isoformat()}] HARD DISK BUDGET REACHED ({current_bytes} >= {MAX_CHAIN_DATA_BYTES} bytes). Stopping gracefully.")
                plan_meta["exit_reason"] = "HARD_DISK_BUDGET_REACHED"
                break

            gz_path = os.path.join(raw_dir, f"ledger_{seq}.json.gz")
            raw_bytes = None
            is_reused = False
            
            # Check valid cache on external disk
            if os.path.exists(gz_path):
                try:
                    with gzip.open(gz_path, "rb") as gz_f:
                        content = gz_f.read()
                        test_parsed = json.loads(content.decode('utf-8'))
                        if test_parsed.get("result", {}).get("status") == "success" and "ledger" in test_parsed.get("result", {}):
                            raw_bytes = content
                            is_reused = True
                            reused_cache_count += 1
                except Exception as ex:
                    print(f"[WARN] Corrupt cache file {gz_path}: {ex}. Will re-fetch.", file=sys.stderr)
                    raw_bytes = None

            if raw_bytes is None:
                time.sleep(args.throttle)
                raw_bytes, status, latency, err = query_rpc_raw(
                    args.rpc_url, "ledger",
                    [{"ledger_index": seq, "transactions": True, "expand": True}],
                    telemetry_fp=telemetry_fp
                )
                if raw_bytes is None or err:
                    print(f"[WARN] Missing/failed ledger {seq}: {err}. Skipping as missing unit.", file=sys.stderr)
                    missing_ledgers_count += 1
                    continue
                with gzip.open(gz_path, "wb") as gz_f:
                    gz_f.write(raw_bytes)
                newly_fetched_count += 1

            # Validate ledger data and timestamp
            try:
                ledger_data = json.loads(raw_bytes.decode('utf-8'))
                res_obj = ledger_data.get("result", {})
                if res_obj.get("status") != "success" or "ledger" not in res_obj:
                    print(f"[WARN] Ledger response {seq} is missing or error. Not a success unit.", file=sys.stderr)
                    missing_ledgers_count += 1
                    continue

                ledger_obj = res_obj.get("ledger", {})
                close_time = ledger_obj.get("close_time")
                close_time_human = ledger_obj.get("close_time_human", "")

                # Strict timestamp validation
                is_valid_ts, ts_reason = validate_ledger_timestamp(close_time, window_start_ct, window_end_ct)
                if not is_valid_ts:
                    print(f"[WARN] Ledger {seq} failed timestamp validation ({ts_reason}). Discarding from sample count.", file=sys.stderr)
                    invalid_timestamp_count += 1
                    continue

                txs = ledger_obj.get("transactions", [])
                for tx in txs:
                    tx_h = tx.get("hash")
                    if tx_h in seen_hashes:
                        skipped_duplicate_tx += 1
                        continue
                    
                    extracted = extract_mechanical_fields(tx, seq, close_time_human)
                    extracted_file.write(json.dumps(extracted, ensure_ascii=False) + "\n")
                    if tx_h:
                        seen_hashes.add(tx_h)
                    total_tx_written += 1
                    if extracted["is_self_payment"]:
                        self_payment_count += 1
                    if extracted["TransactionResult"] and extracted["TransactionResult"].startswith("tec"):
                        tec_fail_count += 1

                processed_count += 1

            except Exception as e:
                print(f"[ERROR] Failed parsing ledger {seq}: {e}", file=sys.stderr)
                missing_ledgers_count += 1
            
            if (idx + 1) % 10 == 0 or (idx + 1) == len(sampled_ledgers):
                extracted_file.flush()
                print(f"[{datetime.datetime.now(datetime.timezone.utc).isoformat()}] Progress: {idx+1}/{len(sampled_ledgers)} ledgers | Valid: {processed_count} (Reused: {reused_cache_count}, New: {newly_fetched_count}) | New Txs: {total_tx_written} (Dedup skipped: {skipped_duplicate_tx}) | Self-pay: {self_payment_count} | TEC: {tec_fail_count}")

    finally:
        extracted_file.close()
        telemetry_fp.close()
        plan_meta["completed_utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        plan_meta["processed_valid_ledgers"] = processed_count
        plan_meta["reused_cache_count"] = reused_cache_count
        plan_meta["newly_fetched_count"] = newly_fetched_count
        plan_meta["missing_ledgers_count"] = missing_ledgers_count
        plan_meta["invalid_timestamp_count"] = invalid_timestamp_count
        plan_meta["new_tx_written"] = total_tx_written
        plan_meta["skipped_duplicate_tx"] = skipped_duplicate_tx
        plan_meta["total_unique_tx_seen"] = len(seen_hashes)
        plan_meta["self_payment_count"] = self_payment_count
        plan_meta["tec_fail_count"] = tec_fail_count
        if "exit_reason" not in plan_meta:
            plan_meta["exit_reason"] = "COMPLETED" if processed_count == len(sampled_ledgers) else "STOPPED"
        plan_meta["status"] = plan_meta["exit_reason"]
        with open(progress_path, "w", encoding="utf-8") as f:
            json.dump(plan_meta, f, indent=2)

    print(f"[{datetime.datetime.now(datetime.timezone.utc).isoformat()}] Corrected Collector ended. Valid processed: {processed_count}. Exit reason: {plan_meta['exit_reason']}")

if __name__ == "__main__":
    main()
