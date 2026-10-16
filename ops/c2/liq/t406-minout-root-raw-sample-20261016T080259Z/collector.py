from pathlib import Path
import json,hashlib,urllib.request,datetime,time,sys,os
sys.path.insert(0,"/data2/liq-m3-four-gates-20261016T003232Z")
import rpc_pacer
out=Path('/data2/liq-minout-root-sample-20261016T080259Z');out.mkdir(mode=0o700)
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*a,**k):return None
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
records=[]
def rpc(method,params):
 rpc_pacer.claim("T406-root-3-sample")
 i=len(records)+1;payload={"jsonrpc":"2.0","id":i,"method":method,"params":params};req=json.dumps(payload,separators=(",",":")).encode();p=out/f"{i:03}-{method}-request.json";p.open("xb").write(req)
 start=time.monotonic_ns()
 request=urllib.request.Request("http://127.0.0.1:8547",data=req,headers={"Content-Type":"application/json"})
 with opener.open(request,timeout=20) as response:
  raw=response.read(16*1024*1024+1);status=response.status
 if len(raw)>16*1024*1024:raise RuntimeError("response cap")
 q=out/f"{i:03}-{method}-response.json";q.open("xb").write(raw);z=json.loads(raw)
 record={"method":method,"request":str(p),"response":str(q),"request_sha256":hashlib.sha256(req).hexdigest(),"response_sha256":hashlib.sha256(raw).hexdigest(),"bytes":len(raw),"status":status,"rtt_ms":(time.monotonic_ns()-start)/1e6,"utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),"id_match":z.get("id")==i}
 records.append(record);(out/"rpc-audit.jsonl").open("a").write(json.dumps(record)+"\n")
 if z.get("id")!=i or "error"in z:raise RuntimeError("RPC id/error")
 return z["result"]
chain=rpc("eth_chainId",[]);sync=rpc("eth_syncing",[]);head=rpc("eth_getBlockByNumber",["latest",False]);age=time.time()-int(head["timestamp"],16)
if chain!="0x1237" or sync is not False or age>30:raise RuntimeError("health paused; no diagnostic request")
audit=[json.loads(x)for x in Path("/data2/liq-minout-diagnostic-20261016T074529Z/rpc-audit-t399.jsonl").read_text().splitlines()]
selected={}
for x in audit:
 if x["method"]=="debug_traceCall":
  n=int(x["params"][1],16)
  if n in [89901027,89901083,89901213] and n not in selected:selected[n]=x
for n,x in selected.items():
 z=rpc(x["method"],x["params"])
 print(json.dumps({"block":n,"top_error":z.get("error"),"top_revert":z.get("revertReason"),"response_sha256":records[-1]["response_sha256"]}))
(out/"SUMMARY.json").open("x").write(json.dumps({"remote":str(out),"health_age":age,"logical_rpc":len(records),"selected_blocks":list(selected),"records":records},indent=2)+"\n")
print("ROOT_SAMPLE",out)
