#!/usr/bin/env python3
"""Bounded, append-only public RPC survey for three EVM mainnets.

All response bodies and ledgers live outside the repository. Economic diagnostics
are delegated to cycle_closure.analyze(tx, receipt); this tool makes no bot/profit claim.
"""
from __future__ import annotations
import argparse, csv, hashlib, json, random, sys, time, urllib.error, urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))
from tools.onchain_research.keccak_topic import keccak256
from tools.onchain_research.cycle_closure import analyze

CHAINS = {
    "zircuit": {"chain_id": 48900, "url": "https://mainnet.zircuit.com", "identity_source": "https://docs.zircuit.com/infra/rpcs"},
    "edu": {"chain_id": 41923, "url": "https://rpc.educhain.xyz", "identity_source": "https://chainlist.org/chain/edu%20chain"},
    "superseed": {"chain_id": 5330, "url": "https://mainnet.superseed.xyz", "identity_source": "https://github.com/ethereum-optimism/superchain-registry/blob/main/chainList.toml"},
}
SIGS = ["Swap(address,uint256,uint256,uint256,uint256,address)", "Swap(address,address,int256,int256,uint160,uint128,int24)"]
TOPICS = ["0x" + keccak256(x.encode()).hex() for x in SIGS]
V4_SIG = "Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)"
V4_TOPIC = "0x" + keccak256(V4_SIG.encode()).hex()
GLOBAL_LAST, GLOBAL_HALT = [0.0], [False]
GLOBAL_MAX = 4500

def utc(): return datetime.now(timezone.utc).isoformat()
def hx(v: Any): return int(v, 16) if isinstance(v, str) and v.startswith("0x") else None

class RPC:
    def __init__(self, chain: str, root: Path):
        self.chain, self.cfg, self.root = chain, CHAINS[chain], root
        self.ledger = root / "ledger" / f"{chain}.jsonl"; self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.raw = root / "raw" / chain; self.raw.mkdir(parents=True, exist_ok=True)
        self.rows = [json.loads(s) for s in self.ledger.read_text().splitlines() if s.strip()] if self.ledger.exists() else []
        self.dispatched = [x for x in self.rows if x.get("state") == "pre"]
        self.count = len(self.dispatched); self.seq = max((int(x["request_id"].rsplit("-",1)[1]) for x in self.dispatched), default=0)
        self.last = 0.0
        for p in (root / "ledger").glob("*.jsonl"):
            for line in p.read_text().splitlines():
                row = json.loads(line)
                if row.get("status_code") == 429: GLOBAL_HALT[0] = True
                if row.get("state") == "pre" and row.get("request_utc"):
                    age=max(0,(datetime.now(timezone.utc)-datetime.fromisoformat(row["request_utc"])).total_seconds())
                    if p == self.ledger: self.last=max(self.last,time.monotonic()-age)
                    GLOBAL_LAST[0]=max(GLOBAL_LAST[0],time.monotonic()-age)
        # A pre without post is counted as dispatched and never replayed under same id.
    def call(self, method, params, span=None):
        if GLOBAL_HALT[0]: raise RuntimeError("task halted after prior HTTP/RPC 429")
        total=sum(1 for p in (self.root/"ledger").glob("*.jsonl") for l in p.read_text().splitlines() if l.strip() and json.loads(l).get("state")=="pre")
        if self.count >= 1500 or total >= GLOBAL_MAX: raise RuntimeError("RPC request budget exhausted")
        delay=max(1.02-(time.monotonic()-self.last), 0.35-(time.monotonic()-GLOBAL_LAST[0]), 0)
        if delay: time.sleep(delay)
        self.seq+=1; rid=f"{self.chain}-{self.seq:06d}"; self.count+=1
        pre={"request_id":rid,"chain":self.chain,"method":method,"block_span":span,"request_utc":utc(),"state":"pre"}
        with self.ledger.open("a") as f: f.write(json.dumps(pre)+"\n"); f.flush()
        GLOBAL_LAST[0]=self.last=time.monotonic()
        body=json.dumps({"jsonrpc":"2.0","id":rid,"method":method,"params":params}).encode()
        req=urllib.request.Request(self.cfg["url"],data=body,headers={"Content-Type":"application/json","User-Agent":"G024AH-public-survey/1.0"})
        data=b""; status=None; err=None
        try:
            with urllib.request.urlopen(req,timeout=12) as response: status=response.status; data=response.read()
        except urllib.error.HTTPError as e: status=e.code; data=e.read(); err=f"HTTP {e.code}: {e.reason}"
        except Exception as e: err=f"{type(e).__name__}: {e}"
        path=None
        if data:
            path=self.raw/f"{rid}.body"
            if path.exists(): raise RuntimeError(f"refusing raw overwrite: {path}")
            path.write_bytes(data)
        sha=hashlib.sha256(data).hexdigest() if data else None
        try: parsed=json.loads(data) if data else None
        except Exception as e: parsed=None; err=err or f"invalid JSON: {e}"
        if isinstance(parsed,dict) and parsed.get("error"):
            err=f"RPC error: {parsed['error']}"
            if any(s in str(parsed["error"]).lower() for s in ("rate limit","too many requests")): GLOBAL_HALT[0]=True
        if status==429: GLOBAL_HALT[0]=True
        post={**pre,"state":"post","response_utc":utc(),"status_code":status,"raw_path":str(path) if path else None,"raw_sha256":sha,"error":err}
        with self.ledger.open("a") as f: f.write(json.dumps(post)+"\n"); f.flush()
        self.rows.append(post)
        if err: raise RuntimeError(f"{rid} {method}: {err}")
        if not isinstance(parsed,dict) or "result" not in parsed: raise RuntimeError(f"{rid} {method}: missing result")
        return parsed["result"]

def boundary(rpc, latest, target):
    lo=0; hi=latest
    # Exponential backoff brackets using observed block timestamps, not assumed cadence.
    distance=1
    while True:
        b=max(0,latest-distance); obj=rpc.call("eth_getBlockByNumber",[hex(b),False],[b,b]); ts=hx((obj or {}).get("timestamp"))
        if ts is None: raise RuntimeError(f"boundary timestamp UNKNOWN at block {b}")
        if ts<=target or b==0: lo=b; break
        hi=b; distance*=2
    while lo<hi:
        mid=(lo+hi)//2; obj=rpc.call("eth_getBlockByNumber",[hex(mid),False],[mid,mid]); ts=hx((obj or {}).get("timestamp"))
        if ts is None: raise RuntimeError(f"boundary timestamp UNKNOWN at block {mid}")
        if ts<target: lo=mid+1
        else: hi=mid
    return lo

def valid_shape(log):
    t=[str(x).lower() for x in log.get("topics",[])]; d=log.get("data")
    return len(t)==3 and isinstance(d,str) and d.startswith("0x") and ((t[0]==TOPICS[0] and len(d)==258) or (t[0]==TOPICS[1] and len(d)==322))
def v4_shape(log):
    t=log.get("topics",[]); d=log.get("data")
    return len(t)==3 and str(t[0]).lower()==V4_TOPIC and isinstance(d,str) and d.startswith("0x") and len(d)==386

def run_chain(chain, root, max_candidates=50, fee_blocks=20):
    rpc=RPC(chain,root); stamp=utc().replace(":","").replace("+00:00","Z")
    out=root/"runs"/stamp/chain; out.mkdir(parents=True,exist_ok=False)
    pre_total=sum(1 for p in (root/"ledger").glob("*.jsonl") for l in p.read_text().splitlines() if l.strip() and json.loads(l).get("state")=="pre")
    result={"chain":chain,"endpoint":rpc.cfg["url"],"identity_source":rpc.cfg["identity_source"],"started_utc":utc(),"first_snapshot":None,"original_window":None,"candidate_count":"UNKNOWN","receipt_sample_count":0,"requests_start_cumulative_chain":rpc.count,"requests_start_cumulative_task":pre_total,"errors":[]}
    try:
        cid=hx(rpc.call("eth_chainId",[])); latest=rpc.call("eth_getBlockByNumber",["latest",False]); number=hx(latest.get("number")); end_ts=hx(latest.get("timestamp"))
        observed=datetime.fromisoformat(result["started_utc"])
        age=(observed-datetime.fromtimestamp(end_ts,timezone.utc)).total_seconds() if end_ts is not None else None
        result["first_snapshot"]={"chainId":cid if cid is not None else "UNKNOWN","latest_number":number if number is not None else "UNKNOWN","latest_timestamp":end_ts if end_ts is not None else "UNKNOWN","observed_utc":result["started_utc"],"head_timestamp_age_seconds":age if age is not None else "UNKNOWN","freshness_threshold_seconds":120,"freshness_pass":age is not None and abs(age)<=120,"freshness_proves_sync":False}
        if cid!=rpc.cfg["chain_id"]: raise RuntimeError(f"eth_chainId mismatch expected {rpc.cfg['chain_id']} got {cid}")
        if number is None or end_ts is None: raise RuntimeError("latest number/timestamp UNKNOWN")
        start=boundary(rpc,number,end_ts-3600); first=rpc.call("eth_getBlockByNumber",[hex(start),False],[start,start]); start_ts=hx(first.get("timestamp"))
        if start_ts is None: raise RuntimeError("start timestamp UNKNOWN")
        logs=[]; v4=[]
        for lo in range(start,number+1,1000):
            hi=min(number,lo+999)
            logs.extend(rpc.call("eth_getLogs",[{"fromBlock":hex(lo),"toBlock":hex(hi),"topics":[TOPICS]}],[lo,hi]))
            v4.extend(rpc.call("eth_getLogs",[{"fromBlock":hex(lo),"toBlock":hex(hi),"topics":[V4_TOPIC]}],[lo,hi]))
        grouped={}
        for log in logs:
            if valid_shape(log) and log.get("transactionHash"): grouped.setdefault(log["transactionHash"].lower(),[]).append(log)
        candidates=sorted(tx for tx,rows in grouped.items() if len(rows)>=2); result["candidate_count"]=len(candidates)
        result["candidate_sampling"]={"rule":"sorted lowercase tx hash; >=2 correctly shaped runtime-keccak V2/V3 Swap events","selected":min(max_candidates,len(candidates)),"limit":max_candidates}
        result["unsupported_event_evidence"]={"v4_signature":V4_SIG,"v4_topic_runtime_keccak":V4_TOPIC,"v4_log_count":len(v4),"v4_correct_shape_count":sum(v4_shape(x) for x in v4),"hook_nonstandard":"UNKNOWN"}
        result["original_window"]={"from_block":start,"from_timestamp":start_ts,"to_block":number,"to_timestamp":end_ts,"actual_seconds":end_ts-start_ts,"end_observed_utc":utc(),"swap_topic_log_count":len(logs),"qualified_candidate_count":len(candidates),"coverage":"observed timestamp boundaries; archive/pruning completeness UNKNOWN"}
        tx_by_hash={}; rows=[]
        for txh in candidates[:max_candidates]:
            receipt=rpc.call("eth_getTransactionReceipt",[txh])
            if not isinstance(receipt,dict): raise RuntimeError(f"receipt UNKNOWN for {txh}")
            tx=rpc.call("eth_getTransactionByHash",[txh]); tx=tx if isinstance(tx,dict) else {}
            diag=analyze(tx,receipt)
            key=hashlib.sha256((chain+txh).encode()).hexdigest()[:16]
            path=out/f"{key}.json"
            if path.exists(): raise RuntimeError(f"refusing overwrite {path}")
            path.write_text(json.dumps({"tx":tx,"receipt":receipt,"closure":diag},indent=2)+"\n")
            tx_by_hash[txh]=tx
            rows.append({"tx_hash":txh,"block_number":receipt.get("blockNumber","UNKNOWN"),"transaction_index":receipt.get("transactionIndex","UNKNOWN"),"from_signer":tx.get("from","UNKNOWN"),"to":tx.get("to","UNKNOWN"),"status":receipt.get("status","UNKNOWN"),"value_raw":tx.get("value","UNKNOWN"),"swap_count":diag.get("swap_event_count","UNKNOWN"),"observed_token_cycle":diag.get("observed_token_cycle","UNKNOWN"),"closed_loop":"UNKNOWN","route":"UNKNOWN","net_profit":"UNKNOWN","bot_identity":"UNKNOWN","gas_fee_wei":diag.get("gas",{}).get("fee_wei","UNKNOWN"),"fee_total":"UNKNOWN","unknown_reasons":diag.get("unknown_reasons",[])})
        result["receipt_sample_count"]=len(rows)
        def concentration(field):
            counts={}
            for row in rows:
                x=row.get(field)
                if isinstance(x,str) and x.startswith("0x"): counts[x.lower()]=counts.get(x.lower(),0)+1
            n=sum(counts.values()); shares=[v/n for v in counts.values()] if n else []
            return {"denominator":n,"top1_share":max(shares) if shares else "UNKNOWN","hhi":sum(x*x for x in shares) if shares else "UNKNOWN","basis":"receipt sample address, not bot identity"}
        result["receipt_sample_address_metrics"]={"from_signer":concentration("from_signer"),"to":concentration("to")}
        fields=list(rows[0]) if rows else ["tx_hash","block_number","transaction_index","from_signer","to","status","value_raw","swap_count","observed_token_cycle","closed_loop","route","net_profit","bot_identity","gas_fee_wei","fee_total","unknown_reasons"]
        with (out/"transactions.jsonl").open("x") as f:
            for row in rows: f.write(json.dumps(row,ensure_ascii=False)+"\n")
        with (out/"transactions.csv").open("x",newline="") as f:
            w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); [w.writerow({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict)) else v for k,v in x.items()}) for x in rows]
        sampled=sorted(random.Random(f"G024AH:{chain}:{start}:{number}").sample(range(start,number+1),min(fee_blocks,number-start+1))) if candidates and number>=start else []
        targets={}
        for tx in tx_by_hash.values():
            to=tx.get("to")
            if isinstance(to,str): targets[to.lower()]=targets.get(to.lower(),0)+1
        top3=sorted(targets,key=lambda a:(-targets[a],a))[:3]; blocktx=[]
        for bn in sampled:
            b=rpc.call("eth_getBlockByNumber",[hex(bn),True],[bn,bn]); blocktx.extend(b.get("transactions",[]) if isinstance(b,dict) else [])
        fee_rows=[]; joined=unknown_status=0
        for tx in blocktx:
            to=tx.get("to")
            if not isinstance(to,str) or to.lower() not in top3: continue
            rec=rpc.call("eth_getTransactionReceipt",[tx["hash"]]); joined+=1; status=hx((rec or {}).get("status"))
            if status not in (0,1): unknown_status+=1
            if status==0:
                gas,price=hx(rec.get("gasUsed")),hx(rec.get("effectiveGasPrice"))
                fee_rows.append({"tx_hash":tx.get("hash"),"to":to.lower(),"block_number":hx(tx.get("blockNumber")),"execution_fee_wei":str(gas*price) if gas is not None and price is not None else "UNKNOWN","l1_fee":"UNKNOWN"})
        fee_sum=str(sum(int(x["execution_fee_wei"]) for x in fee_rows if x["execution_fee_wei"]!="UNKNOWN")) if fee_rows and all(x["execution_fee_wei"]!="UNKNOWN" for x in fee_rows) else ("0" if joined>0 and unknown_status==0 and not fee_rows else "UNKNOWN")
        result["same_to_failure_sample"]={"sampled_blocks":sampled,"sampled_block_count":len(sampled),"window_block_count":number-start+1,"coverage_fraction":len(sampled)/(number-start+1),"top3_to_from_candidate_receipts":top3,"sampled_top_to_fullblock_match_count":joined,"sampled_top_to_status_unknown_count":unknown_status,"sampled_top_to_status0_count":len(fee_rows),"sampled_top_to_status0_execution_fee_wei":fee_sum,"transactions":fee_rows,"unsampled_window_fees":"UNKNOWN","native_symbol_decimals":"UNKNOWN","USD":"UNKNOWN","sampling_bias":"deterministic block sample; only sampled blocks and candidate-receipt top-to addresses"}
        result["closure_summary"]={"closed_fixture":"NOT_TESTED","WETH_native":"NOT_VALIDATED","closed_loop":"UNKNOWN","route":"UNKNOWN","net_profit":"UNKNOWN","infrastructure_cost":"UNKNOWN","bot_count":"UNKNOWN","G015_tier":"UNKNOWN"}
    except Exception as e: result["errors"].append(f"{type(e).__name__}: {e}")
    result["ended_utc"]=utc(); result["requests_end_cumulative_chain"]=rpc.count
    result["requests_this_run_chain"]=rpc.count-result["requests_start_cumulative_chain"]
    result["requests_end_cumulative_task"]=sum(1 for p in (root/"ledger").glob("*.jsonl") for l in p.read_text().splitlines() if l.strip() and json.loads(l).get("state")=="pre")
    result["ledger_entries_cumulative_chain"]=len(rpc.ledger.read_text().splitlines()) if rpc.ledger.exists() else 0
    (out/"manifest.json").write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n")
    return result

def main():
    p=argparse.ArgumentParser(); p.add_argument("--data-dir",required=True,type=Path); p.add_argument("--chains",nargs="*",choices=CHAINS,default=list(CHAINS)); p.add_argument("--max-candidates",type=int,default=50); p.add_argument("--fee-blocks",type=int,default=20); a=p.parse_args()
    if not 0<=a.max_candidates<=50 or not 0<=a.fee_blocks<=20: p.error("sample limits exceed task bounds")
    a.data_dir.mkdir(parents=True,exist_ok=True); results=[]
    for chain in a.chains:
        if GLOBAL_HALT[0]: results.append({"chain":chain,"state":"NOT_RUN_GLOBAL_429_HALT"}); continue
        try: results.append(run_chain(chain,a.data_dir,a.max_candidates,a.fee_blocks))
        except Exception as e: results.append({"chain":chain,"state":"FAILED_BEFORE_MANIFEST","error":f"{type(e).__name__}: {e}"})
    dest=a.data_dir/"actualstdout"/f"run-{utc().replace(':','').replace('+00:00','Z')}.json"; dest.parent.mkdir(parents=True,exist_ok=True); dest.write_text(json.dumps(results,indent=2,ensure_ascii=False)+"\n")
    print(json.dumps(results,ensure_ascii=False))
if __name__=="__main__": main()
