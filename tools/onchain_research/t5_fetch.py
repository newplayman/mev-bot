#!/usr/bin/env python3
"""T5: fetch 90d Morpho liquidations + all markets per chain from official GraphQL. Output raw JSON to DATA."""
import sys, json, time, os
sys.path.insert(0, os.path.dirname(__file__))
from t5_gql import q
DATA = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T5/raw"
CH = {4663: "rh", 5042: "arc", 143: "monad", 999: "hyperevm", 4217: "tempo", 480: "world", 747474: "katana", 8453: "base"}
LQ = """query($first:Int!,$skip:Int!,$w:MarketTransactionFilters!){marketTransactions(first:$first,skip:$skip,orderBy:Timestamp,orderDirection:Desc,where:$w){items{txHash timestamp blockNumber txIndex logIndex type user{address} market{marketId lltv loanAsset{address symbol decimals} collateralAsset{address symbol decimals}} data{... on MarketTransactionLiquidationData{liquidator repaidAssets repaidShares seizedAssets badDebtAssets badDebtShares}}} pageInfo{countTotal count skip}}}"""
MK = """query($first:Int!,$skip:Int!,$w:MarketFilters){markets(first:$first,skip:$skip,where:$w,orderBy:SupplyAssetsUsd,orderDirection:Desc){items{marketId lltv listed oracle{address type} loanAsset{address symbol decimals priceUsd} collateralAsset{address symbol decimals priceUsd} state{supplyAssetsUsd borrowAssetsUsd collateralAssetsUsd supplyAssets borrowAssets collateralAssets utilization price timestamp}} pageInfo{countTotal count skip}}}"""
def main(chains):
    now = int(time.time())
    for cid in chains:
        n = CH[cid]; items = []; skip = 0
        while True:
            d = q(LQ, {"first": 100, "skip": skip, "w": {"chainId_in": [cid], "type_in": ["Liquidation"], "timestamp_gte": now - 90 * 86400, "timestamp_lte": now}})
            if "errors" in d: raise RuntimeError(d["errors"])
            m = d["data"]["marketTransactions"]; items += m["items"]; skip += 100
            if not m["items"] or skip >= m["pageInfo"]["countTotal"]: break
        json.dump({"fetched_at": now, "chain": cid, "total": m["pageInfo"]["countTotal"], "items": items}, open(f"{DATA}/liq_{n}.json", "w"))
        mk = []; skip = 0
        while True:
            d = q(MK, {"first": 100, "skip": skip, "w": {"chainId_in": [cid]}})
            if "errors" in d: raise RuntimeError(d["errors"])
            m = d["data"]["markets"]; mk += m["items"]; skip += 100
            if not m["items"] or skip >= m["pageInfo"]["countTotal"]: break
        json.dump({"fetched_at": int(time.time()), "chain": cid, "items": mk}, open(f"{DATA}/markets_{n}.json", "w"))
        print(n, len(items), "liqs", len(mk), "markets", flush=True)
if __name__ == "__main__":
    main([int(x) for x in sys.argv[1:]] or list(CH))
