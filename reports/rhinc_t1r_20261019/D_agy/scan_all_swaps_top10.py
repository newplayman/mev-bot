import json, os, sys, bisect
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import d_rpc

PAIR_V2 = "0x59F95461E68e0c77605299791E1449f175165B54".lower()
SYNC_TOPIC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
WSNET = "0xb773ec2C326B7f98a5a83fc098825492F020a4c7"
FZ = 92414432

def main():
    print("=== Scanning All 1,629 Swaps for Maximum V3 vs Post-Tax Redemption Discounts ===")
    
    # Load window.json
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../window.json"), "r") as f:
        win = json.load(f)
        
    days = win["day_start_blocks"]
    day_keys = sorted(days.keys())
    
    # 1. Fetch all V2 Sync logs across the entire window
    print("Fetching V2 Sync events for all 8 days...")
    all_syncs = []
    
    # Get initial reserve before window (at day 1 start)
    start_blk = days[day_keys[0]]["first_block"]
    r0_init = d_rpc.call("eth_call", [{"to": PAIR_V2, "data": "0x0902f1ac"}, hex(start_blk)], "init_res")
    cur_r0 = int(r0_init[2:66], 16)
    cur_r1 = int(r0_init[66:130], 16)
    all_syncs.append({
        "blockNumber": start_blk,
        "transactionIndex": -1,
        "logIndex": -1,
        "r0": cur_r0,
        "r1": cur_r1,
        "price_net": (cur_r0 / 1e6) / (cur_r1 / 1e9)
    })
    
    for i, d in enumerate(day_keys):
        b_start = days[d]["first_block"]
        b_end = days[day_keys[i+1]]["first_block"] - 1 if i+1 < len(day_keys) else FZ
        logs = d_rpc.call("eth_getLogs", [{
            "address": PAIR_V2,
            "topics": [SYNC_TOPIC],
            "fromBlock": hex(b_start),
            "toBlock": hex(b_end)
        }], f"sync_logs_{d}")
        print(f"  Day {d} (blocks {b_start}..{b_end}): {len(logs)} sync events")
        for log in logs:
            b_num = int(log["blockNumber"], 16)
            tx_idx = int(log["transactionIndex"], 16)
            lg_idx = int(log["logIndex"], 16)
            data = log["data"]
            # Uniswap V2 Sync data: uint112 reserve0, uint112 reserve1
            r0 = int(data[2:66], 16)
            r1 = int(data[66:130], 16)
            p_net = (r0 / 1e6) / (r1 / 1e9)
            all_syncs.append({
                "blockNumber": b_num,
                "transactionIndex": tx_idx,
                "logIndex": lg_idx,
                "r0": r0,
                "r1": r1,
                "price_net": p_net
            })
            
    print(f"Total V2 Sync events recorded: {len(all_syncs)}")
    all_syncs.sort(key=lambda s: (s["blockNumber"], s["transactionIndex"], s["logIndex"]))
    sync_keys = [(s["blockNumber"], s["transactionIndex"], s["logIndex"]) for s in all_syncs]
    
    # 2. Daily anchor index points for interpolation
    anchor_blocks = []
    anchor_indices = []
    for d in day_keys:
        b = days[d]["first_block"]
        idx_raw = d_rpc.ecs(WSNET, "0x2986c0e5", b, f"anchor_idx_{b}")
        anchor_blocks.append(b)
        anchor_indices.append(int(idx_raw, 16))
    anchor_blocks.append(FZ)
    idx_fz = d_rpc.ecs(WSNET, "0x2986c0e5", FZ, "anchor_idx_fz")
    anchor_indices.append(int(idx_fz, 16))
    
    def get_interpolated_index(blk):
        if blk <= anchor_blocks[0]: return anchor_indices[0]
        if blk >= anchor_blocks[-1]: return anchor_indices[-1]
        idx = bisect.bisect_right(anchor_blocks, blk)
        b0, b1 = anchor_blocks[idx-1], anchor_blocks[idx]
        v0, v1 = anchor_indices[idx-1], anchor_indices[idx]
        frac = (blk - b0) / (b1 - b0)
        return v0 + frac * (v1 - v0)
        
    # 3. Load 1,629 swaps
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_step4_result.json"), "r") as f:
        step4_data = json.load(f)
    events = step4_data["v3_swaps"]["events"]
    print(f"Loaded {len(events)} V3 swaps from probe_step4_result.json")
    
    analyzed_swaps = []
    for ev in events:
        b_num = ev["blockNumber"]
        tx_idx = ev.get("transactionIndex", 0)
        lg_idx = ev.get("logIndex", 0)
        tx_hash = ev["transactionHash"]
        d = ev["data"]
        
        spX96 = int(d[130:194], 16)
        ratio = (spX96 / (2**96)) ** 2
        price_wwsnet = (1e12 / ratio) if ratio > 0 else 0
        
        if price_wwsnet <= 0:
            continue
            
        # Find latest V2 price at or before this swap
        swap_key = (b_num, tx_idx, lg_idx)
        pos = bisect.bisect_right(sync_keys, swap_key)
        if pos == 0:
            v2_state = all_syncs[0]
        else:
            v2_state = all_syncs[pos - 1]
            
        price_net = v2_state["price_net"]
        ws_idx = get_interpolated_index(b_num)
        
        # Theoretical redemption value:
        # 1 WWSNET = (ws_idx / 1e9) NET
        # In V2, 1 NET = price_net USDG
        theo_val_pretax = (ws_idx / 1e9) * price_net
        theo_val_posttax = theo_val_pretax * 0.95
        
        # Discount definition:
        # Discount Rate = (theo_val_posttax - price_wwsnet) / theo_val_posttax
        # Ratio = price_wwsnet / theo_val_posttax
        discount_rate = (theo_val_posttax - price_wwsnet) / theo_val_posttax
        price_ratio = price_wwsnet / theo_val_posttax
        spread_over_v3 = (theo_val_posttax - price_wwsnet) / price_wwsnet
        
        analyzed_swaps.append({
            "blockNumber": b_num,
            "transactionIndex": tx_idx,
            "transactionHash": tx_hash,
            "day": ev["day"],
            "v3_price_wwsnet": price_wwsnet,
            "v2_price_net": price_net,
            "wsnet_index_interp": ws_idx,
            "theo_val_pretax": theo_val_pretax,
            "theo_val_posttax": theo_val_posttax,
            "discount_rate": discount_rate,
            "discount_rate_pct": discount_rate * 100,
            "price_ratio": price_ratio,
            "spread_over_v3_pct": spread_over_v3 * 100
        })
        
    # Sort by discount_rate descending (largest discount = lowest V3 price compared to post-tax value)
    analyzed_swaps.sort(key=lambda x: x["discount_rate"], reverse=True)
    
    top10 = analyzed_swaps[:10]
    print("\n--- TOP 10 LARGEST V3 DISCOUNTS (vs Post-Tax Redemption Value) ---")
    for rank, item in enumerate(top10, 1):
        # Fetch exact on-chain index for top 10 to ensure zero-error precision
        exact_idx = int(d_rpc.ecs(WSNET, "0x2986c0e5", item["blockNumber"], f"exact_idx_{item['blockNumber']}"), 16)
        item["wsnet_index_exact"] = exact_idx
        # recompute with exact index
        item["theo_val_pretax_exact"] = (exact_idx / 1e9) * item["v2_price_net"]
        item["theo_val_posttax_exact"] = item["theo_val_pretax_exact"] * 0.95
        item["discount_rate_exact"] = (item["theo_val_posttax_exact"] - item["v3_price_wwsnet"]) / item["theo_val_posttax_exact"]
        item["discount_rate_pct_exact"] = item["discount_rate_exact"] * 100
        item["spread_over_v3_pct_exact"] = ((item["theo_val_posttax_exact"] - item["v3_price_wwsnet"]) / item["v3_price_wwsnet"]) * 100
        
        print(f"Rank {rank}: Block {item['blockNumber']} (Day {item['day']}) | Tx: {item['transactionHash']}")
        print(f"  V3 Price: {item['v3_price_wwsnet']:.4f} USDG | Post-tax Value: {item['theo_val_posttax_exact']:.4f} USDG")
        print(f"  Discount Rate: {item['discount_rate_pct_exact']:+.2f}% | Spread over V3: {item['spread_over_v3_pct_exact']:+.2f}%")
        print(f"  V3/PostTax Ratio: {item['v3_price_wwsnet']/item['theo_val_posttax_exact']:.4f}")
        
    out_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "top10_v3_discounts.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({
            "total_swaps_scanned": len(analyzed_swaps),
            "window_freeze_block": FZ,
            "v2_syncs_tracked": len(all_syncs),
            "top10_discounts": top10
        }, f, indent=2)
    print(f"\nSaved top 10 discount points to {out_file}")

if __name__ == "__main__":
    main()
