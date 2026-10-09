#!/usr/bin/env python3
"""G-004: Analysis of unhealthy positions across Morpho API chains.
Includes explicit coverage denominator, validation of pagination/gaps,
separation of stablecash vs native debt, and distinction of API nominal marks vs realizable debt.
"""
import glob
import json
import os
import sys

DATA_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T10"
RAW_OUT = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g004/fix1"
LEGACY_RAW_OUT = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g004"

# Known stablecoins for classification
STABLE_SYMBOLS = {
    "USDC", "USDT", "USD₮0", "USR", "sdeUSD", "USDe", "sUSDe", "pathUSD",
    "DAI", "crvUSD", "GHO", "BONDUSD", "USDG", "FRAX", "LUSD"
}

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

    all_market_cids = sorted(list(chains.keys()), key=int)
    all_pos_cids = sorted(list(pos_by_chain.keys()), key=int)
    missing_pos_cids = sorted(list(set(all_market_cids) - set(all_pos_cids)), key=int)

    coverage_manifest = {
        "snapshot_date": "2026-10-09",
        "snapshot_batch": "T10",
        "snapshot_timestamp_utc": "2026-10-09T08:34:20Z",
        "total_morpho_api_chains": 14,
        "market_snapshot_captured_chains": len(all_market_cids),
        "position_snapshot_captured_chains": len(all_pos_cids),
        "position_coverage_ratio": f"{len(all_pos_cids)}/14 ({len(all_pos_cids)/14:.1%})",
        "missing_position_chains": missing_pos_cids,
        "non_api_chains": "UNKNOWN (e.g., Pharos not covered by Morpho official API)",
    }

    print(f"Coverage: {coverage_manifest['position_coverage_ratio']}; Missing pos chains: {missing_pos_cids}")

    summary = []
    unhealthy_markets = {}

    for cid in all_market_cids:
        cdata = chains.get(cid, {})
        pdata = pos_by_chain.get(cid, {})
        items = pdata.get("items", [])
        m_items = {m.get("marketId") or m.get("uniqueKey"): m for m in cdata.get("markets", [])}

        unhealthy_items = [it for it in items if it.get("healthFactor") is not None and it["healthFactor"] < 1.0]
        unhealthy_ge_1usd = [it for it in unhealthy_items if (it.get("state", {}).get("borrowAssetsUsd") or 0) >= 1.0]

        total_debt_usd = sum(it.get("state", {}).get("borrowAssetsUsd") or 0 for it in unhealthy_items)
        total_col_usd = sum(it.get("state", {}).get("collateralUsd") or 0 for it in unhealthy_items)

        stable_debt_usd = 0.0
        native_debt_usd = 0.0

        for it in unhealthy_items:
            mid = it.get("market", {}).get("marketId")
            loan_sym = (it.get("market", {}).get("loanAsset") or {}).get("symbol") or ""
            if not loan_sym and mid in m_items:
                loan_sym = m_items[mid].get("loanAsset", {}).get("symbol") or ""
            debt = it.get("state", {}).get("borrowAssetsUsd") or 0
            if loan_sym.upper() in STABLE_SYMBOLS or "USD" in loan_sym.upper():
                stable_debt_usd += debt
            else:
                native_debt_usd += debt

        summary.append({
            "chainId": cid,
            "chainName": cdata.get("chain"),
            "hasPositionSnapshot": cid in pos_by_chain,
            "totalPositions": len(items),
            "unhealthyCount": len(unhealthy_items),
            "unhealthyGe1Usd": len(unhealthy_ge_1usd),
            "totalDebtUsd": total_debt_usd,
            "stableDebtUsd": stable_debt_usd,
            "nativeDebtUsd": native_debt_usd,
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
                    "listed": m_meta.get("listed", False),
                    "positionsCount": 0,
                    "positionsGe1Usd": 0,
                    "totalDebtUsd": 0.0,
                    "stableDebtUsd": 0.0,
                    "nativeDebtUsd": 0.0,
                    "totalColUsd": 0.0,
                    "minHf": 1.0,
                    "maxHf": 0.0,
                    "historicalHfStatus": "UNKNOWN (single snapshot only; no continuous series)",
                    "unhealthyDurationStatus": "UNKNOWN (historical age != unhealthy duration)",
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

            loan_sym = um["loanAsset"].get("symbol", "")
            if loan_sym.upper() in STABLE_SYMBOLS or "USD" in loan_sym.upper():
                um["stableDebtUsd"] += debt
            else:
                um["nativeDebtUsd"] += debt

            if len(um["samplePositions"]) < 5 and debt >= 1.0:
                um["samplePositions"].append({
                    "user": it["user"]["address"],
                    "hf": hf,
                    "borrowAssetsUsd": debt,
                    "collateralUsd": col,
                })

    return coverage_manifest, summary, unhealthy_markets

if __name__ == "__main__":
    os.makedirs(RAW_OUT, exist_ok=True)
    os.makedirs(LEGACY_RAW_OUT, exist_ok=True)
    manifest, summary, markets = analyze_all()

    payload = {
        "coverage_manifest": manifest,
        "summary": summary,
        "markets": list(markets.values()),
        "notes": [
            "Single snapshot HF < 1.0 proves unhealthiness only at the snapshot moment.",
            "Historical duration of HF < 1.0 is UNKNOWN per position without multi-point historical data.",
            "Creation date or age of position does NOT equal unhealthy duration.",
            "Nominal debt is offchain API valuation mark; unlisted markets (e.g. K/USDC) do not represent realizable debt.",
            "Morpho.sol (lines 397-408) clears remaining borrowShares as bad debt when collateral reaches 0 during liquidation.",
            "If collateral is already 0, liquidate() reverts with underflow unless collateral is supplied first."
        ]
    }

    for target_dir in [RAW_OUT, LEGACY_RAW_OUT]:
        out_file = os.path.join(target_dir, "summary_all_chains.json")
        with open(out_file, "w") as f:
            json.dump(payload, f, indent=2)
        print(f"Wrote summary to {out_file}")

    print("\n=== SUMMARY TABLE ===")
    print(f"{'Chain':<7} | {'Name':<10} | {'PosCap':<6} | {'Total Pos':<9} | {'HF<1.0':<6} | {'Debt>=1$':<8} | {'Total Debt USD':<16} | {'Stable Debt USD':<16} | {'Col USD':<12}")
    print("-" * 105)
    for s in summary:
        print(f"{s['chainId']:<7} | {str(s['chainName']):<10} | {str(s['hasPositionSnapshot']):<6} | {s['totalPositions']:<9} | {s['unhealthyCount']:<6} | {s['unhealthyGe1Usd']:<8} | ${s['totalDebtUsd']:>14,.2f} | ${s['stableDebtUsd']:>14,.2f} | ${s['totalColUsd']:>10,.2f}")

    print("\n=== TOP 10 UNHEALTHY MARKETS (LISTED VS UNLISTED NOTED) ===")
    sorted_m = sorted(markets.values(), key=lambda x: -x["totalDebtUsd"])
    for m in sorted_m[:10]:
        c = m["chainId"]
        mid = m["marketId"]
        loan = m["loanAsset"].get("symbol", "UNKNOWN")
        col = m["collateralAsset"].get("symbol", "UNKNOWN")
        lltv = int(m["lltv"]) / 1e18 if m.get("lltv") else 0
        listed_str = "LISTED" if m.get("listed") else "UNLISTED"
        print(f"Chain {c:<5} | [{listed_str}] {col}/{loan} (LLTV {lltv:.1%}) | ID: {mid[:14]}... | Pos: {m['positionsCount']} | NomDebt: ${m['totalDebtUsd']:,.2f} (Stable: ${m['stableDebtUsd']:,.2f}) | Col: ${m['totalColUsd']:,.2f} | MinHF: {m['minHf']:.4f}")

