#!/usr/bin/env python3
"""T10: all-chain Morpho census: markets (+oracle type/data) and 90d liquidations. Read-only, <=1 rps."""
import sys, json, time, os
sys.path.insert(0, os.path.dirname(__file__))
from t5_gql import q
DATA = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T10"
MK = """query($first:Int!,$skip:Int!,$w:MarketFilters){markets(first:$first,skip:$skip,where:$w,orderBy:BorrowAssetsUsd,orderDirection:Desc){items{marketId lltv listed oracle{address type data{... on MorphoChainlinkOracleV2Data{baseFeedOne{address} baseFeedTwo{address} quoteFeedOne{address} quoteFeedTwo{address} baseOracleVault{address} quoteOracleVault{address}}}} loanAsset{address symbol decimals priceUsd} collateralAsset{address symbol decimals priceUsd} state{supplyAssetsUsd borrowAssetsUsd utilization}} pageInfo{countTotal count skip}}}"""
LQ = """query($first:Int!,$skip:Int!,$w:MarketTransactionFilters!){marketTransactions(first:$first,skip:$skip,orderBy:Timestamp,orderDirection:Desc,where:$w){items{txHash timestamp market{marketId} data{... on MarketTransactionLiquidationData{liquidator repaidAssets badDebtAssets}}} pageInfo{countTotal count skip}}}"""
def main(cids):
    now = int(time.time())
    for cid in cids:
        mk=[]; skip=0
        while True:
            d=q(MK,{"first":100,"skip":skip,"w":{"chainId_in":[cid],"borrowAssetsUsd_gte":1000}})
            if "errors" in d: print(cid,"mk err",d["errors"][:1]); break
            m=d["data"]["markets"]; mk+=m["items"]; skip+=100
            if not m["items"] or skip>=m["pageInfo"]["countTotal"]: break
        items=[]; skip=0
        while True:
            d=q(LQ,{"first":100,"skip":skip,"w":{"chainId_in":[cid],"type_in":["Liquidation"],"timestamp_gte":now-90*86400,"timestamp_lte":now}})
            if "errors" in d: print(cid,"lq err",d["errors"][:1]); break
            m=d["data"]["marketTransactions"]; items+=m["items"]; skip+=100
            if not m["items"] or skip>=m["pageInfo"]["countTotal"]: break
        json.dump({"fetched_at":now,"chain":cid,"markets":mk,"liqs":items},open(f"{DATA}/c{cid}.json","w"))
        print(cid,len(mk),"markets",len(items),"liqs",flush=True)
if __name__=="__main__":
    main([int(x) for x in sys.argv[1:]])
