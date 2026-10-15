import json, os
from collections import Counter
from eth_abi import encode, decode
from eth_utils import keccak
import stage1

OUT=os.path.dirname(os.path.abspath(__file__))
PM=stage1.PM.lower()
SW=stage1.SW
V23={SW["V2"].lower(),SW["V3"].lower(),SW["V3P"].lower()}
V4=SW["V4"].lower()
V2SEL="0x022c0d9f"
V3SEL="0x128acb08"
V4SEL="0xf3cd914c"
KEYT="(address,address,uint24,int24,address)"
SWAP_TYPES={SW["V2"].lower():"V2",SW["V3"].lower():"V3",SW["V3P"].lower():"V3P"}

def L(x): return (x or "").lower()

def log_key(lg):
    topics=lg.get("topics") or []
    if not topics:return None
    t=L(topics[0]); addr=L(lg.get("address"))
    if t in V23:return ("V23",t,addr)
    if t==V4 and len(topics)>1:return ("V4",addr,L(topics[1]))
    return None

def log_desc(lg):
    k=log_key(lg)
    if not k:return None
    idx=int(lg.get("logIndex","0x0"),16)
    if k[0]=="V4":
        return {"venue":"V4","pm":k[1],"pool_id":k[2],"log_index":idx}
    return {"venue":SWAP_TYPES[k[1]],"event_topic":k[1],"pool":k[2],"log_index":idx}

def walk_all(frame,path=()):
    yield frame,path
    for i,ch in enumerate(frame.get("calls") or []):
        yield from walk_all(ch,path+(i,))

def failed_trace_matches(trace, winner_keys):
    matches=[]
    for frame,path in walk_all(trace or {}):
        to=L(frame.get("to")); inp=(frame.get("input") or "").lower()
        sel=inp[:10]
        if to and sel in (V2SEL,V3SEL):
            for k in winner_keys:
                exact=(k[1]==SW["V2"].lower() and sel==V2SEL) or (k[1] in (SW["V3"].lower(),SW["V3P"].lower()) and sel==V3SEL)
                if k[0]=="V23" and to==k[2] and exact:
                    matches.append({"kind":"failed_trace_attempt","venue":"V2" if sel==V2SEL else "V3_CALL",
                                    "event_topic":k[1],"pool":to,"trace_path":list(path),"selector":sel})
        if to==PM and sel==V4SEL:
            try:
                key,params,hookdata=decode([KEYT,"(bool,int256,uint160)","bytes"],bytes.fromhex(inp[10:]))
                pid="0x"+keccak(encode([KEYT],[key])).hex()
                if ("V4",PM,pid.lower()) in winner_keys:
                    matches.append({"kind":"failed_trace_attempt","venue":"V4","pm":PM,"pool_id":pid.lower(),
                                    "trace_path":list(path),"selector":sel})
            except Exception:
                continue
    return matches

class UF:
    def __init__(self): self.p={}
    def find(self,x):
        self.p.setdefault(x,x)
        if self.p[x]!=x:self.p[x]=self.find(self.p[x])
        return self.p[x]
    def union(self,a,b): self.p[self.find(a)]=self.find(b)

def build_entities(rows):
    uf=UF(); s3_by_tx={}
    for r in rows:
        tx=L(r.get("tx"))
        s3={L(x) for x in (r.get("S3") or []) if x and L(x)!="0x"}
        if not s3 and r.get("bot_entity"):s3.add(L(r["bot_entity"]))
        if not s3 and r.get("profit_addr"):s3.add(L(r["profit_addr"]))
        if tx and s3:
            s3_by_tx[tx]=s3
            first=sorted(s3)[0]
            uf.find(first)
            for a in s3:uf.union(first,a)
    return uf,s3_by_tx

def entity_labels(tx,frm,to,uf,s3_by_tx):
    labels=set()
    for a in (L(frm),L(to)):
        if a and a in uf.p:labels.add(uf.find(a))
    for a in s3_by_tx.get(L(tx),set()):
        if a in uf.p:labels.add(uf.find(a))
    return sorted(labels)

def run(client, exec_rows, all_rows):
    uf,s3_by_tx=build_entities(all_rows)
    rows=[]; gaps=[]
    for n,ev in enumerate(exec_rows,1):
        tx=L(ev["tx"]); N=int(ev["N"]); tag=hex(N)
        seqb,jb=client.call("eth_getBlockByNumber",[tag,True])
        blk=jb.get("result")
        if not blk or not isinstance(blk.get("transactions"),list):
            gaps.append({"tx":tx,"N":N,"gap":"BLOCK_MISSING","seq":seqb});continue
        seqr,jr=client.call("eth_getBlockReceipts",[tag])
        rlist=jr.get("result")
        if not isinstance(rlist,list):
            gaps.append({"tx":tx,"N":N,"gap":"RECEIPTS_MISSING","seq":seqr});continue
        receipts={L(x.get("transactionHash")):x for x in rlist}
        winner=receipts.get(tx)
        wtx=next((x for x in blk["transactions"] if L(x.get("hash"))==tx),None)
        if not winner or not wtx:
            gaps.append({"tx":tx,"N":N,"gap":"WINNER_RECEIPT_OR_TX_MISSING","seq_block":seqb,"seq_receipts":seqr});continue
        winner_logs=[log_desc(l) for l in winner.get("logs",[]) if log_key(l)]
        keys=set()
        for d in winner_logs:
            if d["venue"]=="V4":keys.add(("V4",d["pm"],d["pool_id"]))
            else:keys.add(("V23",d["event_topic"],d["pool"]))
        confirmed=[]; failed=[]; failed_unavailable=[]
        txs={L(t.get("hash")):t for t in blk["transactions"]}
        for h,rc in receipts.items():
            if h==tx or not rc:continue
            t=txs.get(h)
            if not t:continue
            status=rc.get("status")
            if status=="0x1":
                matched=[]
                for lg in rc.get("logs",[]):
                    k=log_key(lg)
                    if k and k in keys:
                        desc=log_desc(lg)
                        desc["matched_log_index"]=desc.pop("log_index")
                        matched.append(desc)
                if matched:
                    confirmed.append({"tx":h,"idx":int(t.get("transactionIndex","0x0"),16),
                                      "from":L(t.get("from")),"to":L(t.get("to")),
                                      "status":status,"match_type":"confirmed_exact_swap_log",
                                      "matched_logs":matched})
            elif status=="0x0":
                seqt,jt=client.call("debug_traceTransaction",[h,{"tracer":"callTracer","tracerConfig":{"withLog":True}}])
                tr=jt.get("result")
                if not tr:
                    failed_unavailable.append({"tx":h,"trace_seq":seqt,"error":jt.get("error",{}).get("message","missing trace")})
                    continue
                matches=failed_trace_matches(tr,keys)
                if matches:
                    failed.append({"tx":h,"idx":int(t.get("transactionIndex","0x0"),16),
                                   "from":L(t.get("from")),"to":L(t.get("to")),"status":status,
                                   "trace_seq":seqt,"match_type":"failed_trace_exact_pool_attempt",
                                   "matches":matches})
        senders={L(wtx.get("from"))}; tos={L(wtx.get("to")) if wtx.get("to") else ""}
        known_entities=set()
        winner_entities=entity_labels(tx,wtx.get("from"),wtx.get("to"),uf,s3_by_tx)
        known_entities.update(winner_entities)
        unknown_confirmed=[]
        for c in confirmed:
            if c["from"]:senders.add(c["from"])
            if c["to"]:tos.add(c["to"])
            ents=entity_labels(c["tx"],c.get("from"),c.get("to"),uf,s3_by_tx)
            if ents:known_entities.update(ents)
            else:unknown_confirmed.append(c["tx"])
        p_upper=(1.0/(len(known_entities)+1)) if known_entities else None
        rows.append({"tx":tx,"N":N,"utc_day":ev.get("utc_day"),"weight":ev.get("weight"),
                     "competitor_gross_usd":ev.get("usd_gross"),"winner_idx":int(wtx.get("transactionIndex","0x0"),16),
                     "winner_from":L(wtx.get("from")),"winner_to":L(wtx.get("to")),
                     "winner_s3_entities":winner_entities or None,"winner_pools":winner_logs,
                     "confirmed_competitors":confirmed,"failed_trace_matches":failed,
                     "failed_trace_unavailable":failed_unavailable,
                     "failed_transactions_seen":sum(1 for x in receipts.values() if x.get("status")=="0x0"),
                     "distinct_sender_count_confirmed_including_winner":len(senders),
                     "distinct_to_count_confirmed_including_winner":len(tos-{""}),
                     "s3_entity_count_confirmed_including_winner":len(known_entities) if known_entities else None,
                     "unknown_confirmed_entity_count":len(unknown_confirmed),
                     "k_excluding_winner_confirmed_lower_bound":max(0,len(known_entities)-1) if known_entities else None,
                     "equal_speed_prior_upper_bound_only":p_upper,
                     "equal_speed_prior_is_empirical":False,
                     "source_block_seq":seqb,"source_receipts_seq":seqr,
                     "trace_coverage":"INCOMPLETE" if failed_unavailable else "ALL_FAILED_TX_TRACED"})
        if n%25==0:
            with open(OUT+"/competition_progress.json","w") as f:
                json.dump({"completed_exec_rows":n,"total_exec_rows":len(exec_rows),"gaps":gaps},f,indent=2);f.flush();os.fsync(f.fileno())
    with open(OUT+"/competition_rows.jsonl","w",buffering=1) as f:
        for r in rows:f.write(json.dumps(r,default=str)+"\n")
        f.flush();os.fsync(f.fileno())
    summary={"rows":len(rows),"gaps":gaps,"confirmed_competitors":sum(len(x["confirmed_competitors"]) for x in rows),
             "failed_trace_matches":sum(len(x["failed_trace_matches"]) for x in rows),
             "failed_trace_unavailable":sum(len(x["failed_trace_unavailable"]) for x in rows),
             "method":"V23 exact eventTopic+poolAddress; V4 exact (PoolManager,PoolId); failed tx traced and selector/PoolKey decoded; sender/to and S3 entity counts separate",
             "equal_speed_prior":"1/(k+1) upper-bound under equal-speed scenario only; not an empirical win rate"}
    with open(OUT+"/competition_summary.json","w") as f:
        json.dump(summary,f,indent=2);f.flush();os.fsync(f.fileno())
    return rows,summary
