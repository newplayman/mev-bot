#!/usr/bin/env python3
"""G-004: Analysis of unhealthy positions across all 14 Morpho API chains."""
import glob
import json
import os
import sys

DATA_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T10"
RAW_OUT = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g004"

def load_chain_data():
    chains = {}
    for f in sorted(glob.glob(os.path.join(DATA_DIR, "c*.json"))):
        cid = os.path.basename(f).replace("c", "").replace(".json", "")
        if not cid.isdigit():
            continue
        try:
            d = json.load(open(f))
            chains[cid] = d
        except Exception as e:
            print(f"Error loading {f}: {e}", file=sys.stderr)
    return chains

def load_positions():
    pos_by_chain = {}
    for f in sorted(glob.glob(os.path.join(DATA_DIR, "pos_*.json"))):
        if "bands" in f:
            continue
        cid = os.path.basename(f).replace("pos_", "").replace(".json", "")
        if not cid.isdigit():
            continue
        try:
            d = json.load(open(f))
            pos_by_chain[cid] = d
        except Exception as e:
            print(f"Error loading {f}: {e}", file=sys.stderr)
    return pos_by_chain

def analyze_all():
    chains = load_chain_data()
    pos_by_chain = load_positions()

    all_cids = sorted(list(set(list(chains.keys()) + list(pos_by_chain.keys()))), key=int)
    print(f"Total chains loaded: {len(all_cids)}")

    summary = []
    unhealthy_markets = {}

    for cid in all_cids:
        cdata = chains.get(cid, {})
        pdata = pos_by_chain.get(cid, {})
        items = pdata.get("items", [])
        m_items = {m.get("marketId") or m.get("uniqueKey"): m for m in cdata.get("markets", [])}

        unhealthy_items = [it for it in items if it.get("healthFactor") is not None and it["healthFactor"] < 1.0]
        unhealthy_ge_1usd = [it for it in unhealthy_items if (it.get("state", {}).get("borrowAssetsUsd") or 0) >= 1.0]

        total_debt_usd = sum(it.get("state", {}).get("borrowAssetsUsd") or 0 for it in unhealthy_items)
        total_col_usd = sum(it.get("state", {}).get("collateralUsd") or 0 for it in unhealthy_items)

        summary.append({
            "chainId": cid,
            "chainName": cdata.get("chain"),
            "totalPositions": len(items),
            "unhealthyCount": len(unhealthy_items),
            "unhealthyGe1Usd": len(unhealthy_ge_1usd),
            "totalDebtUsd": total_debt_usd,
            "totalColUsd": total_col_usd,
        })

        for it in unhealthy_items:
            mid = it["market"]["marketId"]
            if mid not in unhealthy_markets:
                m_meta = m_items.get(mid, {})
                unhealthy_markets[mid] = {
                    "chainId": cid,
                    "marketId": mid,
                    "loanAsset": m_meta.get("loanAsset", {}),
                    "collateralAsset": m_meta.get("collateralAsset", {}),
                    "lltv": m_meta.get("lltv"),
                    "oracle": m_meta.get("oracle"),
                    "listed": m_meta.get("listed"),
                    "positionsCount": 0,
                    "positionsGe1Usd": 0,
                    "totalDebtUsd": 0.0,
                    "totalColUsd": 0.0,
                    "minHf": 1.0,
                    "maxHf": 0.0,
                    "samplePositions": [],
                }
            um = unhealthy_markets[mid]
            um["positionsCount"] += 1
            debt = it.get("state", {}).get("borrowAssetsUsd") or 0
            col = it.get("state", {}).get("collateralUsd") or 0
            hf = it.get("healthFactor") or 0
            if debt >= 1.0:
                um["positionsGe1Usd"] += 1
            um["totalDebtUsd"] += debt
            um["totalColUsd"] += col
            um["minHf"] = min(um["minHf"], hf)
            um["maxHf"] = max(um["maxHf"], hf)
            if len(um["samplePositions"]) < 5 and debt >= 1.0:
                um["samplePositions"].append({
                    "user": it["user"]["address"],
                    "hf": hf,
                    "borrowAssetsUsd": debt,
                    "collateralUsd": col,
                })

    return summary, unhealthy_markets

if __name__ == "__main__":
    os.makedirs(RAW_OUT, exist_ok=True)
    summary, markets = analyze_all()

    out_file = os.path.join(RAW_OUT, "summary_all_chains.json")
    with open(out_file, "w") as f:
        json.dump({"summary": summary, "markets": list(markets.values())}, f, indent=2)
    print(f"Wrote summary to {out_file}")

    print("\n=== SUMMARY TABLE ===")
    print(f"{'Chain':<10} | {'Name':<12} | {'Total Pos':<10} | {'HF<1.0':<8} | {'Debt>=1$':<8} | {'Total Debt USD':<18} | {'Total Col USD':<15}")
    print("-" * 95)
    for s in summary:
        print(f"{s['chainId']:<10} | {str(s['chainName']):<12} | {s['totalPositions']:<10} | {s['unhealthyCount']:<8} | {s['unhealthyGe1Usd']:<8} | ${s['totalDebtUsd']:>16,.2f} | ${s['totalColUsd']:>13,.2f}")

    print("\n=== TOP 10 UNHEALTHY MARKETS BY DEBT ===")
    sorted_m = sorted(markets.values(), key=lambda x: -x["totalDebtUsd"])
    for m in sorted_m[:10]:
        c = m["chainId"]
        mid = m["marketId"]
        loan = m["loanAsset"].get("symbol", "UNKNOWN")
        col = m["collateralAsset"].get("symbol", "UNKNOWN")
        lltv = int(m["lltv"]) / 1e18 if m.get("lltv") else 0
        print(f"Chain {c} | {col}/{loan} (LLTV {lltv:.1%}) | ID: {mid[:14]}... | Count: {m['positionsCount']} | Debt: ${m['totalDebtUsd']:,.2f} | Col: ${m['totalColUsd']:,.2f} | MinHF: {m['minHf']:.4f}")
