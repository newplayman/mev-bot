import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import d_rpc

V3_POOL_WWSNET_USDG = "0x8315627976cab8bd937eb53d44d009e265d0e4dc"
WWSNET = "0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA"
WSNET = "0xb773ec2C326B7f98a5a83fc098825492F020a4c7"
NET = "0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf"
STAKING = "0xB078cc304A0B264C5F3680DC0488954ACcd02E87"
PAIR_V2 = "0x59F95461E68e0c77605299791E1449f175165B54"

def inspect_state_at_block(blk, label):
    print(f"\n--- Reading exact state at Block {blk} ({label}) ---")
    blk_hex = hex(blk)
    
    # 1. V3 slot0 & liquidity
    slot0_raw = d_rpc.ec(V3_POOL_WWSNET_USDG, "0x3850c7bd", blk, f"v3_slot0_{blk}")
    spX96 = int(slot0_raw[2:66], 16)
    ratio = (spX96 / (2**96)) ** 2
    price_wwsnet = (1e12 / ratio) if ratio > 0 else 0
    
    liq = int(d_rpc.ec(V3_POOL_WWSNET_USDG, "0x1a686502", blk, f"v3_liq_{blk}"), 16)
    b_usdg = int(d_rpc.ec("0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168", "0x70a08231" + V3_POOL_WWSNET_USDG[2:].lower().rjust(64, '0'), blk), 16)
    b_wws = int(d_rpc.ec(WWSNET, "0x70a08231" + V3_POOL_WWSNET_USDG[2:].lower().rjust(64, '0'), blk), 16)
    
    # 2. V2 reserves
    res_raw = d_rpc.ec(PAIR_V2, "0x0902f1ac", blk, f"v2_res_{blk}")
    r_usdg = int(res_raw[2:66], 16)
    r_net = int(res_raw[66:130], 16)
    price_net = (r_usdg / 1e6) / (r_net / 1e9)
    
    # 3. WSNET index
    idx_raw = d_rpc.ecs(WSNET, "0x2986c0e5", blk, f"index_{blk}")
    index_val = int(idx_raw, 16) if idx_raw else 0
    
    # Theoretical unwrap net value in USDG:
    # 1 WWSNET = (index_val / 1e9) NET
    # In V2, 1 NET = price_net USDG
    # Without tax: (index_val / 1e9) * price_net
    # With 5% tax: (index_val / 1e9) * 0.95 * price_net
    net_units_per_wws = (index_val / 1e9)
    theo_value_no_tax = net_units_per_wws * price_net
    theo_value_after_tax = net_units_per_wws * 0.95 * price_net
    
    spread_vs_notax = ((theo_value_no_tax - price_wwsnet) / price_wwsnet) * 100
    spread_vs_taxed = ((theo_value_after_tax - price_wwsnet) / price_wwsnet) * 100
    
    data = {
        "block": blk,
        "label": label,
        "v3_price_wwsnet_usdg": price_wwsnet,
        "v3_liquidity": liq,
        "v3_balance_usdg": b_usdg / 1e6,
        "v3_balance_wwsnet": b_wws / 1e18,
        "v2_r_usdg": r_usdg / 1e6,
        "v2_r_net": r_net / 1e9,
        "v2_price_net_usdg": price_net,
        "wsnet_index": index_val,
        "theo_value_no_tax": theo_value_no_tax,
        "theo_value_after_tax": theo_value_after_tax,
        "nominal_spread_pct": spread_vs_notax,
        "taxed_spread_pct": spread_vs_taxed
    }
    
    print(f"Block {blk} ({label}):")
    print(f"  V3 WWSNET Price: {price_wwsnet:.4f} USDG (Pool balances: USDG={b_usdg/1e6:.2f}, WWSNET={b_wws/1e18:.4f})")
    print(f"  V2 NET Price:    {price_net:.4f} USDG (Pair reserves: USDG={r_usdg/1e6:.2f}, NET={r_net/1e9:.4f})")
    print(f"  WSNET Index:     {index_val} ({net_units_per_wws:.4f} NET / WWSNET)")
    print(f"  Redeem Value:    {theo_value_no_tax:.4f} USDG (Pre-tax) | {theo_value_after_tax:.4f} USDG (After 5% Tax)")
    print(f"  Nominal Spread:  {spread_vs_notax:+.2f}%")
    print(f"  Taxed Spread:    {spread_vs_taxed:+.2f}%")
    
    return data

def main():
    # Block 89101399: Lowest V3 price
    b_low = inspect_state_at_block(89101399, "LOWEST_V3_DUMP_SAMPLE")
    
    # Block 88347939: Highest V3 price
    b_high = inspect_state_at_block(88347939, "HIGHEST_V3_PUMP_SAMPLE")
    
    # Also inspect Block 92414432 (freeze)
    b_freeze = inspect_state_at_block(92414432, "FREEZE_BLOCK")
    
    out_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_step6_result.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({
            "lowest_dump": b_low,
            "highest_pump": b_high,
            "freeze_block": b_freeze,
            "total_rpc_calls": d_rpc.count()
        }, f, indent=2)
    print(f"\nStep 6 probe saved to {out_file}, total RPC calls: {d_rpc.count()}")

if __name__ == "__main__":
    main()
