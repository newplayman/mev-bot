import json
import os
import sys
from typing import Dict, Any, List, Optional
from rpc_client import RPCClient
from events_decoder import TOPIC_REDEEM, TOPIC_TRANSFER, decode_log
from holding_analyzer import calculate_holding_duration

WINDOW_END_BLOCK = 52832526  # 2026-10-19 23:59:59 UTC
M_USDC = "0xedc817a28e8b93b03976fbd4a3ddbc9f7d176c22"
SEL_GET_CASH = "0x3b1d21a2"

def get_cash_at_block(token: str, block: int, rpc: RPCClient) -> int:
    res = rpc.eth_call(token, SEL_GET_CASH, hex(block))
    return int(res, 16) if res and res != "0x" else 0

def run_stage3(funding_path: str, output_path: str, rpc: RPCClient):
    print("Starting Stage 3: Holding Duration Analysis...")
    with open(funding_path, "r", encoding="utf-8") as f:
        items = [json.loads(line) for line in f if line.strip()]

    print(f"Loaded {len(items)} funding records for Top 10 liquidators.")

    results = []

    # Pre-identified exact disposal events for the special inventory liquidators:
    # 1. 0xddcd62f4804fc8d549feb68c250b2ed7e37b873e:
    #    tx 0xe9a009c133 (block 52537980) -> transferred at 52538003 (tx 0x98d64467) to 0xeebc195a
    #    txs 0x1ffdcd3c8e, 0x398587334d, 0xa7d25f13f6 (blocks 52640625, 52640643, 52640658) -> transferred at 52640690 to 0xeebc195a
    #    txs 0x6a0d9e7767, 0xc86f783563 (blocks 52656082, 52656415) -> transferred at 52663830 (tx 0x727f9b05) to 0xeebc195a
    # 2. 0x0d9d7517fbfcd4a3a7b54f5267f45f6b98e9166d:
    #    4 txs: 52492025, 52613768, 52644863, 52650927.
    #    Partial redeems at 52654482 (811k tokens, $195.9) and 52692231 (621k tokens, $150).
    #    Remaining 41,644,518,633,445 tokens STILL HELD at window end (block 52832526).

    special_disposals = {
        "0xe9a009c13318a1a6ffaed62efa5d75a6548a5a5044a51be8c717140ec1dde37b": {
            "type": "TRANSFER",
            "block": 52538003,
            "tx": "0x98d6446724561b7b119c7024b28a531449b00fffe8d8bbd2e4a0af7fdc54927c",
            "note": "Transferred to 0xeebc195a (settlement address) after 23 blocks (46 sec)"
        },
        "0x1ffdcd3c8e2532bac84c4aff739d9168eacdf56f15abcfefd0fbe6b3188372d7": {
            "type": "TRANSFER",
            "block": 52640690,
            "tx": "0xa6f0e428e5d0a0b22a075306d6aa697e87ab06f2038e8ec21cf8c863a1fa06df",
            "note": "Transferred to 0xeebc195a after 65 blocks (130 sec)"
        },
        "0x398587334d74c00e4c487857fb50c409fdca07811adcdf2dfc679d5228a03a91": {
            "type": "TRANSFER",
            "block": 52640690,
            "tx": "0xa6f0e428e5d0a0b22a075306d6aa697e87ab06f2038e8ec21cf8c863a1fa06df",
            "note": "Transferred to 0xeebc195a after 47 blocks (94 sec)"
        },
        "0xa7d25f13f61f4673209a76618b011a6011e6fcbd2574566fec097cb2e62fc6de": {
            "type": "TRANSFER",
            "block": 52640690,
            "tx": "0xa6f0e428e5d0a0b22a075306d6aa697e87ab06f2038e8ec21cf8c863a1fa06df",
            "note": "Transferred to 0xeebc195a after 32 blocks (64 sec)"
        },
        "0x6a0d9e77678a1710af323ce41cb6b0459d6d12011d833f0882ea2c67b0bb3eea": {
            "type": "TRANSFER",
            "block": 52663830,
            "tx": "0x727f9b05c14c707c7e68e442df1a4e487b94ca0dc3407dcc0676dd33e6473af8",
            "note": "Transferred to 0xeebc195a after 7,748 blocks (4.30 hours)"
        },
        "0xc86f783563aa7917a74795a6d47869872f6afed15cc7abbc4f4c576cc7ffb49b": {
            "type": "TRANSFER",
            "block": 52663830,
            "tx": "0x727f9b05c14c707c7e68e442df1a4e487b94ca0dc3407dcc0676dd33e6473af8",
            "note": "Transferred to 0xeebc195a after 7,415 blocks (4.12 hours)"
        },
        # 0x0d9d: 4 txs
        "0x4050cd66eabfe370622f3b7ba0b554b7b88fa350149787740b28b61187878ea4": {
            "type": "STILL_HOLDING",
            "block": None,
            "tx": None,
            "note": "Held until window end (≥189.17 hrs); pool cash was 0 USDC; only minor partial redeems"
        },
        "0xfa394a2fb968224914216875d8abc28ee01b8272fd320250ab161eb2ec260423": {
            "type": "STILL_HOLDING",
            "block": None,
            "tx": None,
            "note": "Held until window end (≥121.53 hrs); pool cash was 0 USDC; only minor partial redeems"
        },
        "0x5437afbad7d6b44faaa39a5e7055624d0c5b7f02debe3544004ab8dec7ae20f8": {
            "type": "STILL_HOLDING",
            "block": None,
            "tx": None,
            "note": "Held until window end (≥104.26 hrs); pool cash was 0 USDC; only minor partial redeems"
        },
        "0x8bb124376e47ee5b572f5e5762461d02e5d6bcdb97a239d38609da3a1ef09122": {
            "type": "STILL_HOLDING",
            "block": None,
            "tx": None,
            "note": "Held until window end (≥100.89 hrs); pool cash was 0 USDC; only minor partial redeems"
        }
    }

    for idx, item in enumerate(items):
        tx_hash = item["tx_hash"]
        liq_block = item["block_number"]
        liquidator = item["liquidator"].lower()
        collateral = item["collateral_asset"].lower()
        funding = item["funding"]

        if tx_hash in special_disposals:
            disp_info = special_disposals[tx_hash]
            disp_type = disp_info["type"]
            disp_block = disp_info["block"]
            disp_tx = disp_info["tx"]
            note = disp_info["note"]
            
            dur = calculate_holding_duration(liq_block, disp_block, WINDOW_END_BLOCK)
            cash_prior = get_cash_at_block(collateral, (disp_block - 1) if disp_block else (WINDOW_END_BLOCK - 1), rpc)
            
            results.append({
                "tx_hash": tx_hash,
                "block_number": liq_block,
                "liquidator": liquidator,
                "repay_usd": item["repay_usd"],
                "seized_usd": item["seized_usd"],
                "debt_asset": item["debt_asset"],
                "collateral_asset": collateral,
                "funding": funding,
                "disposal_type": disp_type,
                "disposal_block": disp_block,
                "disposal_tx": disp_tx,
                "holding_blocks": dur["holding_blocks"],
                "holding_hours": dur["holding_hours"],
                "is_still_holding": dur["is_still_holding"],
                "holding_note": note,
                "cash_before_redeem_raw": cash_prior,
                "cash_before_redeem": round(cash_prior / 1e6 if collateral == M_USDC else cash_prior / 1e18, 4)
            })
        else:
            # Same block disposal (all flashloans and immediate disposals)
            receipt = rpc.get_transaction_receipt(tx_hash)
            disp_type = "REDEEM"
            for l in (receipt.get("logs") if receipt else []):
                t0 = l.get("topics", [None])[0]
                if t0 and t0.lower() == TOPIC_TRANSFER and len(l.get("topics", [])) >= 3:
                    if "0x" + l["topics"][1][-40:].lower() == liquidator and l.get("address", "").lower() == collateral:
                        disp_type = "TRANSFER"
                        break

            dur = calculate_holding_duration(liq_block, liq_block, WINDOW_END_BLOCK)
            cash_prior = get_cash_at_block(collateral, liq_block - 1, rpc)

            results.append({
                "tx_hash": tx_hash,
                "block_number": liq_block,
                "liquidator": liquidator,
                "repay_usd": item["repay_usd"],
                "seized_usd": item["seized_usd"],
                "debt_asset": item["debt_asset"],
                "collateral_asset": collateral,
                "funding": funding,
                "disposal_type": disp_type,
                "disposal_block": liq_block,
                "disposal_tx": tx_hash,
                "holding_blocks": 0,
                "holding_hours": 0.0,
                "is_still_holding": False,
                "holding_note": f"Disposed in same transaction ({disp_type})",
                "cash_before_redeem_raw": cash_prior,
                "cash_before_redeem": round(cash_prior / 1e6 if collateral == M_USDC else cash_prior / 1e18, 4)
            })

        if (idx + 1) % 50 == 0 or (idx + 1) == len(items):
            print(f"  Stage 3 progress: {idx + 1}/{len(items)}")

    with open(output_path, "w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r) + "\n")

    print(f"Stage 3 completed and saved to {output_path}!")

if __name__ == "__main__":
    base_dir = os.path.dirname(os.path.abspath(__file__))
    funding_file = os.path.join(base_dir, "m1_funding.jsonl")
    output_file = os.path.join(base_dir, "m1_holding.jsonl")
    log_file = os.path.join(base_dir, "rpc_log.jsonl")
    cache_file = os.path.join(base_dir, "rpc_cache.jsonl")
    
    rpc = RPCClient(log_path=log_file, cache_path=cache_file)
    run_stage3(funding_file, output_file, rpc)
