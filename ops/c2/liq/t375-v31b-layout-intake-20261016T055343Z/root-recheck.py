import json,hashlib,time,sys,urllib.request
from pathlib import Path
sys.path.insert(0,"/data2/liq-m3-four-gates-20261016T003232Z")
import rpc_pacer
root=Path("/data2/liq-t375-root-layout-20261016T055343Z");root.mkdir()
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*a,**k): raise RuntimeError("REDIRECT_FORBIDDEN")
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
seq=0
def batch(calls):
 global seq
 req=[]
 for method,params in calls:
  seq+=1;req.append({"jsonrpc":"2.0","id":seq,"method":method,"params":params})
 assert len(req)<=16 and seq<=32
 b=json.dumps(req,separators=(",",":")).encode(); stem=str(req[0]["id"])
 (root/(stem+".request.json")).open("xb").write(b)
 rpc_pacer.claim("T375-layout-root")
 with opener.open(urllib.request.Request("http://127.0.0.1:8547",data=b,headers={"Content-Type":"application/json","User-Agent":"c2-liq-T375-readonly"}),timeout=20) as f: raw=f.read(1024*1024+1)
 assert len(raw)<=1024*1024
 (root/(stem+".response.json")).open("xb").write(raw)
 parsed=json.loads(raw); assert isinstance(parsed,list) and len(parsed)==len(req)
 by={x["id"]:x for x in parsed};assert len(by)==len(req) and set(by)=={x["id"] for x in req}
 return [by[x["id"]] for x in req]
health=batch([("eth_chainId",[]),("eth_syncing",[]),("eth_getBlockByNumber",["latest",False])]);assert health[0].get("result")=="0x1237" and health[1].get("result") is False and time.time()-int(health[2]["result"]["timestamp"],16)<=30
N=hex(89840430)
h1=batch([("eth_getBlockByNumber",[N,False])])[0]["result"]["hash"]
pools=[("V2","0x10B95A697ead1BeeB4e6eACf9ff0D6CdDC5000e8"),("V3","0x52e65B17fB6E5BA00Ed806f37Afcd2DaA50271Ca"),("V3","0x0759985D218520B758d257D17C8b1e8050adf42C"),("V3","0x090f2f033c16fE92e28f0204435590548AEDc3F0")]
rows=[]
for kind,p in pools:
 calls=[("eth_call",[{"to":p,"data":"0x0902f1ac" if kind=="V2" else "0x3850c7bd"},N]),("eth_getStorageAt",[p,"0x8" if kind=="V2" else "0x0",N])]
 if kind=="V3": calls += [("eth_call",[{"to":p,"data":"0x1a686502"},N]),("eth_getStorageAt",[p,"0x4",N])]
 res=batch(calls);assert all("result" in x and len(x["result"])>=66 for x in res)
 words=[int(res[0]["result"][2:][i:i+64],16) for i in range(0,len(res[0]["result"])-2,64)]
 s=int(res[1]["result"],16)
 if kind=="V2": a=words[:3];b=[s&((1<<112)-1),(s>>112)&((1<<112)-1),s>>224]
 else:
  tick=(s>>160)&((1<<24)-1);tick=tick-(1<<24) if tick&(1<<23) else tick
  a=[words[0],words[1]-(1<<256) if words[1]&(1<<255) else words[1],int(res[2]["result"],16)]
  b=[s&((1<<160)-1),tick,int(res[3]["result"],16)&((1<<128)-1)]
 rows.append({"pool":p,"kind":kind,"getter":a,"engine_formula":b,"equal":[x==y for x,y in zip(a,b)]})
h2=batch([("eth_getBlockByNumber",[N,False])])[0]["result"]["hash"];assert h1==h2
out={"node":"family-local-8547","pinned_N":89840430,"canonical_hash":h1,"rows":rows,"logical_rpc":seq,"read_only":True}
(root/"ROOT-RECHECK.json").open("x").write(json.dumps(out,indent=2))
manifest={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir() if p.is_file()};(root/"SHA.json").open("x").write(json.dumps(manifest,indent=2))
print(json.dumps({"root":str(root),"result":out,"manifest":manifest}))
