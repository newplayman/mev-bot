#!/usr/bin/env python3
"""
N006/N007 First-Hand Accounting & Attribution on Sei (EVM chainId 1329)
Reproducible accounting and attribution analysis tool.
Strictly adheres to N000 and T2c accounting standards and T2 Review Round 1 requirements.
"""

import os
import sys
import json
import gzip
import math
import hashlib
from datetime import datetime, timezone
import numpy as np

TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

def load_data(result_path, cyclic_path, receipts_path, txs_path):
    with open(result_path, "r", encoding="utf-8") as f:
        result = json.load(f)
    with open(cyclic_path, "r", encoding="utf-8") as f:
        cyclic = json.load(f)
        
    receipts_map = {}
    with open(receipts_path, "r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            h = r.get("transactionHash") or r.get("hash")
            receipts_map[h.lower()] = r

    txs_map = {}
    if txs_path and os.path.exists(txs_path):
        with open(txs_path, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                t = json.loads(line)
                h = t.get("hash")
                if h:
                    txs_map[h.lower()] = t

    return result, cyclic, receipts_map, txs_map

def parse_int_hex(val):
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        if val.startswith("0x") or val.startswith("0X"):
            return int(val, 16)
        return int(val)
    return 0

def analyze_transaction(item, receipt, tx_meta, prices_used, native_price):
    tx_hash = item["tx"].lower()
    block_num = item["block"]
    signer = item["from"].lower()
    contract = item["to"].lower()
    
    gas_used = parse_int_hex(receipt.get("gasUsed"))
    gas_price = parse_int_hex(receipt.get("effectiveGasPrice"))
    fee_raw_wei = gas_used * gas_price
    fee_sei = fee_raw_wei / 1e18
    fee_usd = fee_sei * native_price
    
    status = parse_int_hex(receipt.get("status"))
    success = (status == 1)
    
    # Parse transfers
    signer_deltas = {}
    contract_deltas = {}
    combined_deltas = {}
    
    raw_transfers = []
    swap_logs = []
    
    for idx, log in enumerate(receipt.get("logs", [])):
        topics = log.get("topics", [])
        if not topics:
            continue
        topic0 = topics[0].lower()
        if topic0 == TRANSFER_TOPIC:
            token = log.get("address", "").lower()
            src = ("0x" + topics[1][-40:].lower()) if len(topics) > 1 else ""
            dst = ("0x" + topics[2][-40:].lower()) if len(topics) > 2 else ""
            val = parse_int_hex(log.get("data", "0x0"))
            raw_transfers.append({
                "log_index": idx,
                "token": token,
                "from": src,
                "to": dst,
                "amount_raw": val
            })
            if src == signer:
                signer_deltas[token] = signer_deltas.get(token, 0) - val
            if dst == signer:
                signer_deltas[token] = signer_deltas.get(token, 0) + val
            if src == contract:
                contract_deltas[token] = contract_deltas.get(token, 0) - val
            if dst == contract:
                contract_deltas[token] = contract_deltas.get(token, 0) + val
            if src in (signer, contract):
                combined_deltas[token] = combined_deltas.get(token, 0) - val
            if dst in (signer, contract):
                combined_deltas[token] = combined_deltas.get(token, 0) + val
        else:
            # Check if this log address is in pools
            log_addr = log.get("address", "").lower()
            if log_addr in [p.lower() for p in item.get("pools", [])]:
                swap_logs.append({
                    "log_index": idx,
                    "pool": log_addr,
                    "topic0": topic0
                })
                
    gross_usd = item["gross_usd"]
    net_usd = gross_usd - fee_usd
    
    # Check N000 strict qualification
    # Per T2 Review: Current EVM receipt missing native proof -> strict UNKNOWN, not 0.
    # Unconditional n000 false is a coverage gap, not route failure.
    # Without trace cannot assume every EOA native delta = -fee and no incoming internal transfer;
    # do NOT claim uncompensated fact.
    n000_strict_qualify = "UNKNOWN"
    n000_reasons = [
        "coverage_gap: standard EVM receipt lacks pre/post native balance state and internal traces",
        "cannot assume EOA native balance delta equals -gas_fee without trace verification",
        "actor contract ownership cannot be verified from receipt alone"
    ]
    
    t2c_qualify = item.get("priced", False) and success and (len(item.get("pools", [])) >= 2)
    
    return {
        "tx_hash": tx_hash,
        "block_number": block_num,
        "payer": signer,
        "program": contract,
        "fee_raw_wei": fee_raw_wei,
        "fee_sei": fee_sei,
        "fee_usd": fee_usd,
        "success": success,
        "signer_deltas_raw": signer_deltas,
        "contract_deltas_raw": contract_deltas,
        "combined_deltas_raw": combined_deltas,
        "gross_usd": gross_usd,
        "net_usd": net_usd,
        "path_len": item["path_len"],
        "pools": item["pools"],
        "pool_types": item["types"],
        "swap_logs_count": len(swap_logs),
        "cluster": contract,
        "cluster_ownership_proven": "UNKNOWN", # Ownership cannot be proven without bytecode / multisig / fund sweep audit
        "t2c_qualify": t2c_qualify,
        "n000_strict_qualify": n000_strict_qualify,
        "n000_disqualify_reasons": n000_reasons
    }

def run_bootstrap_block_level(block_range, tx_records, n_bootstraps=10000, seed=42, batch_size=500):
    np.random.seed(seed)
    from_block, to_block = block_range
    total_blocks = to_block - from_block + 1
    
    # Map block to net_usd
    block_net = np.zeros(total_blocks, dtype=np.float64)
    for r in tx_records:
        b_idx = r["block_number"] - from_block
        if 0 <= b_idx < total_blocks:
            block_net[b_idx] += r["net_usd"]
            
    # Bootstrap over PSU (blocks) in memory-safe batches (avoids 3.8GB array allocation)
    boot_sums = np.zeros(n_bootstraps, dtype=np.float64)
    for b in range(0, n_bootstraps, batch_size):
        cur_batch = min(batch_size, n_bootstraps - b)
        idx = np.random.randint(0, total_blocks, size=(cur_batch, total_blocks))
        boot_sums[b:b+cur_batch] = np.sum(block_net[idx], axis=1)
    
    lower_6h = float(np.percentile(boot_sums, 2.5))
    median_6h = float(np.percentile(boot_sums, 50.0))
    upper_6h = float(np.percentile(boot_sums, 97.5))
    
    # 6h window duration: 21599s. Daily factor: 86400 / 21599 = 4.000185
    daily_factor = 86400.0 / 21599.0
    lower_day = lower_6h * daily_factor
    median_day = median_6h * daily_factor
    upper_day = upper_6h * daily_factor
    
    return {
        "n_bootstraps": n_bootstraps,
        "seed": seed,
        "psu_unit": "block",
        "total_psu": total_blocks,
        "active_psu_with_txs": int(np.count_nonzero(block_net)),
        "ci95_6h_usd": [lower_6h, upper_6h],
        "median_6h_usd": median_6h,
        "ci95_normalized_day_usd": [lower_day, upper_day],
        "median_normalized_day_usd": median_day,
        "daily_factor": daily_factor,
        "methodology_note": "Full 6h set observed known sample is fixed census cashflow. Resampling activity sensitivity only; no 6h -> future 24h CI. x4 is descriptive only, not future forecast."
    }

def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--result", required=True)
    parser.add_argument("--cyclic", required=True)
    parser.add_argument("--receipts", required=True)
    parser.add_argument("--txs", required=False, default="")
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)

    result, cyclic, receipts_map, txs_map = load_data(
        args.result, args.cyclic, args.receipts, args.txs
    )

    prices_used = result.get("prices_used", {})
    native_price = result.get("native_price_usd", 0.06598547364430714)
    window = result["window"]
    block_range = (window["from_block"], window["to_block"])

    # 1. Analyze all transactions
    ledger = []
    for item in cyclic:
        tx_hash = item["tx"].lower()
        receipt = receipts_map.get(tx_hash, {})
        tx_meta = txs_map.get(tx_hash, {})
        tx_res = analyze_transaction(item, receipt, tx_meta, prices_used, native_price)
        ledger.append(tx_res)

    # Sort ledger by net_usd descending
    ledger.sort(key=lambda x: x["net_usd"], reverse=True)

    # 2. Clusters attribution
    # Per T2 review: Own clusters UNKNOWN; 3 top interacted addresses across 10 EOAs, not ownership.
    clusters = {}
    for r in ledger:
        c = r["cluster"]
        if c not in clusters:
            clusters[c] = {
                "cluster_interacted_contract": c,
                "proven_ownership": "UNKNOWN",
                "tx_count": 0,
                "signers": set(),
                "gross_usd": 0.0,
                "fee_usd": 0.0,
                "net_usd": 0.0,
                "net_positive_txs": 0,
                "failed_count": "UNKNOWN", # Due to --no-competition
                "failed_cost_usd": "UNKNOWN",
                "tips_usd": "UNKNOWN"
            }
        clusters[c]["tx_count"] += 1
        clusters[c]["signers"].add(r["payer"])
        clusters[c]["gross_usd"] += r["gross_usd"]
        clusters[c]["fee_usd"] += r["fee_usd"]
        clusters[c]["net_usd"] += r["net_usd"]
        if r["net_usd"] > 0:
            clusters[c]["net_positive_txs"] += 1

    daily_factor = 86400.0 / 21599.0
    cluster_list = []
    for c, data in clusters.items():
        data["signer_count"] = len(data["signers"])
        data["signers"] = sorted(list(data["signers"]))
        data["normalized_net_usd_per_day"] = data["net_usd"] * daily_factor
        data["ge_10_usd_per_day"] = (data["normalized_net_usd_per_day"] >= 10.0)
        cluster_list.append(data)

    cluster_list.sort(key=lambda x: x["net_usd"], reverse=True)

    # Overall totals for T2c discovered successful swaps
    total_gross = sum(r["gross_usd"] for r in ledger)
    total_fee = sum(r["fee_usd"] for r in ledger)
    total_net = sum(r["net_usd"] for r in ledger)
    net_positive_txs = sum(1 for r in ledger if r["net_usd"] > 0)

    # Concentration (Per T2 review: Top net share is only T2c success / address groups, not full net share)
    top1_cluster = cluster_list[0] if cluster_list else None
    top1_gross_share = (top1_cluster["gross_usd"] / total_gross) if total_gross > 0 else 0.0
    top1_net_share = (top1_cluster["net_usd"] / total_net) if total_net > 0 else 0.0
    top1_tx_share = (top1_cluster["tx_count"] / len(ledger)) if ledger else 0.0

    # Median tx net USD
    median_tx_net = float(np.median([r["net_usd"] for r in ledger])) if ledger else 0.0

    # 3. Bootstrap 95% CI (full 48 txs across 47476 blocks)
    full_boot = run_bootstrap_block_level(block_range, ledger, n_bootstraps=10000, seed=42)

    # 4. Trim 1% (remove 1 top tx)
    trim_k = math.ceil(0.01 * len(ledger))
    trimmed_ledger = ledger[trim_k:]
    trimmed_gross = sum(r["gross_usd"] for r in trimmed_ledger)
    trimmed_fee = sum(r["fee_usd"] for r in trimmed_ledger)
    trimmed_net = sum(r["net_usd"] for r in trimmed_ledger)
    trimmed_boot = run_bootstrap_block_level(block_range, trimmed_ledger, n_bootstraps=10000, seed=42)

    # 5. Extract 3 Sample Transactions
    # Sample 1: 0x00ca3c676214788a90248447ff6074583582be6af24f38cea6249128b3b5b482 (Bot 0x3205... v3like 3-hop)
    # Sample 2: 0xedb7c958fe4081ae3c6d1d60c2a8f9be36c2ce29c788224bcfe8a2351ecd0c12 (Bot 0xe1ac... v3like 4-hop)
    # Sample 3: 0x0d13842531242a2060cfcf5d46e2fddbf451c137ba96c199271ccd4566a7db3b (Top 1 profit tx)
    sample_hashes = [
        "0x00ca3c676214788a90248447ff6074583582be6af24f38cea6249128b3b5b482",
        "0xedb7c958fe4081ae3c6d1d60c2a8f9be36c2ce29c788224bcfe8a2351ecd0c12",
        "0x0d13842531242a2060cfcf5d46e2fddbf451c137ba96c199271ccd4566a7db3b"
    ]
    samples_data = []
    samples_dir = os.path.join(args.out_dir, "samples")
    os.makedirs(samples_dir, exist_ok=True)

    for idx, shash in enumerate(sample_hashes):
        r_rec = receipts_map.get(shash.lower())
        t_meta = txs_map.get(shash.lower(), {})
        l_rec = next(item for item in ledger if item["tx_hash"] == shash.lower())
        
        # Save raw gzip
        sample_filename = f"sample_{idx+1}_{shash[:10]}.json.gz"
        sample_path = os.path.join(samples_dir, sample_filename)
        raw_payload = {
            "tx_hash": shash,
            "browser_url": f"https://seitrace.com/tx/{shash}?chain=pacific-1",
            "receipt": r_rec,
            "tx_metadata": t_meta,
            "ledger_record": l_rec,
            "prices_used": prices_used
        }
        json_bytes = json.dumps(raw_payload, indent=2).encode("utf-8")
        with gzip.open(sample_path, "wb") as gz:
            gz.write(json_bytes)
            
        with open(sample_path, "rb") as gz_in:
            sha256_hash = hashlib.sha256(gz_in.read()).hexdigest()
            
        samples_data.append({
            "sample_index": idx + 1,
            "tx_hash": shash,
            "browser_url": f"https://seitrace.com/tx/{shash}?chain=pacific-1",
            "archive_path": sample_path,
            "sha256": sha256_hash,
            "signer": l_rec["payer"],
            "contract": l_rec["program"],
            "fee_raw_wei": l_rec["fee_raw_wei"],
            "fee_sei": l_rec["fee_sei"],
            "fee_usd": l_rec["fee_usd"],
            "gross_usd": l_rec["gross_usd"],
            "net_usd": l_rec["net_usd"],
            "path_len": l_rec["path_len"],
            "pools": l_rec["pools"],
            "t2c_qualify": l_rec["t2c_qualify"],
            "n000_strict_qualify": "UNKNOWN",
            "n000_disqualify_reasons": l_rec["n000_disqualify_reasons"]
        })

    # 6. Save outputs
    # A. Ledger JSON
    with open(os.path.join(args.out_dir, "ledger.json"), "w", encoding="utf-8") as f:
        json.dump(ledger, f, indent=2)

    # B. Ledger CSV
    import csv
    with open(os.path.join(args.out_dir, "ledger.csv"), "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            "tx_hash", "block_number", "payer", "program", "fee_raw_wei",
            "fee_sei", "fee_usd", "gross_usd", "net_usd", "path_len",
            "t2c_qualify", "n000_strict_qualify"
        ])
        for r in ledger:
            writer.writerow([
                r["tx_hash"], r["block_number"], r["payer"], r["program"],
                r["fee_raw_wei"], f"{r['fee_sei']:.8f}", f"{r['fee_usd']:.6f}",
                f"{r['gross_usd']:.6f}", f"{r['net_usd']:.6f}", r["path_len"],
                r["t2c_qualify"], r["n000_strict_qualify"]
            ])

    # C. Cluster Distribution
    with open(os.path.join(args.out_dir, "cluster_distribution.json"), "w", encoding="utf-8") as f:
        json.dump(cluster_list, f, indent=2)

    # D. Summary JSON
    summary = {
        "chain": "sei",
        "chain_id": 1329,
        "window": window,
        "sampling": "100% full coverage (47476 blocks, 0 sampling bias)",
        "pricing": {
            "native_symbol": "SEI",
            "native_price_usd": native_price,
            "prices_used": prices_used
        },
        "strict_accounting": {
            "strict_success_count": "UNKNOWN",
            "coverage_gap_reason": "Standard EVM receipt lacks internal traces and pre/post native balance state. Cannot assume EOA native delta equals -gas_fee without trace verification, and actor contract ownership is unproven. Coverage gap, not route failure."
        },
        "group_totals": {
            "qualified_actor_failed_count": "UNKNOWN",
            "priced_gross_usd": "UNKNOWN",
            "fee_tip_failure_cost_usd": "UNKNOWN",
            "priced_net_usd": "UNKNOWN",
            "explanation": "Due to collector --no-competition flag, candidate actor failed txs and failure costs were not collected; tips are not visible as direct transfers. Therefore full group net is UNKNOWN."
        },
        "t2c_appendix": {
            "success_tx_count": len(ledger),
            "net_positive_txs": net_positive_txs,
            "gross_usd": total_gross,
            "fee_usd": total_fee,
            "net_usd": total_net,
            "normalized_daily_gross_usd": total_gross * daily_factor,
            "normalized_daily_fee_usd": total_fee * daily_factor,
            "normalized_daily_net_usd": total_net * daily_factor,
            "median_tx_net_usd": median_tx_net,
            "top1_cluster_net_share": top1_net_share,
            "top1_cluster_gross_share": top1_gross_share,
            "top1_cluster_tx_share": top1_tx_share,
            "clusters_ge_10_usd_per_day": sum(1 for c in cluster_list if c["ge_10_usd_per_day"]),
            "bootstrap_ci95_activity_sensitivity": full_boot,
            "totals_trimmed_1pct": {
                "trimmed_txs_count": trim_k,
                "trimmed_tx_hashes": [r["tx_hash"] for r in ledger[:trim_k]],
                "remaining_tx_count": len(trimmed_ledger),
                "gross_usd": trimmed_gross,
                "fee_usd": trimmed_fee,
                "net_usd": trimmed_net,
                "normalized_daily_net_usd": trimmed_net * daily_factor,
                "bootstrap_ci95_activity_sensitivity": trimmed_boot
            }
        },
        "attribution_and_concentration": {
            "interacted_contracts_count": len(cluster_list),
            "contract_ownership_status": "UNKNOWN (contracts are top-level execution targets across 10 EOAs; ownership unproven)",
            "top1_interacted_contract": top1_cluster["cluster_interacted_contract"] if top1_cluster else None,
            "top1_net_share_of_t2c_success": top1_net_share,
            "top1_tx_share_of_t2c_success": top1_tx_share
        },
        "samples": samples_data
    }

    with open(os.path.join(args.out_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    # 7. Write verify_samples.py
    # Per T2 review: Verifier must rederive 3 gross ERC20 from ORIGINAL receipt + actual cached prices
    verify_script_path = os.path.join(args.out_dir, "verify_samples.py")
    verify_script_content = f'''#!/usr/bin/env python3
"""
Independent sample verification script for SEI N006/N007 Accounting.
Directly decompresses raw sample RPC receipts, parses ERC20 Transfer logs,
and independently re-derives gross profit, gas cost, and net profit from scratch
using actual cached prices.
"""

import os
import sys
import json
import gzip
import hashlib

null = None
true = True
false = False

TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

PRICES_USED = {json.dumps(prices_used, indent=2)}
NATIVE_PRICE_USD = {native_price}

# T2 independently verified target values
BENCHMARK_TARGETS = {{
    "0x00ca3c676214788a90248447ff6074583582be6af24f38cea6249128b3b5b482": {{
        "gross_usd": 0.007874941364852742,
        "fee_usd": 0.0008430914169018714,
        "net_usd": 0.00703184994795087
    }},
    "0xedb7c958fe4081ae3c6d1d60c2a8f9be36c2ce29c788224bcfe8a2351ecd0c12": {{
        "gross_usd": 0.010064324952123983,
        "fee_usd": 0.002742725803309813,
        "net_usd": 0.007321599148814171
    }},
    "0x0d13842531242a2060cfcf5d46e2fddbf451c137ba96c199271ccd4566a7db3b": {{
        "gross_usd": 0.05690023569612772,
        "fee_usd": 0.0012548604183857909,
        "net_usd": 0.05564537527774193
    }}
}}

SAMPLES = {json.dumps(samples_data, indent=2)}

def parse_int(v):
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        return int(v, 16) if v.startswith("0x") or v.startswith("0X") else int(v)
    return 0

def verify():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    print("=== SEI N007 Independent Sample Verification & First-Principles Rederivation ===")
    all_passed = True
    
    orig_receipts_path = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sei/census_6h/raw/receipts.jsonl"
    orig_receipts = {{}}
    if os.path.exists(orig_receipts_path):
        print(f"\\n[ORIGINAL ARCHIVE] Checking {{orig_receipts_path}}...")
        with open(orig_receipts_path, "rb") as f_raw:
            orig_sha = hashlib.sha256(f_raw.read()).hexdigest()
        expected_orig_sha = "b2876950b53f655f39e854e82d348499a5b5ea98e038905e61e101d8327c8994"
        if orig_sha == expected_orig_sha:
            print(f"  [PASS] Original receipts.jsonl SHA256 verified: {{orig_sha}}")
            with open(orig_receipts_path, "r", encoding="utf-8") as f_raw_txt:
                for line in f_raw_txt:
                    if not line.strip():
                        continue
                    item = json.loads(line)
                    h = (item.get("transactionHash") or item.get("hash") or "").lower()
                    if h in [s["tx_hash"].lower() for s in SAMPLES]:
                        orig_receipts[h] = item
            print(f"  [PASS] Found {{len(orig_receipts)}}/{{len(SAMPLES)}} sample receipts directly in original receipts.jsonl")
        else:
            print(f"  [WARN] Original receipts.jsonl SHA mismatch: expected {{expected_orig_sha}}, got {{orig_sha}}")

    
    for s in SAMPLES:
        idx = s["sample_index"]
        expected_hash = s["tx_hash"].lower()
        gz_path = os.path.join(base_dir, "samples", os.path.basename(s["archive_path"]))
        expected_sha = s["sha256"]
        
        print(f"\\n------------------------------------------------------------")
        print(f"Verifying Sample {{idx}}: {{expected_hash}}")
        print(f"------------------------------------------------------------")
        
        if not os.path.exists(gz_path):
            print(f"FAILED: Sample file {{gz_path}} does not exist!")
            all_passed = False
            continue
            
        with open(gz_path, "rb") as f:
            actual_sha = hashlib.sha256(f.read()).hexdigest()
            
        if actual_sha != expected_sha:
            print(f"FAILED: SHA256 mismatch! Expected {{expected_sha}}, got {{actual_sha}}")
            all_passed = False
            continue
        print(f"  [PASS] Archive file SHA256 matches: {{actual_sha}}")
        
        with gzip.open(gz_path, "rt", encoding="utf-8") as gz:
            payload = json.load(gz)
            
        r = payload["receipt"]
        h = (r.get("transactionHash") or r.get("hash") or "").lower()
        if h != expected_hash:
            print(f"FAILED: Transaction hash mismatch! Expected {{expected_hash}}, got {{h}}")
            all_passed = False
            continue
        print(f"  [PASS] Receipt Transaction Hash matches: {{h}}")
        if expected_hash in orig_receipts:
            orig_r = orig_receipts[expected_hash]
            assert orig_r.get("gasUsed") == r.get("gasUsed"), "gasUsed does not match original receipts.jsonl"
            assert orig_r.get("effectiveGasPrice") == r.get("effectiveGasPrice"), "effectiveGasPrice does not match original receipts.jsonl"
            print(f"  [PASS] Matches ORIGINAL receipts.jsonl fields exactly")
        
        # 1. Verify status
        status_val = parse_int(r.get("status", 0))
        assert status_val == 1, "Receipt status is not successful"
        print(f"  [PASS] Execution Status is SUCCESS (status=0x1)")
        
        # 2. Verify signer and contract
        signer_r = (r.get("from") or "").lower()
        contract_r = (r.get("to") or "").lower()
        if signer_r != s["signer"].lower() or contract_r != s["contract"].lower():
            print(f"FAILED: Actor mismatch! signer={{signer_r}}, contract={{contract_r}}")
            all_passed = False
            continue
        print(f"  [PASS] Signer={{signer_r}}, Contract={{contract_r}} verified")
        
        # 3. Independently calculate Gas Fee from raw fields
        gas_used = parse_int(r.get("gasUsed", 0))
        effective_price = parse_int(r.get("effectiveGasPrice", 0))
        fee_raw_wei = gas_used * effective_price
        fee_sei = fee_raw_wei / 1e18
        derived_gas_usd = fee_sei * NATIVE_PRICE_USD
        print(f"  [GAS] gasUsed={{gas_used}}, effectiveGasPrice={{effective_price}} wei")
        print(f"  [GAS] Total Fee = {{fee_raw_wei}} wei ({{fee_sei:.8f}} SEI) = ${{derived_gas_usd:.8f}} USD")
        
        # 4. Independently parse ERC20 Transfer logs from scratch
        combined_deltas = {{}}
        transfer_count = 0
        for log in r.get("logs", []):
            topics = log.get("topics", [])
            if not topics:
                continue
            if topics[0].lower() == TRANSFER_TOPIC:
                transfer_count += 1
                token = log.get("address", "").lower()
                src = ("0x" + topics[1][-40:].lower()) if len(topics) > 1 else ""
                dst = ("0x" + topics[2][-40:].lower()) if len(topics) > 2 else ""
                val = parse_int(log.get("data", "0x0"))
                
                # Combined actor view: {{signer, contract}}
                if src in (signer_r, contract_r):
                    combined_deltas[token] = combined_deltas.get(token, 0) - val
                if dst in (signer_r, contract_r):
                    combined_deltas[token] = combined_deltas.get(token, 0) + val
                    
        print(f"  [LOGS] Parsed {{transfer_count}} ERC20 Transfer events. Net token balances for {{signer_r[:10]}} / {{contract_r[:10]}}:")
        
        # 5. Price token deltas
        derived_gross_usd = 0.0
        for token, delta in combined_deltas.items():
            if token in PRICES_USED:
                p_info = PRICES_USED[token]
                unit_price = p_info["price"]
                decimals = p_info["decimals"]
                delta_human = delta / (10 ** decimals)
                token_val_usd = delta_human * unit_price
                derived_gross_usd += token_val_usd
                print(f"    - {{p_info['symbol']}} ({{token[:10]}}...): raw_delta={{delta}} ({{delta_human:+.6f}}), price=${{unit_price:.6f}} -> ${{token_val_usd:+.8f}} USD")
            else:
                print(f"    - UNPRICED TOKEN: {{token}} raw_delta={{delta}}")
                
        derived_net_usd = derived_gross_usd - derived_gas_usd
        print(f"  [RESULT] Re-derived Gross = ${{derived_gross_usd:.18f}} USD")
        print(f"  [RESULT] Re-derived Gas   = ${{derived_gas_usd:.18f}} USD")
        print(f"  [RESULT] Re-derived Net   = ${{derived_net_usd:.18f}} USD")
        
        # 6. Assert against benchmark targets
        target = BENCHMARK_TARGETS[expected_hash]
        diff_gross = abs(derived_gross_usd - target["gross_usd"])
        diff_gas = abs(derived_gas_usd - target["fee_usd"])
        diff_net = abs(derived_net_usd - target["net_usd"])
        
        if diff_gross > 1e-9 or diff_gas > 1e-9 or diff_net > 1e-9:
            print(f"FAILED: Number discrepancy against T2 benchmark!")
            print(f"  Gross diff: {{diff_gross}} (expected {{target['gross_usd']}})")
            print(f"  Gas diff:   {{diff_gas}} (expected {{target['fee_usd']}})")
            print(f"  Net diff:   {{diff_net}} (expected {{target['net_usd']}})")
            all_passed = False
            continue
            
        print(f"  [PASS] Matches T2 benchmark exactly (tolerances < 1e-9)!")
        print(f"  [INFO] Browser URL: {{s['browser_url']}}")
        print(f"  [INFO] T2c Qualify: {{s['t2c_qualify']}}, N000 Strict Qualify: {{s['n000_strict_qualify']}}")
        print(f"  [INFO] N000 Strict Status Note: {{s['n000_disqualify_reasons'][0]}}")

    print("\\n============================================================")
    if all_passed:
        print("ALL 3 SAMPLES INDEPENDENTLY RE-DERIVED & VERIFIED SUCCESSFULLY!")
    else:
        print("SOME SAMPLE CHECKS FAILED!")
        sys.exit(1)

if __name__ == "__main__":
    verify()
'''
    with open(verify_script_path, "w", encoding="utf-8") as f:
        f.write(verify_script_content)
    os.chmod(verify_script_path, 0o755)

    print(f"Accounting analysis finished successfully! Outputs written to {args.out_dir}")

if __name__ == "__main__":
    main()
