import sys, json
from mw_rpc import *
from eth_utils import keccak
pool = Pool(CANDIDATE_URLS[:3]+[CANDIDATE_URLS[4]], "rpc_log_mw.jsonl", allowed={CANDIDATE_URLS[4]:{"eth_call"}})
def sel(sig): return "0x"+keccak(sig.encode()).hex()[:8]
COMP="0xfBb21d0380beE3312B33c4353c8936a0F13EF26C"
def call(to,data,blk="latest"):
    try: return pool.call("eth_call",[{"to":to,"data":data},blk if isinstance(blk,str) else hex(blk)])
    except RpcRevert as e: return "REVERT "+str(e)[:100]
    except Exception as e: return "ERR "+str(e)[:100]
def addr(r): return "0x"+r[-40:] if isinstance(r,str) and len(r)>=66 else r
def dec_str(r):
    try:
        b=bytes.fromhex(r[2:]); off=int.from_bytes(b[:32],"big"); n=int.from_bytes(b[off:off+32],"big"); return b[off+32:off+32+n].decode()
    except Exception: return r
pad=lambda a:a.lower().replace("0x","").rjust(64,"0")
print("sels", {s:sel(s) for s in ["oracle()","getFeed(string)","symbol()","aggregator()","typeAndVersion()","protocolSeizeShareMantissa()","liquidationIncentiveMantissa()","exchangeRateStored()","getAssetsIn(address)","getUnderlyingPrice(address)","closeFactorMantissa()","latestRoundData()","underlying()","decimals()"]})
for blk in [51543002, 52000000, 52800000, "latest"]:
    print(blk, "oracle()", addr(call(COMP, sel("oracle()"), blk)), "incentive", call(COMP, sel("liquidationIncentiveMantissa()"), blk))
