#!/usr/bin/env python3
"""T10: fill in market metadata for liquidated markets that dropped below $1k borrow (filtered out by t10_fetch)."""
import json,glob,os,sys
sys.path.insert(0,os.path.dirname(__file__))
from t5_gql import q
from t10_fetch import MK, DATA
for f in sorted(glob.glob(DATA+'/c*.json')):
    d=json.load(open(f)); have={m['marketId'] for m in d['markets']}
    miss=sorted({e['market']['marketId'] for e in d['liqs']}-have)
    extra=[]
    for i in range(0,len(miss),50):
        r=q(MK,{"first":100,"skip":0,"w":{"chainId_in":[d['chain']],"uniqueKey_in":miss[i:i+50]}})
        if "errors" in r: print(d['chain'],r["errors"][:1]); break
        extra+=r["data"]["markets"]["items"]
    d['markets_extra']=extra; json.dump(d,open(f,'w'))
    print(d['chain'],len(miss),len(extra),flush=True)
