#!/usr/bin/env python3
"""
Starknet N-002 Atomic Arbitrage Census & Raw Collector
Scope: Starknet mainnet only.
Method:
  - Query blocks / events in the last 24h window.
  - Extract transactions, receipts, and events.
  - Filter for transactions interacting with >= 2 DEX swap events.
  - Compute sender asset balance deltas via ERC20 Transfer events.
  - Record gas fees (actual_fee in FRI or WEI), execution status (SUCCEEDED / REVERTED), sender address.
  - Save raw RPC responses as gzip in data directory.
"""

import os
import sys
import time
import json
import gzip
import random
import hashlib
import argparse
import urllib.request
import urllib.error

TRANSFER_SELECTOR = "0x99cd8bde557814842a3121e8ddfd433a539b8c9f14bf31ebf108d12e6196e9"

# Known DEX Core / Factory / Router / Pool contracts on Starknet Mainnet
KNOWN_DEX_CORE = {
    # Ekubo Core (handles all pools)
    "0x00000005dd3d2f4429af886cd1a3b08289dbcea99a294197e9eb43b0e0325b4b": "Ekubo",
    "0x05dd3d2f4429af886cd1a3b08289dbcea99a294197e9eb43b0e0325b4b": "Ekubo",
    "0x5dd3d2f4429af886cd1a3b08289dbcea99a294197e9eb43b0e0325b4b": "Ekubo",
    # JediSwap v1
    "0x0dad44c139a476c7a17fc8141e6db680e9abc9f56fe249a105094c44382c2fd": "JediSwapV1Factory",
    "0x041fd22b238fa21cfcf5dd45a8548974d8263b3a531a60388411c5e230f97023": "JediSwapV1Router",
    # JediSwap v2
    "0x01aa950c9b974294787de8df8880ecf668840a6ab8fa8290bf2952212b375148": "JediSwapV2Factory",
    "0x04ba0de31008f4e3edd42b3c31db8f49490505885d684b78f5aa1572850b3a5a": "JediSwapV2FactoryOld",
    # 10KSwap
    "0x01c0a36e26a8f822e0d81f20a5a562b16a8f8a3dfd99801367dd2aea8f1a87a2": "10KSwapFactory",
    "0x07a6f98c03379b9513ca039021ec87dbfa0ac3053c45d88ecd5b504539b2d3c2": "10KSwapRouter",
    # Nostra Pools
    "0x02a93ef8c7679a5f9b1fcf7286a6e1cadf2e9192be4bcb5cb2d1b39062697527": "NostraPoolsFactory",
    "0x04287c2ced065067b52473d405a16aa1307d34b3fb11c362d297f04008248a79": "NostraMoneyMarket",
    # Haiko
    "0x038925b0bcf4dce081042ca26a96300d9e181b910328db54a6c89e5451503f5": "HaikoMarketManager",
    # Aggregators commonly routing multi-DEX
    "0x04270219d365d6b017231b52e92b3fb5d7c8378b05e9abc97724537a80e93b0f": "AVNUExchange",
    "0x00f6f4cf62e3c010e0a618b88431648b2018618bc09c410509440510b21588d2": "FibrousRouter",
}

# Known Swap event selectors
SWAP_EVENT_SELECTORS = {
    "0x157717768aca88da4ac4279765f09f4d0151823d573537fbbeb950cdbd9a870": "EkuboSwap",
    "0xe316f0d9d2a3affa97de1d99bb2aac0538e2666d0d8545545ead241ef0ccab": "StandardSwap",
}

def normalize_hex(val: str) -> str:
    if not val:
        return ""
    val = val.lower().strip()
    if val.startswith("0x"):
        val = val[2:]
    return "0x" + val.lstrip("0").zfill(1)

# Pre-normalized known addresses
NORMALIZED_DEX_MAP = {normalize_hex(k): v for k, v in KNOWN_DEX_CORE.items()}

class StarknetRPCClient:
    def __init__(self, rpc_url: str, delay_sec: float = 0.5):
        self.rpc_url = rpc_url
        self.delay_sec = delay_sec
        self.last_call_time = 0.0

    def call(self, method: str, params: list or dict, retries: int = 5):
        payload = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode("utf-8")
        req = urllib.request.Request(self.rpc_url, data=payload, headers={"Content-Type": "application/json", "User-Agent": "curl/8.0"})
        
        backoff = 1.0
        for attempt in range(retries):
            # rate limiting
            now = time.time()
            elapsed = now - self.last_call_time
            if elapsed < self.delay_sec:
                time.sleep(self.delay_sec - elapsed)
            
            try:
                self.last_call_time = time.time()
                with urllib.request.urlopen(req, timeout=15) as resp:
                    raw_data = resp.read()
                    data = json.loads(raw_data.decode("utf-8"))
                    if "error" in data:
                        raise ValueError(f"RPC Error: {data['error']}")
                    return data.get("result"), raw_data
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:
                    time.sleep(backoff)
                    backoff *= 2.0
                    continue
                raise
            except Exception as e:
                time.sleep(backoff)
                backoff *= 2.0
                if attempt == retries - 1:
                    raise
        raise TimeoutError(f"RPC {method} failed after {retries} retries")

def parse_u256(data_slice: list) -> int:
    if len(data_slice) >= 2:
        try:
            low = int(data_slice[0], 16)
            high = int(data_slice[1], 16)
            return low + (high << 128)
        except Exception:
            return 0
    elif len(data_slice) == 1:
        try:
            return int(data_slice[0], 16)
        except Exception:
            return 0
    return 0

def analyze_receipt(receipt: dict, sender_address: str):
    """
    Analyzes transaction receipt for:
    1. DEX swap events and interacting contracts
    2. ERC20 Transfer events touching the sender
    3. Asset balance deltas for sender
    """
    events = receipt.get("events", [])
    dex_interactions = set()
    transfer_deltas = {}  # token -> net delta
    sender_norm = normalize_hex(sender_address)

    for ev in events:
        from_addr = normalize_hex(ev.get("from_address", ""))
        keys = ev.get("keys", [])
        data = ev.get("data", [])
        
        # Check if emitting contract is a known DEX or aggregator
        if from_addr in NORMALIZED_DEX_MAP:
            dex_interactions.add(NORMALIZED_DEX_MAP[from_addr])
        
        if keys:
            key0 = keys[0].lower()
            # Check for Swap event selector
            if key0 in SWAP_EVENT_SELECTORS:
                dex_interactions.add(SWAP_EVENT_SELECTORS[key0])
            
            # Check for Transfer event selector
            if key0 == TRANSFER_SELECTOR.lower():
                token = from_addr
                t_from = normalize_hex(keys[1]) if len(keys) > 1 else ""
                t_to = normalize_hex(keys[2]) if len(keys) > 2 else ""
                amount = parse_u256(data)
                
                if t_from == sender_norm:
                    transfer_deltas[token] = transfer_deltas.get(token, 0) - amount
                if t_to == sender_norm:
                    transfer_deltas[token] = transfer_deltas.get(token, 0) + amount

    is_multi_dex = len(dex_interactions) >= 2
    
    # Check atomic cycle condition:
    # All non-zero deltas >= 0 (or >= -dust), at least one > 0
    # Dust threshold: 1000 wei / raw units
    has_positive = False
    all_non_negative = True
    for token, d in transfer_deltas.items():
        if d > 1000:
            has_positive = True
        elif d < -1000:
            all_non_negative = False

    is_atomic_arb = is_multi_dex and has_positive and all_non_negative

    return {
        "dex_interactions": list(dex_interactions),
        "is_multi_dex": is_multi_dex,
        "transfer_deltas": transfer_deltas,
        "is_atomic_arb": is_atomic_arb
    }

def run_collection(args):
    data_dir = args.data_dir
    os.makedirs(data_dir, exist_ok=True)
    raw_dir = os.path.join(data_dir, "raw")
    os.makedirs(raw_dir, exist_ok=True)

    client = StarknetRPCClient(args.rpc_url, delay_sec=args.delay)
    
    # Get latest block
    latest_block_data, _ = client.call("starknet_getBlockWithTxHashes", ["latest"])
    latest_num = latest_block_data["block_number"]
    latest_ts = latest_block_data["timestamp"]
    
    # Target 24h window (avg block time ~1.87s, 24h ~ 46200 blocks)
    blocks_24h = int(86400 / 1.87)
    start_block = max(0, latest_num - blocks_24h)
    if args.start_block:
        start_block = args.start_block
    if args.end_block:
        latest_num = args.end_block

    print(f"Collection Window: Block [{start_block} .. {latest_num}] (Total {latest_num - start_block + 1} blocks)")
    print(f"Sampling: seed={args.seed}, sample_blocks={args.sample_blocks}")

    rng = random.Random(args.seed)
    all_blocks = list(range(start_block, latest_num + 1))
    
    if args.sample_blocks and args.sample_blocks < len(all_blocks):
        sampled_block_nums = sorted(rng.sample(all_blocks, args.sample_blocks))
        sampling_rate = round(args.sample_blocks / len(all_blocks), 6)
    else:
        sampled_block_nums = all_blocks
        sampling_rate = 1.0

    print(f"Selected {len(sampled_block_nums)} blocks to inspect. Sampling rate: {sampling_rate * 100:.2f}%")

    collected_records = []
    arb_candidates = []
    total_tx_inspected = 0
    total_reverted = 0
    total_succeeded = 0

    start_wall = time.time()
    max_wall_time = args.max_wall_hours * 3600

    for idx, b_num in enumerate(sampled_block_nums):
        if time.time() - start_wall > max_wall_time:
            print(f"Reached max wall time {args.max_wall_hours}h. Stopping collection.")
            break

        try:
            b_data, b_raw = client.call("starknet_getBlockWithTxs", [{"block_number": b_num}])
        except Exception as e:
            print(f"Block {b_num} fetch error: {e}")
            continue

        # Save raw block
        raw_b_path = os.path.join(raw_dir, f"block_{b_num}.json.gz")
        with gzip.open(raw_b_path, "wb") as f:
            f.write(b_raw)

        txs = b_data.get("transactions", [])
        b_ts = b_data.get("timestamp")

        for tx in txs:
            tx_hash = tx.get("transaction_hash")
            sender = tx.get("sender_address", "")
            tx_type = tx.get("type")
            total_tx_inspected += 1

            if not tx_hash or tx_type != "INVOKE":
                continue

            # Fetch receipt
            try:
                receipt, r_raw = client.call("starknet_getTransactionReceipt", [tx_hash])
            except Exception as e:
                print(f"Receipt fetch error {tx_hash}: {e}")
                continue

            exec_status = receipt.get("execution_status", "UNKNOWN")
            actual_fee = receipt.get("actual_fee", {})
            if exec_status == "REVERTED":
                total_reverted += 1
            elif exec_status == "SUCCEEDED":
                total_succeeded += 1

            # Save raw receipt
            raw_r_path = os.path.join(raw_dir, f"receipt_{tx_hash[:16]}.json.gz")
            with gzip.open(raw_r_path, "wb") as f:
                f.write(r_raw)

            analysis = analyze_receipt(receipt, sender)

            rec = {
                "block_number": b_num,
                "block_timestamp": b_ts,
                "tx_hash": tx_hash,
                "sender": sender,
                "execution_status": exec_status,
                "actual_fee": actual_fee,
                "dex_interactions": analysis["dex_interactions"],
                "is_multi_dex": analysis["is_multi_dex"],
                "transfer_deltas": {k: str(v) for k, v in analysis["transfer_deltas"].items()},
                "is_atomic_arb": analysis["is_atomic_arb"],
                "raw_sha256": hashlib.sha256(r_raw).hexdigest()
            }
            collected_records.append(rec)

            if analysis["is_atomic_arb"] or analysis["is_multi_dex"]:
                arb_candidates.append(rec)
                print(f"Candidate found! tx={tx_hash} dexes={analysis['dex_interactions']} arb={analysis['is_atomic_arb']}")

        if (idx + 1) % 10 == 0 or idx == len(sampled_block_nums) - 1:
            print(f"Progress: {idx+1}/{len(sampled_block_nums)} blocks, {total_tx_inspected} txs, {len(arb_candidates)} multi-DEX/arb candidates")

    # Write summary dataset
    summary_path = os.path.join(data_dir, "collection_summary.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump({
            "utc_end": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "start_block": start_block,
            "end_block": latest_num,
            "sampled_blocks_count": len(sampled_block_nums),
            "sampling_rate": sampling_rate,
            "seed": args.seed,
            "total_tx_inspected": total_tx_inspected,
            "total_succeeded": total_succeeded,
            "total_reverted": total_reverted,
            "arb_candidates_count": len(arb_candidates),
            "candidates": arb_candidates,
            "records_count": len(collected_records)
        }, f, indent=2, ensure_ascii=False)

    print(f"Summary written to {summary_path}")
    print(f"Inspection complete. Total TXs: {total_tx_inspected}, Succeeded: {total_succeeded}, Reverted: {total_reverted}, Arb Candidates: {len(arb_candidates)}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Starknet N-002 Raw Collector")
    parser.add_argument("--rpc-url", default="https://api.cartridge.gg/x/starknet/mainnet", help="Starknet JSON-RPC endpoint")
    parser.add_argument("--data-dir", default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk", help="Output directory")
    parser.add_argument("--delay", type=float, default=0.5, help="Delay between RPC calls in seconds (throttle)")
    parser.add_argument("--sample-blocks", type=int, default=100, help="Number of blocks to sample")
    parser.add_argument("--seed", type=int, default=20261010, help="Random seed for sampling")
    parser.add_argument("--start-block", type=int, default=None, help="Start block override")
    parser.add_argument("--end-block", type=int, default=None, help="End block override")
    parser.add_argument("--max-wall-hours", type=float, default=4.0, help="Maximum collection wall time in hours")
    args = parser.parse_args()

    run_collection(args)
