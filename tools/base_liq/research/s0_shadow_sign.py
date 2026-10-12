#!/usr/bin/env python3
"""Offline-only S0 signer: signs supplied candidate transactions, never broadcasts."""
from __future__ import annotations
import argparse,json,os,stat,time
from pathlib import Path
from typing import Any
from eth_account import Account
from eth_utils import is_address,to_checksum_address,keccak

CHAIN_ID=8453

def insertion_rank(candidate_tip:int, competitors:list[int])->int:
    """Stable descending priority-fee rank (zero-based), ties placed after existing txs."""
    return sum(1 for tip in competitors if int(tip)>=candidate_tip)

def sign_event(event:dict[str,Any],key_path:Path)->dict[str,Any]:
    st=key_path.stat()
    if stat.S_IMODE(st.st_mode)!=0o600: raise PermissionError("key file mode must be 600")
    key=key_path.read_text(encoding="utf-8").strip()
    if not key.startswith("0x"): key="0x"+key
    account=Account.from_key(key)
    if int(event["chain_id"])!=CHAIN_ID: raise ValueError("S0 accepts Base chain_id 8453 only")
    to=event["to"]
    if not is_address(to): raise ValueError("invalid to address")
    tx={"chainId":CHAIN_ID,"nonce":int(event["nonce"]),"to":to_checksum_address(to),"value":0,
        "data":event["data"],"gas":int(event["gas"]),"maxFeePerGas":int(event["max_fee_per_gas"]),
        "maxPriorityFeePerGas":int(event["max_priority_fee_per_gas"]),"type":2}
    if tx["gas"]<=0 or tx["maxFeePerGas"]<tx["maxPriorityFeePerGas"] or tx["maxFeePerGas"]<int(event["base_fee_per_gas"]):
        raise ValueError("invalid gas/fee bounds")
    t0=time.perf_counter_ns(); signed=account.sign_transaction(tx); elapsed=(time.perf_counter_ns()-t0)/1e6
    tip=min(tx["maxPriorityFeePerGas"],tx["maxFeePerGas"]-int(event["base_fee_per_gas"]))
    competitors=[int(x) for x in event.get("candidate_frame_priority_fees_wei",[])]
    result={"event_id":str(event["event_id"]),"signer":account.address,"tx_hash":"0x"+keccak(bytes(signed.raw_transaction)).hex(),
        "opp_to_signature_ms":elapsed,"priority_fee_wei":tip,"candidate_frame_index":event.get("candidate_frame_index"),
        "predicted_position_zero_based":insertion_rank(tip,competitors),"candidate_frame_competitors":len(competitors),
        "actual_winner_tx_hash":event.get("actual_winner_tx_hash"),"actual_winner_index":event.get("actual_winner_index"),
        "placement_is_counterfactual_fee_rank":True}
    # Deliberately discard signed.raw_transaction; this module contains no RPC or broadcast path.
    del signed
    return result

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--input",type=Path,required=True);ap.add_argument("--output",type=Path,required=True)
    ap.add_argument("--key-file",type=Path,default=Path.home()/"base/secrets/probe_key");a=ap.parse_args()
    a.output.parent.mkdir(parents=True,exist_ok=True); count=0
    with a.input.open(encoding="utf-8") as src,a.output.open("a",encoding="utf-8") as dst:
        for line in src:
            if not line.strip():continue
            row=sign_event(json.loads(line),a.key_file);dst.write(json.dumps(row,sort_keys=True,separators=(",",":"))+"\n");count+=1
    print(json.dumps({"status":"signed_only","events":count,"broadcast":False,"output":str(a.output)},sort_keys=True));return 0
if __name__=="__main__":raise SystemExit(main())
