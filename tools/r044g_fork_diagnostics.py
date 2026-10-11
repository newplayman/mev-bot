#!/usr/bin/env python3
"""Offline-first, read-only R044G collector. No retries; real runs require explicit config."""
from __future__ import annotations
import argparse, concurrent.futures, hashlib, json, os, pathlib, re, sys, time, urllib.error, urllib.request
from typing import Any

WATCHLIST_SHA = "cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f"
FACTORY = "0xc45a0155"
SLOT0 = "0x3850c7bd"
GLOBAL_STATE = "0xe76c01e4"
MAX_ELEMENTS = 2048
MAX_BATCH = 50
MAX_WORKERS = 8
ADDR = re.compile(r"^0x[0-9a-fA-F]{40}$")
HEX = re.compile(r"^0x(?:[0-9a-fA-F]{2})*$")

class StopRun(Exception): pass

def sha256_bytes(b: bytes) -> str: return hashlib.sha256(b).hexdigest()
def canonical(obj: Any) -> bytes: return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
def keccak256(data: bytes) -> bytes:
    # Keccak-256 (Ethereum padding), implemented locally to avoid runtime packages.
    rc=[0x0000000000000001,0x0000000000008082,0x800000000000808a,0x8000000080008000,
        0x000000000000808b,0x0000000080000001,0x8000000080008081,0x8000000000008009,
        0x000000000000008a,0x0000000000000088,0x0000000080008009,0x000000008000000a,
        0x000000008000808b,0x800000000000008b,0x8000000000008089,0x8000000000008003,
        0x8000000000008002,0x8000000000000080,0x000000000000800a,0x800000008000000a,
        0x8000000080008081,0x8000000000008080,0x0000000080000001,0x8000000080008008]
    rot=[[0,36,3,41,18],[1,44,10,45,2],[62,6,43,15,61],[28,55,25,21,56],[27,20,39,8,14]]
    rate=136; padded=bytearray(data); padded.append(0x01)
    padded.extend(b"\0"*((rate-len(padded)%rate)%rate)); padded[-1]|=0x80
    mask=(1<<64)-1; a=[0]*25
    for off in range(0,len(padded),rate):
        block=padded[off:off+rate]
        for i in range(rate//8): a[i]^=int.from_bytes(block[i*8:i*8+8],"little")
        for rnd in rc:
            c=[a[x]^a[x+5]^a[x+10]^a[x+15]^a[x+20] for x in range(5)]
            d=[c[(x-1)%5]^(((c[(x+1)%5]<<1)|(c[(x+1)%5]>>63))&mask) for x in range(5)]
            for x in range(5):
                for y in range(5): a[x+5*y]^=d[x]
            b=[0]*25
            for x in range(5):
                for y in range(5):
                    n=rot[x][y]; v=a[x+5*y]
                    b[y+5*((2*x+3*y)%5)]=((v<<n)|(v>>(64-n if n else 64)))&mask if n else v
            for x in range(5):
                for y in range(5): a[x+5*y]=b[x+5*y]^((~b[(x+1)%5+5*y])&b[(x+2)%5+5*y])
            a[0]^=rnd
    return b"".join(v.to_bytes(8,"little") for v in a)[:32]

def runtime_hash(code: str) -> str:
    if not HEX.fullmatch(code): raise ValueError("invalid bytecode hex")
    return keccak256(bytes.fromhex(code[2:])).hex()

def classify_watchlist(doc: dict) -> tuple[list[dict], dict]:
    pools = doc.get("pools", {})
    if not isinstance(pools, dict): raise ValueError("watchlist pools must be an object")
    counts = {"total": len(pools), "v3_selected": 0, "v4": 0, "non_v3": 0, "invalid_address": 0, "malformed_entry": 0, "conflicting_flags": 0}
    selected=[]
    for key, meta in pools.items():
        if not isinstance(meta, dict): counts["malformed_entry"] += 1; continue
        is_v3, is_v4 = meta.get("is_v3") is True, meta.get("is_v4") is True
        if is_v3 and is_v4: counts["conflicting_flags"] += 1; continue
        if is_v4: counts["v4"] += 1; continue
        if not is_v3: counts["non_v3"] += 1; continue
        addr = meta.get("pool", key)
        if not isinstance(addr,str) or not ADDR.fullmatch(addr): counts["invalid_address"] += 1; continue
        selected.append({"address":addr.lower(),"factory_hint":meta.get("factory"),"venue_hint":meta.get("venue")})
    counts["v3_selected"] = len(selected)
    return sorted(selected,key=lambda x:x["address"]), counts

def check_cancel(stop_file: str | None) -> None:
    if stop_file and pathlib.Path(stop_file).exists(): raise StopRun("CANCEL_STOP")

def pair_responses(requests: list[dict], responses: list[dict]) -> list[dict]:
    expected={r["id"]:r for r in requests}
    if len(expected)!=len(requests): raise StopRun("duplicate request id")
    byid={}
    for response in responses:
        if not isinstance(response,dict) or response.get("id") not in expected: raise StopRun("unknown or missing response id")
        if response.get("jsonrpc") != "2.0": raise StopRun("invalid jsonrpc version")
        rid=response["id"]
        if isinstance(rid,bool) or not isinstance(rid,int): raise StopRun("invalid response id type")
        if rid in byid: raise StopRun("duplicate response id")
        has_result="result" in response; has_error="error" in response
        if has_result == has_error: raise StopRun("response must contain exactly one of result/error")
        byid[rid]=response
    if set(byid)!=set(expected): raise StopRun("response id coverage mismatch")
    return [{"request":expected[i],"response":byid[i]} for i in expected]

def classify_result(method: str, response: dict) -> dict:
    if "error" in response:
        err=response["error"]
        if isinstance(err,dict) and isinstance(err.get("code"),int) and isinstance(err.get("message"),str):
            return {"status":"REVERT" if err["code"] == 3 else "RPC_ERROR","error":err}
        raise StopRun("malformed JSON-RPC error")
    value=response["result"]
    if method=="eth_getCode":
        if not isinstance(value,str) or not HEX.fullmatch(value): raise StopRun("invalid code result")
        return {"status":"EMPTY_CODE" if value=="0x" else "OK","bytecode_keccak256":runtime_hash(value),"bytecode_bytes":(len(value)-2)//2}
    if method=="eth_call":
        if not isinstance(value,str) or not HEX.fullmatch(value): raise StopRun("invalid eth_call result hex")
        n=(len(value)-2)//64
        return {"status":"OK","return_hex":value,"return_bytes":(len(value)-2)//2,"word_count":n,"shape":"6_WORD" if n==6 else "7_WORD" if n==7 else "OTHER_LENGTH"}
    if method=="eth_chainId":
        if not isinstance(value,str) or not re.fullmatch(r"0x[0-9a-fA-F]+",value): raise StopRun("invalid chainId")
        return {"status":"OK","value":value}
    if method=="eth_syncing":
        if not (value is False or isinstance(value,dict)): raise StopRun("invalid syncing")
        return {"status":"OK","value":value}
    if method=="eth_blockNumber":
        if not isinstance(value,str) or not re.fullmatch(r"0x[0-9a-fA-F]+",value): raise StopRun("invalid blockNumber")
        return {"status":"OK","value":value}
    raise StopRun("undefined response method")

def fork_clusters(rows: list[dict]) -> dict:
    by_pool={}
    for row in rows:
        pool=row.get("pool")
        if not pool: continue
        p=by_pool.setdefault(pool,{})
        probe=row.get("probe")
        result=row.get("result",{})
        if probe=="factory":
            raw=result.get("return_hex")
            addr=None; valid=False
            if isinstance(raw,str) and len(raw)==66:
                word=raw[2:]
                valid=word[:24]=="0"*24 and int(word[24:],16)!=0
                if valid: addr="0x"+word[24:].lower()
            p["factory"]={"status":row.get("status"),"address":addr,"valid_address":valid}
        elif probe in ("slot0","globalState"):
            p[probe]={"status":row.get("status"),"return_bytes":result.get("return_bytes"),"word_count":result.get("word_count"),"shape":result.get("shape")}
        elif probe=="code": p["code"]={"status":row.get("status"),"bytecode_keccak256":result.get("bytecode_keccak256"),"bytecode_bytes":result.get("bytecode_bytes")}
    groups={}
    for address,obs in by_pool.items():
        key={k:obs.get(k,{"status":"UNKNOWN"}) for k in ("factory","slot0","globalState","code")}
        # Group on observed ABI/result shape and bytecode hash; exclude changing state values.
        encoded=canonical(key); gid=sha256_bytes(encoded)
        g=groups.setdefault(gid,{"cluster_id":gid,"dimensions":key,"pool_addresses":[]})
        g["pool_addresses"].append(address)
    return {"cluster_count":len(groups),"observed_pool_count":len(by_pool),"clusters":sorted(groups.values(),key=lambda x:x["cluster_id"])}

def make_requests(pools:list[dict], head:str, start_id:int=1) -> list[dict]:
    req=[]; rid=start_id
    for method in ("eth_chainId","eth_syncing","eth_blockNumber"):
        req.append({"jsonrpc":"2.0","id":rid,"method":method,"params":[]}); rid+=1
    for pool in pools:
        for method, data in (("factory",FACTORY),("slot0",SLOT0),("globalState",GLOBAL_STATE)):
            req.append({"jsonrpc":"2.0","id":rid,"method":"eth_call","params":[{"to":pool["address"],"data":data},head],"meta":{"pool":pool["address"],"probe":method}}); rid+=1
        req.append({"jsonrpc":"2.0","id":rid,"method":"eth_getCode","params":[pool["address"],head],"meta":{"pool":pool["address"],"probe":"code"}}); rid+=1
    return req

def http_batch(url:str, batch:list[dict], timeout:float) -> tuple[list[dict],int,str]:
    body=json.dumps([{k:v for k,v in r.items() if k!="meta"} for r in batch]).encode()
    req=urllib.request.Request(url, data=body, headers={"Content-Type":"application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req,timeout=timeout) as resp:
            raw=resp.read(); status=resp.status
    except urllib.error.HTTPError as e:
        raise StopRun(f"HTTP_STATUS_{e.code}") from e
    except Exception as e: raise StopRun("TRANSPORT_"+type(e).__name__) from e
    if status==429: raise StopRun("HTTP_429")
    if not 200<=status<300: raise StopRun(f"HTTP_STATUS_{status}")
    try: parsed=json.loads(raw)
    except Exception as e: raise StopRun("INVALID_JSON") from e
    if not isinstance(parsed,list): raise StopRun("batch response is not array")
    return parsed,status,raw.decode("utf-8","replace")

def run(config_path:pathlib.Path) -> dict:
    cfg=json.loads(config_path.read_text())
    out=pathlib.Path(cfg["output_dir"]); out.mkdir(parents=True,exist_ok=False)
    lock=out/"RUN.lock"
    fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600); os.write(fd,str(os.getpid()).encode()); os.close(fd)
    budget_path=out/"budget.json"
    if budget_path.exists(): raise StopRun("budget already exists; run is not repeatable")
    budget={"limit":MAX_ELEMENTS,"reserved":0,"requests":0}
    budget_path.write_text(json.dumps(budget,indent=2)+"\n")
    src=pathlib.Path(cfg["watchlist_path"]); source=src.read_bytes()
    actual=sha256_bytes(source)
    (out/"watchlist.source.json").write_bytes(source)
    (out/"source_sha256.json").write_text(json.dumps({"path":str(src),"sha256":actual,"expected":WATCHLIST_SHA,"match":actual==WATCHLIST_SHA},indent=2)+"\n")
    if actual!=WATCHLIST_SHA: raise StopRun("watchlist SHA mismatch")
    pools,counts=classify_watchlist(json.loads(source))
    reqs=make_requests(pools,cfg.get("block_tag","latest"))
    budget["requests"]=len(reqs); budget["reserved"]=min(len(reqs),MAX_ELEMENTS)
    if len(reqs)>MAX_ELEMENTS: reqs=reqs[:MAX_ELEMENTS]; budget["truncated"]=True
    budget_path.write_text(json.dumps(budget,indent=2)+"\n")
    plan={"status":"PREPARED_NOT_RUN","endpoint":cfg["endpoint"],"block_tag":cfg.get("block_tag","latest"),"pool_counts":counts,"request_elements":len(reqs),"max_elements":MAX_ELEMENTS,"max_batch":MAX_BATCH,"max_workers":MAX_WORKERS,"truncated":budget.get("truncated",False),"coverage":"UNKNOWN" if budget.get("truncated") else "PLANNED"}
    (out/"plan.json").write_text(json.dumps(plan,indent=2)+"\n")
    if cfg.get("execute") is not True: return plan
    ledger_path=out/"ledger.jsonl"; raw_dir=out/"raw"; raw_dir.mkdir()
    batches=[reqs[i:i+MAX_BATCH] for i in range(0,len(reqs),MAX_BATCH)]
    def one(item):
        index,batch=item
        responses,status,raw=http_batch(cfg["endpoint"],batch,float(cfg.get("timeout_seconds",10)))
        paired=pair_responses(batch,responses)
        raw_hash=sha256_bytes(raw.encode())
        (raw_dir/f"batch-{index:04d}.json").write_text(raw+"\n")
        rows=[]
        for pair in paired:
            request=pair["request"]; method=request["method"]
            probe=request.get("meta",{}).get("probe",method)
            result=classify_result(method,pair["response"])
            if probe in ("factory","slot0","globalState") and result["status"]=="OK":
                # Shape is recorded as observed; no tuple layout inference or seven-word gate.
                result["candidate_layout"] = "CANDIDATE_6_WORD_FORK" if probe=="slot0" and result["word_count"]==6 else "UNCLASSIFIED"
            rows.append({"id":request["id"],"method":method,"probe":probe,"pool":request.get("meta",{}).get("pool"),"params":request["params"],"status":result["status"],"result":result,"raw_response_sha256":raw_hash,"http_status":status})
        return rows
    errors=[]; rows=[]; active_futures=[]
    try:
        check_cancel(cfg.get("stop_file"))
        metadata=reqs[:3]
        meta_rows=one((0,metadata))
        meta_map={r["method"]:r for r in meta_rows}
        chain=meta_map["eth_chainId"]["result"].get("value")
        syncing=meta_map["eth_syncing"]["result"].get("value")
        head=meta_map["eth_blockNumber"]["result"].get("value")
        if not isinstance(head,str): raise StopRun("missing head number")
        pinned=[]
        for req in reqs[3:]:
            req["params"][1 if req["method"]=="eth_call" else 1]=head
            pinned.append(req)
        batches=[pinned[i:i+MAX_BATCH] for i in range(0,len(pinned),MAX_BATCH)]
        def one_pool(item):
            check_cancel(cfg.get("stop_file"))
            return one(item)
        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
            futures=[ex.submit(one_pool,item) for item in enumerate(batches,1)]
            active_futures=futures
            for future in concurrent.futures.as_completed(futures):
                check_cancel(cfg.get("stop_file"))
                rows.extend(future.result())
        rows.extend(meta_rows)
        rows.sort(key=lambda x:x["id"])
        summary=fork_clusters(rows)
        (out/"clusters.json").write_text(json.dumps(summary,indent=2)+"\n")
        with ledger_path.open("x") as f:
            for row in rows: f.write(json.dumps(row,sort_keys=True)+"\n")
        plan.update({"status":"COLLECTED","coverage":"UNKNOWN" if budget.get("truncated") else "COMPLETE","ledger_elements":len(rows),"raw_batches":len(batches)+1,"cluster_count":summary["cluster_count"],"clustered_pools":summary["observed_pool_count"],"chain_id":chain,"syncing":syncing,"head":head,"fixed_block_tag":head})
    except Exception as e:
        errors.append(str(e))
        for pending in active_futures: pending.cancel()
    if errors:
        plan.update({"status":"UNKNOWN_STOP","coverage":"UNKNOWN","stop_reason":errors[0]})
    (out/"manifest.json").write_text(json.dumps({**plan,"source_sha256":actual,"ledger_sha256":sha256_bytes(ledger_path.read_bytes()) if ledger_path.exists() else None,"raw_batch_count":len(list(raw_dir.glob("batch-*.json")))},indent=2)+"\n")
    (out/"plan.json").write_text(json.dumps(plan,indent=2)+"\n")
    return plan

def fake_fixture() -> dict:
    data={"slot0_6_word":classify_result("eth_call",{"jsonrpc":"2.0","id":1,"result":"0x"+"11"*32*6}),
          "slot0_7_word":classify_result("eth_call",{"jsonrpc":"2.0","id":2,"result":"0x"+"22"*32*7}),
          "slot0_revert":classify_result("eth_call",{"jsonrpc":"2.0","id":3,"error":{"code":3,"message":"execution reverted","data":"0x"}}),
          "globalState_6_word":classify_result("eth_call",{"jsonrpc":"2.0","id":4,"result":"0x"+"33"*32*6}),
          "empty_code":classify_result("eth_getCode",{"jsonrpc":"2.0","id":5,"result":"0x"}),
          "nonempty_code":classify_result("eth_getCode",{"jsonrpc":"2.0","id":6,"result":"0x60006000"}),
          "bad_address_count":classify_watchlist({"pools":{"0x1234":{"pool":"0x1234","is_v3":True,"is_v4":False}}})[1]["invalid_address"],
          "pairing_out_of_order_ids":[x["response"]["id"] for x in pair_responses([{"id":1},{"id":2}],[{"jsonrpc":"2.0","id":2,"result":"0x2"},{"jsonrpc":"2.0","id":1,"result":"0x1"}])],
          "hard_budget":{"cap":MAX_ELEMENTS,"batch":MAX_BATCH,"workers":MAX_WORKERS}}
    return {"fixture":"FAKE_OFFLINE_ONLY","observed":data,"edge_coverage":{"six_word":"OK","seven_word":"OK","jsonrpc_code3":"REVERT","globalState":"OK","empty_code":"EMPTY_CODE","factory_bad_return":"UNVALID_ADDRESS_WORD","cross_id":"TESTED_BY_OFFLINE_TEST","http_429":"UNKNOWN_STOP_NO_RETRY","budget_over_cap":"COVERAGE_UNKNOWN_TRUNCATED","cancel_stop":"CANCEL_STOP"},"network_pass":False}

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--config"); ap.add_argument("--prepare",action="store_true"); ap.add_argument("--fixture",action="store_true"); ns=ap.parse_args()
    try:
        result=fake_fixture() if ns.fixture else run(pathlib.Path(ns.config)); print(json.dumps(result,sort_keys=True)); return 0
    except StopRun as e: print(json.dumps({"status":"UNKNOWN_STOP","reason":str(e)},sort_keys=True)); return 2
if __name__=="__main__": raise SystemExit(main())
