import json, os, sys, math

def v2_get_amount_out(amount_in, reserve_in, reserve_out):
    if amount_in <= 0 or reserve_in <= 0 or reserve_out <= 0: return 0
    amount_in_with_fee = amount_in * 997
    numerator = amount_in_with_fee * reserve_out
    denominator = reserve_in * 1000 + amount_in_with_fee
    return numerator // denominator

def simulate(usdg_in_raw, spX96, L, index_val, v2_r_net, v2_r_usdg):
    fee_mult = 0.99
    sp = spX96 / (2**96)
    usdg_effective = usdg_in_raw * fee_mult
    inv_sp_new = (1.0 / sp) + (usdg_effective / L)
    sp_new = 1.0 / inv_sp_new
    wwsnet_out_raw = int(L * (sp - sp_new))
    if wwsnet_out_raw <= 0: return -usdg_in_raw, 0, 0
    wsnet_raw = (wwsnet_out_raw * index_val) // (10**18)
    net_raw = wsnet_raw
    net_after_tax = (net_raw * 9500) // 10000
    usdg_out_raw = v2_get_amount_out(net_after_tax, v2_r_net, v2_r_usdg)
    profit_raw = usdg_out_raw - usdg_in_raw
    return profit_raw, wwsnet_out_raw, usdg_out_raw

def main():
    print("=== Optimal Arbitrage Calculation at Block 89101399 (Historical Max Dump) ===")
    step6_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_step6_result.json")
    with open(step6_file, "r", encoding="utf-8") as f:
        d = json.load(f)["lowest_dump"]
        
    v2_r_net = int(d["v2_r_net"] * 1e9)
    v2_r_usdg = int(d["v2_r_usdg"] * 1e6)
    index_val = d["wsnet_index"]
    L = d["v3_liquidity"]
    
    # Calculate sqrtPriceX96 from price_wwsnet
    # price = 1e12 / ((spX96 / 2^96)^2)
    # (spX96 / 2^96)^2 = 1e12 / price
    # spX96 = sqrt(1e12 / price) * 2^96
    price = d["v3_price_wwsnet_usdg"]
    spX96 = int(math.sqrt(1e12 / price) * (2**96))
    
    print(f"Inputs: Price={price:.2f}, L={L}, Index={index_val}, V2_USDG={v2_r_usdg/1e6:.2f}, V2_NET={v2_r_net/1e9:.2f}")
    
    # Grid search for optimal amount
    best_profit = -1e18
    best_amt = 0
    results = []
    
    for amt in range(100, 15000, 100):
        usdg_in_raw = int(amt * 1e6)
        p_raw, wws_raw, out_raw = simulate(usdg_in_raw, spX96, L, index_val, v2_r_net, v2_r_usdg)
        p_usdg = p_raw / 1e6
        results.append({
            "amt_in": amt,
            "profit_usdg": p_usdg,
            "wwsnet_bought": wws_raw / 1e18,
            "usdg_out": out_raw / 1e6
        })
        if p_raw > best_profit:
            best_profit = p_raw
            best_amt = amt
            
    print(f"\n--- GRID SEARCH RESULTS ---")
    for r in results[::10]: # print every 1000 USDG
        print(f"  Input: {r['amt_in']:>5} USDG | Bought WWSNET: {r['wwsnet_bought']:>6.3f} | Out: {r['usdg_out']:>8.2f} USDG | Profit: {r['profit_usdg']:>7.2f} USDG")
        
    print(f"\nOPTIMAL COUNTERFACTUAL BORROW AMOUNT: {best_amt} USDG")
    print(f"MAX COUNTERFACTUAL BUSINESS PROFIT: {best_profit / 1e6:.4f} USDG")
    
    out_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "optimal_dump_result.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({
            "optimal_input_usdg": best_amt,
            "max_counterfactual_profit_usdg": best_profit / 1e6,
            "grid_results": results
        }, f, indent=2)
    print(f"Saved optimal result to {out_file}")

if __name__ == "__main__":
    main()
