#!/usr/bin/env python3
"""Run G-025b's frozen Arbitrum Aave window with a hard request ledger."""
import json
import sys
from pathlib import Path
from tools.onchain_research.gen_g025b import BoundedClient, event_topic, parse_abi_events, checked_result

ROOT = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g025b")
RPC = "https://arbitrum.gateway.tenderly.co"
SRC = "https://raw.githubusercontent.com/aave/aave-v3-core/master/contracts/interfaces/IPool.sol"
ADDR = "0x794a61358D6845594F94dc1DB02A252b5b4814aD"
LO, HI = 511410201, 513624752
EXPECTED = "0xe413a321e8681d831f4dbccbca790d2952b56f977908e45be37335533e005286"

def main():
    client = BoundedClient(ROOT / "raw")
    source = client.request("aave_ipool_master", SRC)
    (ROOT / "raw" / "aave_ipool_master.sol").write_bytes(source)
    source_events = parse_abi_events(source)
    sig = source_events["LiquidationCall"]
    topic = event_topic(sig)
    assert topic == EXPECTED, (sig, topic)
    chain = checked_result(client.request("arb_chainid", RPC, {"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]}))
    assert int(chain, 16) == 42161
    code = checked_result(client.request("aave_pool_code", RPC, {"jsonrpc":"2.0","id":2,"method":"eth_getCode","params":[ADDR,"latest"]}))
    assert code != "0x", "pool address has no deployed code"
    ledger=[]; logs=[]; cursor=LO; span=10_000
    while cursor <= HI:
        end=min(HI,cursor+span-1)
        req={"jsonrpc":"2.0","id":3,"method":"eth_getLogs","params":[{"address":ADDR,"topics":[topic],"fromBlock":hex(cursor),"toBlock":hex(end)}]}
        try:
            result=checked_result(client.request(f"aave_logs_{cursor}_{end}",RPC,req))
            if not isinstance(result,list): raise ValueError("logs result is not an array")
            logs.extend(result); ledger.append({"from":cursor,"to":end,"status":"complete","count":len(result)})
            cursor=end+1
        except Exception as e:
            # Provider range limits are handled by halving only for explicit non-429 errors.
            if "HTTP 429" in str(e):
                ledger.append({"from":cursor,"to":end,"status":"429_STOP","error":str(e)}); break
            if span <= 100:
                ledger.append({"from":cursor,"to":end,"status":"failed","error":str(e)}); break
            span=max(100,span//2)
    covered_end=ledger[-1]["to"] if ledger and ledger[-1]["status"]=="complete" else (ledger[-2]["to"] if len(ledger)>1 and ledger[-1]["status"] in ("failed","429_STOP") and ledger[-2]["status"]=="complete" else LO-1)
    logs.sort(key=lambda x:(int(x["blockNumber"],16),int(x["transactionIndex"],16),int(x["logIndex"],16)))
    (ROOT/"results"/"aave_logs.json").write_text(json.dumps(logs,indent=2)+"\n")
    (ROOT/"results"/"aave_ranges.json").write_text(json.dumps(ledger,indent=2)+"\n")
    # Derive signer/recipient from canonical transaction receipts for all unique event transactions, within budget.
    signers={}; receipts=[]
    for i,tx in enumerate(sorted({x["transactionHash"] for x in logs})):
        if client.attempts >= 2990: break
        try:
            obj=checked_result(client.request(f"aave_tx_{i}",RPC,{"jsonrpc":"2.0","id":4,"method":"eth_getTransactionByHash","params":[tx]}))
            signers[tx]={"from":obj.get("from"),"to":obj.get("to"),"blockNumber":obj.get("blockNumber")}
            receipt=checked_result(client.request(f"aave_receipt_{i}",RPC,{"jsonrpc":"2.0","id":5,"method":"eth_getTransactionReceipt","params":[tx]}))
            if receipt: receipts.append({"transactionHash":tx,"from":receipt.get("from"),"to":receipt.get("to"),"gasUsed":receipt.get("gasUsed"),"effectiveGasPrice":receipt.get("effectiveGasPrice"),"l1Fee":receipt.get("l1Fee")})
        except Exception as e:
            signers[tx]={"status":"UNKNOWN","reason":str(e)}
            break
    (ROOT/"results"/"aave_signers.json").write_text(json.dumps(signers,indent=2)+"\n")
    (ROOT/"results"/"aave_gas.json").write_text(json.dumps(receipts,indent=2)+"\n")
    meta={"chainId":42161,"address":ADDR,"source_url":SRC,"source_sha256":__import__('hashlib').sha256(source).hexdigest(),"event_signature":sig,"topic0":topic,"requested_blocks":[LO,HI],"covered_blocks":[LO,covered_end],"ranges":ledger,"logs":len(logs),"unique_txs":len({x['transactionHash'] for x in logs}),"requests_attempted":client.attempts,"status":"FULL" if covered_end==HI else "PARTIAL","signers_recorded":len(signers),"gas_receipts":len(receipts),"economics":"UNKNOWN: no verified same-block prices, financing, slippage or inventory exit"}
    (ROOT/"results"/"aave_summary.json").write_text(json.dumps(meta,indent=2)+"\n")
    print(json.dumps(meta,indent=2))

if __name__=="__main__": main()
