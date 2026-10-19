import json, os, sys, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import d_rpc

FZ = 92414432

USDG = "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168"
WWSNET = "0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA"
WSNET = "0xb773ec2C326B7f98a5a83fc098825492F020a4c7"
NET = "0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf"
STAKING = "0xB078cc304A0B264C5F3680DC0488954ACcd02E87"
PAIR_V2 = "0x59F95461E68e0c77605299791E1449f175165B54"
POOL_V3 = "0x8315627976cab8bd937eb53d44d009e265d0e4dc"

# NET transfer tax rate: 5% = 500 / 10000
NET_TAX_BPS = 500

def v2_get_amount_out(amount_in, reserve_in, reserve_out):
    """Uniswap V2 constant product getAmountOut with 0.3% fee"""
    if amount_in <= 0 or reserve_in <= 0 or reserve_out <= 0:
        return 0
    amount_in_with_fee = amount_in * 997
    numerator = amount_in_with_fee * reserve_out
    denominator = reserve_in * 1000 + amount_in_with_fee
    return numerator // denominator

def v2_get_amount_in(amount_out, reserve_in, reserve_out):
    if amount_out <= 0 or reserve_in <= 0 or reserve_out <= 0 or amount_out >= reserve_out:
        return 0
    numerator = reserve_in * amount_out * 1000
    denominator = (reserve_out - amount_out) * 997
    return (numerator // denominator) + 1

def simulate_forward_cycle(usdg_in_raw, v3_sqrtPriceX96, v3_liquidity, index_val, v2_r_net, v2_r_usdg):
    """
    Forward cycle:
    1. Swap USDG -> WWSNET in V3
    2. unwrap WWSNET -> wsNET
    3. unstake wsNET -> NET (1:1)
    4. NET transfer to V2 (minus 5% tax) -> swap for USDG
    5. Net profit = USDG_out - USDG_in
    """
    # For small amounts relative to liquidity, we can approximate V3 swap or use exact tick math
    # In V3, sqrtPriceX96 = sqrt(amount1/amount0) * 2^96 where amount1=WWSNET (18 dec), amount0=USDG (6 dec)
    # When swapping token0 (USDG) for token1 (WWSNET):
    # Delta sqrtPrice = ...
    # Let's do exact tick math:
    # Liquidity L = v3_liquidity
    # Delta(1/sqrtP) = Delta(amount0) / L
    # 1/sqrtP_new = 1/sqrtP_current + (usdg_in * 0.99) / L  (since fee = 10000 = 1%)
    # Then Delta(amount1) = L * (sqrtP_current - sqrtP_new)
    
    fee_mult = 0.99 # 1% fee
    sp = v3_sqrtPriceX96 / (2**96)
    usdg_effective = usdg_in_raw * fee_mult
    
    # Check if liquidity is sufficient
    # 1/sp_new = 1/sp + usdg_effective / L
    inv_sp_new = (1.0 / sp) + (usdg_effective / v3_liquidity)
    sp_new = 1.0 / inv_sp_new
    
    # WWSNET out raw (18 decimals)
    wwsnet_out_raw = int(v3_liquidity * (sp - sp_new))
    if wwsnet_out_raw <= 0:
        return {"profit": -usdg_in_raw, "reason": "v3_zero_output"}
        
    # unwrap: WWSNET (18 dec) -> wsNET (9 dec)
    # wsNET_raw = wwsnet_out_raw * index_val / 1e18
    # index_val has 9 decimals, so wsNET_raw = wwsnet_out_raw * index_val // 10^18
    wsnet_raw = (wwsnet_out_raw * index_val) // (10**18)
    
    # unstake: wsNET (9 dec) -> NET (9 dec), 1:1
    net_raw = wsnet_raw
    
    # NET transfer to V2: minus 5% tax
    net_after_tax = (net_raw * (10000 - NET_TAX_BPS)) // 10000
    
    # V2 swap: NET -> USDG
    usdg_out_raw = v2_get_amount_out(net_after_tax, v2_r_net, v2_r_usdg)
    
    profit_raw = usdg_out_raw - usdg_in_raw
    return {
        "usdg_in_raw": usdg_in_raw,
        "usdg_in": usdg_in_raw / 1e6,
        "wwsnet_out_raw": wwsnet_out_raw,
        "wwsnet_out": wwsnet_out_raw / 1e18,
        "net_raw": net_raw,
        "net_after_tax": net_after_tax / 1e9,
        "usdg_out_raw": usdg_out_raw,
        "usdg_out": usdg_out_raw / 1e6,
        "profit_raw": profit_raw,
        "profit_usdg": profit_raw / 1e6,
        "profit_pct": (profit_raw / usdg_in_raw) * 100 if usdg_in_raw > 0 else 0
    }

def simulate_reverse_cycle(usdg_in_raw, v3_sqrtPriceX96, v3_liquidity, index_val, v2_r_net, v2_r_usdg):
    """
    Reverse cycle:
    1. Swap USDG -> NET in V2
    2. NET transfer: minus 5% tax
    3. stake NET -> wsNET (does staking take tax? Yes, transfer NET to Staking incurs 5% tax)
    4. wrap wsNET -> WWSNET
    5. Swap WWSNET -> USDG in V3
    6. Net profit = USDG_out - USDG_in
    """
    # 1. Swap USDG -> NET in V2
    net_from_v2 = v2_get_amount_out(usdg_in_raw, v2_r_usdg, v2_r_net)
    if net_from_v2 <= 0:
        return {"profit": -usdg_in_raw, "reason": "v2_zero_output"}
        
    # NET transfer to recipient: minus 5% tax
    net_received = (net_from_v2 * (10000 - NET_TAX_BPS)) // 10000
    
    # Transfer NET to STAKING: minus 5% tax again (or 0 if already sent directly to staking)
    # Even if sent directly to staking, 5% is already deducted once.
    # Staking: 1 NET -> 1 wsNET
    wsnet_raw = net_received
    
    # wrap: wsNET (9 dec) -> WWSNET (18 dec)
    # WWSNET_raw = wsnet_raw * 10^18 // index_val
    wwsnet_raw = (wsnet_raw * (10**18)) // index_val
    
    # Swap WWSNET -> USDG in V3 (token1 -> token0)
    # Delta(sqrtP) = (wwsnet_raw * 0.99) / L
    # sqrtP_new = sqrtP_current + (wwsnet_raw * 0.99) / L
    # Delta(amount0) = L * (1/sqrtP_current - 1/sqrtP_new)
    fee_mult = 0.99
    sp = v3_sqrtPriceX96 / (2**96)
    wwsnet_effective = wwsnet_raw * fee_mult
    sp_new = sp + (wwsnet_effective / v3_liquidity)
    usdg_out_raw = int(v3_liquidity * ((1.0 / sp) - (1.0 / sp_new)))
    
    profit_raw = usdg_out_raw - usdg_in_raw
    return {
        "usdg_in_raw": usdg_in_raw,
        "usdg_in": usdg_in_raw / 1e6,
        "net_received": net_received / 1e9,
        "wwsnet_raw": wwsnet_raw,
        "wwsnet": wwsnet_raw / 1e18,
        "usdg_out_raw": usdg_out_raw,
        "usdg_out": usdg_out_raw / 1e6,
        "profit_raw": profit_raw,
        "profit_usdg": profit_raw / 1e6,
        "profit_pct": (profit_raw / usdg_in_raw) * 100 if usdg_in_raw > 0 else 0
    }

def main():
    print(f"=== Running D Arbitrage Simulation on Freeze Block {FZ} ===")
    step3_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_step3_result.json")
    with open(step3_file, "r", encoding="utf-8") as f:
        p_data = json.load(f)["price_analysis"]
        
    v2_r_net = p_data["v2_r_net"]
    v2_r_usdg = p_data["v2_r_usdg"]
    v3_spX96 = int(p_data["v3_sqrtPriceX96"])
    index_val = p_data["index_val"]
    
    # Liquidity from step 2
    step2_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_step2_result.json")
    with open(step2_file, "r", encoding="utf-8") as f:
        v3_pool = json.load(f)["v3_pool_wwsnet_usdg"]
    v3_liquidity = v3_pool["liquidity"]
    
    print(f"Parameters: V2 R_USDG={v2_r_usdg}, R_NET={v2_r_net}, V3 Liq={v3_liquidity}, Index={index_val}")
    
    # Test amounts in USDG: 1, 10, 50, 100, 500, 1000, 2000, 5000
    test_amounts = [1, 10, 50, 100, 200, 500, 1000, 2000, 5000]
    
    forward_results = []
    print("\n--- FORWARD CYCLE (Buy WWSNET in V3 -> Redeem to NET -> Sell in V2) ---")
    for amt in test_amounts:
        res = simulate_forward_cycle(int(amt * 1e6), v3_spX96, v3_liquidity, index_val, v2_r_net, v2_r_usdg)
        forward_results.append(res)
        print(f"  USDG In: {amt:>5} | WWSNET Out: {res['wwsnet_out']:>8.4f} | NET after tax: {res['net_after_tax']:>8.4f} | USDG Out: {res['usdg_out']:>8.2f} | Profit: {res['profit_usdg']:>8.2f} ({res['profit_pct']:>6.2f}%)")

    reverse_results = []
    print("\n--- REVERSE CYCLE (Buy NET in V2 -> Stake/Wrap to WWSNET -> Sell in V3) ---")
    for amt in test_amounts:
        res = simulate_reverse_cycle(int(amt * 1e6), v3_spX96, v3_liquidity, index_val, v2_r_net, v2_r_usdg)
        reverse_results.append(res)
        print(f"  USDG In: {amt:>5} | NET Rcvd: {res['net_received']:>8.4f} | WWSNET: {res['wwsnet']:>8.4f} | USDG Out: {res['usdg_out']:>8.2f} | Profit: {res['profit_usdg']:>8.2f} ({res['profit_pct']:>6.2f}%)")

    out_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "simulation_result.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({
            "freeze_block": FZ,
            "forward_cycle": forward_results,
            "reverse_cycle": reverse_results
        }, f, indent=2)
    print(f"\nSimulation results saved to {out_file}")

if __name__ == "__main__":
    main()
