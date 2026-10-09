#!/usr/bin/env python3
"""
nevm_sui_collect.py: SUI raw transaction and checkpoint collector for N-002.
Complies with all constraints:
- Public GraphQL endpoint: https://graphql.mainnet.sui.io/graphql
- Strictly throttled <= 0.5 rps (delay >= 2.0s)
- Exponential backoff on HTTP 429 / network errors
- Saves full raw responses gzipped
- Extracts raw balance changes, gas costs, sender deltas, and dex calls
- Preserves failures, fees, and signer identities
- Enforces max storage <= 2GB and max wall-time <= 4h
"""

import sys
import os
import json
import time
import random
import gzip
import hashlib
import argparse
import urllib.request
from datetime import datetime, timezone

DEX_PACKAGES = {
    "0x1eabed72c53feb3805120a081dc15963c204dc8d091542592abaf7a35689b2fb": "Cetus",
    "0x000000000000000000000000000000000000000000000000000000000000dee9": "DeepBook_V2",
    "0xdee9": "DeepBook_V2",
    "0x2c8d603bc51326b8c13cef9dd07031a408a48dddb541963357661df5d3204809": "DeepBook_V3",
    "0xf48222c4e057fa468baf136bff8e12504209d43850c5778f76159292a96f621e": "DeepBook_V3",
    "0xcaf6ba059d539a97646d47f0b9ddf843e138d215e2a12ca1f4585d386f7aec3a": "DeepBook_V3",
    "0xd075338d105482f1527cbfd363d6413558f184dec36d9138a70261e87f486e9c": "Turbos",
    "0x3492c874c1e3b3e2984e8c41b589e642d4d0a5d6459e5a9cfc2d52fd7c89c267": "Turbos_Bluefin_Pool",
    "0x3ec740df8428aa9c93aaef7f8cc1542ac3194fd014826b51bfe245346d64efc7": "Bluefin_Perp",
    "0x25929e7f29e0a30eb4e692952ba1b5b65a3a4d65ab5f2a32e1ba3edcb587f26d": "FlowX",
    "0xde2c47eb0da8c74e4d0f6a220c41619681221b9c2590518095f0f0c2d3f3c772": "FlowX",
    "0x4e2df80a5e2fd0392878298c51ce15164222111ccea05504b9291b158f552677": "Aftermath",
    "0xefe170ec0be4d762196bededd7a065816576198a6527c99282a2551a08edd38c": "Aftermath",
    "0x70285592c97965e811e0c6f98dccc3a9c2b4ad854b3594faab9597ada267b860": "Momentum"
}

STANDARD_PACKAGES = {
    "0x1", "0x2", "0x3",
    "0x0000000000000000000000000000000000000000000000000000000000000001",
    "0x0000000000000000000000000000000000000000000000000000000000000002",
    "0x0000000000000000000000000000000000000000000000000000000000000003"
}

GRAPHQL_QUERY = """
query GetCheckpointData($sn: UInt53!) {
  checkpoint(sequenceNumber: $sn) {
    sequenceNumber
    timestamp
    networkTotalTransactions
    epoch {
      epochId
      referenceGasPrice
    }
    transactions(first: 50) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        digest
        sender {
          address
        }
        gasInput {
          gasPrice
          gasBudget
        }
        effects {
          status
          gasEffects {
            gasSummary {
              computationCost
              storageCost
              storageRebate
              nonRefundableStorageFee
            }
          }
          balanceChangesJson
        }
        transactionJson
      }
    }
  }
}
"""

def fetch_checkpoint(endpoint, sn, max_retries=5):
    body = json.dumps({
        "query": GRAPHQL_QUERY,
        "variables": {"sn": sn}
    }).encode("utf-8")
    
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "nevm-sui-collector/1.0"
    }
    
    backoff = 2.0
    for attempt in range(max_retries):
        t0 = time.time()
        try:
            req = urllib.request.Request(endpoint, data=body, headers=headers)
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                latency = round((time.time() - t0) * 1000, 2)
                return True, raw, latency, None
        except urllib.error.HTTPError as e:
            if e.code == 429:
                print(f"[WARN] HTTP 429 encountered for sn={sn}, backoff {backoff}s...", file=sys.stderr)
                time.sleep(backoff)
                backoff = min(backoff * 2.0, 60.0)
            else:
                return False, None, 0, f"HTTPError {e.code}: {e.reason}"
        except Exception as e:
            time.sleep(backoff)
            backoff = min(backoff * 2.0, 30.0)
            if attempt == max_retries - 1:
                return False, None, 0, str(e)
    return False, None, 0, "Exceeded max retries"

def parse_tx(tx, cp_meta):
    digest = tx.get("digest")
    sender_obj = tx.get("sender")
    sender = sender_obj.get("address") if sender_obj else None
    
    effects = tx.get("effects") or {}
    status = effects.get("status") # SUCCESS / FAILURE
    
    gas_input = tx.get("gasInput") or {}
    gas_price = int(gas_input.get("gasPrice", 0)) if gas_input.get("gasPrice") else 0
    gas_budget = int(gas_input.get("gasBudget", 0)) if gas_input.get("gasBudget") else 0
    
    gas_summary = (effects.get("gasEffects") or {}).get("gasSummary") or {}
    comp_cost = int(gas_summary.get("computationCost", 0)) if gas_summary.get("computationCost") else 0
    storage_cost = int(gas_summary.get("storageCost", 0)) if gas_summary.get("storageCost") else 0
    storage_rebate = int(gas_summary.get("storageRebate", 0)) if gas_summary.get("storageRebate") else 0
    non_refundable = int(gas_summary.get("nonRefundableStorageFee", 0)) if gas_summary.get("nonRefundableStorageFee") else 0
    net_fee = comp_cost + storage_cost - storage_rebate
    
    rgp = int(cp_meta.get("referenceGasPrice", 100))
    gas_ratio = round(gas_price / rgp, 4) if rgp > 0 else 1.0
    
    balance_changes = effects.get("balanceChangesJson") or []
    sender_deltas = {}
    if sender and isinstance(balance_changes, list):
        for bc in balance_changes:
            owner = bc.get("owner", {})
            owner_addr = owner.get("AddressOwner")
            if owner_addr and owner_addr.lower() == sender.lower():
                coin = bc.get("coinType")
                amt = int(bc.get("amount", 0))
                sender_deltas[coin] = sender_deltas.get(coin, 0) + amt
                
    # Parse PTB commands
    t_json = tx.get("transactionJson") or {}
    pt = t_json.get("kind", {}).get("programmableTransaction") or {}
    commands = pt.get("commands") or []
    
    dex_calls = []
    custom_packages = set()
    for cmd in commands:
        if "moveCall" in cmd:
            mc = cmd["moveCall"]
            pkg = (mc.get("package") or "").lower()
            mod = mc.get("module")
            fn = mc.get("function")
            
            # Match DEX
            matched_dex = None
            for dex_p, name in DEX_PACKAGES.items():
                if pkg == dex_p.lower():
                    matched_dex = name
                    break
            if matched_dex:
                dex_calls.append({"dex": matched_dex, "module": mod, "function": fn})
            elif pkg not in STANDARD_PACKAGES and not pkg.startswith("0x000000000000000000000000000000000000000000000000000000000000000"):
                custom_packages.add(pkg)
                
    return {
        "checkpoint_sn": cp_meta["sequenceNumber"],
        "checkpoint_timestamp": cp_meta["timestamp"],
        "epoch_id": cp_meta["epochId"],
        "reference_gas_price": rgp,
        "digest": digest,
        "sender": sender,
        "status": status,
        "gas_price": gas_price,
        "gas_budget": gas_budget,
        "gas_price_ratio": gas_ratio,
        "computation_cost": comp_cost,
        "storage_cost": storage_cost,
        "storage_rebate": storage_rebate,
        "non_refundable_storage_fee": non_refundable,
        "net_fee_mist": net_fee,
        "sender_deltas": sender_deltas,
        "dex_call_count": len(dex_calls),
        "dex_calls": dex_calls,
        "custom_packages": list(custom_packages),
        "is_ptb": bool(pt)
    }

def get_dir_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            fp = os.path.join(root, f)
            if not os.path.islink(fp):
                total += os.path.getsize(fp)
    return total

def main():
    parser = argparse.ArgumentParser(description="SUI N-002 collector")
    parser.add_argument("--data-dir", default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sui")
    parser.add_argument("--start-sn", type=int, default=331737229, help="24h start checkpoint")
    parser.add_argument("--end-sn", type=int, default=332115000, help="24h end checkpoint")
    parser.add_argument("--sample-count", type=int, default=1500, help="Sample target count")
    parser.add_argument("--seed", type=int, default=20261010, help="Random sampling seed")
    parser.add_argument("--max-runtime-hours", type=float, default=3.8, help="Max wall-time in hours")
    parser.add_argument("--max-disk-mb", type=int, default=1900, help="Max disk storage in MB (safety < 2GB)")
    parser.add_argument("--throttle-delay", type=float, default=2.1, help="Delay between requests (<= 0.5 rps)")
    args = parser.parse_args()

    endpoint = "https://graphql.mainnet.sui.io/graphql"
    os.makedirs(args.data_dir, exist_ok=True)
    raw_dir = os.path.join(args.data_dir, "raw_checkpoints")
    os.makedirs(raw_dir, exist_ok=True)
    
    txs_out_path = os.path.join(args.data_dir, "collected_txs.jsonl.gz")
    state_file = os.path.join(args.data_dir, "collection_state.json")
    
    # Generate deterministic uniform sample
    random.seed(args.seed)
    total_range = list(range(args.start_sn, args.end_sn + 1))
    sample_sns = sorted(random.sample(total_range, min(args.sample_count, len(total_range))))
    
    print(f"=== SUI N-002 Collector Initialized ===")
    print(f"Window: [{args.start_sn}, {args.end_sn}] (Total: {len(total_range):,} checkpoints)")
    print(f"Sampling: {len(sample_sns)} checkpoints (Seed: {args.seed})")
    print(f"Throttle delay: {args.throttle_delay}s (effective rps <= {round(1.0/args.throttle_delay, 3)})")
    print(f"Max wall-time: {args.max_runtime_hours} hours, Max storage: {args.max_disk_mb} MB")

    start_time = time.time()
    max_duration_sec = args.max_runtime_hours * 3600
    
    completed_checkpoints = 0
    total_txs_collected = 0
    failed_checkpoints = 0
    
    # Open append gz
    with gzip.open(txs_out_path, "at", encoding="utf-8") as gz_f:
        for idx, sn in enumerate(sample_sns):
            # Check resource limits
            elapsed = time.time() - start_time
            if elapsed >= max_duration_sec:
                print(f"[HALT] Reached maximum runtime limit of {args.max_runtime_hours} hours. Stopping gracefully.")
                break
            
            cur_disk_mb = get_dir_size(args.data_dir) / (1024 * 1024)
            if cur_disk_mb >= args.max_disk_mb:
                print(f"[HALT] Storage usage reached {cur_disk_mb:.2f} MB (>= limit {args.max_disk_mb} MB). Stopping gracefully.")
                break
                
            success, raw_bytes, latency, err = fetch_checkpoint(endpoint, sn)
            if not success:
                print(f"[ERROR] Failed fetching sn={sn}: {err}")
                failed_checkpoints += 1
                time.sleep(args.throttle_delay)
                continue
                
            # Save raw gzipped
            raw_gz_path = os.path.join(raw_dir, f"checkpoint_{sn}.json.gz")
            with gzip.open(raw_gz_path, "wb") as f_raw:
                f_raw.write(raw_bytes)
                
            # Parse
            try:
                data = json.loads(raw_bytes.decode("utf-8"))
                cp = data.get("data", {}).get("checkpoint")
                if not cp:
                    print(f"[WARN] No checkpoint data in response for sn={sn}")
                    failed_checkpoints += 1
                    time.sleep(args.throttle_delay)
                    continue
                    
                cp_meta = {
                    "sequenceNumber": cp["sequenceNumber"],
                    "timestamp": cp["timestamp"],
                    "epochId": cp.get("epoch", {}).get("epochId"),
                    "referenceGasPrice": cp.get("epoch", {}).get("referenceGasPrice")
                }
                
                tx_nodes = cp.get("transactions", {}).get("nodes", [])
                for t in tx_nodes:
                    parsed_tx = parse_tx(t, cp_meta)
                    gz_f.write(json.dumps(parsed_tx) + "\n")
                    total_txs_collected += 1
                    
                completed_checkpoints += 1
            except Exception as e:
                print(f"[ERROR] Failed parsing sn={sn}: {e}", file=sys.stderr)
                failed_checkpoints += 1
                
            # Update state file periodically
            if completed_checkpoints % 5 == 0 or idx == len(sample_sns) - 1:
                state = {
                    "last_updated_utc": datetime.now(timezone.utc).isoformat(),
                    "completed_checkpoints": completed_checkpoints,
                    "target_checkpoints": len(sample_sns),
                    "total_txs_collected": total_txs_collected,
                    "failed_checkpoints": failed_checkpoints,
                    "elapsed_sec": round(time.time() - start_time, 1),
                    "current_disk_mb": round(cur_disk_mb, 2),
                    "last_sn": sn
                }
                with open(state_file, "w", encoding="utf-8") as f_st:
                    json.dump(state, f_st, indent=2)
                    
            if idx % 10 == 0:
                print(f"Progress [{idx+1}/{len(sample_sns)}]: CPs={completed_checkpoints}, TXs={total_txs_collected}, Disk={cur_disk_mb:.1f}MB, Elapsed={round(elapsed/60, 1)}m")
                
            time.sleep(args.throttle_delay)

    print(f"=== SUI N-002 Collector Finished ===")
    print(f"Completed Checkpoints: {completed_checkpoints}, Total TXs: {total_txs_collected}")

if __name__ == "__main__":
    main()
