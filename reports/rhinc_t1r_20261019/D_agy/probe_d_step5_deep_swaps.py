import json, os, sys, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import d_rpc

FZ = 92414432
V3_POOL_WWSNET_USDG = "0x8315627976cab8bd937eb53d44d009e265d0e4dc"
WWSNET = "0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA"
WSNET = "0xb773ec2C326B7f98a5a83fc098825492F020a4c7"
NET = "0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf"
STAKING = "0xB078cc304A0B264C5F3680DC0488954ACcd02E87"
USDG = "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168"
PAIR_V2 = "0x59F95461E68e0c77605299791E1449f175165B54"

def parse_swap_log(data, topics):
    # Swap log layout:
    # topics[0]: Swap event topic
    # topics[1]: sender (address)
    # topics[2]: recipient (address)
    # data: amount0 (int256), amount1 (int256), sqrtPriceX96 (uint160), liquidity (uint128), tick (int24)
    sender = "0x" + topics[1][-40:]
    recipient = "0x" + topics[2][-40:]
    
    # decode int256
    def to_int256(h):
        val = int(h, 16)
        if val >= (1 << 255):
            val -= (1 << 256)
        return val

    a0_raw = to_int256(data[2:66])
    a1_raw = to_int256(data[66:130])
    sqrtPriceX96 = int(data[130:194], 16)
    liquidity = int(data[194:258], 16)
    tick_raw = to_int256(data[258:322])
    
    return {
        "sender": sender,
        "recipient": recipient,
        "amount0_raw": a0_raw, # USDG
        "amount1_raw": a1_raw, # WWSNET
        "sqrtPriceX96": sqrtPriceX96,
        "liquidity": liquidity,
        "tick": tick_raw
    }

def analyze_swaps():
    print("--- Loading Step 4 Swap Events & Analyzing Transactions ---")
    step4_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_step4_result.json")
    with open(step4_file, "r", encoding="utf-8") as f:
        step4_data = json.load(f)
    
    events = step4_data["v3_swaps"]["events"]
    print(f"Total raw swap events to analyze: {len(events)}")
    
    # We will sample representative txs and check:
    # 1. Price distribution across the window
    # 2. Check if any tx interacts with WWSNET unwrap or STAKING unstake
    # To avoid huge RPC calls, we analyze price on all 1629 events (offline since data has sqrtPriceX96!),
    # and sample 20 interesting transactions for receipt / trace inspection!
    
    parsed_swaps = []
    
    # Track min and max price of WWSNET in USDG
    min_price = 1e9
    max_price = 0
    min_event = None
    max_event = None
    
    for ev in events:
        # In step4 we only saved data and topics? Let's check event fields
        # If topics were not in event, let's parse data
        d = ev["data"]
        # In V3 swap:
        # amount0: offset 0..64
        # amount1: 64..128
        # sqrtPriceX96: 128..192
        # liquidity: 192..256
        # tick: 256..320
        def to_int256(h):
            val = int(h, 16)
            if val >= (1 << 255): val -= (1 << 256)
            return val
        a0 = to_int256(d[2:66])
        a1 = to_int256(d[66:130])
        spX96 = int(d[130:194], 16)
        liq = int(d[194:258], 16)
        tick = to_int256(d[258:322])
        
        # Calculate spot price in USDG per WWSNET
        # ratio = (spX96 / 2^96)^2  (raw WWSNET per raw USDG)
        # 1 WWSNET = (1 / ratio) * 1e-12 USDG
        ratio = (spX96 / (2**96)) ** 2
        price_wwsnet_usdg = (1.0 / ratio) * 1e-12 if ratio > 0 else 0
        
        if price_wwsnet_usdg < min_price and price_wwsnet_usdg > 0:
            min_price = price_wwsnet_usdg
            min_event = {**ev, "price": price_wwsnet_usdg, "amount0": a0, "amount1": a1}
        if price_wwsnet_usdg > max_price:
            max_price = price_wwsnet_usdg
            max_event = {**ev, "price": price_wwsnet_usdg, "amount0": a0, "amount1": a1}
            
        parsed_swaps.append({
            "blockNumber": ev["blockNumber"],
            "txHash": ev["transactionHash"],
            "amount0_usdg": a0 / 1e6,
            "amount1_wwsnet": a1 / 1e18,
            "price_usdg": price_wwsnet_usdg,
            "day": ev["day"]
        })

    print(f"Swap Price Summary across 1,629 Swaps (7 UTC Days + 10-19):")
    print(f"  Min Price: {min_price:.4f} USDG / WWSNET (in block {min_event['blockNumber']}, tx {min_event['transactionHash']})")
    print(f"  Max Price: {max_price:.4f} USDG / WWSNET (in block {max_event['blockNumber']}, tx {max_event['transactionHash']})")
    
    # Now let's inspect the MIN PRICE transaction and MAX PRICE transaction
    # and a few others to see if anyone performed unwrap/unstake or atomic arbitrage!
    sample_hashes = [min_event["transactionHash"], max_event["transactionHash"]]
    # Add a few random ones from different days
    day_seen = set()
    for s in parsed_swaps:
        if s["day"] not in day_seen:
            sample_hashes.append(s["txHash"])
            day_seen.add(s["day"])
    sample_hashes = list(set(sample_hashes))[:10]
    
    receipts_info = []
    for th in sample_hashes:
        rec = d_rpc.call("eth_getTransactionReceipt", [th], f"receipt_{th[:10]}")
        tx = d_rpc.call("eth_getTransactionByHash", [th], f"tx_{th[:10]}")
        
        # Check logs in receipt to see which contracts were touched
        contracts_touched = set()
        for log in rec.get("logs", []):
            contracts_touched.add(log.get("address", "").lower())
            
        has_wwsnet = WWSNET.lower() in contracts_touched
        has_wsnet = WSNET.lower() in contracts_touched
        has_net = NET.lower() in contracts_touched
        has_staking = STAKING.lower() in contracts_touched
        has_v2 = PAIR_V2.lower() in contracts_touched
        
        is_atomic_arb = (has_wwsnet and (has_wsnet or has_net or has_staking) and has_v2)
        
        info = {
            "txHash": th,
            "blockNumber": int(rec.get("blockNumber", "0x0"), 16),
            "from": rec.get("from"),
            "to": rec.get("to"),
            "status": rec.get("status"),
            "gasUsed": int(rec.get("gasUsed", "0x0"), 16),
            "contracts_touched": list(contracts_touched),
            "has_v3_pool": V3_POOL_WWSNET_USDG.lower() in contracts_touched,
            "has_wwsnet": has_wwsnet,
            "has_wsnet": has_wsnet,
            "has_net": has_net,
            "has_staking": has_staking,
            "has_v2_pair": has_v2,
            "is_atomic_arb": is_atomic_arb
        }
        receipts_info.append(info)
        print(f"Sample Tx {th[:12]}... (block {info['blockNumber']}):")
        print(f"  from={info['from']}, to={info['to']}, gasUsed={info['gasUsed']}")
        print(f"  has_wwsnet={has_wwsnet}, has_staking={has_staking}, has_v2={has_v2} -> is_atomic_arb={is_atomic_arb}")

    out_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_step5_result.json")
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({
            "min_price": min_price,
            "min_event": min_event,
            "max_price": max_price,
            "max_event": max_event,
            "sample_receipts": receipts_info,
            "swaps_count": len(parsed_swaps),
            "parsed_swaps": parsed_swaps[:100], # save first 100 for inspection
            "total_rpc_calls": d_rpc.count()
        }, f, indent=2)
    print(f"\nStep 5 probe saved to {out_file}, total RPC calls: {d_rpc.count()}")

if __name__ == "__main__":
    analyze_swaps()
