import json, time, urllib.request, collections, sys
URL="https://rpc.mainnet.chain.robinhood.com"
import urllib.error
def rpc(m,p):
    for a in range(3):
        time.sleep(5)
        r=urllib.request.Request(URL,data=json.dumps({"jsonrpc":"2.0","id":1,"method":m,"params":p}).encode(),headers={"Content-Type":"application/json","User-Agent":"rh-audit/1"})
        try: return json.loads(urllib.request.urlopen(r,timeout=60).read())
        except urllib.error.HTTPError as e:
            ra=e.headers.get("Retry-After"); w=float(ra) if ra and ra.isdigit() else 30
            print("HTTP",e.code,"retry after",w,file=sys.stderr)
            if e.code!=429: sys.exit("non-429 HTTP error, abort: %s"%e.code)
            time.sleep(min(w,90))
    return {"error":"429x3"}
T={"V3":"0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67","V4":"0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",
"PCSV3":"0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83","V2":"0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822",
"SOLIDLY":"0xb3e2773606abfd36b5bd91394b3a54d1398336c65005baf7bf7a05efeffaf75b","ALGEBRA_I":"0x087f22af9b429eb1558f395356b51eef6c92b05dde10c8790d83f15b7e8d2d78",
"CURVEBUY":"0xec36bf571f136799e8dc0b0b8bea4b04d8bd3d43de838aab0d5fc21d4cbfc455","EXCHANGE":"0xa6fee24309b1d83d9ec7b9e4dbb73c6f882746efbfb26db7b7d9e9f2fb6dc95a",
"ROUTE_TRIAL":"0x12d17f84e6133abf305523c41f394084a62469cdaf0d5a850d24c514347464b9","SOLVER":"0x93485dcd31a905e3ffd7b012abe3438fa8fa77f98ddc9f50e879d3fa7ccdc324"}
R={v:k for k,v in T.items()}
head=int(rpc("eth_blockNumber",[])["result"],16)
W=int(sys.argv[2]); N=int(sys.argv[3])
cnt=collections.Counter(); pools=collections.defaultdict(set); txpools=collections.defaultdict(set); txkinds=collections.defaultdict(set); blocks=0; errs=[]
perpool=collections.Counter(); blockswaps=collections.Counter()
for i in range(N):
    s=head-50-i*(864000//N)
    res=rpc("eth_getLogs",[{"fromBlock":hex(s-W+1),"toBlock":hex(s),"topics":[list(T.values())]}])
    if "result" not in res: errs.append(res.get("error")); print("err",res.get("error"),file=sys.stderr); continue
    blocks+=W
    for l in res["result"]:
        k=R[l["topics"][0]]; cnt[k]+=1
        pid = l["topics"][1] if k=="V4" else l["address"].lower()
        if k in("V3","V4","PCSV3","V2","SOLIDLY","ALGEBRA_I"):
            pools[k].add(pid); perpool[(k,pid)]+=1; txpools[l["transactionHash"]].add(pid); blockswaps[int(l["blockNumber"],16)]+=1
        txkinds[l["transactionHash"]].add(k)
scale=864000/blocks if blocks else 0
out={"head":head,"window":W,"windows":N,"blocks_sampled":blocks,"errors":errs,"counts":cnt,"per_day_est":{k:round(v*scale) for k,v in cnt.items()},
"distinct_pools_seen":{k:len(v) for k,v in pools.items()},
"swap_txs":len(txpools),"multi_pool_swap_txs":sum(1 for v in txpools.values() if len(v)>=2),"multi_pool_3plus":sum(1 for v in txpools.values() if len(v)>=3),
"txs_with_route_trial_or_solver_and_swap":sum(1 for t,v in txkinds.items() if ({"ROUTE_TRIAL","SOLVER"}&v) and ({"V3","V4","PCSV3","V2","SOLIDLY"}&v)),
"blocks_with_swaps":len(blockswaps),
"top_pools":[(k,p,c) for (k,p),c in perpool.most_common(40)],
"pools":{k:sorted(v) for k,v in pools.items()}}
json.dump(out,open(sys.argv[1],"w"),indent=1,default=list)
print(json.dumps({k:out[k] for k in out if k not in("pools","top_pools")},default=list,indent=1))
for x in out["top_pools"][:25]: print(x)
