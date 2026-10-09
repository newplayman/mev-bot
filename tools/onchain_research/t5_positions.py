#!/usr/bin/env python3
"""T5: fetch current Morpho borrow positions (healthFactor) per chain via official GraphQL."""
import sys, json, time, os
sys.path.insert(0, os.path.dirname(__file__))
from t5_gql import q
DATA = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T5/raw"
Q = """query($first:Int!,$skip:Int!,$w:MarketPositionFilters){marketPositions(first:$first,skip:$skip,where:$w,orderBy:BorrowShares,orderDirection:Desc){items{healthFactor priceVariationToLiquidationPrice market{marketId lltv collateralAsset{symbol} loanAsset{symbol}} user{address} state{collateralUsd borrowAssetsUsd borrowAssets collateral timestamp}} pageInfo{countTotal count skip}}}"""
def main(cid, name):
    items = []; skip = 0
    while True:
        d = q(Q, {"first": 100, "skip": skip, "w": {"chainId_in": [cid], "borrowShares_gte": "1"}})
        if "errors" in d: raise RuntimeError(d["errors"])
        m = d["data"]["marketPositions"]; items += m["items"]; skip += 100
        if not m["items"] or skip >= m["pageInfo"]["countTotal"]: break
    json.dump({"fetched_at": int(time.time()), "items": items}, open(f"{DATA}/positions_{name}.json", "w"))
    print(name, len(items))
if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2])
