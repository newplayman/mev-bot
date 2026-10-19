import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import d_rpc

FZ = 92414432

# Load window.json
window_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "window.json")
with open(window_path, "r", encoding="utf-8") as f:
    WINDOW = json.load(f)

DAY_STARTS = WINDOW["day_start_blocks"]

V3_POOL_WWSNET_USDG = "0x8315627976cab8bd937eb53d44d009e265d0e4dc"
WWSNET = "0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA"
WSNET = "0xb773ec2C326B7f98a5a83fc098825492F020a4c7"
NET = "0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf"
USDG = "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168"
PAIR_V2 = "0x59F95461E68e0c77605299791E1449f175165B54"

SWAP_TOPIC_V3 = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

def get_day_ranges():
    days = [
        ("2026-10-12", DAY_STARTS["2026-10-12"]["first_block"], DAY_STARTS["2026-10-13"]["first_block"] - 1),
        ("2026-10-13", DAY_STARTS["2026-10-13"]["first_block"], DAY_STARTS["2026-10-14"]["first_block"] - 1),
        ("2026-10-14", DAY_STARTS["2026-10-14"]["first_block"], DAY_STARTS["2026-10-15"]["first_block"] - 1),
        ("2026-10-15", DAY_STARTS["2026-10-15"]["first_block"], DAY_STARTS["2026-10-16"]["first_block"] - 1),
        ("2026-10-16", DAY_STARTS["2026-10-16"]["first_block"], DAY_STARTS["2026-10-17"]["first_block"] - 1),
        ("2026-10-17", DAY_STARTS["2026-10-17"]["first_block"], DAY_STARTS["2026-10-18"]["first_block"] - 1),
        ("2026-10-18", DAY_STARTS["2026-10-18"]["first_block"], DAY_STARTS["2026-10-19"]["first_block"] - 1),
        ("2026-10-19", DAY_STARTS["2026-10-19"]["first_block"], FZ)
    ]
    return days

def scan_v3_swaps():
    print("--- Scanning V3 WWSNET/USDG Pool Swaps across 7 UTC days + 10-19 ---")
    days = get_day_ranges()
    results = {}
    total_swaps = 0
    all_swap_events = []
    
    for day, start_b, end_b in days:
        # eth_getLogs with chunking if needed, but per day is ~845k blocks
        # Let's query eth_getLogs for the V3 pool with topic0 = Swap
        # Archive node might handle it or need sub-chunks. Let's try single call per day first:
        try:
            logs = d_rpc.call("eth_getLogs", [{
                "address": V3_POOL_WWSNET_USDG,
                "topics": [SWAP_TOPIC_V3],
                "fromBlock": hex(start_b),
                "toBlock": hex(end_b)
            }], f"v3_swaps_{day}")
            cnt = len(logs)
            results[day] = {"start_block": start_b, "end_block": end_b, "swap_count": cnt}
            total_swaps += cnt
            if cnt > 0:
                print(f"  {day} ({start_b}..{end_b}): {cnt} SWAPS FOUND!")
                for l in logs:
                    all_swap_events.append({
                        "day": day,
                        "blockNumber": int(l["blockNumber"], 16),
                        "transactionHash": l["transactionHash"],
                        "logIndex": int(l["logIndex"], 16),
                        "data": l["data"]
                    })
            else:
                print(f"  {day} ({start_b}..{end_b}): 0 swaps")
        except Exception as e:
            print(f"  {day} query failed: {e}, will attempt subchunking")
            results[day] = {"error": str(e)}

    return {"by_day": results, "total_swaps": total_swaps, "events": all_swap_events}

def check_pool_liquidity_events():
    print("\n--- Checking V3 Pool Mint / Burn (Liquidity) Events across Full Window ---")
    start_b = DAY_STARTS["2026-10-12"]["first_block"]
    end_b = FZ
    # Mint: 0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde
    # Burn: 0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c
    MINT_TOPIC = "0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde"
    BURN_TOPIC = "0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c"
    
    mints = d_rpc.call("eth_getLogs", [{
        "address": V3_POOL_WWSNET_USDG,
        "topics": [MINT_TOPIC],
        "fromBlock": hex(start_b),
        "toBlock": hex(end_b)
    }], "v3_mints_window")
    
    burns = d_rpc.call("eth_getLogs", [{
        "address": V3_POOL_WWSNET_USDG,
        "topics": [BURN_TOPIC],
        "fromBlock": hex(start_b),
        "toBlock": hex(end_b)
    }], "v3_burns_window")
    
    print(f"  Window Mint events: {len(mints)}")
    print(f"  Window Burn events: {len(burns)}")
    return {"mints_count": len(mints), "burns_count": len(burns), "mints": mints, "burns": burns}

def main():
    swaps_data = scan_v3_swaps()
    liq_data = check_pool_liquidity_events()
    
    out_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_step4_result.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({
            "freeze_block": FZ,
            "v3_swaps": swaps_data,
            "v3_liquidity": liq_data,
            "total_rpc_calls": d_rpc.count()
        }, f, indent=2)
    print(f"\nStep 4 probe saved to {out_file}, total RPC calls: {d_rpc.count()}")

if __name__ == "__main__":
    main()
