#!/usr/bin/env python3
"""Offline decoding and signer/gas accounting for captured G-025b Aave evidence."""
import csv, json, hashlib
from collections import Counter
from pathlib import Path

ROOT=Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g025b")
logs=json.loads((ROOT/"results/aave_logs.json").read_text())
signers=json.loads((ROOT/"results/aave_signers.json").read_text())
receipts=json.loads((ROOT/"results/aave_gas.json").read_text())
by_tx={r["transactionHash"].lower():r for r in receipts}
decoded=[]
for log in logs:
    words=[int(log["data"][2+i*64:2+(i+1)*64],16) for i in range(4)]
    tx=log["transactionHash"].lower(); signer=signers.get(tx,{})
    decoded.append({"block":int(log["blockNumber"],16),"timestamp":int(log["blockTimestamp"],16),"log_index":int(log["logIndex"],16),"tx_hash":tx,"tx_from":signer.get("from"),"tx_to":signer.get("to"),"collateral_asset":"0x"+log["topics"][1][-40:],"debt_asset":"0x"+log["topics"][2][-40:],"user":"0x"+log["topics"][3][-40:],"debt_to_cover_raw":words[0],"collateral_liquidated_raw":words[1],"liquidator":"0x"+log["data"][2+128:2+192][-40:],"receive_a_token":bool(words[3]),"gas_used":int(by_tx[tx]["gasUsed"],16) if tx in by_tx else None,"effective_gas_price_wei":int(by_tx[tx]["effectiveGasPrice"],16) if tx in by_tx else None,"arb_l1_fee_raw":by_tx[tx].get("l1Fee") if tx in by_tx else None})
(ROOT/"results/aave_events.json").write_text(json.dumps(decoded,indent=2)+"\n")
with (ROOT/"results/aave_events.csv").open("w",newline="") as f:
    w=csv.DictWriter(f,fieldnames=decoded[0].keys()); w.writeheader();w.writerows(decoded)
event_counts=Counter(x["tx_from"] for x in decoded if x["tx_from"])
tx_counts=Counter({addr:len({x["tx_hash"] for x in decoded if x["tx_from"]==addr}) for addr in event_counts})
liq_counts=Counter(x["liquidator"] for x in decoded)
gas_totals={"receipt_count":len(receipts),"gas_used_sum":sum(int(x["gasUsed"],16) for x in receipts),"fee_wei_sum":sum(int(x["gasUsed"],16)*int(x["effectiveGasPrice"],16) for x in receipts),"receipts_with_l1Fee":sum(x.get("l1Fee") is not None for x in receipts)}
meta=json.loads((ROOT/"results/aave_summary.json").read_text())
meta.update({"unique_signers":len(tx_counts),"top_signer_by_unique_tx":max(tx_counts.items(),key=lambda kv:kv[1]) if tx_counts else None,"top_signer_share":(max(tx_counts.values())/meta["unique_txs"]) if tx_counts else None,"top_liquidator_by_event_count":max(liq_counts.items(),key=lambda kv:kv[1]) if liq_counts else None,"gas_totals":gas_totals,"amount_units":"raw uint256; underlying decimals/reserve configuration not independently verified","net_profit":"UNKNOWN"})
meta.pop("ranges",None)
(ROOT/"results/aave_summary.json").write_text(json.dumps(meta,indent=2)+"\n")
print(json.dumps(meta,indent=2))
