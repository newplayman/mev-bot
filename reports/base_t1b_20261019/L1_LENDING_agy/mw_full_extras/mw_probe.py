import sys, json
from mw_rpc import *
pool = Pool(CANDIDATE_URLS, "rpc_log_mw.jsonl")
COMP="0xfBb21d0380beE3312B33c4353c8936a0F13EF26C"
bor="06fd8cfc02980d08ca47ba721422f7e74597e59a"
data="0x5ec88c79"+"0"*24+bor
res={}
for ep in pool.eps:
    r={}
    try:
        r["blockNumber"]=int(pool.call("eth_blockNumber",[],restrict=[ep],max_attempts=1),16)
    except Exception as e: r["blockNumber"]="ERR "+str(e)[:100]
    try:
        v=pool.call("eth_call",[{"to":COMP,"data":data},hex(51543002)],restrict=[ep],max_attempts=1)
        r["hist_eth_call"]=v
        r["hist_ok"]= isinstance(v,str) and int(v[2+128:2+192],16)==103000917009101088207
    except Exception as e: r["hist_eth_call"]="ERR "+str(e)[:150]; r["hist_ok"]=False
    try:
        rc=pool.call("eth_getTransactionReceipt",["0x37040bc39ee616ee347bc8f4de5203343f6d63b864f8fff4be12cbf16427e5f7"],restrict=[ep],max_attempts=1)
        r["receipt_ok"]=isinstance(rc,dict) and rc.get("blockNumber")==hex(51543003); r["has_l1Fee"]= isinstance(rc,dict) and "l1Fee" in rc
    except Exception as e: r["receipt_ok"]="ERR "+str(e)[:100]
    res[ep.host]=r
print(json.dumps(res,indent=1))
print(pool.summary())
