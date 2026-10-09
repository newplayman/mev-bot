#!/usr/bin/env python3
"""T10: positions with HF<=1.05 (and market borrowApy) per chain via Morpho GraphQL."""
import sys,os,json,time
sys.path.insert(0,os.path.dirname(__file__))
from t5_gql import q
DATA="/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T10"
Q="""query($first:Int!,$skip:Int!,$w:MarketPositionFilters){marketPositions(first:$first,skip:$skip,where:$w,orderBy:BorrowShares,orderDirection:Desc){items{healthFactor market{marketId lltv state{borrowApy borrowAssetsUsd}} user{address} state{collateralUsd borrowAssetsUsd}} pageInfo{countTotal count skip}}}"""
for cid in map(int,sys.argv[1:]):
    items=[];skip=0
    while True:
        d=q(Q,{"first":100,"skip":skip,"w":{"chainId_in":[cid],"healthFactor_lte":1.05,"borrowShares_gte":"1"}})
        if "errors" in d: print(cid,d["errors"][:1]);break
        m=d["data"]["marketPositions"]; items+=m["items"]; skip+=100
        if not m["items"] or skip>=m["pageInfo"]["countTotal"] or skip>=3000: break
    json.dump({"fetched_at":int(time.time()),"items":items},open(f"{DATA}/pos_{cid}.json","w")); print(cid,len(items),flush=True)
