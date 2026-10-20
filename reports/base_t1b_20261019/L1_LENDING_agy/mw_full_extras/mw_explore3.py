import sys, json
from mw_rpc import *
from eth_utils import keccak
pool = Pool(CANDIDATE_URLS[:3]+[CANDIDATE_URLS[4]], "rpc_log_mw.jsonl", allowed={CANDIDATE_URLS[4]:{"eth_call"}})
def sel(sig): return "0x"+keccak(sig.encode()).hex()[:8]
ORA="0xec942be8a8114bfd0396a5052c36027f2ca6a9d0"
def call(to,data,blk="latest"):
    try: return pool.call("eth_call",[{"to":to,"data":data},blk if isinstance(blk,str) else hex(blk)])
    except RpcRevert as e: return "REVERT "+str(e)[:100]
    except Exception as e: return "ERR "+str(e)[:100]
def addr(r): return "0x"+r[-40:] if isinstance(r,str) and len(r)>=66 else r
def dec_str(r):
    try:
        b=bytes.fromhex(r[2:]); off=int.from_bytes(b[:32],"big"); n=int.from_bytes(b[off:off+32],"big"); return b[off+32:off+32+n].decode()
    except Exception: return r
def enc_str(fn,s):
    b=s.encode(); return sel(fn)+ (32).to_bytes(32,"big").hex()+len(b).to_bytes(32,"big").hex()+b.hex().ljust(64*((len(b)+31)//32),"0")
mp=json.load(open("mw_markets_probe.json"))
print("oracle typeAndVersion", dec_str(call(ORA, sel("typeAndVersion()"))))
out={}
for m,d in mp.items():
    us=dec_str(call(d["und"], sel("symbol()")))
    fe=addr(call(ORA, enc_str("getFeed(string)",us)))
    r=dict(sym=d["sym"],und_sym=us,feed=fe)
    if isinstance(fe,str) and len(fe)==42 and int(fe,16)!=0:
        r["tv_feed"]=dec_str(call(fe, sel("typeAndVersion()")))
        r["agg"]=addr(call(fe, sel("aggregator()")))
        r["desc"]=dec_str(call(fe, sel("description()")))
        for fn in ["baseOracle()","multiplierOracle()","secondMultiplierOracle()","baseFeed()","multiplierFeed()"]:
            v=call(fe, sel(fn)); 
            if isinstance(v,str) and v.startswith("0x") and len(v)==66: r[fn]=addr(v)
        if r["agg"] and len(str(r["agg"]))==42: r["tv_agg"]=dec_str(call(r["agg"], sel("typeAndVersion()")))
    out[m]=r; print(m, json.dumps(r), flush=True)
json.dump(out,open("mw_feeds_probe.json","w"),indent=1)
print(pool.used)
