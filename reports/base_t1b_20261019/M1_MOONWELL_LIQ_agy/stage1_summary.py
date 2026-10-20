import json
import os
import sys
from collections import defaultdict
from rpc_client import RPCClient

def run_stage1(input_path: str, output_path: str, rpc: RPCClient):
    print(f"Reading input from {input_path}...")
    with open(input_path, "r", encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]

    print(f"Loaded {len(rows)} liquidation events.")
    
    # Aggregation containers
    liq_groups = defaultdict(list)
    all_tx_froms = set()
    all_liquidators = set()
    
    total_repay = 0.0
    total_seized = 0.0
    total_net_est = 0.0
    total_net_liq = 0.0
    calm_total = 0
    burst_total = 0

    for r in rows:
        liq = r["liquidator"].lower()
        liq_groups[liq].append(r)
        all_liquidators.add(liq)
        all_tx_froms.add(r["tx_from"].lower())
        
        repay = float(r.get("repay_usd", 0.0))
        seized = float(r.get("seized_usd", 0.0))
        net_est = float(r.get("net_est_usd", 0.0))
        net_liq = float(r.get("net_liq_usd", 0.0))
        
        total_repay += repay
        total_seized += seized
        total_net_est += net_est
        total_net_liq += net_liq
        
        if r.get("is_burst", False):
            burst_total += 1
        else:
            calm_total += 1

    print(f"Found {len(all_liquidators)} unique liquidators, {len(all_tx_froms)} unique tx_from EOAs.")

    # Fetch code for liquidators to determine Contract vs EOA
    print("Fetching eth_getCode for liquidators...")
    liq_code_info = {}
    for idx, liq in enumerate(sorted(all_liquidators)):
        code_hex = rpc.get_code(liq)
        # 0x or empty means EOA, otherwise contract
        code_bytes_len = max(0, (len(code_hex) - 2) // 2) if code_hex.startswith("0x") else 0
        is_contract = code_bytes_len > 0
        liq_code_info[liq] = {
            "is_contract": is_contract,
            "code_size_bytes": code_bytes_len
        }
        if (idx + 1) % 10 == 0 or (idx + 1) == len(all_liquidators):
            print(f"  eth_getCode progress: {idx + 1}/{len(all_liquidators)}")

    # Fetch nonce for tx_from EOAs
    print("Fetching eth_getTransactionCount for tx_from EOAs...")
    tx_from_nonces = {}
    for idx, eoa in enumerate(sorted(all_tx_froms)):
        nonce = rpc.get_transaction_count(eoa)
        tx_from_nonces[eoa] = nonce
        if (idx + 1) % 20 == 0 or (idx + 1) == len(all_tx_froms):
            print(f"  eth_getTransactionCount progress: {idx + 1}/{len(all_tx_froms)}")

    # Build detailed liquidator records
    liquidator_list = []
    for liq, items in liq_groups.items():
        repay_sum = sum(float(x.get("repay_usd", 0.0)) for x in items)
        seized_sum = sum(float(x.get("seized_usd", 0.0)) for x in items)
        net_est_sum = sum(float(x.get("net_est_usd", 0.0)) for x in items)
        net_liq_sum = sum(float(x.get("net_liq_usd", 0.0)) for x in items)
        
        calm_count = sum(1 for x in items if not x.get("is_burst", False))
        burst_count = sum(1 for x in items if x.get("is_burst", False))
        
        dates = sorted(x["day_utc"] for x in items)
        blocks = sorted(x["block_number"] for x in items)
        
        debt_tokens = sorted(list(set(x["debt_asset"].lower() for x in items if "debt_asset" in x)))
        collateral_tokens = sorted(list(set(x["collateral_asset"].lower() for x in items if "collateral_asset" in x)))
        
        tx_from_set = sorted(list(set(x["tx_from"].lower() for x in items if "tx_from" in x)))
        tx_from_details = [{"address": addr, "current_nonce": tx_from_nonces.get(addr, 0)} for addr in tx_from_set]
        
        c_info = liq_code_info.get(liq, {"is_contract": False, "code_size_bytes": 0})

        liquidator_list.append({
            "liquidator": liq,
            "is_contract": c_info["is_contract"],
            "code_size_bytes": c_info["code_size_bytes"],
            "total_tx_count": len(items),
            "calm_tx_count": calm_count,
            "burst_tx_count": burst_count,
            "repay_usd_sum": round(repay_sum, 6),
            "seized_usd_sum": round(seized_sum, 6),
            "net_est_usd_sum": round(net_est_sum, 6),
            "net_liq_usd_sum": round(net_liq_sum, 6),
            "first_date": dates[0],
            "last_date": dates[-1],
            "first_block": blocks[0],
            "last_block": blocks[-1],
            "debt_tokens": debt_tokens,
            "collateral_tokens": collateral_tokens,
            "tx_from_list": tx_from_details
        })

    # Sort liquidators by repay_usd_sum descending
    liquidator_list.sort(key=lambda x: x["repay_usd_sum"], reverse=True)

    # Verification: check sum of repay_usd_sum matches total_repay
    stage1_total_repay = sum(x["repay_usd_sum"] for x in liquidator_list)
    repay_diff = abs(stage1_total_repay - total_repay)
    print(f"Validation check: total_repay={total_repay:.6f}, stage1_sum={stage1_total_repay:.6f}, diff={repay_diff:.6f}")
    assert repay_diff < 0.01, f"Validation failed: diff {repay_diff} >= 0.01"

    output_data = {
        "summary": {
            "total_liquidators": len(all_liquidators),
            "total_txs": len(rows),
            "calm_txs": calm_total,
            "burst_txs": burst_total,
            "total_repay_usd": round(total_repay, 6),
            "total_seized_usd": round(total_seized, 6),
            "total_net_est_usd": round(total_net_est, 6),
            "total_net_liq_usd": round(total_net_liq, 6),
            "repay_diff_vs_input": round(repay_diff, 8)
        },
        "liquidators": liquidator_list
    }

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output_data, f, indent=2, ensure_ascii=False)

    print(f"Stage 1 completed successfully and saved to {output_path}!")
    return output_data

if __name__ == "__main__":
    base_dir = os.path.dirname(os.path.abspath(__file__))
    input_file = os.path.join(base_dir, "..", "L1_LENDING_agy", "l1_rows_moonwell_full.jsonl")
    output_file = os.path.join(base_dir, "m1_stage1_liquidators.json")
    log_file = os.path.join(base_dir, "rpc_log.jsonl")
    cache_file = os.path.join(base_dir, "rpc_cache.jsonl")
    
    rpc = RPCClient(log_path=log_file, cache_path=cache_file)
    run_stage1(input_file, output_file, rpc)
