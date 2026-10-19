import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import d_rpc

V3_POOL = "0x8315627976cab8bd937eb53d44d009e265d0e4dc".lower()
USDG = "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168".lower()
WWSNET = "0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA".lower()
WSNET = "0xb773ec2C326B7f98a5a83fc098825492F020a4c7".lower()
NET = "0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf".lower()
PAIR_V2 = "0x59F95461E68e0c77605299791E1449f175165B54".lower()
STAKING = "0xB078cc304A0B264C5F3680DC0488954ACcd02E87".lower()

DUMP_TX = "0xcbadceb35c5805edc3cb9af7fda0fdec8324be0e27a1d8b2b5e0cde515af493e".lower()

def main():
    print("=== Analyzing Blocks 89101399 and 89101400 ===")
    
    # 1. Block 89101399
    b399 = d_rpc.call("eth_getBlockByNumber", [hex(89101399), True], "get_b399")
    txs399 = b399["transactions"]
    dump_idx = -1
    for i, tx in enumerate(txs399):
        if tx["hash"].lower() == DUMP_TX:
            dump_idx = i
            break
    print(f"Dump tx found at index {dump_idx} in block 89101399 (total {len(txs399)} txs).")
    
    # Check if any subsequent tx in 89101399 touched V3 pool
    v3_after_dump_in_399 = []
    for i in range(dump_idx + 1, len(txs399)):
        tx = txs399[i]
        # check to address
        to = (tx.get("to") or "").lower()
        tx_hash = tx["hash"]
        receipt = d_rpc.call("eth_getTransactionReceipt", [tx_hash], f"rcpt_{tx_hash[:10]}")
        # check if receipt logs touch V3 pool
        touched = (to == V3_POOL)
        for log in receipt.get("logs", []):
            if log.get("address", "").lower() == V3_POOL:
                touched = True
                break
        if touched:
            v3_after_dump_in_399.append((i, tx_hash))
            
    print(f"V3 pool touches after dump tx in block 89101399: {len(v3_after_dump_in_399)}")
    for idx, th in v3_after_dump_in_399:
        print(f"  Index {idx}: {th}")
        
    # 2. Block 89101400
    b400 = d_rpc.call("eth_getBlockByNumber", [hex(89101400), True], "get_b400")
    txs400 = b400["transactions"]
    print(f"Block 89101400 total txs: {len(txs400)}")
    
    v3_touches_in_400 = []
    for i, tx in enumerate(txs400):
        to = (tx.get("to") or "").lower()
        tx_hash = tx["hash"]
        receipt = d_rpc.call("eth_getTransactionReceipt", [tx_hash], f"rcpt400_{tx_hash[:10]}")
        touched = (to == V3_POOL)
        for log in receipt.get("logs", []):
            if log.get("address", "").lower() == V3_POOL:
                touched = True
                break
        if touched:
            v3_touches_in_400.append((i, tx_hash, tx, receipt))
            
    print(f"V3 pool touches in block 89101400: {len(v3_touches_in_400)}")
    for idx, th, tx, rcpt in v3_touches_in_400:
        print(f"  Index {idx}: {th} (from: {tx['from']}, to: {tx['to']})")
        
    # The next tx touching V3 pool after the dump tx!
    if v3_after_dump_in_399:
        next_touch_tx = v3_after_dump_in_399[0][1]
        print(f"NEXT TOUCH TX IS IN 89101399: {next_touch_tx}")
    else:
        next_touch_tx = v3_touches_in_400[0][1]
        print(f"NEXT TOUCH TX IS IN 89101400: {next_touch_tx}")
        
    # Now inspect the buyback tx (0x0c9c0d4f...) in detail
    buyback_tx = None
    buyback_rcpt = None
    for idx, th, tx, rcpt in v3_touches_in_400:
        if th.lower().startswith("0x0c9c0d4f"):
            buyback_tx = tx
            buyback_rcpt = rcpt
            break
            
    if not buyback_tx:
        # maybe search all txs in 400 for prefix 0x0c9c0d4f
        for tx in txs400:
            if tx["hash"].lower().startswith("0x0c9c0d4f"):
                buyback_tx = tx
                buyback_rcpt = d_rpc.call("eth_getTransactionReceipt", [tx["hash"]], "rcpt_buyback")
                break
                
    full_hash = buyback_tx["hash"]
    print(f"\n=== Detailed Analysis of Buyback Tx: {full_hash} ===")
    print(f"Block Number: {int(buyback_tx['blockNumber'], 16)}")
    print(f"Transaction Index: {int(buyback_tx['transactionIndex'], 16)}")
    print(f"From (Sender): {buyback_tx['from']}")
    print(f"To (Recipient): {buyback_tx['to']}")
    print(f"Value: {int(buyback_tx['value'], 16)}")
    print(f"Gas: {int(buyback_tx['gas'], 16)}")
    print(f"Gas Price: {int(buyback_tx['gasPrice'], 16)}")
    print(f"Gas Used: {int(buyback_rcpt['gasUsed'], 16)}")
    print(f"Status: {int(buyback_rcpt['status'], 16)}")
    
    # Check sender code length (EOA or Contract?)
    from_code = d_rpc.ecs(buyback_tx["from"], "0x", int(buyback_tx['blockNumber'], 16), "from_code")
    from_code_len = 0
    # eth_getCode:
    from_code_res = d_rpc.call("eth_getCode", [buyback_tx["from"], buyback_tx['blockNumber']], "get_code_from")
    from_is_contract = len(from_code_res) > 2
    print(f"Sender {buyback_tx['from']} code length: {len(from_code_res)//2 - 1} bytes (Is contract: {from_is_contract})")
    
    to_code_res = d_rpc.call("eth_getCode", [buyback_tx["to"], buyback_tx['blockNumber']], "get_code_to")
    print(f"Recipient/To {buyback_tx['to']} code length: {len(to_code_res)//2 - 1} bytes")
    
    # Analyze logs
    print(f"\n--- Logs in Receipt ({len(buyback_rcpt['logs'])} logs) ---")
    touched_addresses = set()
    usdg_transfers = []
    net_transfers = []
    wwsnet_transfers = []
    wsnet_transfers = []
    v3_swaps = []
    
    TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
    SWAP_V3_TOPIC = "0xc42079f94a6350d7e6235f29174924f9d5fb82df412d02f8dd3708ec49f12942"
    
    for log_idx, log in enumerate(buyback_rcpt['logs']):
        laddr = log['address'].lower()
        touched_addresses.add(laddr)
        topics = log.get('topics', [])
        data = log.get('data', '')
        
        name = "Unknown"
        if laddr == USDG: name = "USDG"
        elif laddr == WWSNET: name = "WWSNET"
        elif laddr == WSNET: name = "WSNET"
        elif laddr == NET: name = "NET"
        elif laddr == V3_POOL: name = "V3_POOL"
        elif laddr == PAIR_V2: name = "V2_PAIR"
        elif laddr == STAKING: name = "STAKING"
        
        print(f"Log #{log_idx} on {name} ({laddr}):")
        if topics and topics[0].lower() == TRANSFER_TOPIC:
            src = "0x" + topics[1][-40:]
            dst = "0x" + topics[2][-40:]
            val = int(data, 16)
            print(f"  Transfer from {src} to {dst}: {val}")
            if laddr == USDG:
                usdg_transfers.append({"from": src, "to": dst, "val": val, "val_human": val / 1e6})
            elif laddr == NET:
                net_transfers.append({"from": src, "to": dst, "val": val, "val_human": val / 1e9})
            elif laddr == WWSNET:
                wwsnet_transfers.append({"from": src, "to": dst, "val": val, "val_human": val / 1e18})
            elif laddr == WSNET:
                wsnet_transfers.append({"from": src, "to": dst, "val": val, "val_human": val / 1e9})
        elif topics and topics[0].lower() == SWAP_V3_TOPIC:
            print(f"  V3 Swap Event!")
            v3_swaps.append({"address": laddr, "topics": topics, "data": data})
        else:
            print(f"  Topic0: {topics[0] if topics else 'None'}")
            
    # Check if debug_traceTransaction is supported
    trace_res = None
    try:
        trace_res = d_rpc.call("debug_traceTransaction", [full_hash, {"tracer": "callTracer"}], "trace_buyback")
        print("debug_traceTransaction SUCCESS!")
    except Exception as e:
        print(f"debug_traceTransaction failed: {e}")
        try:
            trace_res = d_rpc.call("trace_transaction", [full_hash], "trace_tx")
            print("trace_transaction SUCCESS!")
        except Exception as e2:
            print(f"trace_transaction failed: {e2}")

    out_data = {
        "dump_tx": DUMP_TX,
        "dump_block": 89101399,
        "dump_idx": dump_idx,
        "v3_after_dump_in_399": v3_after_dump_in_399,
        "next_touch_tx": next_touch_tx,
        "buyback_full_hash": full_hash,
        "buyback_tx": buyback_tx,
        "buyback_rcpt": buyback_rcpt,
        "from_is_contract": from_is_contract,
        "usdg_transfers": usdg_transfers,
        "net_transfers": net_transfers,
        "wwsnet_transfers": wwsnet_transfers,
        "wsnet_transfers": wsnet_transfers,
        "v3_swaps": v3_swaps,
        "has_v2_pair_interaction": (PAIR_V2 in touched_addresses),
        "has_staking_interaction": (STAKING in touched_addresses),
        "has_unwrap_interaction": (WWSNET in touched_addresses and any("0xde0e9a3e" in str(log) for log in buyback_rcpt['logs'])),
        "trace": trace_res
    }
    
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "buyback_investigation.json"), "w", encoding="utf-8") as f:
        json.dump(out_data, f, indent=2)
    print("Saved investigation to buyback_investigation.json")

if __name__ == "__main__":
    main()
