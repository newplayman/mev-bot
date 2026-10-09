#!/usr/bin/env python3
"""G-004: Historical time evidence and verification of unhealthy positions.
Strictly distinguishes position calendar age from continuous unhealthy duration.
A single snapshot HF < 1.0 or first transaction timestamp does NOT prove continuous unhealthiness > 1h.
Historical HF is UNKNOWN per position/market without multi-point historical traces.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from t5_gql import q

RAW_OUT = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g004/fix1"
LEGACY_RAW_OUT = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g004"
T10_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T10"

TARGET_MARKETS = [
    {"chainId": 999, "marketId": "0x8eecdd03f1e12e03c04abefdb3f536067e071ad2c3f63e7b04c9a034889d0ba5", "name": "AVLT/USDt0"},
    {"chainId": 8453, "marketId": "0xff0f2bd52ca786a4f8149f96622885e880222d8bed12bbbf5950296be8d03f89", "name": "USR/USDC"},
    {"chainId": 1, "marketId": "0xd9e34b1eed46d123ac1b69b224de1881dbc88798bc7b70f504920f62f58f28cc", "name": "wstUSR/USDC"},
    {"chainId": 1, "marketId": "0x1dca6989b0d2b0a546530b3a739e91402eee2e1536a2d3ded4f5ce589a9cd1c2", "name": "BONDUSD/USR"},
    {"chainId": 42161, "marketId": "0xfdb8221edcae73f73485d55c30e706906114bc2ff4634870c5c57e8fb83eae6a", "name": "K/USDC"},
    {"chainId": 480, "marketId": "0x5a96ea60ddb8ece11b0dd1176f05bbc44ec92197ba206adb086db559146cc964", "name": "sdeUSD/USDC"},
]

def verify_live_and_history(reuse_existing=True):
    os.makedirs(RAW_OUT, exist_ok=True)
    os.makedirs(LEGACY_RAW_OUT, exist_ok=True)

    existing_file = os.path.join(LEGACY_RAW_OUT, "duration_evidence.json")
    if reuse_existing and os.path.exists(existing_file):
        print(f"Reusing existing duration snapshot from {existing_file}")
        with open(existing_file, "r") as f:
            raw_data = json.load(f)
    else:
        raw_data = {}

    now_ts = int(time.time())
    results = {}

    for tm in TARGET_MARKETS:
        cid = tm["chainId"]
        mid = tm["marketId"]
        name = tm["name"]
        print(f"\n--- Checking {name} (Chain {cid}, Market {mid[:10]}...) ---")

        if mid in raw_data and reuse_existing:
            m_res = raw_data[mid]
            live_items = m_res.get("topLivePositions", [])
            total_live = m_res.get("totalLiveUnhealthy", len(live_items))
            tx_items = m_res.get("recentMarketTransactions", [])
            top_user = m_res.get("topUser")
            top_user_first_tx = m_res.get("topUserFirstTx")
            top_user_last_tx = m_res.get("topUserLastTx")
        else:
            time.sleep(1.2)  # rate limit <= 1 rps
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

            time.sleep(1.2)  # rate limit <= 1 rps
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

            top_user = live_items[0]["user"]["address"] if live_items else None
            top_user_first_tx = None
            top_user_last_tx = None
            if top_user:
                time.sleep(1.2)  # rate limit <= 1 rps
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
                u_txs = utx_resp.get("data", {}).get("marketTransactions", {}).get("items", [])
                if u_txs:
                    top_user_first_tx = u_txs[0]
                    top_user_last_tx = u_txs[-1]

        first_ts = top_user_first_tx.get("timestamp") if top_user_first_tx else None
        last_ts = top_user_last_tx.get("timestamp") if top_user_last_tx else None
        account_age_days = ((now_ts - first_ts) / 86400.0) if first_ts else None

        print(f"  Live unhealthy count (snapshot): {total_live}")
        print(f"  Top user: {top_user}")
        print(f"  Position calendar age: {account_age_days:.1f} days (NOTE: age != unhealthy duration)" if account_age_days else "  Position age: N/A")

        results[mid] = {
            "name": name,
            "chainId": cid,
            "marketId": mid,
            "verifiedAt": now_ts,
            "snapshotHf": live_items[0]["healthFactor"] if live_items else None,
            "totalLiveUnhealthyAtSnapshot": total_live,
            "topLivePositions": live_items[:5],
            "recentMarketTransactions": tx_items[:5],
            "topUser": top_user,
            "topUserFirstTx": top_user_first_tx,
            "topUserLastTx": top_user_last_tx,
            "positionCalendarAgeDays": account_age_days,
            # Explicit evidence & duration limitations
            "historicalHfStatus": "historicalHF unavailable / UNKNOWN",
            "unhealthyDurationStatus": "duration UNKNOWN",
            "durationAssessment": (
                "Single snapshot HF and position createdAt != continuously unhealthy > 1h. "
                "Last liquidation timestamp (e.g. 14.9 days) also does not prove continuous HF < 1.0. "
                "Even knowing two historical HF endpoints does not prove absence of intermittent recovery."
            )
        }

    for target_dir in [RAW_OUT, LEGACY_RAW_OUT]:
        out_file = os.path.join(target_dir, "duration_evidence.json")
        with open(out_file, "w") as f:
            json.dump(results, f, indent=2)
        print(f"Wrote duration evidence to {out_file}")

if __name__ == "__main__":
    verify_live_and_history(reuse_existing=True)

