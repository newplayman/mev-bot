from pathlib import Path
import json,base64,hashlib,collections
p=Path("/data2/liq-k1-collector-luna-xhigh-20261015T222814Z");s={"records":0,"new_records":0,"response_bytes":0,"request_sha_bad":0,"response_sha_bad":0,"id_bad":0,"rpc_errors":0,"partial":0,"methods":{},"response_b64_missing":0};bykey={};prefix=hashlib.sha256();ids=[];newm=collections.Counter()
for line in (p/"RPC-RAW.jsonl").open("rb"):
 r=json.loads(line);s["records"]+=1
 if s["records"]<=14385:prefix.update(line)
 else:s["new_records"]+=1;newm[r["method"]]+=1
 req=base64.b64decode(r["request_b64"]);rb=base64.b64decode(r["response_b64"] or "");s["response_b64_missing"]+=r["response_b64"] is None;s["response_bytes"]+=len(rb);s["request_sha_bad"]+=hashlib.sha256(req).hexdigest()!=r["request_sha256"];s["response_sha_bad"]+=hashlib.sha256(rb).hexdigest()!=r["response_sha256"];s["partial"]+=not r["response_complete"];ids.append(r["req_id"])
 try:q=json.loads(req);v=json.loads(rb);s["id_bad"]+=v.get("id")!=q.get("id");s["rpc_errors"]+=bool(v.get("error"))
 except Exception:s.setdefault("parse_bad",0);s["parse_bad"]+=1
 bykey[r["request_key"]]=r;s["methods"][r["method"]]=s["methods"].get(r["method"],0)+1
s["prefix14385_sha256"]=prefix.hexdigest();s["new_method_counts"]=dict(newm);s["id_unique"]=len(set(ids))==len(ids);s["id_range"]=[min(ids),max(ids)]
st={}
for l in (p/"STATE-INDEX.jsonl").open():
 r=json.loads(l);st[r["item_key"]]=r
s["state_latest_n"]=len(st);s["query_finalized"]=sum(r.get("item_finalized",False) for r in st.values());s["complete_pool_n"]=sum(bool(x.get("complete")) for r in st.values() for x in r.get("pool_states",[]));s["pool_entries"]=sum(len(r.get("pool_states",[])) for r in st.values())
tax={}
for l in (p/"TOKEN-TAX-EVIDENCE.jsonl").open():
 r=json.loads(l);tax[r.get("context_key")]=r
bound=[x for x in tax.values() if x.get("direction_sequence_bound") is True];s["latest_tax_context_n"]=len(tax);s["bound_context_n"]=len(bound);s["bound_statuses"]=dict(collections.Counter(x.get("tax_status") for x in bound));s["unbound_latest_n"]=sum(x.get("direction_sequence_bound") is not True for x in tax.values())
samples=[]
for status in ["ZERO_TAX_PROVEN_FOR_CONTEXT","TAXED_OBSERVED_FOR_CONTEXT","UNKNOWN"]:
 x=next((x for x in bound if x.get("tax_status")==status and x.get("simulation_rpc",{}).get("request_key") and bykey.get(x["simulation_rpc"]["request_key"],{}).get("req_id",0)>14385),None)
 if x:
  raw=bykey[x["simulation_rpc"]["request_key"]];samples.append({"context":x,"request":json.loads(base64.b64decode(raw["request_b64"])),"response":json.loads(base64.b64decode(raw["response_b64"])),"response_sha256":raw["response_sha256"]})
s["tax_samples"]=samples;s["last_manifest"]=json.loads((p/"RUN-MANIFEST.jsonl").read_text().splitlines()[-1]);s["last_exit"]=json.loads((p/"collector.exit.jsonl").read_text().splitlines()[-1]);s["file_sha256"]={n:hashlib.sha256((p/n).read_bytes()).hexdigest() for n in ["RPC-RAW.jsonl","RPC-LEDGER.jsonl","RPC-PROGRESS.jsonl","STATE-INDEX.jsonl","HEALTH.jsonl","TOKEN-TAX-EVIDENCE.jsonl","collector-r2.py","run_collector-r2.sh"]};s["health_new"]= [json.loads(l) for l in (p/"HEALTH.jsonl").read_text().splitlines()[53:]]
print(json.dumps(s))
