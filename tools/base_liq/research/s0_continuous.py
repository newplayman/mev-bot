#!/usr/bin/env python3
"""Seven-day S0 counterfactual signer: Flashblocks + observer positions, never broadcasts."""
from __future__ import annotations
import argparse,asyncio,json,time
from collections import deque
from pathlib import Path
from typing import Any
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus
from probe.common import decode_flashblock,append_jsonl
from research.a1_flashblock_order import WS_URL,get_base_fee,tx_list,effective_tip
from research.s0_shadow_sign import sign_event
from research.schema_validation import (SchemaValidationError, observer_issues,
    read_validated_jsonl, s0_candidate_issues)

def keyed(rows:list[dict[str,Any]])->dict[tuple[str,str],dict[str,Any]]:
    return {(x["market_id"].lower(),x["borrower"].lower()):x for x in rows}
def match_candidate(position:dict[str,Any],template:dict[str,Any],block:int,index:int)->dict[str,Any]|None:
    if (position["market_id"].lower(),position["borrower"].lower()) != (template["market_id"].lower(),template["borrower"].lower()):return None
    signal_block=int(template["signal_block"]);signal_index=int(template["signal_fb_index"])
    target=int(template.get("target_fb_index",signal_index+1))
    if block!=signal_block or index<target:return None
    result=dict(template);result["candidate_frame_index"]=index
    result["event_id"]=f"{signal_block}:{template['market_id']}:{template['borrower']}"
    return result
def read_jsonl(path:Path,validator=None,*,allow_missing:bool=False)->list[dict[str,Any]]:
    if validator is not None:return read_validated_jsonl(path,validator,allow_missing=allow_missing)
    if not path.exists():return []
    rows=[]
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                try:rows.append(json.loads(line))
                except json.JSONDecodeError:continue # ignore the writer's current partial line
    return rows
def load_map_if_changed(path:Path,cache:dict[str,Any],validator)->dict[tuple[str,str],dict[str,Any]]:
    stamp=path.stat().st_mtime_ns
    if cache.get("stamp")!=stamp:
        rows=keyed(read_jsonl(path,validator))
        cache["stamp"]=stamp;cache["rows"]=rows
    return cache.get("rows",{})
async def run(observer:Path,candidates:Path,key:Path,output:Path,stop:Path,timeout_s:int=604800)->dict[str,Any]:
    started=time.monotonic();deadline=started+min(timeout_s,604800)
    counters={"frames":0,"positions":0,"signed":0,"unmatched":0,"errors":0,"broadcast":False}
    try:
        read_jsonl(observer,observer_issues)
        read_jsonl(candidates,s0_candidate_issues)
    except SchemaValidationError as exc:
        return {**counters,"status":"stopped_schema_validation","reason":str(exc)}
    seen={str(x.get("event_id")) for x in read_jsonl(output,allow_missing=True)}
    position_cache={};candidate_cache={}
    connect_times=deque();backoff=30
    while time.monotonic()<deadline and not stop.exists():
        now=time.monotonic()
        while connect_times and now-connect_times[0]>=3600:connect_times.popleft()
        if len(connect_times)>=6:return {**counters,"status":"stopped_connection_budget","reason":"six connections in one hour"}
        connect_times.append(now)
        try:
            async with connect(WS_URL,open_timeout=15,ping_interval=20,ping_timeout=20,max_size=16*1024*1024) as ws:
                backoff=30;base_by_block={};tx_hashes_by_block={}
                while time.monotonic()<deadline and not stop.exists():
                    try:message=await asyncio.wait_for(ws.recv(),timeout=30)
                    except asyncio.TimeoutError:continue
                    try:
                        decoded=decode_flashblock(message);block,index,payload=decoded["block"],decoded["index"],decoded["payload"]
                        if index==0:base_by_block[block]=get_base_fee(payload)
                        base=base_by_block.get(block)
                        if base is None:continue
                        fees=[];bucket=tx_hashes_by_block.setdefault(block,set())
                        from eth_utils import keccak
                        from hexbytes import HexBytes
                        for raw in tx_list(payload):
                            digest=keccak(bytes(HexBytes(raw)))
                            if digest in bucket:continue
                            bucket.add(digest)
                            try:fees.append(effective_tip(raw,base))
                            except Exception:counters["errors"]+=1
                        counters["frames"]+=1
                        positions=load_map_if_changed(observer,position_cache,observer_issues);templates=load_map_if_changed(candidates,candidate_cache,s0_candidate_issues);counters["positions"]=len(positions)
                        for ident,template in templates.items():
                            position=positions.get(ident)
                            if not position:continue
                            payload_event=match_candidate(position,template,block,index)
                            if not payload_event:continue
                            event_id=payload_event["event_id"]
                            if event_id in seen:continue
                            event={**payload_event,"chain_id":8453,"base_fee_per_gas":base,"candidate_frame_priority_fees_wei":fees}
                            row=sign_event(event,key)
                            row.update({"signal_block":block,"signal_fb_index":int(template["signal_fb_index"]),
                                "observed_fb_index":index,"delta_fb":index-int(template["signal_fb_index"]),
                                "observer_first_liq_block":position["first_liq_block_B0"],"broadcast":False})
                            append_jsonl(output,row);seen.add(event_id);counters["signed"]+=1
                    except SchemaValidationError:raise
                    except Exception:counters["errors"]+=1
        except SchemaValidationError as exc:
            return {**counters,"status":"stopped_schema_validation","reason":str(exc)}
        except InvalidStatus as exc:
            status=getattr(exc,"response",None);code=getattr(status,"status_code",None)
            if code and 400<=code<500:return {**counters,"status":"stopped_http_4xx","http_status":code,"broadcast":False}
            await asyncio.sleep(backoff);backoff=min(backoff*2,600)
        except Exception:
            await asyncio.sleep(backoff);backoff=min(backoff*2,600)
    reason="stop_file" if stop.exists() else "seven_day_window_complete"
    return {**counters,"status":"stopped","reason":reason,"elapsed_s":round(time.monotonic()-started,3),"broadcast":False}
def main()->int:
    ap=argparse.ArgumentParser();ap.add_argument("--observer",type=Path,default=Path.home()/"base/c112/run_7d/out/positions_liq.jsonl")
    ap.add_argument("--candidates",type=Path,default=Path.home()/"base/c112/s0/candidates.jsonl")
    ap.add_argument("--key-file",type=Path,default=Path.home()/"base/secrets/probe_key")
    ap.add_argument("--output",type=Path,default=Path.home()/"base/c112/s0/continuous_signed.jsonl")
    ap.add_argument("--stop-file",type=Path,default=Path.home()/"base/secrets/S0_STOP");ap.add_argument("--timeout-s",type=int,default=604800);a=ap.parse_args()
    result=asyncio.run(run(a.observer,a.candidates,a.key_file,a.output,a.stop_file,a.timeout_s));print(json.dumps(result,sort_keys=True));return 0 if result["status"]=="stopped" else 2
if __name__=="__main__":raise SystemExit(main())
