import json
import os
import sys
from typing import Dict, Any, List, Tuple
from rpc_client import RPCClient
from events_decoder import (
    TOPIC_LIQUIDATE_BORROW,
    TOPIC_TRANSFER,
    TOPIC_REDEEM,
    TOPIC_BALANCER_FLASHLOAN,
    TOPIC_AAVE_FLASHLOAN,
    TOPIC_UNISWAP_V3_FLASH,
    decode_log
)

BALANCER_VAULT = "0xbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb"

def analyze_tx_funding(tx_hash: str, liq_info: Dict[str, Any], rpc: RPCClient) -> Dict[str, Any]:
    receipt = rpc.get_transaction_receipt(tx_hash)
    if not receipt or not receipt.get("logs"):
        return {
            "tx_hash": tx_hash,
            "block_number": liq_info.get("block_number"),
            "liquidator": liq_info.get("liquidator"),
            "borrower": liq_info.get("borrower"),
            "repay_usd": liq_info.get("repay_usd"),
            "seized_usd": liq_info.get("seized_usd"),
            "debt_asset": liq_info.get("debt_asset"),
            "collateral_asset": liq_info.get("collateral_asset"),
            "funding": "UNKNOWN",
            "flash_protocol": None,
            "flash_source_contract": None,
            "flash_fee_amount": 0,
            "flash_fee_usd": 0.0,
            "evidence_log_indices": [],
            "evidence_description": "Failed to fetch receipt or no logs."
        }

    logs = receipt["logs"]
    liquidator = liq_info.get("liquidator", "").lower()
    debt_mtoken = liq_info.get("debt_asset", "").lower()
    
    # 1. Search for explicit flashloan events
    flash_found = False
    flash_proto = None
    flash_src = None
    flash_fee = 0
    evidence_indices = []
    
    for idx, log in enumerate(logs):
        topics = log.get("topics", [])
        if not topics:
            continue
        t0 = topics[0].lower()
        c_addr = log.get("address", "").lower()

        # Balancer FlashLoan or Balancer Vault log
        if t0 == TOPIC_BALANCER_FLASHLOAN or c_addr == BALANCER_VAULT:
            flash_found = True
            flash_proto = "Balancer"
            flash_src = BALANCER_VAULT
            evidence_indices.append(idx)
        elif t0 == TOPIC_AAVE_FLASHLOAN:
            flash_found = True
            flash_proto = "Aave"
            flash_src = c_addr
            evidence_indices.append(idx)
        elif t0 == TOPIC_UNISWAP_V3_FLASH:
            flash_found = True
            flash_proto = "UniswapV3"
            flash_src = c_addr
            evidence_indices.append(idx)

    # 2. Trace ERC20 transfers of the debt underlying asset
    # Find transfer to the debt mToken (repay)
    repay_log_idx = -1
    repay_payer = None
    repay_amount = 0
    underlying_token = None

    transfers = []
    for idx, log in enumerate(logs):
        topics = log.get("topics", [])
        if not topics:
            continue
        t0 = topics[0].lower()
        if t0 == TOPIC_TRANSFER and len(topics) >= 3:
            token = log.get("address", "").lower()
            from_addr = "0x" + topics[1][-40:].lower()
            to_addr = "0x" + topics[2][-40:].lower()
            val = int(log.get("data", "0x0"), 16) if log.get("data") != "0x" else 0
            transfers.append({
                "idx": idx,
                "token": token,
                "from": from_addr,
                "to": to_addr,
                "val": val
            })
            if to_addr == debt_mtoken:
                repay_log_idx = idx
                repay_payer = from_addr
                repay_amount = val
                underlying_token = token

    # Check if there was an inflow to payer/liquidator before repay and outflow after repay
    inflow_sources = []
    outflow_targets = []

    if repay_payer:
        for t in transfers:
            if t["token"] == underlying_token:
                if t["idx"] < repay_log_idx and t["to"] in (repay_payer, liquidator):
                    inflow_sources.append(t)
                elif t["idx"] > repay_log_idx and t["from"] in (repay_payer, liquidator):
                    outflow_targets.append(t)

    # Check for roundtrip transfer (flash loan / flash swap pattern)
    is_roundtrip = False
    roundtrip_contract = None
    roundtrip_indices = []

    for tin in inflow_sources:
        src = tin["from"]
        for tout in outflow_targets:
            if tout["to"] == src and tout["val"] >= tin["val"] * 0.99:
                is_roundtrip = True
                roundtrip_contract = src
                roundtrip_indices = [tin["idx"], repay_log_idx, tout["idx"]]
                flash_fee = max(0, tout["val"] - tin["val"])
                break
        if is_roundtrip:
            break

    # Determine Funding Class
    funding_type = "UNKNOWN"
    description = ""

    if flash_found or is_roundtrip:
        funding_type = "FLASH"
        proto = flash_proto or "FlashSwap/CustomPool"
        src = flash_src or roundtrip_contract
        all_indices = sorted(list(set(evidence_indices + roundtrip_indices + ([repay_log_idx] if repay_log_idx >= 0 else []))))
        description = f"Flashloan detected from {proto} ({src}). Repaid in same tx."
        return {
            "tx_hash": tx_hash,
            "block_number": liq_info.get("block_number"),
            "liquidator": liquidator,
            "borrower": liq_info.get("borrower"),
            "repay_usd": liq_info.get("repay_usd"),
            "seized_usd": liq_info.get("seized_usd"),
            "debt_asset": debt_mtoken,
            "collateral_asset": liq_info.get("collateral_asset"),
            "funding": funding_type,
            "flash_protocol": proto,
            "flash_source_contract": src,
            "flash_fee_amount": flash_fee,
            "flash_fee_usd": 0.0, # Will be calculated if fee token price known
            "evidence_log_indices": all_indices,
            "evidence_description": description
        }
    else:
        # Check if direct inventory: payer transferred directly to mToken without prior inflow
        if repay_log_idx >= 0:
            funding_type = "INVENTORY"
            evidence_indices = [repay_log_idx]
            description = f"Repayment from inventory ({repay_payer}). No flashloan borrowing or roundtrip in tx."
        else:
            # Fallback check
            funding_type = "INVENTORY"
            description = "No flashloan events or token borrowing detected in tx."

        return {
            "tx_hash": tx_hash,
            "block_number": liq_info.get("block_number"),
            "liquidator": liquidator,
            "borrower": liq_info.get("borrower"),
            "repay_usd": liq_info.get("repay_usd"),
            "seized_usd": liq_info.get("seized_usd"),
            "debt_asset": debt_mtoken,
            "collateral_asset": liq_info.get("collateral_asset"),
            "funding": funding_type,
            "flash_protocol": None,
            "flash_source_contract": None,
            "flash_fee_amount": 0,
            "flash_fee_usd": 0.0,
            "evidence_log_indices": evidence_indices,
            "evidence_description": description
        }

def run_stage2(stage1_path: str, raw_input_path: str, output_path: str, rpc: RPCClient):
    print("Starting Stage 2: Funding Source Analysis...")
    with open(stage1_path, "r", encoding="utf-8") as f:
        stage1_data = json.load(f)

    # Top 10 liquidators
    top10_addrs = set(x["liquidator"].lower() for x in stage1_data["liquidators"][:10])
    print(f"Top 10 liquidators selected: {len(top10_addrs)}")

    with open(raw_input_path, "r", encoding="utf-8") as f:
        all_rows = [json.loads(line) for line in f if line.strip()]

    target_txs = [r for r in all_rows if r["liquidator"].lower() in top10_addrs]
    print(f"Total transactions for Top 10 liquidators: {len(target_txs)} (capped at 200)")
    assert len(target_txs) <= 200, f"Target tx count {len(target_txs)} exceeds 200 limit"

    funding_results = []
    flash_count = 0
    inventory_count = 0
    unknown_count = 0
    flash_repay_usd = 0.0
    inventory_repay_usd = 0.0

    for idx, tx in enumerate(target_txs):
        tx_hash = tx["tx_hash"]
        res = analyze_tx_funding(tx_hash, tx, rpc)
        funding_results.append(res)
        
        ftype = res["funding"]
        repay_val = float(tx.get("repay_usd", 0.0))
        if ftype == "FLASH":
            flash_count += 1
            flash_repay_usd += repay_val
        elif ftype == "INVENTORY":
            inventory_count += 1
            inventory_repay_usd += repay_val
        else:
            unknown_count += 1

        if (idx + 1) % 20 == 0 or (idx + 1) == len(target_txs):
            print(f"  Processed {idx + 1}/{len(target_txs)} transactions... (FLASH: {flash_count}, INVENTORY: {inventory_count}, UNKNOWN: {unknown_count})")

    # Save to jsonl
    with open(output_path, "w", encoding="utf-8") as f:
        for item in funding_results:
            f.write(json.dumps(item) + "\n")

    print("\nStage 2 Summary:")
    print(f"  Total analyzed txs: {len(funding_results)}")
    print(f"  FLASH txs: {flash_count} ({flash_count/len(funding_results)*100:.1f}%), Repay USD: ${flash_repay_usd:.2f}")
    print(f"  INVENTORY txs: {inventory_count} ({inventory_count/len(funding_results)*100:.1f}%), Repay USD: ${inventory_repay_usd:.2f}")
    print(f"  UNKNOWN txs: {unknown_count}")
    print(f"Results saved to {output_path}")

if __name__ == "__main__":
    base_dir = os.path.dirname(os.path.abspath(__file__))
    s1_path = os.path.join(base_dir, "m1_stage1_liquidators.json")
    raw_path = os.path.join(base_dir, "..", "L1_LENDING_agy", "l1_rows_moonwell_full.jsonl")
    out_path = os.path.join(base_dir, "m1_funding.jsonl")
    log_file = os.path.join(base_dir, "rpc_log.jsonl")
    cache_file = os.path.join(base_dir, "rpc_cache.jsonl")

    rpc = RPCClient(log_path=log_file, cache_path=cache_file)
    run_stage2(s1_path, raw_path, out_path, rpc)
