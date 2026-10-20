import sys, json
from mw_rpc import *
from eth_utils import keccak
pool = Pool(CANDIDATE_URLS[:3]+[CANDIDATE_URLS[4]], "rpc_log_mw.jsonl", allowed={CANDIDATE_URLS[4]:{"eth_call"}})
def sel(sig): return "0x"+keccak(sig.encode()).hex()[:8]
COMP="0xfBb21d0380beE3312B33c4353c8936a0F13EF26C"; ORA="0xec942be8a8114bfd0396a5052c36027f2ca6a9d0"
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
def enc_str(s):
    b=s.encode(); return "0x"+sel("getFeed(string)")[2:]+ (32).to_bytes(32,"big").hex()+len(b).to_bytes(32,"big").hex()+b.hex().ljust(64*((len(b)+31)//32),"0")
logs=json.load(open("data/moonwell_logs_raw.json"))
mk=set()
for l in logs:
    mk.add(l["address"].lower()); d=l["data"][2:]; mk.add("0x"+d[192:256][-40:])
mk=sorted(mk); print(len(mk), mk)
print("seizeShare", call(mk[0], sel("protocolSeizeShareMantissa()")))
out={}
for m in mk:
    sym=dec_str(call(m, sel("symbol()")))
    dec=call(m, sel("decimals()"))
    und=addr(call(m, sel("underlying()")))
    ex=call(m, sel("exchangeRateStored()"))
    pr=call(ORA, sel("getUnderlyingPrice(address)")+pad(m))
    fe=addr(call(ORA, enc_str(sym)))
    agg=addr(call(fe, sel("aggregator()"))) if isinstance(fe,str) and fe.startswith("0x") and len(fe)==42 else None
    tv=dec_str(call(agg, sel("typeAndVersion()"))) if agg and agg.startswith("0x") and len(agg)==42 else None
    tvf=dec_str(call(fe, sel("typeAndVersion()"))) if isinstance(fe,str) and len(fe)==42 else None
    out[m]=dict(sym=sym,dec=dec,und=und,ex=int(ex,16) if ex.startswith("0x") else ex,price=int(pr,16) if pr.startswith("0x") else pr,feed=fe,agg=agg,tv_agg=tv,tv_feed=tvf)
    print(m, json.dumps(out[m]), flush=True)
json.dump(out,open("mw_markets_probe.json","w"),indent=1)
print(pool.used)
