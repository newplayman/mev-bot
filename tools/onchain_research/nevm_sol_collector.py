#!/usr/bin/env python3
"""
Solana On-Chain Research Collector for N-002-SOL (Corrective Revision)
Paces calls conservatively (default >=4.0s interval, <=0.25 rps) to official Solana RPC.
Uses exact 24h blockTime frozen sampling plan (seed=20261010, target >=600 slots).
Strict accounting compliance:
- Native SOL delta = postBalances[0] - preBalances[0] (native diff contains fee/tip, never subtract twice).
- SPL token deltas tracked in integer base units (amount/decimals), owner-keyed, no floats.
- Slot-level signature deduplication.
- Budget control: <=4h total window from initial 16:29:31Z, chain <=2GB, line <=20GB.
- Periodic partial checkpoints and isolated run directory.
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

# Official Program IDs for known DEXes and protocols on Solana
DEX_PROGRAMS = {
    "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8": "Raydium AMM v4",
    "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK": "Raydium CLMM",
    "CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C": "Raydium CPMM",
    "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc": "Orca Whirlpool",
    "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo": "Meteora DLMM",
    "Eo7WjKq67rjJQSZxS6z3YkapzY3eMj6Xy8X5EQVn5UaB": "Meteora DAMM",
    "PhoeNiXZ8ByJGLkxNfZRnkUfjvmuYqLR89jjFHGqdXY": "Phoenix",
    "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P": "Pump.fun Bonding Curve",
    "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA": "PumpSwap AMM",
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
    """
    Extracts transactions from a block with strict accounting rules:
    - Dedups signatures within the slot.
    - Native SOL delta for fee payer: postBalances[0] - preBalances[0].
      DO NOT subtract fee or Jito tip twice!
    - SPL Token deltas tracked in integer base units (amount/decimals), owner-keyed.
    - Preserves raw mechanical indicators without inventing profit classification.
    - N-004 directive: extract record version ('legacy', '0', '1', 'UNKNOWN').
      Note: This field change is for future resume only; the running background
      collector PID 1981 uses pre-existing code and does not output this field.
    """
    txs = block_data.get("transactions", [])
    block_time = block_data.get("blockTime")
    extracted_records = []
    seen_signatures = set()

    for tx in txs:
        transaction = tx.get("transaction", {})
        signatures = transaction.get("signatures", [])
        if not signatures:
            continue
        sig = signatures[0]
        if sig in seen_signatures:
            continue
        seen_signatures.add(sig)

        # N-004 directive: extract record version from raw transaction.version.
        # RPC requests maxSupportedTransactionVersion=1, but returned transactions
        # can be 'legacy', 0, 1, or UNKNOWN. Never assume 1 for all transactions!
        raw_v = tx.get("version")
        if raw_v is None and isinstance(transaction, dict):
            raw_v = transaction.get("version")

        if isinstance(raw_v, bool):
            tx_version = "UNKNOWN"
        elif raw_v == "legacy":
            tx_version = "legacy"
        elif raw_v == 0 or raw_v == "0":
            tx_version = "0"
        elif raw_v == 1 or raw_v == "1":
            tx_version = "1"
        else:
            tx_version = "UNKNOWN"

        message = transaction.get("message", {})
        account_keys = message.get("accountKeys", [])
        parsed_keys = []
        for k in account_keys:
            if isinstance(k, dict):
                parsed_keys.append(k.get("pubkey", ""))
            else:
                parsed_keys.append(str(k))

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
        # In Solana, postBalances[0] - preBalances[0] natively includes fee and any Jito tip paid from account 0.
        # DO NOT subtract fee or tip twice!
        sol_delta_lamports = 0
        if pre_balances and post_balances:
            sol_delta_lamports = post_balances[0] - pre_balances[0]

        # 4. SPL Token deltas for signer (Integer raw token amounts, owner-keyed)
        pre_token_balances = meta.get("preTokenBalances") or []
        post_token_balances = meta.get("postTokenBalances") or []

        # Map: mint -> {"amount": int, "decimals": int}
        pre_tokens = {}
        for b in pre_token_balances:
            if b.get("owner") == signer:
                mint = b.get("mint")
                ui_info = b.get("uiTokenAmount", {})
                amt_str = ui_info.get("amount") or "0"
                decimals = ui_info.get("decimals") or 0
                try:
                    pre_tokens[mint] = {"amount": int(amt_str), "decimals": decimals}
                except ValueError:
                    pass

        post_tokens = {}
        for b in post_token_balances:
            if b.get("owner") == signer:
                mint = b.get("mint")
                ui_info = b.get("uiTokenAmount", {})
                amt_str = ui_info.get("amount") or "0"
                decimals = ui_info.get("decimals") or 0
                try:
                    post_tokens[mint] = {"amount": int(amt_str), "decimals": decimals}
                except ValueError:
                    pass

        token_deltas_raw = {}
        all_mints = set(pre_tokens.keys()) | set(post_tokens.keys())
        has_negative_token_leg = False
        is_zero_token_delta = True

        for m in all_mints:
            pre_amt = pre_tokens.get(m, {}).get("amount", 0)
            post_amt = post_tokens.get(m, {}).get("amount", 0)
            decimals = post_tokens.get(m, {}).get("decimals") if m in post_tokens else pre_tokens.get(m, {}).get("decimals", 0)
            delta_amt = post_amt - pre_amt
            if delta_amt != 0:
                is_zero_token_delta = False
                if delta_amt < 0:
                    has_negative_token_leg = True
            token_deltas_raw[m] = {
                "delta_base_units": delta_amt,
                "decimals": decimals
            }

        # 5. Top-level programs
        instructions = message.get("instructions", [])
        top_programs = []
        for ix in instructions:
            pid_idx = ix.get("programIdIndex")
            if pid_idx is not None and pid_idx < len(parsed_keys):
                top_programs.append(parsed_keys[pid_idx])

        # Mechanical indicators
        is_multi_dex = (num_dex_invokes >= 2 or unique_dex_count >= 2)
        # Note: We do NOT label as proven arbitrage without comprehensive accounting validation
        is_candidate_interaction = (is_success and is_multi_dex)

        record = {
            "slot": slot,
            "block_time": block_time,
            "signature": sig,
            "version": tx_version,
            "signer": signer,
            "err": err,
            "is_success": is_success,
            "fee_lamports": fee,
            "jito_tip_lamports": jito_tip_lamports,
            "dex_invocations": dex_invocations,
            "num_dex_invokes": num_dex_invokes,
            "unique_dex_count": unique_dex_count,
            "sol_delta_lamports": sol_delta_lamports,
            "token_deltas_raw": token_deltas_raw,
            "has_negative_token_leg": has_negative_token_leg,
            "is_zero_token_delta": is_zero_token_delta,
            "top_programs": top_programs,
            "is_candidate_interaction": is_candidate_interaction
        }
        extracted_records.append(record)

    return extracted_records

def main():
    parser = argparse.ArgumentParser(description="Solana N-002 Research Collector (Corrective Revision)")
    parser.add_argument("--plan-file", type=str, default="", help="Path to frozen sampling plan JSON")
    parser.add_argument("--target-slots", type=int, default=600, help="Target number of slots (>=600)")
    parser.add_argument("--seed", type=int, default=20261010, help="Random seed for sampling")
    parser.add_argument("--interval", type=float, default=4.0, help="Interval between requests (seconds, >=4.0s for <=0.25 rps)")
    parser.add_argument("--data-dir", type=str, default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol")
    parser.add_argument("--run-subdir", type=str, default="run2", help="Subdirectory for this run (e.g. run2)")
    parser.add_argument("--endpoint", type=str, default="https://api.mainnet-beta.solana.com")
    parser.add_argument("--initial-start-utc", type=str, default="2026-10-09T16:29:31.189250+00:00", help="Initial run start UTC for budget deadline")
    parser.add_argument("--max-budget-hours", type=float, default=4.0, help="Max time budget in hours from initial start")
    parser.add_argument("--max-chain-gb", type=float, default=2.0, help="Max raw storage in GB")
    parser.add_argument("--max-line-gb", type=float, default=20.0, help="Max line storage in GB")
    parser.add_argument("--checkpoint-interval", type=int, default=5, help="Interval in slots to emit checkpoint")
    args = parser.parse_args()

    # Isolated run directories
    run_dir = os.path.join(args.data_dir, args.run_subdir)
    raw_dir = os.path.join(run_dir, "raw")
    extracted_dir = os.path.join(run_dir, "extracted")
    logs_dir = os.path.join(run_dir, "logs")
    os.makedirs(raw_dir, exist_ok=True)
    os.makedirs(extracted_dir, exist_ok=True)
    os.makedirs(logs_dir, exist_ok=True)

    log_file = os.path.join(logs_dir, f"collector_{datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d_%H%M%S')}.log")
    checkpoint_file = os.path.join(args.data_dir, "N002_CHECKPOINT.json")
    started_file = os.path.join(args.data_dir, "N002_STARTED_RUN2.json")
    completed_file = os.path.join(args.data_dir, "N002_COMPLETED_RUN2.json")
    blocked_file = os.path.join(args.data_dir, "N002_BLOCKED.json")
    records_file = os.path.join(extracted_dir, "records.jsonl.gz")

    log_msg(f"Initializing Solana N-002 Corrective Collector (PID: {os.getpid()})", log_file)
    log_msg(f"Run Subdir: {args.run_subdir}, Request Interval: {args.interval}s (pace <=0.25 rps)", log_file)
    log_msg(f"Endpoint: {args.endpoint}", log_file)

    # Budget deadline calculation
    try:
        init_start_dt = datetime.datetime.fromisoformat(args.initial_start_utc)
    except:
        init_start_dt = datetime.datetime.now(datetime.timezone.utc)
    budget_deadline = init_start_dt + datetime.timedelta(hours=args.max_budget_hours)
    log_msg(f"Initial Start: {init_start_dt.isoformat()}, Budget Deadline: {budget_deadline.isoformat()} (<= {args.max_budget_hours}h)", log_file)

    # Load or generate sampling plan
    plan_data = None
    if args.plan_file and os.path.exists(args.plan_file):
        with open(args.plan_file, "r") as pf:
            plan_data = json.load(pf)
        log_msg(f"Loaded frozen sampling plan from {args.plan_file} (slots: {len(plan_data.get('sampled_slots', []))})", log_file)
    else:
        # Check if default plan exists in data_dir
        default_plan = os.path.join(args.data_dir, "sampling_plan.json")
        if os.path.exists(default_plan):
            with open(default_plan, "r") as pf:
                plan_data = json.load(pf)
            log_msg(f"Loaded default sampling plan from {default_plan} (slots: {len(plan_data.get('sampled_slots', []))})", log_file)

    if not plan_data:
        log_msg("FATAL: No sampling plan provided or found. Must use frozen sampling plan with verified blockTime bounds.", log_file)
        sys.exit(1)

    sampled_slots = plan_data.get("sampled_slots", [])
    slot_start = plan_data.get("slot_start")
    slot_end = plan_data.get("slot_end")
    time_start = plan_data.get("block_time_start")
    time_end = plan_data.get("block_time_end")

    utc_start = datetime.datetime.now(datetime.timezone.utc).isoformat()
    # Write N002_STARTED_RUN2.json
    started_info = {
        "status": "RUNNING",
        "collector_pid": os.getpid(),
        "run_subdir": args.run_subdir,
        "foreground_command": f"python3 tools/onchain_research/nevm_sol_collector.py --plan-file {args.plan_file or os.path.join(args.data_dir, 'sampling_plan.json')} --interval {args.interval} --run-subdir {args.run_subdir}",
        "utc_start": utc_start,
        "initial_budget_start": init_start_dt.isoformat(),
        "budget_deadline": budget_deadline.isoformat(),
        "sampling_plan": {
            "slot_start": slot_start,
            "slot_end": slot_end,
            "block_time_start": time_start,
            "block_time_end": time_end,
            "total_slots": len(sampled_slots),
            "seed": plan_data.get("seed")
        },
        "throttle": {
            "interval_sec": args.interval,
            "max_rps": round(1.0 / args.interval, 3),
            "backoff_on_429": "exponential"
        },
        "storage": {
            "run_dir": run_dir,
            "raw_dir": raw_dir,
            "extracted_dir": extracted_dir
        },
        "logfile": log_file
    }
    with open(started_file, "w") as f:
        json.dump(started_info, f, indent=2)
    log_msg(f"Emitted {started_file}", log_file)

    # Cache reuse sources: old raw dir
    old_raw_dir = os.path.join(args.data_dir, "raw")

    successful_slots = 0
    reused_cache_slots = 0
    skipped_slots = 0
    failed_slots = 0
    total_tx_count = 0
    total_candidate_count = 0
    total_failed_tx_count = 0
    total_raw_bytes = 0

    t_start = time.time()

    for idx, slot in enumerate(sampled_slots, 1):
        # 1. Budget and resource limits check
        now_dt = datetime.datetime.now(datetime.timezone.utc)
        if now_dt >= budget_deadline:
            log_msg(f"WARNING: Budget deadline reached ({now_dt.isoformat()} >= {budget_deadline.isoformat()}). Halting collection cleanly.", log_file)
            break

        if total_raw_bytes > args.max_chain_gb * 1024 * 1024 * 1024:
            log_msg(f"WARNING: Raw storage limit exceeded ({total_raw_bytes} > {args.max_chain_gb}GB). Halting collection cleanly.", log_file)
            break

        slot_file = os.path.join(raw_dir, f"slot_{slot}.json.gz")
        old_slot_file = os.path.join(old_raw_dir, f"slot_{slot}.json.gz")

        # 2. Check if already exists in run2 or old raw
        source_file = None
        if os.path.exists(slot_file):
            source_file = slot_file
        elif os.path.exists(old_slot_file):
            source_file = old_slot_file
            # Copy or link to raw_dir to isolate run2
            try:
                with open(old_slot_file, "rb") as sf, open(slot_file, "wb") as df:
                    df.write(sf.read())
                source_file = slot_file
                reused_cache_slots += 1
            except Exception as ce:
                source_file = old_slot_file

        if source_file and os.path.exists(source_file):
            try:
                with gzip.open(source_file, "rt", encoding="utf-8") as f:
                    res_data = json.load(f)
                block_res = res_data.get("result")
                if block_res:
                    extracted = extract_slot_transactions(slot, block_res)
                    successful_slots += 1
                    total_tx_count += len(extracted)
                    total_candidate_count += sum(1 for r in extracted if r["is_candidate_interaction"])
                    total_failed_tx_count += sum(1 for r in extracted if not r["is_success"])
                    raw_sz = os.path.getsize(source_file)
                    total_raw_bytes += raw_sz

                    with gzip.open(records_file, "at", encoding="utf-8") as rf:
                        for r in extracted:
                            rf.write(json.dumps(r) + "\n")

                    log_msg(f"[{idx}/{len(sampled_slots)}] Slot {slot} loaded from cache (Txs: {len(extracted)})", log_file)
                    continue
            except Exception as e:
                log_msg(f"Error loading cached slot {slot}: {e}, will fetch via RPC...", log_file)

        # 3. Call getBlock via RPC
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

        # Method rate limit monitor
        rem = headers.get("x-ratelimit-method-remaining")
        if rem is not None:
            try:
                if int(rem) <= 2:
                    time.sleep(3.0)
            except:
                pass

        if err or status != 200:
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

        try:
            parsed_res = json.loads(body)
            block_res = parsed_res.get("result")
            if not block_res:
                rpc_err = parsed_res.get("error")
                if rpc_err and (rpc_err.get("code") in [-32007, -32009] or "skipped" in rpc_err.get("message", "").lower()):
                    skipped_slots += 1
                    time.sleep(args.interval)
                    continue
                failed_slots += 1
                log_msg(f"[{idx}/{len(sampled_slots)}] Slot {slot} no result: {parsed_res.get('error')}", log_file)
                time.sleep(args.interval)
                continue

            # Validate blockTime bounds
            bt = block_res.get("blockTime")
            if bt and time_start and time_end:
                if bt < time_start - 7200 or bt > time_end + 7200:
                    log_msg(f"[{idx}/{len(sampled_slots)}] WARNING: Slot {slot} blockTime {bt} diverges from plan bounds [{time_start}, {time_end}]", log_file)

            # Save raw gzipped response
            with gzip.open(slot_file, "wb") as gf:
                gf.write(body)
            raw_sz = os.path.getsize(slot_file)
            total_raw_bytes += raw_sz

            # Extract mechanical fields
            extracted = extract_slot_transactions(slot, block_res)
            successful_slots += 1
            slot_tx = len(extracted)
            slot_cand = sum(1 for r in extracted if r["is_candidate_interaction"])
            slot_fail = sum(1 for r in extracted if not r["is_success"])

            total_tx_count += slot_tx
            total_candidate_count += slot_cand
            total_failed_tx_count += slot_fail

            # Append to records
            with gzip.open(records_file, "at", encoding="utf-8") as rf:
                for r in extracted:
                    rf.write(json.dumps(r) + "\n")

            elapsed = time.time() - t_start
            rate = successful_slots / elapsed if elapsed > 0 else 0
            eta_m = ((len(sampled_slots) - idx) / rate / 60) if rate > 0 else 0

            log_msg(
                f"[{idx}/{len(sampled_slots)}] Slot {slot} OK | Txs: {slot_tx} | Cand: {slot_cand} | Fail: {slot_fail} | "
                f"Total Txs: {total_tx_count} | Raw: {total_raw_bytes/(1024*1024):.1f} MB | ETA: {eta_m:.1f}m", log_file
            )

        except Exception as e:
            failed_slots += 1
            log_msg(f"[{idx}/{len(sampled_slots)}] Slot {slot} parse exception: {e}", log_file)

        # 4. Partial Checkpoint emission
        if idx % args.checkpoint_interval == 0 or idx == len(sampled_slots):
            checkpoint_data = {
                "checkpoint_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "collector_pid": os.getpid(),
                "current_index": idx,
                "target_slots": len(sampled_slots),
                "successful_slots": successful_slots,
                "reused_cache_slots": reused_cache_slots,
                "skipped_slots": skipped_slots,
                "failed_slots": failed_slots,
                "total_transactions": total_tx_count,
                "total_candidate_interactions": total_candidate_count,
                "total_failed_transactions": total_failed_tx_count,
                "total_raw_bytes": total_raw_bytes,
                "raw_mb": round(total_raw_bytes / (1024 * 1024), 2),
                "elapsed_sec": round(time.time() - t_start, 1)
            }
            try:
                with open(checkpoint_file, "w") as cf:
                    json.dump(checkpoint_data, cf, indent=2)
            except:
                pass

        time.sleep(args.interval)

    # Collection Finished / Stopped
    utc_end = datetime.datetime.now(datetime.timezone.utc).isoformat()
    duration_sec = time.time() - t_start

    completed_data = {
        "status": "COMPLETED" if successful_slots + skipped_slots >= len(sampled_slots) else "PARTIAL_STOPPED",
        "utc_start": utc_start,
        "utc_end": utc_end,
        "duration_sec": round(duration_sec, 2),
        "sampling": {
            "target_slots": len(sampled_slots),
            "successful_slots": successful_slots,
            "reused_cache_slots": reused_cache_slots,
            "skipped_slots": skipped_slots,
            "failed_slots": failed_slots,
            "coverage_pct": round(successful_slots / len(sampled_slots) * 100, 2)
        },
        "dataset_summary": {
            "total_transactions": total_tx_count,
            "total_failed_transactions": total_failed_tx_count,
            "total_candidate_interactions": total_candidate_count,
            "total_raw_storage_bytes": total_raw_bytes,
            "total_raw_storage_mb": round(total_raw_bytes / (1024 * 1024), 2)
        },
        "files": {
            "run_dir": run_dir,
            "raw_dir": raw_dir,
            "extracted_records": records_file,
            "log_file": log_file
        }
    }
    with open(completed_file, "w") as f:
        json.dump(completed_data, f, indent=2)

    log_msg(f"Collection state emitted to {completed_file}", log_file)
    log_msg(f"Finished: {successful_slots}/{len(sampled_slots)} slots, {total_tx_count} txs, {total_raw_bytes/(1024*1024):.2f} MB storage", log_file)

if __name__ == "__main__":
    main()
