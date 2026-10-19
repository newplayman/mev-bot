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

def test_wwsnet_details():
    print("--- Probing WWSNET rate & index ---")
    # Let's inspect WWSNET storage or rate functions
    # Does WWSNET have index(), wsNET(), sNET(), rate() etc?
    # Let's read slot 0..10 of WWSNET
    slots = {}
    for i in range(10):
        val = d_rpc.call("eth_getStorageAt", [WWSNET, hex(i), hex(FZ)], f"wwsnet_slot_{i}")
        slots[f"slot_{i}"] = val
    print("WWSNET storage slots 0-9:")
    for k, v in slots.items():
        print(f"  {k}: {v}")
    return slots

def test_staking_details():
    print("--- Probing STAKING storage & epoch ---")
    slots = {}
    for i in range(10):
        val = d_rpc.call("eth_getStorageAt", [STAKING, hex(i), hex(FZ)], f"staking_slot_{i}")
        slots[f"slot_{i}"] = val
    print("STAKING storage slots 0-9:")
    for k, v in slots.items():
        print(f"  {k}: {v}")
    
    # Check index() on STAKING
    # Olympus Staking usually has index() -> uint256 (the current rebasing index)
    # keccak256("index()") = 0x2986c0e5
    idx_raw = d_rpc.ecs(STAKING, "0x2986c0e5", FZ, "staking_index")
    print(f"STAKING.index() (0x2986c0e5): {idx_raw}")
    if idx_raw:
        idx_val = int(idx_raw, 16)
        print(f"  Index value: {idx_val} ({idx_val / 1e9} in gwei/NET or {idx_val / 1e18})")
    
    # Check index() on wsNET
    idx_wsnet = d_rpc.ecs(WSNET, "0x2986c0e5", FZ, "wsnet_index")
    print(f"WSNET.index() (0x2986c0e5): {idx_wsnet}")
    if idx_wsnet:
        idx_val = int(idx_wsnet, 16)
        print(f"  WSNET Index value: {idx_val}")

    # Check index() on wwsNET
    idx_wwsnet = d_rpc.ecs(WWSNET, "0x2986c0e5", FZ, "wwsnet_index")
    print(f"WWSNET.index() (0x2986c0e5): {idx_wwsnet}")
    if idx_wwsnet:
        idx_val = int(idx_wwsnet, 16)
        print(f"  WWSNET Index value: {idx_val}")

    return {"slots": slots, "staking_index": idx_raw, "wsnet_index": idx_wsnet, "wwsnet_index": idx_wwsnet}

def calculate_prices():
    print("\n--- Calculating Price Relationships at Freeze Block 92414432 ---")
    # V2 Pair: NET / USDG
    # token0 = USDG (6 decimals), token1 = NET (9 decimals)
    res_raw = d_rpc.ec(PAIR_V2, "0x0902f1ac", FZ, "v2_reserves")
    r_usdg = int(res_raw[2:66], 16)
    r_net = int(res_raw[66:130], 16)
    
    # Spot price of NET in USDG in V2:
    # 1 NET (raw 1e9) in USDG
    # Constant product: (r_usdg / 1e6) / (r_net / 1e9) = (r_usdg * 1e3) / r_net
    v2_usdg_per_net = (r_usdg / 1e6) / (r_net / 1e9)
    print(f"V2 Reserves: USDG={r_usdg} ({r_usdg/1e6:.4f}), NET={r_net} ({r_net/1e9:.4f})")
    print(f"V2 Spot Price: 1 NET = {v2_usdg_per_net:.6f} USDG")

    # V3 Pool: USDG (token0, 6 dec) / WWSNET (token1, 18 dec)
    slot0_raw = d_rpc.ec(POOL_V3, "0x3850c7bd", FZ, "v3_slot0")
    sqrtPriceX96 = int(slot0_raw[2:66], 16)
    # Price = (sqrtPriceX96 / 2^96)^2
    # In Uniswap V3: price = token1_raw / token0_raw
    # So 1 raw token0 (1e-6 USDG) = price * 1e-18 WWSNET
    # Or token0_raw / token1_raw = (2^96 / sqrtPriceX96)^2
    # 1 WWSNET = (2^96 / sqrtPriceX96)^2 * (1e18 / 1e6) USDG = (2^96 / sqrtPriceX96)^2 * 1e12 USDG
    # Let's verify tick and sqrtPriceX96:
    # 1.0001^tick:
    tick_raw = int(slot0_raw[66:130], 16)
    tick = tick_raw if tick_raw < (1 << 23) else tick_raw - (1 << 24)
    if tick_raw >= (1 << 255): tick = tick_raw - (1 << 256)
    
    ratio = (sqrtPriceX96 / (2**96)) ** 2
    # ratio is token1/token0 in raw units
    # 1 raw USDG = ratio raw WWSNET
    # 1 USDG = ratio * 1e-6 * 1e18 = ratio * 1e12 WWSNET
    # 1 WWSNET = (1 / ratio) * 1e-12 USDG
    v3_usdg_per_wwsnet = (1.0 / ratio) * 1e-12
    print(f"V3 sqrtPriceX96: {sqrtPriceX96}, tick: {tick}")
    print(f"V3 ratio (raw WWSNET per raw USDG): {ratio:.6e}")
    print(f"V3 Spot Price: 1 WWSNET = {v3_usdg_per_wwsnet:.6f} USDG")

    # Next: unwrap ratio of WWSNET to NET
    # Let's read index
    idx_raw = d_rpc.ecs(WSNET, "0x2986c0e5", FZ, "wsnet_index")
    index_val = int(idx_raw, 16) if idx_raw else None
    print(f"Underlying Index: {index_val}")
    
    return {
        "v2_r_usdg": r_usdg,
        "v2_r_net": r_net,
        "v2_usdg_per_net": v2_usdg_per_net,
        "v3_sqrtPriceX96": str(sqrtPriceX96),
        "v3_tick": tick,
        "v3_usdg_per_wwsnet": v3_usdg_per_wwsnet,
        "index_val": index_val
    }

def main():
    s_wws = test_wwsnet_details()
    s_stk = test_staking_details()
    prices = calculate_prices()
    
    out_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_step3_result.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({
            "freeze_block": FZ,
            "wwsnet_slots": s_wws,
            "staking_data": s_stk,
            "price_analysis": prices,
            "total_rpc_calls": d_rpc.count()
        }, f, indent=2)
    print(f"\nStep 3 probe saved to {out_file}, total RPC calls: {d_rpc.count()}")

if __name__ == "__main__":
    main()
