import json, time, urllib.request, collections, sys
URL="https://rpc.mainnet.chain.robinhood.com"
def rpc(m,p):
    time.sleep(2.5)
    r=urllib.request.Request(URL,data=json.dumps({"jsonrpc":"2.0","id":1,"method":m,"params":p}).encode(),headers={"Content-Type":"application/json","User-Agent":"rh-audit/1"})
    return json.loads(urllib.request.urlopen(r,timeout=30).read())
head=int(rpc("eth_blockNumber",[])["result"],16)
b0=rpc("eth_getBlockByNumber",[hex(head),False])["result"]; b1=rpc("eth_getBlockByNumber",[hex(head-86400),False])["result"]
dt=int(b0["timestamp"],16)-int(b1["timestamp"],16); print("head",head,"blocks/s over 86400 blocks:",86400/dt, "txs in head block", len(b0["transactions"]))
topics=collections.Counter(); emit=collections.defaultdict(set); nblocks=0; nlogs=0; txs=set()
W=3
for i in range(12):
    s=head-100-i*72000
    res=rpc("eth_getLogs",[{"fromBlock":hex(s),"toBlock":hex(s+W-1)}])
    if "result" not in res: print("err",res.get("error")); continue
    nblocks+=W
    for l in res["result"]:
        t=l["topics"][0] if l["topics"] else "none"; topics[t]+=1; emit[t].add(l["address"].lower()); nlogs+=1; txs.add(l["transactionHash"])
print("blocks",nblocks,"logs",nlogs,"txs_with_logs",len(txs))
for t,c in topics.most_common(40): print(t,c,"emitters",len(emit[t]))
json.dump({"head":head,"topics":topics.most_common(),"emitters":{k:sorted(v) for k,v in emit.items()}},open(sys.argv[1],"w"))
