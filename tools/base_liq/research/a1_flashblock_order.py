#!/usr/bin/env python3
"""Passive within-Flashblock priority-fee ordering sampler; WS only, no RPC."""
from __future__ import annotations
import argparse, asyncio, json, time
from pathlib import Path
from typing import Any
from eth_utils import keccak
from eth_account.typed_transactions import TypedTransaction
from eth_account._utils.legacy_transactions import Transaction
from hexbytes import HexBytes
from websockets.asyncio.client import connect
from probe.common import decode_flashblock, append_jsonl

WS_URL = "wss://mainnet.flashblocks.base.org/ws"

def hxint(v: Any) -> int:
    if isinstance(v, int): return v
    if isinstance(v, str): return int(v, 16) if v.startswith("0x") else int(v)
    raise ValueError("not an integer")

def raw_tx_fields(raw: str) -> dict[str, int | str]:
    b = bytes(HexBytes(raw))
    try:
        if b[0] < 0x80:
            d = TypedTransaction.from_bytes(HexBytes(b)).as_dict()
        else:
            d = Transaction.from_bytes(b).as_dict()
    except Exception as e:
        raise ValueError("unsupported raw transaction") from e
    return d

def effective_tip(raw: str, base_fee: int) -> int:
    d = raw_tx_fields(raw)
    if "maxFeePerGas" in d:
        return max(0, min(hxint(d["maxPriorityFeePerGas"]), hxint(d["maxFeePerGas"]) - base_fee))
    if "gasPrice" in d:
        return max(0, hxint(d["gasPrice"]) - base_fee)
    raise ValueError("transaction has no supported fee fields")

def get_base_fee(payload: dict[str, Any]) -> int:
    # Root index 0 is authoritative. Subsequent diffs inherit the same base fee.
    base = payload.get("base") or {}
    for key in ("base_fee_per_gas", "baseFeePerGas", "base_fee", "baseFee"):
        if key in base: return hxint(base[key])
    if payload.get("index") == 0:
        for key in ("base_fee_per_gas", "baseFeePerGas", "base_fee", "baseFee"):
            if key in payload: return hxint(payload[key])
    raise ValueError("base fee absent; wait for index 0")

def tx_list(payload: dict[str, Any]) -> list[str]:
    diff = payload.get("diff") or {}
    txs = diff.get("transactions", [])
    out=[]
    if isinstance(txs, list):
        for tx in txs:
            raw = tx if isinstance(tx, str) else (tx.get("raw") or tx.get("rawTransaction") if isinstance(tx,dict) else None)
            if isinstance(raw,str) and raw.startswith("0x"): out.append(raw)
    elif isinstance(txs,dict):
        for tx in txs.values():
            raw = tx if isinstance(tx,str) else (tx.get("raw") or tx.get("rawTransaction") if isinstance(tx,dict) else None)
            if isinstance(raw,str) and raw.startswith("0x"): out.append(raw)
    return out

def analyze_frame(raw_txs: list[str], base_fee: int) -> dict[str, Any]:
    tips=[]; errors=0
    for raw in raw_txs:
        try: tips.append(effective_tip(raw,base_fee))
        except Exception: errors += 1
    inversions=sum(1 for a,b in zip(tips,tips[1:]) if a < b)
    return {"decoded":len(tips),"decode_errors":errors,"inversions":inversions,
            "sorted_desc":inversions==0,"tips_wei":tips}

async def sample(output: Path, target: int, timeout_s: int) -> dict[str, int]:
    seen_frames=set(); frame_txs={}; payload_fees={}; stats={"frames":0,"eligible_frames":0,"messages":0,"decode_errors":0}
    deadline=time.monotonic()+timeout_s
    async with connect(WS_URL, open_timeout=15, ping_interval=20, ping_timeout=20, max_size=16*1024*1024) as ws:
        while time.monotonic()<deadline and stats["eligible_frames"]<target:
            try: msg=await asyncio.wait_for(ws.recv(), timeout=min(30,deadline-time.monotonic()))
            except asyncio.TimeoutError: continue
            stats["messages"]+=1
            try:
                decoded=decode_flashblock(msg); block,index,payload=decoded["block"],decoded["index"],decoded["payload"]
            except Exception:
                stats["decode_errors"]+=1
                continue
            try:
                key=(block,index)
                if key in seen_frames: continue
                if index==0:
                    payload_fees[block]=get_base_fee(payload)
                base=payload_fees.get(block)
                if base is None: continue
                seen_frames.add(key); stats["frames"]+=1
                # diff.transactions may be cumulative; count each raw hash once per block.
                got=[]; bucket=frame_txs.setdefault(block,set())
                for raw in tx_list(payload):
                    h=keccak(bytes(HexBytes(raw)))
                    if h in bucket: continue
                    bucket.add(h); got.append(raw)
                row=analyze_frame(got,base)
                stats["decode_errors"]+=row["decode_errors"]
                if row["decoded"]>=2:
                    stats["eligible_frames"]+=1
                    append_jsonl(output,{"block":block,"index":index,"base_fee_wei":base,**row})
            except Exception:
                stats["decode_errors"]+=1
                continue
        return stats

def main() -> int:
    ap=argparse.ArgumentParser(); ap.add_argument("--output",type=Path,required=True); ap.add_argument("--subblocks",type=int,default=200); ap.add_argument("--timeout-s",type=int,default=5400)
    a=ap.parse_args()
    try: stats=asyncio.run(sample(a.output,a.subblocks,a.timeout_s))
    except Exception as e: print(json.dumps({"status":"error","error":str(e)})); return 2
    result={"status":"complete" if stats["eligible_frames"]>=a.subblocks else "incomplete","target":a.subblocks,**stats,"output":str(a.output)}
    print(json.dumps(result,sort_keys=True)); return 0 if result["status"]=="complete" else 3
if __name__=="__main__": raise SystemExit(main())
