#!/usr/bin/env python3
"""Offline-preparable, fail-closed family JSON-RPC smoke client."""
import argparse, concurrent.futures, fcntl, hashlib, json, pathlib, statistics, threading, time, urllib.error, urllib.request, uuid

ENDPOINT = "http://100.107.67.17:8547"
ALLOWED = {"eth_chainId", "eth_syncing", "eth_blockNumber", "eth_call", "eth_getLogs", "eth_getBlockByNumber"}
class Stop(Exception): pass

def validate_item(x):
    if not isinstance(x, dict) or x.get("method") not in ALLOWED: raise ValueError("method not allowlisted")
    p=x.get("params")
    if not isinstance(p,list): raise ValueError("params must be an array")
    m=x["method"]
    expected={"eth_chainId":0,"eth_syncing":0,"eth_blockNumber":0,"eth_call":2,"eth_getLogs":1,"eth_getBlockByNumber":2}[m]
    if len(p)!=expected: raise ValueError("invalid params arity")
    if m=="eth_call":
        if not isinstance(p[0],dict) or not isinstance(p[0].get("to"),str) or len(p[0]["to"])!=42 or not p[0]["to"].startswith("0x") or any(c not in "0123456789abcdefABCDEF" for c in p[0]["to"][2:]) or not isinstance(p[0].get("data"),str) or not p[0]["data"].startswith("0x") or any(c not in "0123456789abcdefABCDEF" for c in p[0]["data"][2:]) or not isinstance(p[1],str):raise ValueError("invalid eth_call params")
        try:int(p[1],16)
        except ValueError:raise ValueError("eth_call block must be a pinned hex quantity")
    if m=="eth_getLogs":
        if not isinstance(p[0],dict) or not isinstance(p[0].get("address"),str) or len(p[0]["address"])!=42 or not p[0]["address"].startswith("0x") or any(c not in "0123456789abcdefABCDEF" for c in p[0]["address"][2:]):raise ValueError("invalid getLogs params")
        try:lo=int(p[0]["fromBlock"],16);hi=int(p[0]["toBlock"],16)
        except (KeyError,TypeError,ValueError):raise ValueError("getLogs requires hexadecimal block bounds")
        if lo<0 or hi<lo or hi-lo>9:raise ValueError("getLogs range must be at most ten blocks")
    if m=="eth_getBlockByNumber":
        if not isinstance(p[0],str) or not p[0].startswith("0x") or type(p[1]) is not bool:raise ValueError("invalid getBlockByNumber params")
        try:int(p[0],16)
        except ValueError:raise ValueError("block number must be a pinned hex quantity")

def validate(cfg):
    if cfg.get("endpoint") != ENDPOINT: raise ValueError("endpoint must equal fixed Tailscale URL")
    if type(cfg.get("batch_size")) is not int or not 1 <= cfg["batch_size"] <= 50: raise ValueError("batch_size must be 1..50")
    if type(cfg.get("concurrency")) is not int or not 1 <= cfg["concurrency"] <= 8: raise ValueError("concurrency must be 1..8")
    if cfg.get("budget") != 100: raise ValueError("budget must equal 100")
    if type(cfg.get("timeout_seconds")) not in (int,float) or cfg["timeout_seconds"]<=0: raise ValueError("invalid timeout")
    requests=cfg.get("requests")
    if not isinstance(requests,list) or len(requests)!=97:raise ValueError("requests must contain exactly 97 frozen tail elements")
    for x in requests: validate_item(x)
    if sum(x["method"]=="eth_call" for x in requests)!=91 or sum(x["method"]=="eth_getLogs" for x in requests)!=6:raise ValueError("tail must be 91 eth_call plus 6 eth_getLogs")
    for x in requests:
        meta=x.get("pool_meta")
        if not isinstance(meta,dict) or type(meta.get("is_v3")) is not bool or meta.get("is_v4") is not False or not isinstance(meta.get("venue"),str):raise ValueError("pool classification metadata missing/invalid")
        if x["method"]=="eth_call":
            addr=x["params"][0].get("to"); sig="0x3850c7bd" if meta["is_v3"] else "0x0902f1ac"
            if meta.get("address")!=addr or meta.get("selector")!=sig or x["params"][0].get("data")!=sig:raise ValueError("selector/address conflicts with frozen pool classification")
        elif meta.get("address")!=x["params"][0].get("address"):raise ValueError("getLogs address conflicts with pool metadata")

class Client:
    def __init__(self,cfg,run_dir,transport=None):
        validate(cfg); self.cfg=cfg; self.dir=pathlib.Path(run_dir); self.transport=transport if transport is not None else self.http
        self.dir.mkdir(parents=True,exist_ok=False); (self.dir/"raw").mkdir(); self.lock=open(self.dir/"budget.lock","a+"); fcntl.flock(self.lock,fcntl.LOCK_EX)
        self.state=self.dir/"budget.json"; self.used=0; self.ledger=self.dir/"ledger.jsonl"; self.http_count=0; self.active=0; self.peak=0; self.guard=threading.RLock(); self.stopped=False; self.run_id=uuid.uuid4().hex
    @staticmethod
    def http(url,body,timeout):
        req=urllib.request.Request(url,data=body,headers={"Content-Type":"application/json"},method="POST")
        try:
            with urllib.request.urlopen(req,timeout=timeout) as r:return r.status,r.read()
        except urllib.error.HTTPError as e:return e.code,e.read()
    def _reserve(self,n):
        with self.guard:
            if self.stopped: raise Stop("UNKNOWN stop flag set before reserve")
            if self.used+n>100: raise Stop("request cap: reservation would exceed 100")
            self.used+=n; self.state.write_text(json.dumps({"run_id":self.run_id,"reserved":self.used,"budget":100})+"\n")
    def _append(self,rows):
        with self.ledger.open("a") as f:
            for row in rows:f.write(json.dumps(row,separators=(",",":"))+"\n")
    def _row(self,i,x,batch,start,end,status,**extra):
        row={"id":i,"method":x["method"],"params":x["params"],"source":ENDPOINT,"batch":batch,"monotonic_start_ns":start,"monotonic_end_ns":end,"http_status":status,**extra}
        if "pool_meta" in x:row["pool_meta"]=x["pool_meta"]
        return row
    def close(self):
        if not self.lock.closed: fcntl.flock(self.lock,fcntl.LOCK_UN); self.lock.close()
    def batch(self,items,batch_no):
        if not items or len(items)>self.cfg["batch_size"]:raise Stop("batch size invalid")
        for x in items: validate_item(x)
        self._reserve(len(items)); ids=[uuid.uuid4().hex for _ in items]; reqs=[{"jsonrpc":"2.0","id":i,"method":x["method"],"params":x["params"]} for i,x in zip(ids,items)]
        start=time.monotonic_ns(); status=None; raw=b""; path=None
        with self.guard:self.active+=1;self.peak=max(self.peak,self.active)
        try:
            self.http_count+=1
            status,raw=self.transport(ENDPOINT,json.dumps(reqs).encode(),self.cfg["timeout_seconds"])
            end=time.monotonic_ns(); path=self.dir/"raw"/f"batch-{batch_no:02d}.json"; path.write_bytes(raw)
            rawsha=hashlib.sha256(raw).hexdigest()
            if status!=200:raise Stop(f"HTTP status {status}; UNKNOWN")
            decoded=json.loads(raw); decoded=decoded if isinstance(decoded,list) else [decoded]; got={}
            for obj in decoded:
                if not isinstance(obj,dict) or "id" not in obj:raise Stop("missing response id; UNKNOWN")
                if obj["id"] not in ids:raise Stop("wrong response id; UNKNOWN")
                if obj["id"] in got:raise Stop("duplicate response id; UNKNOWN")
                if obj.get("jsonrpc")!="2.0":raise Stop("invalid jsonrpc version; UNKNOWN")
                hasr="result" in obj; hase="error" in obj
                if hasr==hase:raise Stop("response must contain exactly one of result/error; UNKNOWN")
                if hase and (not isinstance(obj["error"],dict) or type(obj["error"].get("code")) is not int or not isinstance(obj["error"].get("message"),str)):raise Stop("malformed JSON-RPC error; UNKNOWN")
                if hasr and x_result_invalid(obj["result"], reqs[ids.index(obj["id"])]):raise Stop("malformed or short state result; UNKNOWN")
                got[obj["id"]]=obj
            if set(got)!=set(ids):raise Stop("incomplete response id set; UNKNOWN")
            rows=[]; problems=[]
            for i,x in zip(ids,items):
                obj=got[i]; result=obj.get("result"); err=obj.get("error")
                row=self._row(i,x,batch_no,start,end,status,error=err,result_length=len(json.dumps(result)) if "result" in obj else None,raw_file=str(path.relative_to(self.dir)),raw_sha256=rawsha)
                if "result" in obj:row["result"]=result
                rows.append(row)
                if err is not None:problems.append(f"JSON-RPC error {err!r}")
            self._append(rows)
            if problems:
                with self.guard:self.stopped=True
                raise Stop("; ".join(problems))
            return [got[i] for i in ids]
        except BaseException as e:
            end=time.monotonic_ns()
            # Existing per-element rows are final. Errors before append produce one UNKNOWN row per reservation.
            existing=set()
            if self.ledger.exists():
                for line in self.ledger.read_text().splitlines():
                    try: existing.add(json.loads(line)["id"])
                    except Exception: pass
            missing=[(i,x) for i,x in zip(ids,items) if i not in existing]
            if missing:
                sha=hashlib.sha256(raw).hexdigest() if raw else None
                self._append([self._row(i,x,batch_no,start,end,status,error={"type":"UNKNOWN","detail":str(e)},raw_file=str(path.relative_to(self.dir)) if path else None,raw_sha256=sha) for i,x in missing])
            with self.guard:self.stopped=True
            raise
        finally:
            with self.guard:self.active-=1

def make_plan(cfg):return [{"method":m,"params":[]} for m in ("eth_chainId","eth_syncing","eth_blockNumber")]

def x_result_invalid(result,req):
    if req["method"]=="eth_call":
        data=req["params"][0]["data"].lower()
        required={"0x0902f1ac":3,"0x3850c7bd":7}.get(data)
        if required is not None:
            return not isinstance(result,str) or not result.startswith("0x") or len(result)<2+64*required or (len(result)-2)%64!=0
    return False

def execute(cfg,run_dir,transport=None):
    c=Client(cfg,run_dir,transport); started=time.monotonic_ns(); failure=None; meta=[]; timings=[]; results=[]
    try:
        for j,item in enumerate(make_plan(cfg),1):
            t=time.monotonic_ns(); answer=c.batch([item],j)[0];timings.append(time.monotonic_ns()-t);meta.append(answer)
            if j==1 and answer.get("result")!="0x1237":raise Stop("chainId mismatch; stopped after first request")
        head=int(meta[2]["result"],16)
        tail=[json.loads(json.dumps(x)) for x in cfg["requests"]]
        if len(tail)!=97:raise Stop("frozen requests must contain exactly 97 elements")
        for x in tail:
            if x["method"]=="eth_call":x["params"][1]=hex(head)
            if x["method"]=="eth_getLogs":x["params"][0].update(fromBlock=hex(max(0,head-9)),toBlock=hex(head))
        width=min(cfg["batch_size"],14);groups=[tail[i:i+width] for i in range(0,len(tail),width)]
        if len(groups)>7:raise Stop("plan exceeds seven batches")
        executor=concurrent.futures.ThreadPoolExecutor(max_workers=min(cfg["concurrency"],7)); futures=[]
        try:
            for idx,g in enumerate(groups):
                with c.guard:
                    if c.stopped:raise Stop("UNKNOWN before scheduling next batch")
                futures.append(executor.submit(c.batch,g,idx+4))
            for f in concurrent.futures.as_completed(futures):
                try:results.extend(f.result())
                except Exception as e:
                    with c.guard:c.stopped=True
                    for pending in futures:pending.cancel()
                    failure=str(e)
        finally:executor.shutdown(wait=True,cancel_futures=True)
    except Exception as e:failure=str(e)
    rows=[]
    if c.ledger.exists():
        for line in c.ledger.read_text().splitlines():
            try:rows.append(json.loads(line))
            except Exception:pass
    success=sum(1 for r in rows if r.get("http_status")==200 and r.get("error") is None and ("result" in r))
    errors=len(rows)-success; reserved=c.used; wall=time.monotonic_ns()-started
    batch_rtt={}
    for r in rows:
        if r.get("monotonic_end_ns") and r.get("monotonic_start_ns"):
            batch_rtt[r["batch"]]=max(0,r["monotonic_end_ns"]-r["monotonic_start_ns"])
    rtts=sorted(batch_rtt.values())
    p50=statistics.median(rtts) if rtts else None;p99=rtts[min(len(rtts)-1,int(.99*(len(rtts)-1)))] if rtts else None
    syncing=meta[1].get("result") if len(meta)>1 else None
    ready=(len(meta)==3 and meta[0].get("result")=="0x1237" and syncing is False and success==100 and errors==0 and reserved==100 and len(results)==97)
    smoke_complete=(len(meta)==3 and meta[0].get("result")=="0x1237" and success==100 and errors==0 and reserved==100 and len(results)==97)
    verdict="PASS" if smoke_complete else ("UNKNOWN_STOP" if reserved or failure else "NOT_RUN")
    summary={"status":verdict,"verdict":verdict,"failure_reason":failure,"elements_reserved":reserved,"http_batches":c.http_count,"peak_concurrency":c.peak,"success_elements":success,"error_elements":errors,"ledger_elements":len(rows),"wall_ns":wall,"rtt_p50_ns":p50,"rtt_p99_ns":p99,"rtt_sample_count":len(rtts),"rtt_metric_classification":"DEGENERATE" if len(rtts)<2 else "CALCULATED","rtt_included_in_verdict":False,"elements_per_second":success/(wall/1e9) if wall else None,"throughput_classification":"DEGENERATE" if not wall else "CALCULATED","comparison_note":"Batch and sequential probes use different methods; n is small, so this is not a pure latency comparison.","head_state_ready":bool(ready),"full_bootstrap_complete":False}
    (c.dir/"summary.json").write_text(json.dumps(summary,indent=2)+"\n");c.close();return summary

def main():
    p=argparse.ArgumentParser();p.add_argument("--config",required=True);p.add_argument("--run-dir",required=True);p.add_argument("--execute-smoke",action="store_true");a=p.parse_args()
    try:
        cfg=json.load(open(a.config));validate(cfg)
        if not a.execute_smoke:print(json.dumps({"status":"NOT_RUN","mode":"PLAN_ONLY","network":False,"budget":100,"endpoint":ENDPOINT}));return 0
        summary=execute(cfg,a.run_dir);print(json.dumps(summary,indent=2));return 0 if summary["status"]=="PASS" else 2
    except Exception as e:print(json.dumps({"status":"UNKNOWN_STOP","error":str(e)}));return 2
if __name__=="__main__":raise SystemExit(main())
