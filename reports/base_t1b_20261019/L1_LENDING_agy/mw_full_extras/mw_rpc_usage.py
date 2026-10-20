import json, collections
tot=0; byep=collections.defaultdict(lambda: collections.Counter()); meth=collections.Counter(); notes=collections.Counter()
first=last=None
for l in open("rpc_log_mw.jsonl"):
    r=json.loads(l); tot+=1
    ep=r["endpoint"]; st=r["status"]
    c=byep[ep]; c["total"]+=1
    note=r.get("note","")
    if st==200 and not note: c["ok"]+=1
    elif st==200: c["http200_rpc_error"]+=1; notes[(ep,note.split(" ")[0])]+=1
    elif st==429: c["http429"]+=1
    elif st>=500: c["http5xx"]+=1
    elif st==0: c["conn_err_timeout"]+=1
    else: c[f"http{st}"]+=1
    meth[r["method"]]+=1
    first=first or r["ts"]; last=r["ts"]
print("总请求(日志行数)",tot,"首",first,"末",last)
for ep,c in byep.items():
    print(ep,dict(c),"成功率 %.1f%%"%(100*c["ok"]/c["total"]))
print("方法:",dict(meth))
print("200 但 RPC 层错误:",dict(notes))
