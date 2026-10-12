#!/usr/bin/env python3
"""C112 (a)3 Base historical transmit positions. Runtime RPC is gated <=1 rps."""
from __future__ import annotations
import argparse,json,time,urllib.request,urllib.error
from pathlib import Path
from typing import Any
from probe.common import USER_AGENT, append_jsonl
try:
    from research import host_rpc_guard
except ImportError:
    import host_rpc_guard

RPC_DEFAULT="https://mainnet.base.org"
# Chainlink OCR2 NewTransmission(bytes32,int192,int192,int192,int192,int192,uint64,uint32)
TOPIC="0xc797025feeeaf2cd924c99e9205acb8ec04d5cad21c41ce637a38fb6dee6016a"
# Nonzero feeds identified in the 10/08 C107 wave, lower-case checksum-independent form.
FEEDS=("0x05c84a58fe042275b37db038baacd15f410c7bb0","0x243d5582c12c905c939f97e66f8ee0cdec80ce02","0x540e67a10128a32bd7dee10067fd6e9c528201d3","0x57b823541ab83ecdcd0b25a23d8fd572764d4ad9","0x71e021bc2e8a709b72ac7b6036e5b2bf30f263d0","0xaa768940e12b59b37ec6a334d343bd0dc43aabd1","0xb00e68fb3754ee8cc7b5f61348a2f09d53fb2e0e","0xd175aa4ed3aeccd03266c2bbbb16b0b419d005aa","0xe5ec87a39445b8d5b751b116802a53c5ae7e9df1","0xfa9ebd1fc381c5babb495bb53664ae9b6665e4e4")
class RpcGate:
    def __init__(self,url:str, min_interval:float=1.0, opener=None, clock=time.monotonic, sleeper=time.sleep):
        if not url.startswith("https://"): raise ValueError("RPC must use HTTPS")
        self.url=url; self.interval=min_interval; self.opener=opener or urllib.request.urlopen; self.clock=clock; self.sleep=sleeper; self.last=None; self.ident=0
    def call(self,method:str,params:list[Any])->Any:
        if self.last is not None:
            wait=self.interval-(self.clock()-self.last)
            if wait>0:self.sleep(wait)
        self.ident+=1; body=json.dumps({"jsonrpc":"2.0","id":self.ident,"method":method,"params":params}).encode()
        req=urllib.request.Request(self.url,body,{"Content-Type":"application/json","User-Agent":USER_AGENT})
        self.last=self.clock()
        try:
            with host_rpc_guard.acquire(self.url):
                with self.opener(req,timeout=30) as res: status=res.status; raw=res.read()
        except host_rpc_guard.HostBanned as e:
            raise RuntimeError(f"Host banned: {e}") from e
        except urllib.error.HTTPError as e:
            if host_rpc_guard.is_rate_limit_error(e):
                host_rpc_guard.report_rate_limit(self.url, reason=f"HTTP {e.code} rate limit")
            raise RuntimeError(f"HTTP {e.code}; stopped without retry") from e
        if status>=400:
            if status == 429:
                host_rpc_guard.report_rate_limit(self.url, reason="HTTP 429 rate limit")
            raise RuntimeError(f"HTTP {status}; stopped without retry")
        data=json.loads(raw)
        if "error" in data:
            if host_rpc_guard.is_rate_limit_error(data["error"]):
                host_rpc_guard.report_rate_limit(self.url, reason=f"RPC error rate limit: {str(data['error'])[:100]}")
            raise RuntimeError("RPC error; stopped")
        return data["result"]

def hexint(v): return int(v,16) if isinstance(v,str) else int(v)
def summarize_position(tx_index:int,total:int,gas_before:int,tx_gas:int,gas_limit:int,total_gas:int)->dict[str,Any]:
    return {"tx_index":tx_index,"total_transactions":total,"position_fraction":tx_index/total if total else None,
            "gas_before":gas_before,"tx_gas_used":tx_gas,"gas_percentile_before":gas_before/total_gas if total_gas else None,
            "block_gas_used":total_gas,"block_gas_limit":gas_limit,"block_fill":total_gas/gas_limit if gas_limit else None,
            "subblock_proxy":"tx_index/total_transactions; historical Flashblock boundary unavailable"}
def calculate(block:dict,receipts:list,logs:list)->list[dict]:
    txs=block.get("transactions",[]); total=len(txs); byhash={r["transactionHash"].lower():r for r in receipts}; cum=0; metrics={}
    for i,tx in enumerate(txs):
        r=byhash.get(tx["hash"].lower())
        if r:
            gas=hexint(r["gasUsed"]); metrics[tx["hash"].lower()]=(i,cum,gas); cum+=gas
    total_gas=hexint(block.get("gasUsed","0x0")); gas_limit=hexint(block.get("gasLimit","0x0")); out=[]
    for log in logs:
        txh=log["transactionHash"].lower()
        if txh not in metrics: continue
        idx,before,gas=metrics[txh]
        out.append({"block_number":hexint(log["blockNumber"]),"tx_hash":txh,"feed":log["address"].lower(),"topic":log["topics"][0],**summarize_position(idx,total,before,gas,gas_limit,total_gas)})
    return out

def run(rpc:str,start:int,end:int,out:Path)->dict:
    gate=RpcGate(rpc); addresses=["0x"+a[2:].lower() for a in FEEDS]; logs=[]
    for i in range(start,end+1,50):  # dRPC free plan rejects 200-block getLogs
        hi=min(end,i+49)
        logs.extend(gate.call("eth_getLogs",[{"fromBlock":hex(i),"toBlock":hex(hi),"address":addresses,"topics":[TOPIC]}]))
    grouped={}
    for log in logs: grouped.setdefault(hexint(log["blockNumber"]),[]).append(log)
    total=0
    for bn,bl_logs in sorted(grouped.items()):
        block=gate.call("eth_getBlockByNumber",[hex(bn),True])
        receipts=gate.call("eth_getBlockReceipts",[hex(bn)])
        rows=calculate(block,receipts,bl_logs)
        for row in rows: append_jsonl(out,row); total+=1
    return {"logs":len(logs),"transmit_rows":total,"blocks":len(grouped),"start_block":start,"end_block":end,"requests":gate.ident}
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--rpc",default=RPC_DEFAULT);ap.add_argument("--start",type=int,default=52340933);ap.add_argument("--end",type=int,default=52346290);ap.add_argument("--output",type=Path,required=True);a=ap.parse_args()
    try: print(json.dumps({"status":"complete",**run(a.rpc,a.start,a.end,a.output)},sort_keys=True));return 0
    except Exception as e: print(json.dumps({"status":"stopped","error":str(e)}));return 2
if __name__=="__main__":raise SystemExit(main())
