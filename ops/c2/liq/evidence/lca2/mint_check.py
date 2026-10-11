import json, urllib.request, sys
RPC="http://127.0.0.1:8547"; T=json.load(open(sys.argv[1])); LO,HI=int(sys.argv[2]),int(sys.argv[3])
TR="0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"; Z="0x"+"0"*64
def rpc(m,p):
    q=urllib.request.Request(RPC,json.dumps({"jsonrpc":"2.0","id":1,"method":m,"params":p}).encode(),{"Content-Type":"application/json"})
    return json.load(urllib.request.urlopen(q,timeout=120))
first={}; b=LO
while b<=HI:
    e=min(b+9999,HI); res=rpc("eth_getLogs",[{"fromBlock":hex(b),"toBlock":hex(e),"address":T,"topics":[TR,Z]}])
    if "error" in res: print(json.dumps({"err":res["error"],"at":b})); sys.exit(2)
    for l in res["result"]:
        a=l["address"].lower(); first.setdefault(a,int(l["blockNumber"],16))
    b=e+1
print(json.dumps({"lo":LO,"hi":HI,"tokens_with_mint":len(first),"first":first}))
