#!/usr/bin/env python3
"""
Solana On-Chain Research Collector for N-002-SOL
Paces calls conservatively (<=0.5 rps, 2.0s interval) to official Solana RPC.
Performs uniform random sampling across the latest 24h window (seed=20261010, target >=600 slots).
Saves raw full getBlock responses in gzip, and mechanically extracts transaction fields.
"""

import os
import sys
import json
import time
import gzip
import random
import argparse
import datetime
import urllib.request
import urllib.error

# Program IDs for known DEXes on Solana
DEX_PROGRAMS = {
    "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8": "Raydium AMM v4",
    "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK": "Raydium CLMM",
    "CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C": "Raydium CPMM",
    "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc": "Orca Whirlpool",
    "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo": "Meteora DLMM",
    "Eo7WjKq67rjJQSZxS6z3YkapzY3eMj6Xy8X5EQVn5UaB": "Meteora DAMM",
    "PhoeNiXZ8ByJGLkxNfZRnkUfjvmuYqLR89jjFHGqdXY": "Phoenix",
    "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P": "Pump.fun",
    "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4": "Jupiter v6"
}

# Jito Tip payment accounts
JITO_TIP_ACCOUNTS = {
    "96gYZGLnJYVFmbjzopPSU6QiEV5fGqZNyN9nmNhvrZU5",
    "HFqU5x63VTqvQss8hp11i4wVV8bD44PvwucfZ2bU7gRe",
    "Cw8CFyM9FkoMi7K7Crf6HNQqf4uEMzpKw6QNghXLvLkY",
    "ADaUMid9yfUytqMBgopwjb2DTLSokTSzL1zt6iGPaS49",
    "DfXygSm4jCyNCybVYYK6DwvWqjKee8pbDmJGcLWNDXjh",
    "ADuUkR4vqLUMWXxW9gh6D6L8pMSawimctcNZ5pGwDcEt",
    "DttWaMuVvTiduZRnguLF7jNxTgiMBZ1hyAumKUiL2KRL",
    "3AVi9Tg9Uo68tJfuvoKvqKNWKkC5wPdSSdeBnizKZ6jT"
}

def log_msg(msg, log_file=None):
    ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    if log_file:
        try:
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except:
            pass

def post_rpc(endpoint, method, params, timeout=30, retries=5):
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params
    }
    body_bytes = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
    }

    backoff = 4.0
    for attempt in range(retries):
        t0 = time.time()
        try:
            req = urllib.request.Request(endpoint, data=body_bytes, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                resp_bytes = resp.read()
                lat_ms = (time.time() - t0) * 1000
                headers_dict = dict(resp.headers)
                return resp.status, resp_bytes, lat_ms, headers_dict, None
        except urllib.error.HTTPError as e:
            lat_ms = (time.time() - t0) * 1000
            resp_bytes = e.read()
            if e.code == 429:
                time.sleep(backoff)
                backoff = min(backoff * 2.0, 60.0)
                continue
            return e.code, resp_bytes, lat_ms, dict(e.headers), f"HTTPError {e.code}"
        except Exception as e:
            lat_ms = (time.time() - t0) * 1000
            time.sleep(backoff)
            backoff = min(backoff * 2.0, 60.0)
            if attempt == retries - 1:
                return None, b"", lat_ms, {}, str(e)
    return None, b"", 0, {}, "Max retries exceeded"

def extract_slot_transactions(slot, block_data):
    txs = block_data.get("transactions", [])
    block_time = block_data.get("blockTime")
    extracted_records = []

    for tx in txs:
        transaction = tx.get("transaction", {})
        signatures = transaction.get("signatures", [])
        if not signatures:
            continue
        sig = signatures[0]
        
        message = transaction.get("message", {})
        account_keys = message.get("accountKeys", [])
        # In v0/v1 transactions, accountKeys can be a list of strings or list of objects
        parsed_keys = []
        for k in account_keys:
            if isinstance(k, dict):
                parsed_keys.append(k.get("pubkey", ""))
            else:
                parsed_keys.append(str(k))
        
        # Add loadedAddresses if available
        meta = tx.get("meta") or {}
        loaded = meta.get("loadedAddresses") or {}
        loaded_writable = loaded.get("writable", [])
        loaded_readonly = loaded.get("readonly", [])
        all_account_keys = parsed_keys + [str(x) for x in loaded_writable] + [str(x) for x in loaded_readonly]
        
        signer = parsed_keys[0] if parsed_keys else ""
        err = meta.get("err")
        is_success = (err is None)
        fee = meta.get("fee", 0)

        # 1. Detect DEX invocations from logMessages
        logs = meta.get("logMessages") or []
        dex_invocations = {}
        for line in logs:
            for prog_id, name in DEX_PROGRAMS.items():
                if f"Program {prog_id} invoke" in line:
                    dex_invocations[name] = dex_invocations.get(name, 0) + 1
        
        num_dex_invokes = sum(dex_invocations.values())
        unique_dex_count = len(dex_invocations)

        # 2. Check Jito tip payments
        pre_balances = meta.get("preBalances") or []
        post_balances = meta.get("postBalances") or []
        jito_tip_lamports = 0
        for idx, addr in enumerate(all_account_keys):
            if addr in JITO_TIP_ACCOUNTS:
                if idx < len(pre_balances) and idx < len(post_balances):
                    diff = post_balances[idx] - pre_balances[idx]
                    if diff > 0:
                        jito_tip_lamports += diff

        # 3. Native SOL delta for signer (Fee Payer)
        sol_delta_lamports = 0
        if pre_balances and post_balances:
            sol_delta_lamports = post_balances[0] - pre_balances[0]

        # 4. SPL Token deltas for signer
        token_deltas = {}
        pre_token_balances = meta.get("preTokenBalances") or []
        post_token_balances = meta.get("postTokenBalances") or []
        
        # Pre token amounts
        pre_map = {}
        for b in pre_token_balances:
            if b.get("owner") == signer:
                mint = b.get("mint")
                ui_amt = b.get("uiTokenAmount", {}).get("uiAmount") or 0.0
                pre_map[mint] = ui_amt
        
        # Post token amounts
        post_map = {}
        for b in post_token_balances:
            if b.get("owner") == signer:
                mint = b.get("mint")
                ui_amt = b.get("uiTokenAmount", {}).get("uiAmount") or 0.0
                post_map[mint] = ui_amt
        
        all_mints = set(pre_map.keys()) | set(post_map.keys())
        for m in all_mints:
            diff = post_map.get(m, 0.0) - pre_map.get(m, 0.0)
            if abs(diff) > 1e-12:
                token_deltas[m] = round(diff, 9)

        # 5. Top-level program (for clustering)
        instructions = message.get("instructions", [])
        top_programs = []
        for ix in instructions:
            pid_idx = ix.get("programIdIndex")
            if pid_idx is not None and pid_idx < len(parsed_keys):
                top_programs.append(parsed_keys[pid_idx])

        # Raw candidate criteria:
        # Multi-dex interaction (>= 2 DEX calls or >= 2 distinct DEXes)
        is_multi_dex = (num_dex_invokes >= 2 or unique_dex_count >= 2)
        
        # Candidate arbitrage flag (mechanical identification)
        is_candidate_arb = (is_success and is_multi_dex)

        record = {
            "slot": slot,
            "block_time": block_time,
            "signature": sig,
            "signer": signer,
            "err": err,
            "is_success": is_success,
            "fee_lamports": fee,
            "jito_tip_lamports": jito_tip_lamports,
            "dex_invocations": dex_invocations,
            "num_dex_invokes": num_dex_invokes,
            "unique_dex_count": unique_dex_count,
            "sol_delta_lamports": sol_delta_lamports,
            "token_deltas": token_deltas,
            "top_programs": top_programs,
            "is_candidate_arb": is_candidate_arb
        }
        extracted_records.append(record)

    return extracted_records

def main():
    parser = argparse.ArgumentParser(description="Solana N-002 Research Collector")
    parser.add_argument("--target-slots", type=int, default=600, help="Target number of slots (>=600)")
    parser.add_argument("--hours", type=float, default=24.0, help="Sampling window in hours")
    parser.add_argument("--seed", type=int, default=20261010, help="Random seed for sampling")
    parser.add_argument("--interval", type=float, default=2.0, help="Interval between requests (seconds)")
    parser.add_argument("--data-dir", type=str, default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol")
    parser.add_argument("--endpoint", type=str, default="https://api.mainnet-beta.solana.com")
    args = parser.parse_args()

    raw_dir = os.path.join(args.data_dir, "raw")
    extracted_dir = os.path.join(args.data_dir, "extracted")
    logs_dir = os.path.join(args.data_dir, "logs")
    os.makedirs(raw_dir, exist_ok=True)
    os.makedirs(extracted_dir, exist_ok=True)
    os.makedirs(logs_dir, exist_ok=True)

    log_file = os.path.join(logs_dir, f"collector_{datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d_%H%M%S')}.log")
    started_file = os.path.join(args.data_dir, "N002_STARTED.json")
    completed_file = os.path.join(args.data_dir, "N002_COMPLETED.json")
    blocked_file = os.path.join(args.data_dir, "N002_BLOCKED.json")
    records_file = os.path.join(extracted_dir, "records.jsonl.gz")

    log_msg(f"Initializing Solana N-002 Collector (PID: {os.getpid()})", log_file)
    log_msg(f"Target slots: {args.target_slots}, Window: {args.hours}h, Seed: {args.seed}, Interval: {args.interval}s", log_file)
    log_msg(f"Endpoint: {args.endpoint}", log_file)

    # 1. Preflight: get latest finalized slot
    status, body, lat, _, err = post_rpc(args.endpoint, "getSlot", [{"commitment": "finalized"}])
    if err or not body:
        log_msg(f"FATAL: Failed to query getSlot: {err}", log_file)
        with open(blocked_file, "w") as f:
            json.dump({"error": err, "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat()}, f, indent=2)
        sys.exit(1)
    
    try:
        latest_slot = json.loads(body)["result"]
    except Exception as e:
        log_msg(f"FATAL: Parsing getSlot failed: {e}", log_file)
        with open(blocked_file, "w") as f:
            json.dump({"error": str(e), "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat()}, f, indent=2)
        sys.exit(1)
    
    log_msg(f"Latest finalized slot: {latest_slot}", log_file)

    # Calculate 24h window slots (~332,000 slots based on on-chain blockTime verification)
    slots_24h = int(args.hours * 3600 * 3.84) # 331,776 slots
    slot_start = latest_slot - slots_24h
    slot_end = latest_slot
    total_slots_in_window = slot_end - slot_start + 1
    sampling_rate = args.target_slots / total_slots_in_window

    log_msg(f"Sampling window: [{slot_start}, {slot_end}] (total {total_slots_in_window} slots, sampling rate: {sampling_rate:.6f})", log_file)

    # Generate uniform random sample of slots
    rng = random.Random(args.seed)
    sampled_slots = sorted(rng.sample(range(slot_start, slot_end + 1), args.target_slots))

    utc_start = datetime.datetime.now(datetime.timezone.utc).isoformat()
    # Write N002_STARTED.json
    started_data = {
        "status": "STARTED",
        "collector_pid": os.getpid(),
        "foreground_command": f"python3 tools/onchain_research/nevm_sol_collector.py --target-slots {args.target_slots} --seed {args.seed} --interval {args.interval}",
        "utc_start": utc_start,
        "utc_window": {
            "hours": args.hours,
            "slot_start": slot_start,
            "slot_end": slot_end,
            "total_slots": total_slots_in_window
        },
        "sampling": {
            "method": "uniform_random",
            "seed": args.seed,
            "target_slots": args.target_slots,
            "sampling_rate": sampling_rate
        },
        "throttle": {
            "interval_sec": args.interval,
            "max_rps": round(1.0 / args.interval, 2),
            "backoff_on_429": "exponential"
        },
        "storage": {
            "data_dir": args.data_dir,
            "raw_dir": raw_dir,
            "extracted_dir": extracted_dir
        },
        "logfile": log_file
    }
    with open(started_file, "w") as f:
        json.dump(started_data, f, indent=2)
    log_msg(f"Emitted {started_file}", log_file)

    # Collection Loop
    successful_slots = 0
    skipped_slots = 0
    failed_slots = 0
    total_tx_count = 0
    total_candidate_arb_count = 0
    total_failed_tx_count = 0
    total_raw_bytes = 0

    t_start = time.time()
    for idx, slot in enumerate(sampled_slots, 1):
        slot_file = os.path.join(raw_dir, f"slot_{slot}.json.gz")
        
        # Check if already downloaded
        if os.path.exists(slot_file):
            log_msg(f"[{idx}/{len(sampled_slots)}] Slot {slot} already exists, loading...", log_file)
            try:
                with gzip.open(slot_file, "rt", encoding="utf-8") as f:
                    res_data = json.load(f)
                block_res = res_data.get("result")
                if block_res:
                    extracted = extract_slot_transactions(slot, block_res)
                    successful_slots += 1
                    total_tx_count += len(extracted)
                    total_candidate_arb_count += sum(1 for r in extracted if r["is_candidate_arb"])
                    total_failed_tx_count += sum(1 for r in extracted if not r["is_success"])
                    total_raw_bytes += os.path.getsize(slot_file)
                    
                    with gzip.open(records_file, "at", encoding="utf-8") as rf:
                        for r in extracted:
                            rf.write(json.dumps(r) + "\n")
                    continue
            except Exception as e:
                log_msg(f"Error loading existing slot {slot}: {e}, re-fetching...", log_file)

        # Call getBlock
        params = [
            slot,
            {
                "encoding": "json",
                "maxSupportedTransactionVersion": 1,
                "transactionDetails": "full",
                "rewards": False
            }
        ]
        status, body, lat, headers, err = post_rpc(args.endpoint, "getBlock", params)
        
        # Check rate-limit header for pacing
        rem = headers.get("x-ratelimit-method-remaining")
        if rem is not None:
            try:
                rem_val = int(rem)
                if rem_val <= 2:
                    time.sleep(2.0)
            except:
                pass

        if err or status != 200:
            # Check if skipped slot
            try:
                err_data = json.loads(body)
                rpc_code = err_data.get("error", {}).get("code")
                rpc_msg = err_data.get("error", {}).get("message", "")
                if rpc_code in [-32007, -32009] or "skipped" in rpc_msg.lower():
                    skipped_slots += 1
                    log_msg(f"[{idx}/{len(sampled_slots)}] Slot {slot} skipped by validator (code {rpc_code})", log_file)
                    time.sleep(args.interval)
                    continue
            except:
                pass

            failed_slots += 1
            log_msg(f"[{idx}/{len(sampled_slots)}] Slot {slot} RPC error: status={status}, err={err}", log_file)
            time.sleep(args.interval)
            continue

        # Check response body
        try:
            parsed_res = json.loads(body)
            block_res = parsed_res.get("result")
            if not block_res:
                # Might be skipped or empty
                rpc_err = parsed_res.get("error")
                if rpc_err:
                    if rpc_err.get("code") in [-32007, -32009] or "skipped" in rpc_err.get("message", "").lower():
                        skipped_slots += 1
                        time.sleep(args.interval)
                        continue
                failed_slots += 1
                log_msg(f"[{idx}/{len(sampled_slots)}] Slot {slot} no result in response: {parsed_res.get('error')}", log_file)
                time.sleep(args.interval)
                continue

            # Save raw gzipped response
            with gzip.open(slot_file, "wb") as gf:
                gf.write(body)
            raw_sz = os.path.getsize(slot_file)
            total_raw_bytes += raw_sz

            # Extract mechanical fields
            extracted = extract_slot_transactions(slot, block_res)
            successful_slots += 1
            slot_tx_count = len(extracted)
            slot_candidates = sum(1 for r in extracted if r["is_candidate_arb"])
            slot_failed = sum(1 for r in extracted if not r["is_success"])

            total_tx_count += slot_tx_count
            total_candidate_arb_count += slot_candidates
            total_failed_tx_count += slot_failed

            # Append to records.jsonl.gz
            with gzip.open(records_file, "at", encoding="utf-8") as rf:
                for r in extracted:
                    rf.write(json.dumps(r) + "\n")

            if idx % 10 == 0 or idx == len(sampled_slots) or slot_candidates > 0:
                elapsed = time.time() - t_start
                rate_slots_sec = successful_slots / elapsed if elapsed > 0 else 0
                remaining_sec = (len(sampled_slots) - idx) / rate_slots_sec if rate_slots_sec > 0 else 0
                log_msg(
                    f"[{idx}/{len(sampled_slots)}] Slot {slot} OK | Txs: {slot_tx_count} | Cand: {slot_candidates} | Fail: {slot_failed} | "
                    f"Total Txs: {total_tx_count} | Total Cand: {total_candidate_arb_count} | Raw: {total_raw_bytes/(1024*1024):.1f} MB | "
                    f"ETA: {remaining_sec/60:.1f}m", log_file
                )

        except Exception as e:
            failed_slots += 1
            log_msg(f"[{idx}/{len(sampled_slots)}] Slot {slot} parsing/saving failed: {e}", log_file)

        time.sleep(args.interval)

    # Collection Finished
    utc_end = datetime.datetime.now(datetime.timezone.utc).isoformat()
    duration_sec = time.time() - t_start

    completed_data = {
        "status": "COMPLETED",
        "utc_start": utc_start,
        "utc_end": utc_end,
        "duration_sec": round(duration_sec, 2),
        "sampling": {
            "seed": args.seed,
            "target_slots": args.target_slots,
            "sampled_slots_count": len(sampled_slots),
            "successful_slots": successful_slots,
            "skipped_slots": skipped_slots,
            "failed_slots": failed_slots,
            "coverage_pct": round(successful_slots / args.target_slots * 100, 2)
        },
        "dataset_summary": {
            "total_transactions": total_tx_count,
            "total_failed_transactions": total_failed_tx_count,
            "total_arbitrage_candidates": total_candidate_arb_count,
            "total_raw_storage_bytes": total_raw_bytes,
            "total_raw_storage_mb": round(total_raw_bytes / (1024 * 1024), 2)
        },
        "files": {
            "raw_dir": raw_dir,
            "extracted_records": records_file,
            "log_file": log_file
        }
    }
    with open(completed_file, "w") as f:
        json.dump(completed_data, f, indent=2)

    log_msg(f"Collection complete! Written to {completed_file}", log_file)
    log_msg(f"Summary: {successful_slots}/{args.target_slots} slots, {total_tx_count} txs, {total_candidate_arb_count} arb candidates, {total_raw_bytes/(1024*1024):.2f} MB storage", log_file)

if __name__ == "__main__":
    main()
