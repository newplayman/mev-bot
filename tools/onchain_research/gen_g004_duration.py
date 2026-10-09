#!/usr/bin/env python3
"""G-004: Historical time evidence and live verification of unhealthy positions."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from t5_gql import q

DATA_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g004"
T10_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T10"

# Target top markets to investigate
TARGET_MARKETS = [
    # Chain 999 (HyperEVM): AVLT/USDt0
    {"chainId": 999, "marketId": "0x8eecdd03f1e12e03c04abefdb3f536067e071ad2c3f63e7b04c9a034889d0ba5", "name": "AVLT/USDt0"},
    # Chain 8453 (Base): USR/USDC
    {"chainId": 8453, "marketId": "0xff0f2bd52ca786a4f8149f96622885e880222d8bed12bbbf5950296be8d03f89", "name": "USR/USDC"},
    # Chain 1 (Ethereum): wstUSR/USDC
    {"chainId": 1, "marketId": "0xd9e34b1eed46d123ac1b69b224de1881dbc88798bc7b70f504920f62f58f28cc", "name": "wstUSR/USDC"},
    # Chain 1 (Ethereum): BONDUSD/USR
    {"chainId": 1, "marketId": "0x1dca6989b0d2b0a546530b3a739e91402eee2e1536a2d3ded4f5ce589a9cd1c2", "name": "BONDUSD/USR"},
    # Chain 42161 (Arbitrum): K/USDC
    {"chainId": 42161, "marketId": "0xfdb8221edcae73f73485d55c30e706906114bc2ff4634870c5c57e8fb83eae6a", "name": "K/USDC"},
    # Chain 480 (World): sdeUSD/USDC
    {"chainId": 480, "marketId": "0x5a96ea60ddb8ece11b0dd1176f05bbc44ec92197ba206adb086db559146cc964", "name": "sdeUSD/USDC"},
]

def verify_live_and_history():
    now_ts = int(time.time())
    results = {}

    for tm in TARGET_MARKETS:
        cid = tm["chainId"]
        mid = tm["marketId"]
        name = tm["name"]
        print(f"\n--- Checking {name} (Chain {cid}, Market {mid[:10]}...) ---")

        # 1. Fetch current live market positions for this market
        Q_POS = """
        query($mid: String!) {
          marketPositions(first: 50, where: { marketUniqueKey_in: [$mid], healthFactor_lte: 1.0, borrowShares_gte: "1" }, orderBy: BorrowShares, orderDirection: Desc) {
            items {
              user { address }
              healthFactor
              state {
                borrowAssetsUsd
                collateralUsd
                borrowShares
                collateral
                timestamp
              }
            }
            pageInfo { countTotal }
          }
        }
        """
        pos_resp = q(Q_POS, {"mid": mid})
        live_items = pos_resp.get("data", {}).get("marketPositions", {}).get("items", [])
        total_live = pos_resp.get("data", {}).get("marketPositions", {}).get("pageInfo", {}).get("countTotal", 0)
        print(f"Live unhealthy positions: {total_live} (fetched {len(live_items)})")

        # 2. Fetch last 5 market transactions (to see when liquidations or borrows occurred)
        Q_TX = """
        query($mid: String!) {
          marketTransactions(first: 10, where: { marketUniqueKey_in: [$mid] }, orderBy: Timestamp, orderDirection: Desc) {
            items {
              type
              timestamp
              txHash
              user { address }
            }
            pageInfo { countTotal }
          }
        }
        """
        tx_resp = q(Q_TX, {"mid": mid})
        tx_items = tx_resp.get("data", {}).get("marketTransactions", {}).get("items", [])
        total_txs = tx_resp.get("data", {}).get("marketTransactions", {}).get("pageInfo", {}).get("countTotal", 0)
        print(f"Total historical market transactions: {total_txs}, last tx ts: {tx_items[0]['timestamp'] if tx_items else 'None'}")

        # Check top user transaction history for historical evidence of position age
        top_user_history = []
        if live_items:
            top_user = live_items[0]["user"]["address"]
            Q_USER_TX = """
            query($mid: String!, $user: String!) {
              marketTransactions(first: 20, where: { marketUniqueKey_in: [$mid], userAddress_in: [$user] }, orderBy: Timestamp, orderDirection: Asc) {
                items {
                  type
                  timestamp
                  txHash
                }
              }
            }
            """
            utx_resp = q(Q_USER_TX, {"mid": mid, "user": top_user})
            top_user_history = utx_resp.get("data", {}).get("marketTransactions", {}).get("items", [])
            print(f"Top user {top_user[:10]}... tx count: {len(top_user_history)}")
            if top_user_history:
                first_ts = top_user_history[0]["timestamp"]
                last_ts = top_user_history[-1]["timestamp"]
                print(f"  First tx ts: {first_ts} ({time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(first_ts))})")
                print(f"  Last tx ts: {last_ts} ({time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(last_ts))})")
                age_days = (now_ts - first_ts) / 86400.0
                print(f"  Position age: {age_days:.1f} days")

        results[mid] = {
            "name": name,
            "chainId": cid,
            "marketId": mid,
            "verifiedAt": now_ts,
            "totalLiveUnhealthy": total_live,
            "topLivePositions": live_items[:5],
            "recentMarketTransactions": tx_items[:5],
            "topUser": live_items[0]["user"]["address"] if live_items else None,
            "topUserFirstTx": top_user_history[0] if top_user_history else None,
            "topUserLastTx": top_user_history[-1] if top_user_history else None,
        }

    out_file = os.path.join(DATA_DIR, "duration_evidence.json")
    with open(out_file, "w") as f:
        json.dump(results, f, indent=2)
    print(f"\nWrote duration evidence to {out_file}")

if __name__ == "__main__":
    verify_live_and_history()
