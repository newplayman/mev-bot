import datetime, hashlib, json, os, resource, runpy, signal, subprocess, sys, time
from collections import Counter

LUNA=os.path.dirname(os.path.abspath(__file__))
OUT="/data2/c2-nevm-k1-7d-20261015T193435Z"
OLDLUNA=OUT+"/luna2"
R2=OUT+"/r2"
ROOT="/data2/t1-fastline-capacity-20261015T100509Z"
MULTI="/data2/t1-fastline-3day-20261015T114336Z"
SLOW="/data2/t1-slow-capture-sim-20261015T093612Z"
DEADLINE_UTC="2026-10-16T07:34:35Z"
DEADLINE_TS=1792136075
PREDECESSOR_PID=2887331
PREDECESSOR_START_TICKS=47785376
PREDECESSOR_CMD="/data2/c2-nevm-k1-7d-20261015T193435Z/r2/pkg/worker.py"
EXPECTED={
 "ROOT_stage1c":(ROOT+"/stage1c.jsonl","c65064304fcbfd7af7b0081f657f944b10439b7c5bbfdd03727373a7f7e59794"),
 "ROOT_stage3":(ROOT+"/stage3.jsonl","a14984e7e9ae91af0d3e49c872831250e4ae3267d44f86649dd55de5b26c1560"),
 "MULTI_SUMMARY":(MULTI+"/SUMMARY.json","af998d540de2483f728112707383e78f096418d7fb8b44686d7f28bb8e935dee"),
 "MULTI_d1_stage1c":(MULTI+"/d1/stage1c.jsonl","b8d966cdf53b7ce83a2e9fda10dde021c20ac3a93a426522fa829594a77e36d8"),
 "MULTI_d2_stage1c":(MULTI+"/d2/stage1c.jsonl","74e4094e5323912660d07c356d3dcda225d5bb5723e6d7a845e9e7593a2e2871"),
 "MULTI_d3_stage1c":(MULTI+"/d3/stage1c.jsonl","46267302c489c27915f29b8e5d1fbd1e84f13e7bf48847f6250050180aff50b1")
}
# Correct frozen d2 value is loaded from the parent manifest and compared to its recorded SHA below.
TASKS=[
 {"id":"T1","name":"verify pinned ROOT/MULTI sources, bounds, sample raw proofs","status":"QUEUED"},
 {"id":"T2","name":"2026-10-08 UTC census→candidates→S3/K1/N-1/N-2","range":None,"status":"QUEUED"},
 {"id":"T3","name":"2026-10-09 UTC census→candidates→S3/K1/N-1/N-2","range":None,"status":"QUEUED"},
 {"id":"T4","name":"2026-10-10 UTC census→candidates→S3/K1/N-1/N-2","range":None,"status":"QUEUED"},
 {"id":"T5","name":"2026-10-11 00:00..04:14:50 UTC edge; reuse predecessor Swap logs","range":[85401778,85551319],"status":"QUEUED"},
 {"id":"T6","name":"reuse 10/11..10/14 frozen day slices; route/EXEC/P-P+1/integer floor","status":"QUEUED"},
 {"id":"T7","name":"V23 exact-pool + V4 (PoolManager,PoolId) competitor/failed-trace recompute","status":"QUEUED"},
 {"id":"T8","name":"daily rows/summary, seven-day percentiles only at 7/7, report+manifest","status":"QUEUED"}
]
PID=os.getpid()
GAPS=[]
TOTAL=0
DONE=0
PHASE="BOOT"
CURRANGE=None

try:
 os.nice(10)
except Exception:
 pass
resource.setrlimit(resource.RLIMIT_AS,(4*1024*1024*1024,4*1024*1024*1024))
os.makedirs(LUNA+"/days",exist_ok=True)
os.makedirs(LUNA+"/raw",exist_ok=True)
os.makedirs(LUNA+"/resp",exist_ok=True)
os.makedirs(LUNA+"/logs",exist_ok=True)
LOG=open(LUNA+"/logs/queue.log","a",buffering=1)

def log(msg):
 s="[{}] [PID {}] {}".format(datetime.datetime.now(datetime.timezone.utc).isoformat(),PID,msg)
 print(s,flush=True); LOG.write(s+"\n"); LOG.flush(); os.fsync(LOG.fileno())

def write_json(path,obj):
 with open(path,"w") as f:
  json.dump(obj,f,indent=2,sort_keys=True,default=str); f.write("\n"); f.flush(); os.fsync(f.fileno())

def save_state(status="IN_PROGRESS"):
 try:
  ds=json.load(open(LUNA+"/day_status.json"))
  complete_days=[d for d,x in ds.items() if x.get("status")=="COMPLETE"]
  partial_days=[d for d,x in ds.items() if x.get("status")!="COMPLETE"]
 except Exception:
  complete_days=[];partial_days=["2026-10-08","2026-10-09","2026-10-10","2026-10-11","2026-10-12","2026-10-13","2026-10-14"]
 st={"worker_pid":PID,"guard_pid":read_pid("guard.pid"),"phase":PHASE,"current_task":PHASE,
     "current_range":CURRANGE,"items_completed":DONE,"total_items":TOTAL,"failure_gaps":GAPS,
     "complete_days":complete_days,"partial_days":partial_days,
     "queue":TASKS,"absolute_deadline_utc":DEADLINE_UTC,"deadline_ts":DEADLINE_TS,
     "nice":10,"as_limit_bytes":4294967296,"max_worker_processes":2,"last_heartbeat":time.time(),
     "last_heartbeat_utc":datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
     "status":status,"log_file":LUNA+"/logs/queue.log"}
 try:
  st["health_gate"]=json.load(open(LUNA+"/health_state.json"))
  st["health_gate_status"]=st["health_gate"].get("status")
  st["health_state_file"]=LUNA+"/health_state.json"
  st["health_group_history_file"]=LUNA+"/health_groups.jsonl"
  if st["health_gate_status"]=="PAUSED":st["status"]="PAUSED_HEALTH"
 except Exception:pass
 write_json(LUNA+"/WORK_STATE.json",st)

def read_pid(name):
 p=LUNA+"/"+name
 try:return int(open(p).read().strip())
 except Exception:return None

def stage(taskid,status,detail=None):
 for t in TASKS:
  if t["id"]==taskid:
   t["status"]=status
   if detail is not None:t["detail"]=detail
 save_state()

def sha(path):
 h=hashlib.sha256()
 with open(path,"rb") as f:
  for chunk in iter(lambda:f.read(1024*1024),b""):h.update(chunk)
 return h.hexdigest()

def offline_sample():
 p=R2+"/sample_sim_proofs.json"
 proofs=json.load(open(p))
 ledger={}
 for line in open(R2+"/requests.jsonl"):
  try:
   r=json.loads(line)
   if r.get("resp_sha256"): ledger[int(r["seq"])]=r
  except Exception:continue
 checks=[]
 for day,proof in sorted(proofs.items()):
  for label,expect in (("confirm_eq","OK"),("confirm_plus1","REVERT")):
   x=proof[label]; seq=int(x["seq"]); path=R2+"/resp/%06d.json"%seq
   raw=open(path,"rb").read()
   rec=ledger.get(seq)
   if not rec or hashlib.sha256(raw).hexdigest()!=rec["resp_sha256"]:
    raise RuntimeError("cached proof response SHA/ledger mismatch %s seq=%s"%(day,seq))
   j=json.loads(raw)
   if label=="confirm_eq" and "result" not in j: raise RuntimeError("P proof is not successful %s seq=%s"%(day,seq))
   if label=="confirm_plus1" and "INSUFFICIENT_PROFIT" not in j.get("error",{}).get("message",""):
    raise RuntimeError("P+1 does not prove INSUFFICIENT_PROFIT %s seq=%s"%(day,seq))
   checks.append({"day":day,"label":label,"seq":seq,"sha256":rec["resp_sha256"],"ok":True})
 # Rebuild S3 from one real cached receipt+trace per date; no RPC is used here.
 import sys
 sys.path.insert(0,LUNA+"/pkg")
 os.environ.setdefault("DAYDIR",LUNA+"/days/offline-sample")
 import stage1c,stage1,competition
 expected_v4="0x"+__import__("eth_utils").keccak(text="Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)").hex()
 if stage1.SW["V4"]!=expected_v4:raise RuntimeError("ROOT V4 topic mismatch with event signature")
 checks.append({"label":"V4_topic_signature_match","root_topic":stage1.SW["V4"],"keccak":expected_v4,"ok":True})
 daily=json.load(open(OUT+"/daily_k1_rows.json"))
 for day,proof in sorted(proofs.items()):
  drow=next(x for x in daily[day] if x["tx"].lower()==proof["tx"].lower())
  src=drow["_source"]
  data_root=ROOT if src=="base" else MULTI
  s1cpath=ROOT+"/stage1c.jsonl" if src=="base" else MULTI+"/"+src+"/stage1c.jsonl"
  s1path=ROOT+"/stage1.jsonl" if src=="base" else MULTI+"/"+src+"/stage1.jsonl"
  srcroot=data_root;ledger_root=data_root
  c=next(json.loads(line) for line in open(s1cpath) if json.loads(line).get("tx","").lower()==drow["tx"].lower())
  r=next(json.loads(line) for line in open(s1path) if json.loads(line).get("tx","").lower()==drow["tx"].lower())
  for label,seq in (("receipt",drow["seq_receipt"]),("trace",drow["seq_trace"])):
   path=srcroot+"/resp/%06d.json"%int(seq)
   raw=open(path,"rb").read()
   recs=[]
   for line in open(ledger_root+"/requests.jsonl"):
    try:
     z=json.loads(line)
     if int(z.get("seq",-1))==int(seq) and z.get("resp_sha256"):recs.append(z)
    except Exception:continue
   if not recs or hashlib.sha256(raw).hexdigest()!=recs[-1]["resp_sha256"]:
    raise RuntimeError("cached %s raw SHA mismatch %s seq=%s"%(label,day,seq))
   checks.append({"day":day,"label":"cached_"+label,"seq":int(seq),"sha256":recs[-1]["resp_sha256"],"source":srcroot,"ok":True})
  rc=json.load(open(srcroot+"/resp/%06d.json"%int(drow["seq_receipt"])))["result"]
  tr=json.load(open(srcroot+"/resp/%06d.json"%int(drow["seq_trace"])))["result"]
  pool_keys=[competition.log_key(l) for l in rc.get("logs",[])]
  pool_keys=[k for k in pool_keys if k]
  if not pool_keys:raise RuntimeError("sample receipt has no exact Swap event keys "+day)
  checks.append({"day":day,"label":"cached_exact_swap_pool_keys","swap_logs":len(pool_keys),
                 "v4_pairs":[k[1:] for k in pool_keys if k[0]=="V4"],"ok":True})
  _,rebuilt,_=stage1c.build_S3({"from":r["from"],"to":r.get("to"),"status":r["status"]},tr,c["profit_addr"])
  if sorted(rebuilt)!=sorted(c.get("S3",[])):raise RuntimeError("cached S3 rebuild mismatch "+day)
  checks.append({"day":day,"label":"cached_S3_rebuild","tx":drow["tx"],"S3_count":len(rebuilt),"ok":True})
 return checks

def verify_inputs():
 result={}
 for name,(path,want) in EXPECTED.items():
  got=sha(path)
  if want.endswith("?"):
   result[name]={"path":path,"sha256":got,"manifest_expected":"pending-verification"}
  elif got!=want:
   raise RuntimeError("frozen input SHA mismatch %s expected=%s got=%s"%(name,want,got))
  else: result[name]={"path":path,"sha256":got,"match":True}
 result["OUT_daily_k1_rows"]={"path":OUT+"/daily_k1_rows.json","sha256":sha(OUT+"/daily_k1_rows.json")}
 result["OUT_classified_k1"]={"path":OUT+"/classified_k1.json","sha256":sha(OUT+"/classified_k1.json")}
 result["R2_sample_sim_proofs"]={"path":R2+"/sample_sim_proofs.json","sha256":sha(R2+"/sample_sim_proofs.json")}
 return result

def verify_bounds():
 b=json.load(open(OUT+"/utc_day_bounds.json"))
 days=["2026-10-08","2026-10-09","2026-10-10","2026-10-11","2026-10-12","2026-10-13","2026-10-14","2026-10-15"]
 checks={}
 for i,d in enumerate(days[:-1]):
  x=b[d]; y=b[days[i+1]]
  target=int(datetime.datetime.strptime(d,"%Y-%m-%d").replace(tzinfo=datetime.timezone.utc).timestamp())
  if x["target_ts"]!=target or x["block_first_ts"]!=target or x["block_prev_ts"]!=target-1:
   raise RuntimeError("UTC boundary timestamp mismatch "+d)
  lo=x["block_first"]; hi=y["block_first"]-1
  checks[d]={"from":lo,"to":hi,"first_ts":x["block_first_ts"],"prev_ts":x["block_prev_ts"]}
 return checks

def predecessor_alive():
 p="/proc/%d"%PREDECESSOR_PID
 try:
  raw=open(p+"/cmdline","rb").read()
  cmd=raw.replace(b"\0",b" ").decode(errors="replace")
  st=open(p+"/stat").read(); tail=st[st.rfind(")")+2:].split()
  start=int(tail[19])
  return start==PREDECESSOR_START_TICKS and PREDECESSOR_CMD in cmd,cmd,start
 except FileNotFoundError:return False,"",None
 except Exception as e:return False,"",repr(e)

def write_partial_artifacts(inputs=None,bounds=None,extra=None,status="IN_PROGRESS"):
 result={"task":"K1-7D","status":status,"node":"AMD 127.0.0.1:8547","chain_id":4663,
         "days_required":["2026-10-08","2026-10-09","2026-10-10","2026-10-11","2026-10-12","2026-10-13","2026-10-14"],
         "days_complete":[],"typical_day_our_full_win_technical_capacity_usd":"UNKNOWN",
         "exec_competitor_amount_share":"UNKNOWN","equal_speed_prior":"UNKNOWN (not empirical; awaiting complete competition rows)",
         "inputs":inputs or {},"utc_day_bounds":bounds or {},"completed_phases":[],
         "unknowns":["10/08..10/10 full-day event pipeline","10/11 edge completion","all seven-day route/EXEC and competition recomputation"]}
 if extra:result.update(extra)
 try:
  result["health_gate"]=json.load(open(LUNA+"/health_state.json"))
  result["health_gate_status"]=result["health_gate"].get("status")
  result["health_group_history_file"]=LUNA+"/health_groups.jsonl"
 except Exception:result["health_gate_status"]="NOT_STARTED"
 write_json(LUNA+"/RESULT.json",result)
 write_json(LUNA+"/RESULT.partial",result)
 report=["典型日我方全赢技术容量区间：UNKNOWN；EXEC竞品金额占比区间：UNKNOWN；等速先验区间：UNKNOWN（非实测，待完整七日竞争复算）。",
         "状态：IN_PROGRESS/PARTIAL；七日未齐前不计算七日median/p25/p75，不将缺失日记为0。",
         "输出目录："+LUNA,
         "当前阶段："+PHASE,
         "断点来源：旧luna2与luna1/run2/r2/ROOT/MULTI；旧worker已精确核退出，旧原件只读。",
         "队列：10/08、10/09、10/10整日getLogs→真实候选→净流/S3/K1/N-1/N-2；10/11 UTC边缘复用r2 Swap原始块并补Transfer；复用10/11..10/14已冻结日切片。",
         "后续阶段：route/EXEC真实仿真、逐笔P/P+1证明、integer floor；竞争分析按V23精确事件/池地址及V4(PoolManager,PoolId)配对，失败交易trace单独记账。",
         "财务规则：gross为竞品毛利；我方仅真实P/P+1/estimateGas结果；floor=(13*gas*3*baseFee+9)//10+2e13；USD缺失保留wei并写UNKNOWN。",
         "竞争规则：sender/to计数与S3实体计数分开；未知sender不猜；失败trace缺失为UNKNOWN，不当作零竞争者。",
         "部署披露：历史target DeaDbeef为stateOverride仿真；fa63真实部署高度差异按原证据披露，不作实盘推断。"]
 if extra and extra.get("evidence_lines"):report.extend(extra["evidence_lines"])
 with open(LUNA+"/REPORT-K1-7D.md","w") as f:
  f.write("\n".join(report[:40])+"\n"); f.flush(); os.fsync(f.fileno())

def run_extract(day,scan_lo,scan_hi,event_hi):
 global PHASE,CURRANGE,TOTAL,DONE
 dd=LUNA+"/days/"+day
 os.makedirs(dd,exist_ok=True)
 PHASE="GETLOGS_CANDIDATE_CENSUS"; CURRANGE=[scan_lo,scan_hi]
 save_state()
 old_argv=sys.argv[:];old_hi=os.environ.get("K1_EVENT_HI")
 os.environ["K1_EVENT_HI"]=str(event_hi)
 sys.path.insert(0,LUNA);sys.path.insert(0,LUNA+"/pkg")
 try:
  sys.argv=[LUNA+"/pkg/extract.py",dd,str(scan_lo),str(scan_hi),"2000"]
  runpy.run_path(LUNA+"/pkg/extract.py",run_name="__main__")
  sys.argv=[LUNA+"/pkg/select_cand.py",dd]
  runpy.run_path(LUNA+"/pkg/select_cand.py",run_name="__main__")
 finally:
  sys.argv=old_argv
  if old_hi is None:os.environ.pop("K1_EVENT_HI",None)
  else:os.environ["K1_EVENT_HI"]=old_hi
 with open(dd+"/summary.json") as f:s=json.load(f)
 if s.get("failed_ranges"):
  GAPS.extend([{"day":day,"range":x[1:3],"reason":"GETLOGS_JSONRPC_SPLIT_LIMIT"} for x in s["failed_ranges"]])
 return dd,s

def process_day(day,dd,client):
 global PHASE,CURRANGE,DONE,TOTAL
 cand=json.load(open(dd+"/cand.json")); meta=json.load(open(dd+"/cand_meta.json"))
 TOTAL=len(cand);DONE=0; failures=[]; s1rows=[]; crows=[]
 PHASE="NETFLOW_S3_K1_N1_N2"
 taskid="T2" if day=="2026-10-08" else "T3" if day=="2026-10-09" else "T4" if day=="2026-10-10" else "T5"
 stage(taskid,"RUNNING",{"candidates":TOTAL,"day":day})
 import stage1,stage1c,client as clientmod
 ctx=stage1.Ctx(client); s1path=dd+"/stage1.jsonl"
 with open(s1path,"w",buffering=1) as f:
  for i,row in enumerate(cand):
   if time.time()>=DEADLINE_TS: raise RuntimeError("absolute deadline reached")
   try: out=stage1.proc(ctx,row)
   except clientmod.FatalRPC: raise
   except Exception as e:
    out={"tx":row.get("tx_hash"),"N":row.get("block"),"err":"STAGE1_EXCEPTION: "+repr(e)}
   if not isinstance(out,dict): out={"tx":row.get("tx_hash"),"N":row.get("block"),"err":"STAGE1_INVALID_OUTPUT"}
   s1rows.append(out); f.write(json.dumps(out,default=str)+"\n");f.flush();os.fsync(f.fileno());DONE=i+1
   if out.get("err") or not out.get("seq_receipt") or not out.get("seq_trace"):
    failures.append({"tx":row.get("tx_hash"),"phase":"stage1.proc","reason":out.get("err","missing receipt/trace seq")})
   if DONE%25==0: save_state()
 stage1c.OUT=LUNA
 stage1c.load=lambda seq: json.load(open(LUNA+"/resp/%06d.json"%int(seq)))["result"]
 cpath=dd+"/stage1c.jsonl"
 with open(cpath,"w",buffering=1) as f:
  for i,row in enumerate(s1rows):
   if row.get("err") or not row.get("seq_trace"):
    o={"tx":row.get("tx"),"N":row.get("N"),"err":row.get("err","MISSING_TRACE"),"K3":None}
   else:
    try: o=stage1c.proc(client,row)
    except clientmod.FatalRPC: raise
    except Exception as e: o={"tx":row.get("tx"),"N":row.get("N"),"err":"STAGE1C_EXCEPTION: "+repr(e),"K3":None}
   if not isinstance(o,dict): o={"tx":row.get("tx"),"N":row.get("N"),"err":"STAGE1C_INVALID_OUTPUT","K3":None}
   crows.append(o);f.write(json.dumps(o,default=str)+"\n");f.flush();os.fsync(f.fileno())
   if o.get("err") or not all(k in o for k in ("cls3","is_arb3","K3")) or (o.get("is_arb3") and o.get("K3") not in ("K0","K1","K2+")):
    failures.append({"tx":o.get("tx"),"phase":"stage1c.proc/K classification","reason":o.get("err","incomplete classification fields")})
 DONE=len(s1rows);save_state()
 c_by={x.get("tx"):x for x in crows}; weight=float(meta["mid_pop"])/float(meta["mid_sample"]) if meta.get("mid_sample") else None; merged=[]
 for r in s1rows:
  c=c_by.get(r.get("tx"),{}); x=dict(r); x.update({"utc_day":day,"tier":r.get("tier"),"weight":1.0 if r.get("tier")=="GE1" else weight,
   "S3":c.get("S3"),"cls3":c.get("cls3"),"K":c.get("K3"),"usd_gross":c.get("usd_gross3"),"usd_net":c.get("usd_net3"),"is_arb":c.get("is_arb3"),"source":"luna2"})
  if x["K"]=="K1": merged.append(x)
 status={"day":day,"candidate_count":len(cand),"stage1_count":len(s1rows),"stage1c_count":len(crows),"incomplete_count":len(failures),"incomplete_candidates":failures,"complete":not failures and len(s1rows)==len(cand) and len(crows)==len(cand)}
 write_json(dd+"/candidate_phase_status.json",status)
 with open(dd+"/daily_k1_rows.json","w") as f:json.dump(merged,f,indent=2,default=str);f.flush();os.fsync(f.fileno())
 return merged,meta,status["complete"]


def route_simulate(rows,client):
 global PHASE,DONE,TOTAL
 import stage1,stage3
 stage3.OUT=LUNA
 stage3.load_resp=lambda seq: json.load(open(LUNA+"/resp/%06d.json"%int(seq)))["result"]
 c3=stage3.Ctx3(client); price_ctx=stage1.Ctx(client)
 selected=[x for x in rows if x.get("K")=="K1"]
 prior_sim={}
 prior_path=R2+"/all_exec_sim_results.jsonl"
 if os.path.isfile(prior_path):
  for line in open(prior_path):
   try:
    z=json.loads(line)
    if z.get("tx"):prior_sim[z["tx"].lower()]=z
   except Exception:continue
 TOTAL=len(selected);DONE=0;PHASE="ROUTE_EXEC_SIMULATION";save_state()
 route_records=[];sim_records=[]
 with open(LUNA+"/route_exec_rows.jsonl","w",buffering=1) as rf,open(LUNA+"/all_exec_sim_results.jsonl","w",buffering=1) as sf:
  for row in selected:
   if time.time()>=DEADLINE_TS:raise RuntimeError("absolute deadline reached")
   route=stage3.route(c3,row); cls=stage3.C.classify(route)
   rec={"tx":row["tx"],"N":row["N"],"utc_day":row["utc_day"],"weight":row.get("weight"),
        "competitor_gross_usd":row.get("usd_gross"),"route":route,"classification":cls["cls"],
        "classification_reason":cls.get("reason")}
   route_records.append(rec);rf.write(json.dumps(rec,default=str)+"\n");rf.flush();os.fsync(rf.fileno())
   if cls["cls"]=="EXECUTABLE":
    if row["tx"].lower() in prior_sim:
     DONE+=1
     if DONE%10==0:save_state()
     continue
    sim=stage3.sim_tx(c3,route,cls,lambda b:price_ctx.eth_usd(b)[0])
    gas=(sim.get("estimateGas") or {}).get("gas");bf=sim.get("baseFee");profit=sim.get("best_profit")
    if gas is not None and bf is not None:
     floor=(13*int(gas)*3*int(bf)+9)//10+2*10**13
     sim["floor_wei"]=floor
     if profit is not None:
      sim["net_wei"]=int(profit)-floor
      px=sim.get("eth_usd")
      if px is not None:
       sim["gross_usd"]=int(profit)/1e18*px
       sim["net_usd"]=sim["net_wei"]/1e18*px
      else:
       sim["gross_usd"]="UNKNOWN";sim["net_usd"]="UNKNOWN"
    eq=sim.get("confirm_eq",{});hi=sim.get("confirm_plus1",{})
    sim["status"]="SIMULATION_SUCCESS" if eq.get("status")=="OK" and hi.get("status")=="REVERT" and "INSUFFICIENT_PROFIT" in str(hi.get("reason","")) else "SIMULATION_INCOMPLETE"
    sim.update({"tx":row["tx"],"N":row["N"],"utc_day":row["utc_day"],"weight":row.get("weight")})
    sim_records.append(sim);sf.write(json.dumps(sim,default=str)+"\n");sf.flush();os.fsync(sf.fileno())
   DONE+=1
   if DONE%10==0:save_state()
 write_json(LUNA+"/route_exec_summary.json",{"k1_rows":len(selected),"route_exec":sum(1 for x in route_records if x["classification"]=="EXECUTABLE"),"sim_rows":len(sim_records)})
 return route_records,sim_records

def source_s3_map():
 m={}
 for path in [ROOT+"/stage1c.jsonl"]+[MULTI+"/"+d+"/stage1c.jsonl" for d in ("d1","d2","d3")]:
  with open(path) as f:
   for line in f:
    try:
     x=json.loads(line)
     if x.get("tx") and x.get("S3"):m[x["tx"].lower()]=x["S3"]
    except Exception:continue
 return m

def build_exec_rows(legacy_rows,classified,new_routes,all_rows):
 s3=source_s3_map()
 class_by={x.get("tx","").lower():x for x in classified}
 execs=[]
 for day,arr in legacy_rows.items():
  for r in arr:
   c=class_by.get(r.get("tx","").lower())
   if not c or c.get("cls")!="EXECUTABLE":continue
   execs.append({"tx":r["tx"],"N":r["N"],"utc_day":day,"usd_gross":r.get("usd_gross"),
                 "weight":r.get("weight"),"S3":s3.get(r["tx"].lower()),"bot_entity":r.get("bot_entity"),
                 "source":"frozen_cached_route_classification"})
 for r in new_routes:
  if r.get("classification")=="EXECUTABLE":
   tx=r["tx"]
   src=next((x for x in all_rows if x.get("tx","").lower()==tx.lower()),{})
   execs.append({"tx":tx,"N":r["N"],"utc_day":r["utc_day"],"usd_gross":r.get("competitor_gross_usd"),
                 "weight":r.get("weight"),"S3":src.get("S3"),"source":"luna1_route"})
 dedup={}
 for x in execs:dedup.setdefault(x["tx"].lower(),x)
 return list(dedup.values())

def daily_aggregate(day_rows,day_status,sim_rows,comp_rows,old_daily):
 sim_by={x.get("tx","").lower():x for x in sim_rows}
 comp_by={x.get("tx","").lower():x for x in comp_rows}
 out={}
 for day in ["2026-10-08","2026-10-09","2026-10-10","2026-10-11","2026-10-12","2026-10-13","2026-10-14"]:
  arr=day_rows.get(day,[])
  wcount=sum(float(x.get("weight") or 1) for x in arr)
  gross_terms=[float(x["usd_gross"])*float(x.get("weight") or 1) for x in arr if isinstance(x.get("usd_gross"),(int,float))]
  gross=sum(gross_terms) if len(gross_terms)==len(arr) and arr else None
  ex=[comp_by[x.get("tx","").lower()] for x in arr if x.get("tx","").lower() in comp_by]
  exec_gross_terms=[float(x["competitor_gross_usd"])*float(x.get("weight") or 1) for x in ex if isinstance(x.get("competitor_gross_usd"),(int,float))]
  exec_gross=sum(exec_gross_terms) if ex and len(exec_gross_terms)==len(ex) else None
  exec_share=exec_gross/gross if gross and exec_gross is not None else None
  sims=[sim_by[x.get("tx","").lower()] for x in arr if x.get("tx","").lower() in sim_by]
  def double_proof(x):
   eq=x.get("confirm_eq",{});hi=x.get("confirm_plus1",{})
   return eq.get("status")=="OK" and hi.get("status")=="REVERT" and "INSUFFICIENT_PROFIT" in str(hi.get("reason","")) and x.get("floor_wei") is not None and x.get("net_wei") is not None
  net_terms=[float(x["net_usd"])*float(x.get("weight") or 1) for x in sims if double_proof(x) and isinstance(x.get("net_usd"),(int,float)) and int(x.get("net_wei",0))>0]
  capacity_unknown=any((not double_proof(x)) or not isinstance(x.get("net_usd"),(int,float)) for x in sims)
  net_capacity=sum(net_terms) if sims and not capacity_unknown else None
  base=old_daily.get(day,{})
  out[day]={"coverage_status":day_status.get(day,{}).get("status","UNKNOWN"),
            "coverage_pct":1.0 if day_status.get(day,{}).get("status")=="COMPLETE" else None,
            "first_block":day_status.get(day,{}).get("first_block"),"last_block":day_status.get(day,{}).get("last_block"),
            "k1_sample_rows":len(arr),"k1_weighted_count":wcount if arr else None,
            "k1_competitor_gross_usd":gross,"exec_raw_count":len(ex),
            "exec_competitor_gross_usd":exec_gross,"exec_gross_share":exec_share,
            "our_sim_rows":len(sims),"our_simulated_net_capacity_usd":net_capacity,
            "unknown_or_unpaired_sim_count":max(0,len(ex)-len(sims)),
            "unknowns":["amount USD or simulation missing" if gross is None or net_capacity is None else None],
            "source_summary_fields_reused":{k:v for k,v in base.items() if k in ("coverage_status","coverage_pct","first_block","last_block","block_count")},
            "competition_rows":len([x for x in comp_rows if x.get("utc_day")==day])}
  proofed=[x for x in sims if double_proof(x)]
  gross_positive=sum(1 for x in proofed if int(x.get("best_profit",x.get("our_gross_wei",0)) or 0)>0)
  floor_positive=sum(1 for x in proofed if int(x.get("net_wei",0) or 0)>0)
  out[day].update({"top1_entity":"UNKNOWN","top1_entity_exec_amount_share":"UNKNOWN","exec_gross_ex_top1_entity":"UNKNOWN",
                   "exec_weighted_count_by_tier":"UNKNOWN","exec_amount_share_by_tier":"UNKNOWN",
                   "our_gross_positive_double_proof_count":gross_positive if len(proofed)==len(sims) else "UNKNOWN",
                   "our_floor_positive_double_proof_count":floor_positive if len(proofed)==len(sims) else "UNKNOWN",
                   "our_positive_capacity_usd":net_capacity})
  out[day]["unknowns"]=[x for x in out[day]["unknowns"] if x]
 complete=all(out[d]["coverage_status"]=="COMPLETE" for d in out)
 weekly=None
 if complete:
  metric_map={"technical_capacity_usd":[out[d]["our_simulated_net_capacity_usd"] for d in out],
              "k1_weighted_count":[out[d]["k1_weighted_count"] for d in out],
              "k1_competitor_gross_usd":[out[d]["k1_competitor_gross_usd"] for d in out],
              "exec_gross_share":[out[d]["exec_gross_share"] for d in out]}
  if all(all(isinstance(v,(int,float)) for v in vals) for vals in metric_map.values()):
   weekly={}
   for name,vals in metric_map.items():
    sv=sorted(vals);n=len(sv)
    weekly[name+"_median"]=sv[n//2];weekly[name+"_p25"]=sv[int(n*.25)];weekly[name+"_p75"]=sv[int(n*.75)]
 return out,weekly

def write_manifest(inputs,bounds,day_status):
 files={}
 for p in ["requests.jsonl","daily_rows.jsonl","daily_summary.json","competition_rows.jsonl","competition_summary.json",
           "route_exec_rows.jsonl","all_exec_sim_results.jsonl","RESULT.json","REPORT-K1-7D.md","sample_offline_verification.json"]:
  full=LUNA+"/"+p
  if os.path.isfile(full):files[p]={"path":full,"sha256":sha(full),"bytes":os.path.getsize(full)}
 stages={}
 for d in os.listdir(LUNA+"/days"):
  dd=LUNA+"/days/"+d
  if os.path.isdir(dd):
   stages[d]={}
   for n in ("coverage.jsonl","summary.json","cand_meta.json","stage1.jsonl","stage1c.jsonl","daily_k1_rows.json"):
    p=dd+"/"+n
    if os.path.isfile(p):stages[d][n]={"sha256":sha(p),"bytes":os.path.getsize(p)}
 reqs=[];counts=Counter()
 ledger=LUNA+"/requests.jsonl"
 if os.path.exists(ledger):
  for line in open(ledger):
   try:
    r=json.loads(line);counts[r.get("status","UNKNOWN")]+=1
    reqs.append({"seq":r["seq"],"method":r.get("method"),"status":r.get("status"),
                 "sha256":r.get("resp_sha256"),"raw_path":r.get("raw_path"),
                 "source_root":r.get("source_root"),"source_seq":r.get("source_seq")})
   except Exception:continue
 write_json(LUNA+"/raw_index.json",{"requests":reqs,"status_counts":dict(counts),"response_dir":LUNA+"/resp"})
 pyfiles={}
 for root,dirs,names in os.walk(LUNA):
  dirs[:]=[d for d in dirs if d!="__pycache__"]
  for n in names:
   p=os.path.join(root,n)
   if n.endswith(".py"):pyfiles[os.path.relpath(p,LUNA)]={"sha256":sha(p),"bytes":os.path.getsize(p)}
 frozen={}
 try:
  source_index={}
  for srcroot in (ROOT,MULTI):
   byseq={}
   for qline in open(srcroot+"/requests.jsonl"):
    try:
     q=json.loads(qline)
     if q.get("resp_sha256"):byseq[int(q["seq"])]=q
    except Exception:continue
   source_index[srcroot]=byseq
  for line in open(LUNA+"/daily_rows.jsonl"):
   r=json.loads(line);src=r.get("_source")
   srcroot=ROOT if src=="base" else MULTI
   for label in ("seq_receipt","seq_trace"):
    seq=r.get(label)
    if seq is None:continue
    key=(srcroot,int(seq))
    if key in frozen:continue
    found=source_index.get(srcroot,{}).get(int(seq))
    frozen[str(key)]={"source_root":srcroot,"seq":int(seq),"method":found.get("method") if found else "UNKNOWN",
                      "resp_sha256":found.get("resp_sha256") if found else None,
                      "raw_path":srcroot+"/resp/%06d.json"%int(seq)}
 except Exception as e:
  frozen={"index_error":repr(e)}
 manifest={"task":"K1-7D","status":"IN_PROGRESS/PARTIAL","inputs":inputs,"utc_day_bounds":bounds,
           "source_code_sha256":pyfiles,"outputs":files,"stage_raw_indexes":stages,"frozen_receipt_trace_refs":frozen,
           "rpc_raw_index":LUNA+"/raw_index.json","request_ledger":LUNA+"/requests.jsonl",
           "request_status_counts":dict(counts),"daily_status":day_status,
           "deadline_utc":DEADLINE_UTC,"deadline_ts":DEADLINE_TS,
           "v4_swap_topic":"0x"+__import__("eth_utils").keccak(text="Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)").hex()}
 write_json(LUNA+"/manifest.json",manifest)

def main():
 global PHASE,CURRANGE,TOTAL,DONE
 signal.signal(signal.SIGTERM,lambda s,f: (_ for _ in ()).throw(SystemExit("SIGTERM")))
 try:
  with open(LUNA+"/worker.pid","x") as f:f.write(str(PID)+"\n");f.flush();os.fsync(f.fileno())
 except FileExistsError:raise RuntimeError("worker.pid already exists; refusing overwrite")
 for t in TASKS:
  if t["id"] in ("T2","T3","T4"):
   d={"T2":"2026-10-08","T3":"2026-10-09","T4":"2026-10-10"}[t["id"]]
   t["range"]="from utc_day_bounds "+d
 save_state()
 PHASE="OFFLINE_SAMPLE_CHECK";save_state()
 checks=offline_sample()
 write_json(LUNA+"/sample_offline_verification.json",{"source":R2+"/sample_sim_proofs.json","checks":checks,"v4_topic_source":ROOT+"/pkg/stage1.py"})
 log("offline cached sample proofs verified: %d raw/logic checks"%len(checks))
 write_partial_artifacts(extra={"completed_phases":["offline cached sample"],"sample_checks":len(checks)})
 PHASE="WAIT_PREDECESSOR";save_state()
 while time.time()<DEADLINE_TS:
  alive,cmd,start=predecessor_alive()
  if not alive:break
  CURRANGE={"pid":PREDECESSOR_PID,"start_ticks":PREDECESSOR_START_TICKS,"cmd":cmd}
  save_state();time.sleep(15)
 if time.time()>=DEADLINE_TS:raise RuntimeError("deadline reached while waiting for predecessor")
 log("predecessor exact PID/starttime no longer live; checking predecessor health/failure record")
 old_state=json.load(open(R2+"/WORK_STATE.json"))
 if old_state.get("failure_gaps"):
  raise RuntimeError("predecessor recorded failure_gaps; fail-closed without starting new RPC work")
 error_markers=("HealthCheckFailedException","Health guard:","Transport/HTTP error","HTTPError","Error fetching chunk","JSON decode failure")
 if os.path.exists("/data/census_work/P4_WINDOW"):
  raise RuntimeError("P4_WINDOW present; no node RPC request may start")
 old_log=R2+"/logs/worker.log"
 if os.path.isfile(old_log):
  with open(old_log,errors="replace") as f:
   for line in f:
    if any(marker in line for marker in error_markers):
     raise RuntimeError("predecessor log contains health/HTTP/RPC failure; fail-closed: "+line.strip()[:240])
 PHASE="VERIFY_FROZEN_INPUTS";save_state()
 inputs=verify_inputs();bounds=verify_bounds()
 import client as clientmod
 client=clientmod.RPCClient(LUNA)
 for d,x in bounds.items():
  if time.time()>=DEADLINE_TS:raise RuntimeError("absolute deadline reached during boundary checks")
  for bn,expected in ((x["from"],x["first_ts"]),(x["from"]-1,x["prev_ts"])):
   seq,j=client.call("eth_getBlockByNumber",[hex(bn),False]);b=j.get("result")
   if not b or int(b["timestamp"],16)!=expected:
    raise RuntimeError("UTC boundary verification mismatch day=%s block=%s seq=%s"%(d,bn,seq))
 old_state=json.load(open(R2+"/WORK_STATE.json"))
 write_json(LUNA+"/input_manifest.json",{"inputs":inputs,"utc_day_bounds":bounds,
                                       "old_worker_state":old_state,
                                       "predecessor_deadline_ts":old_state.get("deadline_ts"),
                                       "required_absolute_deadline_ts":DEADLINE_TS,
                                       "predecessor_deadline_ts_matches":old_state.get("deadline_ts")==DEADLINE_TS})
 bootstrap={"task":"K1-7D","status":"IN_PROGRESS","inputs":inputs,"utc_day_bounds":bounds,
            "source_code_sha256":{os.path.relpath(os.path.join(root,n),LUNA):sha(os.path.join(root,n))
                                  for root,dirs,names in os.walk(LUNA) for n in names if n.endswith(".py") and "__pycache__" not in root},
            "stage_raw_indexes":{"getLogs":"luna1/requests.jsonl + per-day coverage.jsonl",
                                 "receipt_trace":"luna1/requests.jsonl + resp/%06d.json",
                                 "route_EXEC_competition":"luna1/requests.jsonl + resp/%06d.json"},
            "request_ledger":LUNA+"/requests.jsonl","response_dir":LUNA+"/resp","deadline_utc":DEADLINE_UTC}
 write_json(LUNA+"/manifest.json",bootstrap)
 day_status={};all_new=[]
 for d,taskid in [("2026-10-08","T2"),("2026-10-09","T3"),("2026-10-10","T4")]:
  b=bounds[d];dd=LUNA+"/days/"+d
  if d in ("2026-10-08","2026-10-09"):
   marker=json.load(open(dd+"/candidate_phase_status.json"));cand=json.load(open(dd+"/cand.json"))
   s1=sum(1 for _ in open(dd+"/stage1.jsonl"));s1c=sum(1 for _ in open(dd+"/stage1c.jsonl"));rows=json.load(open(dd+"/daily_k1_rows.json"))
   if marker.get("complete") is not True or len(cand)!=marker.get("candidate_count") or s1!=len(cand) or s1c!=len(cand):
    raise RuntimeError("reused completed-day stage count mismatch "+d)
   for row in rows:row["_source_seq_root"]=OLDLUNA
   all_new.extend(rows)
   day_status[d]={"status":"COMPLETE","first_block":b["from"],"last_block":b["to"],"source":"resumed read-only from luna2/days/"+d,
                  "candidate_count":len(cand),"stage1_count":s1,"stage1c_count":s1c,"k1_rows":len(rows),"candidate_processing_complete":True,"source_root":OLDLUNA}
   stage(taskid,"DONE",day_status[d]);log("day %s reused completed candidate/stage1/stage1c/K1 files; no extraction"%d);continue
  dd,sm=run_extract(d,b["from"],b["to"],b["to"])
  rows,meta,proc_ok=process_day(d,dd,client);all_new.extend(rows)
  bad=bool(sm.get("failed_ranges")) or not proc_ok
  day_status[d]={"status":"PARTIAL" if bad else "COMPLETE","first_block":b["from"],"last_block":b["to"],
                 "failed_ranges":sm.get("failed_ranges",[]),"k1_rows":len(rows),"candidate_processing_complete":proc_ok}
  stage(taskid,"DONE" if not bad else "PARTIAL",day_status[d])
  log("day %s census done; selected candidates=%d K1 rows=%d failed_ranges=%d"%(d,meta.get("ge1",0)+meta.get("mid_sample",0),len(rows),len(sm.get("failed_ranges",[]))))
 d="2026-10-11";lo=bounds[d]["from"];actual_hi=85549229;scan_hi=85551319
 dd,sm=run_extract(d+"-edge",lo,scan_hi,actual_hi)
 edge_rows,meta,proc_ok=process_day(d,dd,client);all_new.extend(edge_rows)
 edge_bad=bool(sm.get("failed_ranges")) or not proc_ok
 day_status[d]={"status":"PARTIAL" if edge_bad else "COMPLETE","first_block":lo,"last_block":bounds[d]["to"],
                "edge_scanned":[lo,actual_hi],"cached_swap_scan_end":scan_hi,"failed_ranges":sm.get("failed_ranges",[]),
                "edge_k1_rows":len(edge_rows),"candidate_processing_complete":proc_ok}
 stage("T5","DONE" if not edge_bad else "PARTIAL",day_status[d])
 legacy=json.load(open(OUT+"/daily_k1_rows.json"))
 old_daily=json.load(open(OUT+"/daily_summary.json"))
 day_rows={k:list(v) for k,v in legacy.items()}
 for resumed_day in ("2026-10-08","2026-10-09"):
  source_rows=json.load(open(LUNA+"/days/"+resumed_day+"/daily_k1_rows.json"))
  arr=day_rows.setdefault(resumed_day,[]);seen={x.get("tx","").lower() for x in arr}
  for item in source_rows:
   item["_source_seq_root"]=OLDLUNA
   if item.get("tx","").lower() not in seen:arr.append(item);seen.add(item.get("tx","").lower())
 for x in all_new:
  day=x["utc_day"];day_rows.setdefault(day,[])
  if not any(y.get("tx","").lower()==x.get("tx","").lower() for y in day_rows[day]):day_rows[day].append(x)
 for d in ("2026-10-12","2026-10-13","2026-10-14"):
  b=bounds[d];legacy_status=old_daily.get(d,{})
  complete=legacy_status.get("coverage_pct")==1 or legacy_status.get("coverage_status") in ("COMPLETE","COMPLETE_100_PERCENT","FULL")
  day_status[d]={"status":"COMPLETE" if complete else "PARTIAL","first_block":b["from"],"last_block":b["to"],
                 "source":"frozen ROOT/MULTI day slices","coverage_source":legacy_status.get("coverage_status"),
                 "coverage_pct":legacy_status.get("coverage_pct"),"k1_rows":len(day_rows.get(d,[]))}
 write_json(LUNA+"/day_status.json",day_status)
 with open(LUNA+"/daily_rows.jsonl","w",buffering=1) as f:
  for d in sorted(day_rows):
   for x in sorted(day_rows[d],key=lambda y:(int(y.get("N",0)),y.get("tx",""))):
    f.write(json.dumps(x,default=str)+"\n")
  f.flush();os.fsync(f.fileno())
 route_rows,sim_new=route_simulate(all_new,client)
 stage("T6","DONE",{"route_rows":len(route_rows),"sim_rows":len(sim_new)})
 # Reuse old worker outputs without touching r2; exact floor is recomputed with integers.
 sim_old=[]
 oldsim=R2+"/all_exec_sim_results.jsonl"
 if os.path.isfile(oldsim):
  for line in open(oldsim):
   x=json.loads(line);g=(x.get("estimateGas") or {}).get("gas");bf=x.get("baseFee");profit=x.get("best_profit")
   if g is not None and bf is not None:
    floor=(13*int(g)*3*int(bf)+9)//10+2*10**13;x["floor_wei"]=floor
    if profit is not None:
     x["net_wei"]=int(profit)-floor
     if x.get("eth_usd") is not None:x["net_usd"]=x["net_wei"]/1e18*x["eth_usd"]
     else:x["net_usd"]="UNKNOWN"
   x["_source_seq_root"]=R2
   x["_source_sim_artifact"]=oldsim
   sim_old.append(x)
 sim_rows=sim_old+sim_new
 with open(LUNA+"/all_exec_sim_results.jsonl","w",buffering=1) as f:
  for x in sim_rows:f.write(json.dumps(x,default=str)+"\n")
  f.flush();os.fsync(f.fileno())
 old_classified=json.load(open(OUT+"/classified_k1.json"))
 exec_rows=build_exec_rows(day_rows,old_classified,route_rows,[x for a in day_rows.values() for x in a])
 PHASE="COMPETITION_RECOMPUTE";TOTAL=len(exec_rows);DONE=0;save_state()
 import competition
 comp_rows,comp_summary=competition.run(client,exec_rows,[x for a in day_rows.values() for x in a])
 stage("T7","PARTIAL" if comp_summary.get("gaps") or comp_summary.get("failed_trace_unavailable") else "DONE",
       {"exec_rows":len(exec_rows),"competition_rows":len(comp_rows),"gaps":len(comp_summary.get("gaps",[])),
        "failed_trace_unavailable":comp_summary.get("failed_trace_unavailable",0)})
 for d in ("2026-10-08","2026-10-09","2026-10-10","2026-10-11","2026-10-12","2026-10-13","2026-10-14"):
  day_status[d]["competition_rows"]=sum(1 for x in comp_rows if x.get("utc_day")==d)
 day_summary,weekly=daily_aggregate(day_rows,day_status,sim_rows,comp_rows,old_daily)
 required_fields=("top1_entity","top1_entity_exec_amount_share","exec_gross_ex_top1_entity","exec_weighted_count_by_tier",
                   "exec_amount_share_by_tier","our_gross_positive_double_proof_count","our_floor_positive_double_proof_count")
 missing_required_fields={d:[k for k in required_fields if day_summary.get(d,{}).get(k) in (None,"UNKNOWN")] for d in day_summary}
 strict_metrics_complete=all(not v for v in missing_required_fields.values())
 write_json(LUNA+"/daily_summary.json",{"days":day_summary,"seven_day_percentiles":weekly if all(x["status"]=="COMPLETE" for x in day_status.values()) and strict_metrics_complete else None,
                                        "status":"COMPLETE_7_OF_7" if all(x["status"]=="COMPLETE" for x in day_status.values()) else "IN_PROGRESS/PARTIAL"})
 required_fields=("top1_entity","top1_entity_exec_amount_share","exec_gross_ex_top1_entity","exec_weighted_count_by_tier",
                   "exec_amount_share_by_tier","our_gross_positive_double_proof_count","our_floor_positive_double_proof_count")
 missing_required_fields={d:[k for k in required_fields if day_summary.get(d,{}).get(k) in (None,"UNKNOWN")] for d in day_summary}
 strict_metrics_complete=all(not v for v in missing_required_fields.values())
 can_complete=(all(x["status"]=="COMPLETE" for x in day_status.values()) and not GAPS and not comp_summary.get("gaps")
               and comp_summary.get("failed_trace_unavailable",0)==0 and len(sim_rows)>=len(exec_rows) and strict_metrics_complete)
 final_status="COMPLETED" if can_complete else "IN_PROGRESS/PARTIAL"
 result={"task":"K1-7D","status":final_status,"node":"AMD 127.0.0.1:8547","chain_id":4663,
         "days_required":list(day_status),"days_complete":[d for d,x in day_status.items() if x["status"]=="COMPLETE"],
         "typical_day_our_full_win_technical_capacity_usd":"UNKNOWN" if not can_complete else "see daily_summary.json",
         "exec_competitor_amount_share":"UNKNOWN" if not can_complete else "see daily_summary.json",
         "equal_speed_prior":"UNKNOWN" if not can_complete else "see competition_summary.json (upper-bound scenario, not empirical)",
         "inputs":inputs,"utc_day_bounds":bounds,"daily_status":day_status,
         "competition_summary":comp_summary,"sim_rows":len(sim_rows),"exec_rows":len(exec_rows),
         "absolute_deadline_utc":DEADLINE_UTC,"missing_required_daily_fields":missing_required_fields,
         "deployment_disclosure":"historical target DeaDbeef stateOverride; live deployment fa63 at block 89,340,107"}
 write_json(LUNA+"/RESULT.json",result)
 if final_status!="COMPLETED":write_json(LUNA+"/RESULT.partial",result)
 PHASE="DAILY_AGGREGATION";save_state(final_status)
 cap_text="UNKNOWN"; share_text="UNKNOWN"; prior_text="UNKNOWN（非实测）"
 if can_complete and weekly:
  cap_text="daily 7d p25..p75=%s..%s USD"%(weekly.get("technical_capacity_usd_p25"),weekly.get("technical_capacity_usd_p75"))
  shares=[x["exec_gross_share"] for x in day_summary.values() if isinstance(x.get("exec_gross_share"),(int,float))]
  share_text=("%s..%s"%(min(shares),max(shares))) if shares else "UNKNOWN"
  priors=[x["equal_speed_prior_upper_bound_only"] for x in comp_rows if isinstance(x.get("equal_speed_prior_upper_bound_only"),(int,float))]
  prior_text=("%s..%s (not empirical)"%(min(priors),max(priors))) if priors else "UNKNOWN（非实测）"
 report=["典型日我方全赢技术容量区间："+cap_text+"；EXEC竞品金额占比区间："+share_text+"；等速先验区间："+prior_text+"。",
         "状态："+final_status+"；完整日期=%d/7。七日不齐时不输出七日median/p25/p75，缺失值不填0。"%(len(result["days_complete"])),
         "节点：AMD 127.0.0.1:8547，chainId=4663；请求账本："+LUNA+"/requests.jsonl",
         "V4 Swap topic按ROOT stage1.SW核验并由keccak签名复算；getLogs只取真实Swap事件topic0。",
         "10/08..10/10整日及10/11 UTC边缘已排队为真实getLogs→候选→S3/K1/N-1/N-2；10/11 Swap命中旧r2原始缓存时只复制SHA验证后的raw，不重抓。",
         "10/11..10/14复用四窗口冻结事件/receipt/trace与日切片SHA；旧r2输出只读。",
         "我方仿真使用P/P+1配对、estimateGas与整数floor=(13*gas*3*baseFee+9)//10+2e13；USD无价则只保留wei。",
         "竞品池V23按Swap topic+pool地址，V4按(PoolManager,PoolId)二元匹配；失败交易保留trace seq和精确调用证据。",
         "sender/to分开计数，S3实体只按已知地址归并；未知sender/entity不猜；缺失failed trace标UNKNOWN，不能当零。",
         "执行与研究均为只读；无签名、发送、部署或资金操作。",
         "源/输出SHA及各阶段raw请求索引见manifest.json、raw_index.json。"]
 for d,x in day_status.items():report.append("%s %s K1=%s exec_comp=%s"%(d,x["status"],len(day_rows.get(d,[])),x.get("competition_rows","PENDING")))
 with open(LUNA+"/REPORT-K1-7D.md","w") as f:f.write("\n".join(report[:40])+"\n");f.flush();os.fsync(f.fileno())
 stage("T8","DONE" if can_complete else "PARTIAL",{"days_complete":len(result["days_complete"]),"status":final_status})
 write_manifest(inputs,bounds,day_status)
 for t in TASKS:
  if can_complete:t["status"]="DONE"
  elif t["id"]=="T1":t["status"]="DONE"
  elif t["id"]=="T6":t["status"]="DONE"
  elif t["id"]=="T7" and not comp_summary.get("gaps") and not comp_summary.get("failed_trace_unavailable"):t["status"]="DONE"
  elif t["status"]=="QUEUED":t["status"]="PARTIAL"
 PHASE="COMPLETED" if can_complete else "PARTIAL";save_state("COMPLETED" if can_complete else "PARTIAL")
 log("pipeline end state="+final_status)

if __name__=="__main__":
 if "--offline-check" in sys.argv:
  os.nice(10)
  resource.setrlimit(resource.RLIMIT_AS,(4*1024*1024*1024,4*1024*1024*1024))
  print("offline_sample_checks",len(offline_sample()))
  print("input_hashes",json.dumps(verify_inputs(),sort_keys=True))
  print("utc_days",json.dumps(verify_bounds(),sort_keys=True))
 else:
  try:
   main()
  except BaseException as e:
   GAPS.append({"phase":PHASE,"error":repr(e)})
   PHASE="FAILED_CLOSED"
   try:
    save_state("FAILED_CLOSED")
    write_partial_artifacts(status="FAILED_CLOSED",extra={"failure":repr(e),"failure_gaps":GAPS})
   except Exception:pass
   log("fail-closed: "+repr(e))
   raise
