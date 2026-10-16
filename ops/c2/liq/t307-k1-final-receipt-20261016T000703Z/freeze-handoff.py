from pathlib import Path
import json,hashlib,datetime,base64
p=Path("/data2/liq-k1-collector-luna-xhigh-20261015T222814Z");stamp=datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ");out=Path("/data2")/("liq-k1-capture-final-"+stamp);out.mkdir()
st={};receipts={};tax={}
for n,key,d in [("STATE-INDEX.jsonl","item_key",st),("RECEIPTS-INDEX.jsonl","tx",receipts),("TOKEN-TAX-EVIDENCE.jsonl","context_key",tax)]:
 for l in (p/n).open():
  x=json.loads(l)
  if x.get(key) and not x.get("event"):d[x[key]]=x
errors=[]
for x in st.values():
 if not x.get("item_finalized"):
  errors.append({"tx":x["tx"],"N":x["N"],"state_block_N_minus_1":x["state_block_N_minus_1"],"incomplete_reasons":x.get("incomplete_reasons"),"pool_errors":[{"pool":v.get("pool"),"venue":v.get("venue"),"status":v.get("status"),"errors":v.get("errors")} for v in x.get("pool_states",[]) if v.get("errors")]})
files=["RPC-RAW.jsonl","RPC-LEDGER.jsonl","RPC-PROGRESS.jsonl","STATE-INDEX.jsonl","RECEIPTS-INDEX.jsonl","TOKEN-TAX-EVIDENCE.jsonl","HEALTH.jsonl","RUN-MANIFEST.jsonl","collector.exit.jsonl","collector-r2.py","run_collector-r2.sh"]
m={"schema":"k1-capture-final-handoff-v1","source_root":str(p),"raw_records":15806,"processed_state_items":len(st),"query_finalized":sum(bool(x.get("item_finalized")) for x in st.values()),"complete_pool_entries":sum(bool(v.get("complete")) for x in st.values() for v in x.get("pool_states",[])),"inputs_complete_for_M3":False,"freeze_utc":stamp,"policy":"root will not rerun collector; fixed raw handoff to existing S author for scope-aware reuse;tax contexts not global registration","files":[{"path":str(p/n),"bytes":(p/n).stat().st_size,"sha256":hashlib.sha256((p/n).read_bytes()).hexdigest()} for n in files],"remaining_query_gaps":errors}
(out/"HANDOFF-MANIFEST.json").write_text(json.dumps(m,ensure_ascii=False,indent=2)+"\n");(out/"STATE-LATEST.json").write_text(json.dumps(list(st.values()),ensure_ascii=False)+"\n");(out/"TAX-LATEST.json").write_text(json.dumps(list(tax.values()),ensure_ascii=False)+"\n");print(json.dumps({"freeze_root":str(out),"manifest_sha256":hashlib.sha256((out/"HANDOFF-MANIFEST.json").read_bytes()).hexdigest(),"manifest":m},ensure_ascii=False))
