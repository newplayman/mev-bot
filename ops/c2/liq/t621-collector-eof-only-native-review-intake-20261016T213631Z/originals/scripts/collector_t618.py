#!/usr/bin/env python3
"""T605 bounded, read-only T600 exact-request T611 bounded collector v1. Default operation is offline."""
from __future__ import annotations
import argparse, fcntl, hashlib, http.client, json, os, socket, sys, time
from pathlib import Path
from urllib.parse import urlsplit

ENDPOINT = "http://192.168.3.111:8547"
HTTP_PATH = "/"
INDEX_SHA256 = "ae2810ae581161032f6fa99f3b4af4c4964cf55db1db2e1688b19cf81f293d50"
TRACE_SHA256 = "f3ea217a989fd68f44e845c8381a01d88cc98a4c3adcf5aaa0289dd3dfb29434"
OLD_ACCOUNTING_SHA256 = "531942dcb1663a501eb3b742da52712892a658a7bb856382ea07ae932f71af57"
OLD_CARRY = {"logical": 6282, "raw_seq": 5659, "payload_bytes": 3571161}
N = 90211074
N_HASH = "0x1e72fa084f8b131116dff7cdaf05f7cc539f90d4a1c74bf1590c6f3bec99e895"
RUNTIME_SHA256 = "adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4"
RUNTIME_BYTES = 14231
METHODS = {"eth_chainId", "eth_syncing", "eth_getBlockByNumber", "eth_getCode", "eth_getStorageAt", "debug_traceCall"}
TOTAL_LOGICAL_CAP = 25000
PER_DIAGNOSTIC_CAP = 32
PLANNED_REQUESTS = 27
MAX_RPS = 5
RESPONSE_CAP = 16 * 1024 * 1024
TOTAL_BYTE_CAP = 256 * 1024 * 1024
TIMEOUT_S = 15
# Stable scope-wide paths: all cooperating research collectors must use this same lock and journal.
SHARED_LOCK = Path("/data2/liq-research-scope/carry.lock")
SHARED_CARRY = Path("/data2/liq-research-scope/carry.jsonl")
FROZEN_T578_ACCOUNTING = Path("/data2/liq-t578-final-call-fixed20-20261016T190438Z/accounting.jsonl")
TRACE_BODY_SHA256 = TRACE_SHA256
EXPECTED_CHAIN_ID = 4663
DIAGNOSTIC_ID = "T600_SOURCE143_EXACT_TRACE_DIAGNOSTIC"

class Stop(RuntimeError): pass

def sha(b: bytes) -> str: return hashlib.sha256(b).hexdigest()
def file_sha(p: Path) -> str:
    h=hashlib.sha256()
    with p.open("rb") as f:
        for c in iter(lambda:f.read(1024*1024), b""): h.update(c)
    return h.hexdigest()
def canonical(v) -> bytes: return json.dumps(v, sort_keys=True, separators=(",", ":")).encode()
def write_exclusive(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd=os.open(path, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data); f.flush(); os.fsync(f.fileno())
def append_durable(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd=os.open(path, os.O_WRONLY|os.O_APPEND|os.O_CREAT, 0o600)
    with os.fdopen(fd, "ab") as f:
        f.write(data); f.flush(); os.fsync(f.fileno())

def load_plan(index_path: Path, request_dir: Path) -> list[dict]:
    ib=index_path.read_bytes()
    if sha(ib) != INDEX_SHA256: raise Stop("request_index_sha_mismatch")
    idx=json.loads(ib)
    if idx.get("phase") != "PREPARED_NOT_EXECUTED" or idx.get("endpoint") != ENDPOINT or idx.get("http_target") != HTTP_PATH:
        raise Stop("index_scope_mismatch")
    rows=idx.get("requests")
    if not isinstance(rows,list) or len(rows)!=PLANNED_REQUESTS: raise Stop("request_count_not_27")
    seen=set(); plan=[]
    for order,row in enumerate(rows,1):
        if row.get("order")!=order or row.get("attempts")!=1: raise Stop("request_order_or_attempt_pin_mismatch")
        rel=row.get("path")
        if not isinstance(rel,str) or not rel.startswith("requests/") or "/" in rel[len("requests/"):] or ".." in rel:
            raise Stop("unsafe_request_path")
        body=(request_dir/rel).read_bytes()
        if sha(body)!=row.get("sha256") or len(body)!=row.get("body_bytes"): raise Stop("body_sha_or_length_mismatch:"+str(order))
        q=json.loads(body)
        if not isinstance(q,dict) or q.get("jsonrpc")!="2.0" or q.get("id")!=row.get("id") or q.get("method")!=row.get("method"):
            raise Stop("body_identity_mismatch:"+str(order))
        if q["method"] not in METHODS or q["id"] in seen: raise Stop("method_or_id_not_allowed")
        seen.add(q["id"])
        if order<=3 and q["method"] not in ("eth_chainId","eth_getBlockByNumber","eth_syncing"): raise Stop("health_order_invalid")
        if order==26 and (row["method"]!="debug_traceCall" or row["sha256"]!=TRACE_SHA256): raise Stop("trace_request_not_frozen")
        plan.append({"order":order,"id":row["id"],"method":row["method"],"path":rel,"sha256":row["sha256"],"body":body})
    if [p["id"] for p in plan] != list(range(6283,6310)): raise Stop("id_range_mismatch")
    return plan

def endpoint_is_pinned() -> None:
    u=urlsplit(ENDPOINT)
    if (u.scheme,u.hostname,u.port,u.path,u.username,u.password,u.query,u.fragment)!=("http","192.168.3.111",8547,"",None,None,"",""):
        raise Stop("endpoint_pin_invalid")

def append_journal(path: Path, row: dict) -> dict:
    # Hash chain makes a partial edit, branch, or duplicate continuation visible.
    prev=row.pop("prev_sha256", None)
    row["prev_sha256"]=prev
    digest=sha(canonical(row))
    row["row_sha256"]=digest
    append_durable(path, canonical(row)+b"\n")
    return row

def read_carry(path: Path) -> dict:
    if not path.is_file(): raise Stop("shared_carry_missing_genesis_review_required")
    raw=path.read_bytes()
    if not raw.endswith(b"\n"): raise Stop("shared_carry_partial_tail")
    rows=[]
    for i,line in enumerate(raw.splitlines(),1):
        try: r=json.loads(line)
        except Exception as e: raise Stop("shared_carry_invalid_json_line_"+str(i)) from e
        claimed=r.pop("row_sha256",None)
        if claimed!=sha(canonical(r)): raise Stop("shared_carry_hash_mismatch_line_"+str(i))
        r["row_sha256"]=claimed
        rows.append(r)
    if not rows or rows[0].get("kind")!="genesis": raise Stop("shared_carry_genesis_missing")
    previous=None; state=None; pending=None; diagnostic_attempts=0
    for r in rows:
        if r.get("prev_sha256")!=previous: raise Stop("shared_carry_chain_break")
        previous=r["row_sha256"]
        kind=r.get("kind")
        if kind=="genesis":
            if state is not None or r.get("source_accounting_sha256")!=OLD_ACCOUNTING_SHA256 or r.get("counters")!=OLD_CARRY:
                raise Stop("genesis_reference_or_counter_mismatch")
            state=dict(OLD_CARRY)
        elif kind=="attempt":
            if pending is not None: raise Stop("shared_carry_unclosed_attempt")
            reqn=r.get("request_bytes")
            if not isinstance(reqn,int) or reqn<0: raise Stop("request_byte_count_invalid")
            expected={"logical":state["logical"]+1,"raw_seq":state["raw_seq"]+1,"payload_bytes":state["payload_bytes"]+reqn}
            if r.get("diagnostic_id")==DIAGNOSTIC_ID: diagnostic_attempts+=1
            if r.get("before")!=state or r.get("after")!=expected: raise Stop("attempt_counter_chain_mismatch")
            if expected["payload_bytes"]>TOTAL_BYTE_CAP: raise Stop("shared_byte_cap_exceeded_on_request")
            state=expected; pending=r.get("attempt_key")
        elif kind=="response":
            if pending is None or r.get("attempt_key")!=pending: raise Stop("orphan_response_record")
            n=r.get("response_bytes")
            if not isinstance(n,int) or n<0: raise Stop("response_byte_count_invalid")
            state["payload_bytes"]+=n
            if state["payload_bytes"]>TOTAL_BYTE_CAP: raise Stop("shared_byte_cap_exceeded")
            if r.get("cumulative_payload_bytes")!=state["payload_bytes"]: raise Stop("shared_response_byte_chain_mismatch")
            pending=None
        else: raise Stop("unknown_shared_carry_record")
    if pending is not None: raise Stop("shared_carry_last_attempt_incomplete_no_retry")
    return {"counters":state,"last_sha256":previous,"rows":len(rows),"diagnostic_attempts":diagnostic_attempts}

def validate_approval(path: Path, plan: list[dict]) -> None:
    a=json.loads(path.read_bytes())
    required={"approved":True,"scope":"T600_SOURCE143_EXACT_TRACE_DIAGNOSTIC","endpoint":ENDPOINT,
              "request_index_sha256":INDEX_SHA256,"request_count":PLANNED_REQUESTS,"N":N,
              "host":"AMD /data2","no_production_actions":True,
              "old_scope_inactive_proof_path":"/data2/liq-research-scope/proofs/t578-scope-inactive.json"}
    for k,v in required.items():
        if a.get(k)!=v: raise Stop("approval_field_mismatch:"+k)
    proof_sha=a.get("old_scope_inactive_proof_sha256")
    if not isinstance(proof_sha,str) or len(proof_sha)!=64 or any(c not in "0123456789abcdef" for c in proof_sha):
        raise Stop("old_scope_inactive_proof_sha256_missing_or_invalid")
    proof_path=Path(required["old_scope_inactive_proof_path"])
    proof_raw=proof_path.read_bytes()
    if sha(proof_raw)!=proof_sha: raise Stop("old_scope_inactive_proof_hash_mismatch")
    proof=json.loads(proof_raw)
    if proof.get("status")!="INACTIVE" or proof.get("known_old_research_writers_stopped") is not True:
        raise Stop("old_scope_inactive_proof_not_closed")
    if proof.get("accounting_sha256")!=OLD_ACCOUNTING_SHA256 or proof.get("counters")!=OLD_CARRY:
        raise Stop("old_scope_inactive_proof_carry_mismatch")
    if not FROZEN_T578_ACCOUNTING.is_file() or file_sha(FROZEN_T578_ACCOUNTING)!=OLD_ACCOUNTING_SHA256:
        raise Stop("frozen_T578_accounting_file_missing_or_sha_mismatch")
    if a.get("planned_methods")!=[p["method"] for p in plan]: raise Stop("approval_method_plan_mismatch")

class HTTPTransport:
    def __init__(self, timeout=TIMEOUT_S): self.timeout=timeout
    def __call__(self, body: bytes, max_response_bytes: int) -> tuple[int,bytes,bool]:
        if not isinstance(max_response_bytes,int) or max_response_bytes<1 or max_response_bytes>RESPONSE_CAP:
            raise Stop("invalid_transport_response_budget")
        c=http.client.HTTPConnection("192.168.3.111",8547,timeout=self.timeout)
        try:
            c.request("POST","/",body=body,headers={"Content-Type":"application/json","User-Agent":"t600-source143-trace-diagnostic/1.0","Accept-Encoding":"identity"})
            r=c.getresponse()
            declared=r.length
            if declared is not None and declared>max_response_bytes:
                raise TransportReadError(r.status,b"","declared_response_exceeds_remaining_budget")
            data=bytearray()
            try:
                while len(data)<max_response_bytes:
                    chunk=r.read1(min(65536,max_response_bytes-len(data)))
                    if not chunk:
                        if declared is not None and len(data)!=declared:
                            raise TransportReadError(r.status,bytes(data),"content_length_eof_mismatch")
                        return r.status,bytes(data),True
                    data.extend(chunk)
            except (OSError,TimeoutError,socket.timeout,http.client.HTTPException,EOFError) as e:
                raise TransportReadError(r.status,bytes(data),type(e).__name__) from e
            # At the hard cap no additional byte is read to prove EOF.
            if not r.chunked and declared is not None and len(data)==declared:
                return r.status,bytes(data),True
            if declared is not None and len(data)!=declared:
                raise TransportReadError(r.status,bytes(data),"content_length_eof_mismatch")
            raise TransportReadError(r.status,bytes(data),"hard_cap_reached_completion_unknown")
        finally:
            c.close()

class TransportReadError(Exception):
    def __init__(self,status,partial,reason="read_error"):
        self.status=status; self.partial=bytes(partial); self.reason=reason

def response_valid(status: int, raw: bytes, request_id: int) -> dict:
    if len(raw)>RESPONSE_CAP: raise Stop("response_over_16MiB")
    if status!=200: raise Stop("http_status_"+str(status))
    try: obj=json.loads(raw)
    except Exception as e: raise Stop("response_json_invalid") from e
    if not isinstance(obj,dict) or obj.get("jsonrpc")!="2.0" or obj.get("id")!=request_id: raise Stop("response_id_or_envelope_invalid")
    if "error" in obj: raise Stop("rpc_error_response")
    if "result" not in obj: raise Stop("response_result_missing")
    return obj

def block_num(v):
    try: return int(v,16)
    except Exception as e: raise Stop("block_number_invalid") from e

def check_health(responses: dict[int,dict], now_s: int) -> None:
    chain=responses[6283].get("result")
    latest=responses[6284].get("result")
    syncing=responses[6285].get("result")
    if not isinstance(chain,str) or not chain.startswith("0x") or len(chain)<=2 or any(c not in "0123456789abcdefABCDEF" for c in chain[2:]):
        raise Stop("health_chain_quantity_invalid")
    chain_value=int(chain[2:],16)
    if chain_value!=EXPECTED_CHAIN_ID: raise Stop("health_chain_not_4663")
    if not isinstance(latest,dict) or not isinstance(latest.get("number"),str) or not isinstance(latest.get("timestamp"),str): raise Stop("health_latest_shape_invalid")
    head=block_num(latest["number"]); age=now_s-block_num(latest["timestamp"])
    if head<N+10: raise Stop("health_head_below_N_plus_10")
    if age<0 or age>30: raise Stop("health_latest_age_outside_0_to_30s")
    if syncing is not False: raise Stop("health_syncing_not_false")
    # Values are retained in outcome; no Ohio comparison or new health method.
    responses["_health"]={"chain_id":chain,"head":head,"N":N,"head_minus_N":head-N,"age_seconds":age,"syncing":syncing}

def check_incremental_identity(order: int, response: dict) -> None:
    result=response.get("result")
    if order==4:
        if not isinstance(result,dict) or result.get("number")!=hex(N) or str(result.get("hash","")).lower()!=N_HASH:
            raise Stop("N_header_before_mismatch_stop")
    elif order==5:
        if not isinstance(result,str) or not result.startswith("0x"):
            raise Stop("N_runtime_code_missing_stop")
        try: raw=bytes.fromhex(result[2:])
        except Exception as e: raise Stop("N_runtime_code_hex_invalid_stop") from e
        if len(raw)!=RUNTIME_BYTES or sha(raw)!=RUNTIME_SHA256:
            raise Stop("N_runtime_code_pin_mismatch_stop")
    elif order==27:
        if not isinstance(result,dict) or result.get("number")!=hex(N) or str(result.get("hash","")).lower()!=N_HASH:
            raise Stop("N_header_after_mismatch_stop")

def check_identity_and_headers(plan: list[dict], responses: dict[int,dict]) -> None:
    before=responses.get(6286,{}).get("result"); after=responses.get(6309,{}).get("result")
    if not isinstance(before,dict) or not isinstance(after,dict): raise Stop("N_header_missing")
    if before.get("number")!=hex(N) or after.get("number")!=hex(N): raise Stop("N_header_number_changed")
    if before.get("hash","").lower()!=N_HASH or after.get("hash","").lower()!=N_HASH or before.get("hash","").lower()!=after.get("hash","").lower():
        raise Stop("N_header_canonical_hash_mismatch")
    code=responses.get(6287,{}).get("result")
    if not isinstance(code,str) or not code.startswith("0x"): raise Stop("N_runtime_code_missing")
    try: b=bytes.fromhex(code[2:])
    except Exception as e: raise Stop("N_runtime_code_hex_invalid") from e
    if len(b)!=RUNTIME_BYTES or sha(b)!=RUNTIME_SHA256: raise Stop("N_runtime_code_pin_mismatch")
    # Other token / implementation observations are reported as UNKNOWN, never production qualification.

def execute(plan: list[dict], out_root: Path, carry_path: Path, lock_path: Path,
            transport, now_fn=lambda: int(time.time())) -> dict:
    endpoint_is_pinned()
    if not lock_path.is_file() or lock_path.is_symlink(): raise Stop("shared_scope_lock_missing_initialization_review_required")
    fd=os.open(lock_path,os.O_RDWR)
    with os.fdopen(fd,"r+b") as lock:
        try: fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as e: raise Stop("research_scope_lock_busy_no_request_sent") from e
        carry=read_carry(carry_path)
        state=carry["counters"]; last=carry["last_sha256"]
        carry_start=dict(state); carry_start_sha=last
        if state["logical"]+PLANNED_REQUESTS>TOTAL_LOGICAL_CAP: raise Stop("historical_logical_cap_exceeded")
        if carry["diagnostic_attempts"]+PLANNED_REQUESTS>PER_DIAGNOSTIC_CAP: raise Stop("per_diagnostic_cap_exceeded")
        if len(plan)>PER_DIAGNOSTIC_CAP: raise Stop("plan_over_32_logical")
        if not out_root.exists(): out_root.mkdir(parents=True)
        raw_req=out_root/"raw"/"requests"; raw_resp=out_root/"raw"/"responses"
        raw_req.mkdir(parents=True,exist_ok=True); raw_resp.mkdir(parents=True,exist_ok=True)
        responses={}; refs=[]; previous_send=None
        for p in plan:
            request_bytes=len(p["body"])
            before=dict(state)
            after={"logical":state["logical"]+1,"raw_seq":state["raw_seq"]+1,
                   "payload_bytes":state["payload_bytes"]+request_bytes}
            if after["logical"]>TOTAL_LOGICAL_CAP: raise Stop("historical_logical_cap_before_request")
            if carry["diagnostic_attempts"]+len(refs)+1>PER_DIAGNOSTIC_CAP: raise Stop("per_diagnostic_cap_before_request")
            if after["payload_bytes"]>TOTAL_BYTE_CAP: raise Stop("cumulative_byte_cap_before_request")
            response_limit=min(RESPONSE_CAP,TOTAL_BYTE_CAP-after["payload_bytes"])
            if response_limit<=0: raise Stop("no_response_budget_before_request")
            key=f'{after["raw_seq"]}-{p["id"]}-{p["method"]}'
            reqpath=raw_req/(key+".json")
            write_exclusive(reqpath,p["body"])
            attempt={"kind":"attempt","diagnostic_id":DIAGNOSTIC_ID,"attempt_key":key,
                     "order":p["order"],"id":p["id"],"method":p["method"],
                     "request_sha256":p["sha256"],"request_bytes":request_bytes,
                     "before":before,"after":after,"prev_sha256":last}
            ar=append_journal(carry_path,attempt); last=ar["row_sha256"]; state=after
            now=time.monotonic()
            if previous_send is not None:
                delay=max(0.0,(1.0/MAX_RPS)-(now-previous_send))
                if delay: time.sleep(delay)
            previous_send=time.monotonic()
            status=None; raw=b""; complete=False; transport_error=None
            try:
                status,raw,complete=transport(p["body"],response_limit)
                if not isinstance(raw,bytes): raise TypeError("transport_must_return_bytes")
            except TransportReadError as e:
                status,raw=e.status,e.partial; complete=False
                transport_error="TransportReadError:"+e.reason+":partial_response_preserved"
            except (OSError,TimeoutError,socket.timeout,ConnectionError) as e:
                transport_error=type(e).__name__+":"+str(e)
            if len(raw)>response_limit or len(raw)>RESPONSE_CAP:
                raise Stop("transport_response_read_limit_contract_violated_no_raw_write")
            if state["payload_bytes"]+len(raw)>TOTAL_BYTE_CAP:
                raise Stop("transport_response_cumulative_limit_contract_violated_no_raw_write")
            resp_sha=sha(raw); resppath=raw_resp/(key+".json")
            if status is not None: write_exclusive(resppath,raw)
            response_after=state["payload_bytes"]+len(raw)
            response_rec={"kind":"response","attempt_key":key,"http_status":status,
                          "response_sha256":resp_sha,"response_bytes":len(raw),
                          "cumulative_payload_bytes":response_after,"transport_error":transport_error,
                          "completion_known":complete,"response_limit_bytes":response_limit,
                          "prev_sha256":last}
            rr=append_journal(carry_path,response_rec); last=rr["row_sha256"]
            state["payload_bytes"]=response_after
            ref={"order":p["order"],"id":p["id"],"method":p["method"],
                 "request_sha256":p["sha256"],"request_bytes":request_bytes,
                 "request_path":str(reqpath),"http_status":status,"response_sha256":resp_sha,
                 "response_bytes":len(raw),"response_path":str(resppath) if status is not None else None,
                 "response_limit_bytes":response_limit,"response_complete":complete,
                 "cumulative_logical":state["logical"],"cumulative_raw_seq":state["raw_seq"],
                 "cumulative_payload_bytes":state["payload_bytes"],"transport_error":transport_error}
            refs.append(ref)
            if transport_error: raise Stop("transport_error:"+transport_error)
            if not complete: raise Stop("response_truncated_or_completion_unknown")
            obj=response_valid(status,raw,p["id"]); responses[p["id"]]=obj
            check_incremental_identity(p["order"],obj)
            if p["order"]==3: check_health(responses,now_fn())
        check_identity_and_headers(plan,responses)
        return {"mode":"run","health":responses["_health"],"rpc_refs":refs,
                "carry_start":carry_start,"carry_start_sha256":carry_start_sha,
                "carry_end":dict(state),"carry_end_sha256":last,
                "all_27_response_validations_passed":len(refs)==PLANNED_REQUESTS,
                "unknown_implementation_qualification":"UNKNOWN; observational code/storage results do not confer production qualification",
                "logical_added":len(refs),"bytes_added":sum(x["request_bytes"]+x["response_bytes"] for x in refs)}

def preflight(args) -> dict:
    plan=load_plan(args.index,args.request_dir)
    endpoint_is_pinned()
    return {"status":"PREPARED_OFFLINE_ONLY","endpoint":ENDPOINT,"path":HTTP_PATH,"index_sha256":INDEX_SHA256,
            "request_count":len(plan),"methods":[p["method"] for p in plan],"trace_request_sha256":plan[25]["sha256"],
            "planned_logical":len(plan),"max_logical":PER_DIAGNOSTIC_CAP,"historical_total_cap":TOTAL_LOGICAL_CAP,
            "response_cap_bytes":RESPONSE_CAP,"total_byte_cap":TOTAL_BYTE_CAP,"rps_cap":MAX_RPS,
            "network_used":False,"run_authorized":False}

def main(argv=None) -> int:
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--preflight",action="store_true",help="offline input and binding validation; default")
    ap.add_argument("--run",action="store_true",help="requires Tier 1 approval file; never used by T605 preparation")
    ap.add_argument("--index",type=Path,required=True)
    ap.add_argument("--request-dir",type=Path,required=True)
    ap.add_argument("--out-root",type=Path,default=Path("/data2/liq-t600-source143-trace-20261016T204000Z"))
    ap.add_argument("--approval-record",type=Path,default=Path("/data2/liq-t600-source143-trace-20261016T204000Z/approval/T1K-execution-approval.json"))
    ap.add_argument("--shared-carry",type=Path,default=SHARED_CARRY)
    ap.add_argument("--shared-lock",type=Path,default=SHARED_LOCK)
    args=ap.parse_args(argv)
    try:
        plan=load_plan(args.index,args.request_dir)
        if args.run:
            if args.preflight: raise Stop("select_exactly_one_mode")
            validate_approval(args.approval_record,plan)
            result=execute(plan,args.out_root,args.shared_carry,args.shared_lock,HTTPTransport())
        else:
            result=preflight(args)
        print(json.dumps(result,sort_keys=True,separators=(",",":")))
        return 0
    except (Stop,OSError,ValueError,json.JSONDecodeError) as e:
        print(json.dumps({"status":"STOP","reason":str(e),"network_used":False if not args.run else "unknown"},sort_keys=True),file=sys.stderr)
        return 2

if __name__=="__main__": raise SystemExit(main())
