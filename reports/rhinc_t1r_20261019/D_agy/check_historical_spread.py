import json, os, sys, math

def main():
    print("=== Scanning All 1,629 Historical Swaps for Spread Outliers (Fixed Math) ===")
    step4_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_step4_result.json")
    with open(step4_file, "r", encoding="utf-8") as f:
        step4_data = json.load(f)
        
    events = step4_data["v3_swaps"]["events"]
    print(f"Loaded {len(events)} swap events.")
    
    records = []
    min_price = 1e9
    max_price = 0
    
    for ev in events:
        d = ev["data"]
        spX96 = int(d[130:194], 16)
        ratio = (spX96 / (2**96)) ** 2 # raw WWSNET per raw USDG
        # 1 raw USDG = ratio raw WWSNET
        # 1 USDG = 1e6 raw USDG = 1e6 * ratio * 1e-18 WWSNET = ratio * 1e-12 WWSNET
        # 1 WWSNET = 1 / (ratio * 1e-12) USDG = (1e12 / ratio) USDG
        price_wwsnet = (1e12 / ratio) if ratio > 0 else 0
        
        # Parse amounts
        def to_int256(h):
            val = int(h, 16)
            if val >= (1 << 255): val -= (1 << 256)
            return val
        a0 = to_int256(d[2:66]) / 1e6 # USDG
        a1 = to_int256(d[66:130]) / 1e18 # WWSNET
        
        records.append({
            "blockNumber": ev["blockNumber"],
            "txHash": ev["transactionHash"],
            "day": ev["day"],
            "usdg_delta": a0,
            "wwsnet_delta": a1,
            "price_wwsnet": price_wwsnet
        })
        if price_wwsnet > 0:
            if price_wwsnet < min_price: min_price = price_wwsnet
            if price_wwsnet > max_price: max_price = price_wwsnet
            
    print(f"Across 1,629 Swaps:")
    print(f"  Absolute Min WWSNET V3 Spot Price: {min_price:.4f} USDG")
    print(f"  Absolute Max WWSNET V3 Spot Price: {max_price:.4f} USDG")
    
    valid_records = [r for r in records if r["price_wwsnet"] > 0]
    valid_records.sort(key=lambda x: x["price_wwsnet"])
    
    print("\n--- 5 LOWEST V3 SPOT PRICES (Candidates for Forward Buy WWSNET -> Redeem) ---")
    for r in valid_records[:5]:
        print(f"  Block {r['blockNumber']} ({r['day']}): Spot Price = {r['price_wwsnet']:.4f} USDG | Swap: USDG={r['usdg_delta']:.2f}, WWSNET={r['wwsnet_delta']:.4f} | Tx: {r['txHash']}")

    print("\n--- 5 HIGHEST V3 SPOT PRICES (Candidates for Reverse Mint -> Sell WWSNET) ---")
    for r in valid_records[-5:]:
        print(f"  Block {r['blockNumber']} ({r['day']}): Spot Price = {r['price_wwsnet']:.4f} USDG | Swap: USDG={r['usdg_delta']:.2f}, WWSNET={r['wwsnet_delta']:.4f} | Tx: {r['txHash']}")

    out_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "historical_spread_result.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({
            "total_swaps": len(events),
            "min_price": min_price,
            "max_price": max_price,
            "lowest_5": valid_records[:5],
            "highest_5": valid_records[-5:]
        }, f, indent=2)
    print(f"Saved spread analysis to {out_file}")

if __name__ == "__main__":
    main()
