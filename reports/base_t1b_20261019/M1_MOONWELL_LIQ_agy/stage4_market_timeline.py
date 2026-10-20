import json
import os
import sys
import time
from datetime import datetime, timezone
from typing import Dict, Any, List
from rpc_client import RPCClient

M_USDC = "0xedc817a28e8b93b03976fbd4a3ddbc9f7d176c22"
M_AERO = "0x73902f619ceb9b31fd8efecf435cbdf89e369ba6"

# Selectors verified on-chain
SEL_GET_CASH = "0x3b1d21a2"
SEL_TOTAL_BORROWS = "0x47bd3718"
SEL_TOTAL_RESERVES = "0x8f840ddd"
SEL_EXCHANGE_RATE = "0x182df0f5"
SEL_SUPPLY_RATE = "0xd3bd2c72"

START_BLOCK = 51536527  # 2026-09-20 00:00:00 UTC
END_BLOCK = 52832526    # 2026-10-19 23:59:59 UTC
START_TS = 1789862400   # 2026-09-20 00:00:00 UTC

def block_to_timestamp(block: int) -> int:
    return START_TS + (block - START_BLOCK) * 2

def timestamp_to_iso(ts: int) -> str:
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    return dt.strftime("%Y-%m-%d %H:%M:%S UTC")

def fetch_mtoken_state(token: str, block: int, rpc: RPCClient, decimals: int) -> Dict[str, Any]:
    hex_b = hex(block)
    cash_raw = rpc.eth_call(token, SEL_GET_CASH, hex_b)
    borrows_raw = rpc.eth_call(token, SEL_TOTAL_BORROWS, hex_b)
    reserves_raw = rpc.eth_call(token, SEL_TOTAL_RESERVES, hex_b)
    rate_raw = rpc.eth_call(token, SEL_EXCHANGE_RATE, hex_b)
    supply_rate_raw = rpc.eth_call(token, SEL_SUPPLY_RATE, hex_b)

    cash_int = int(cash_raw, 16) if cash_raw and cash_raw != "0x" else 0
    borrows_int = int(borrows_raw, 16) if borrows_raw and borrows_raw != "0x" else 0
    reserves_int = int(reserves_raw, 16) if reserves_raw and reserves_raw != "0x" else 0
    rate_int = int(rate_raw, 16) if rate_raw and rate_raw != "0x" else 0
    supply_rate_int = int(supply_rate_raw, 16) if supply_rate_raw and supply_rate_raw != "0x" else 0

    cash_norm = cash_int / (10 ** decimals)
    borrows_norm = borrows_int / (10 ** decimals)
    reserves_norm = reserves_int / (10 ** decimals)
    # exchangeRate has (18 - 8 + decimals) or mantissa decimals
    # For mUSDC (underlying 6 decimals, mToken 8 decimals): mantissa is 10**(18 + 6 - 8) = 10**16
    # exchangeRate = (totalCash + totalBorrows - totalReserves) / totalSupply
    # In Moonwell, exchangeRateStored is scaled by 1e18 or 1e16
    # supplyRatePerTimestamp is per second, annualized = rate * 31536000 / 1e18
    supply_apy = (supply_rate_int * 31536000) / 1e18

    ts = block_to_timestamp(block)

    return {
        "token": token,
        "block": block,
        "timestamp": ts,
        "utc_time": timestamp_to_iso(ts),
        "cash_raw": cash_int,
        "cash": round(cash_norm, 4),
        "borrows_raw": borrows_int,
        "borrows": round(borrows_norm, 4),
        "reserves_raw": reserves_int,
        "reserves": round(reserves_norm, 4),
        "exchange_rate_raw": rate_int,
        "exchange_rate": rate_int / 1e18, # will adjust based on token
        "supply_rate_per_sec_raw": supply_rate_int,
        "supply_apy_est": round(supply_apy, 6)
    }

def run_stage4(output_path: str, rpc: RPCClient):
    print("Starting Stage 4: Market Timeline Analysis...")
    # 1. Base 6h sampling for mUSDC (step = 10800 blocks)
    step_6h = 10800
    sample_blocks_6h = list(range(START_BLOCK, END_BLOCK + 1, step_6h))
    if sample_blocks_6h[-1] != END_BLOCK:
        sample_blocks_6h.append(END_BLOCK)

    print(f"Sampling mUSDC at 6h intervals ({len(sample_blocks_6h)} points)...")
    musdc_6h_points = []
    low_cash_ranges = [] # list of (start_blk, end_blk) to densify

    for idx, blk in enumerate(sample_blocks_6h):
        state = fetch_mtoken_state(M_USDC, blk, rpc, decimals=6)
        musdc_6h_points.append(state)
        if (idx + 1) % 20 == 0 or (idx + 1) == len(sample_blocks_6h):
            print(f"  mUSDC 6h progress: {idx + 1}/{len(sample_blocks_6h)} (current cash: {state['cash']} USDC)")

    # Identify low cash intervals (< 100,000 USDC)
    # Threshold in human USDC = 100,000
    dense_blocks_set = set(sample_blocks_6h)
    step_30m = 900 # 30 min = 900 blocks
    
    for i in range(len(musdc_6h_points)):
        pt = musdc_6h_points[i]
        if pt["cash"] < 100000.0:
            # Densify window from previous 6h point to next 6h point
            blk_prev = sample_blocks_6h[max(0, i - 1)]
            blk_next = sample_blocks_6h[min(len(sample_blocks_6h) - 1, i + 1)]
            for b in range(blk_prev, blk_next + 1, step_30m):
                dense_blocks_set.add(b)

    all_musdc_blocks = sorted(list(dense_blocks_set))
    print(f"Total mUSDC points after 30m densification in low-cash periods: {len(all_musdc_blocks)}")

    # Fetch cash for all densified points; full state for 6h points
    all_musdc_points = []
    existing_map = {p["block"]: p for p in musdc_6h_points}

    for idx, blk in enumerate(all_musdc_blocks):
        if blk in existing_map:
            all_musdc_points.append(existing_map[blk])
        else:
            # For 30m intermediate points, query getCash
            hex_b = hex(blk)
            cash_raw = rpc.eth_call(M_USDC, SEL_GET_CASH, hex_b)
            cash_int = int(cash_raw, 16) if cash_raw and cash_raw != "0x" else 0
            cash_norm = cash_int / 1e6
            ts = block_to_timestamp(blk)
            all_musdc_points.append({
                "token": M_USDC,
                "block": blk,
                "timestamp": ts,
                "utc_time": timestamp_to_iso(ts),
                "cash_raw": cash_int,
                "cash": round(cash_norm, 4),
                "is_densified_point": True
            })
        if (idx + 1) % 100 == 0 or (idx + 1) == len(all_musdc_blocks):
            print(f"  mUSDC densified progress: {idx + 1}/{len(all_musdc_blocks)}")

    all_musdc_points.sort(key=lambda x: x["block"])

    # 2. Daily sampling for mAERO (every 24h = 43200 blocks)
    step_24h = 43200
    maero_blocks = list(range(START_BLOCK, END_BLOCK + 1, step_24h))
    if maero_blocks[-1] != END_BLOCK:
        maero_blocks.append(END_BLOCK)

    print(f"Sampling mAERO at daily intervals ({len(maero_blocks)} points)...")
    maero_points = []
    for idx, blk in enumerate(maero_blocks):
        st = fetch_mtoken_state(M_AERO, blk, rpc, decimals=18)
        maero_points.append(st)
        if (idx + 1) % 10 == 0 or (idx + 1) == len(maero_blocks):
            print(f"  mAERO progress: {idx + 1}/{len(maero_blocks)}")

    # 3. Analyze zero cash and near-zero cash intervals for mUSDC
    # Exact intervals where cash == 0 or cash < 10,000 USDC
    zero_cash_intervals = []
    lt10k_cash_intervals = []

    current_zero_start = None
    current_lt10k_start = None

    for pt in all_musdc_points:
        blk = pt["block"]
        ts = pt["timestamp"]
        cash = pt["cash"]

        # Check zero cash (raw == 0 or cash == 0)
        if pt["cash_raw"] == 0:
            if current_zero_start is None:
                current_zero_start = pt
        else:
            if current_zero_start is not None:
                duration_hrs = (ts - current_zero_start["timestamp"]) / 3600.0
                zero_cash_intervals.append({
                    "start_block": current_zero_start["block"],
                    "end_block": blk,
                    "start_utc": current_zero_start["utc_time"],
                    "end_utc": pt["utc_time"],
                    "duration_hours": round(duration_hrs, 2)
                })
                current_zero_start = None

        # Check < 10,000 USDC
        if cash < 10000.0:
            if current_lt10k_start is None:
                current_lt10k_start = pt
        else:
            if current_lt10k_start is not None:
                duration_hrs = (ts - current_lt10k_start["timestamp"]) / 3600.0
                lt10k_cash_intervals.append({
                    "start_block": current_lt10k_start["block"],
                    "end_block": blk,
                    "start_utc": current_lt10k_start["utc_time"],
                    "end_utc": pt["utc_time"],
                    "duration_hours": round(duration_hrs, 2)
                })
                current_lt10k_start = None

    if current_zero_start is not None:
        last_pt = all_musdc_points[-1]
        zero_cash_intervals.append({
            "start_block": current_zero_start["block"],
            "end_block": last_pt["block"],
            "start_utc": current_zero_start["utc_time"],
            "end_utc": last_pt["utc_time"],
            "duration_hours": round((last_pt["timestamp"] - current_zero_start["timestamp"]) / 3600.0, 2)
        })

    if current_lt10k_start is not None:
        last_pt = all_musdc_points[-1]
        lt10k_cash_intervals.append({
            "start_block": current_lt10k_start["block"],
            "end_block": last_pt["block"],
            "start_utc": current_lt10k_start["utc_time"],
            "end_utc": last_pt["utc_time"],
            "duration_hours": round((last_pt["timestamp"] - current_lt10k_start["timestamp"]) / 3600.0, 2)
        })

    total_zero_hours = sum(x["duration_hours"] for x in zero_cash_intervals)
    total_lt10k_hours = sum(x["duration_hours"] for x in lt10k_cash_intervals)

    print(f"\nZero Cash Analysis:")
    print(f"  Zero cash intervals found: {len(zero_cash_intervals)}, total duration: {total_zero_hours:.2f} hours")
    for z in zero_cash_intervals:
        print(f"    {z['start_utc']} -> {z['end_utc']}: {z['duration_hours']} hrs (blocks {z['start_block']}..{z['end_block']})")

    print(f"\n< 10k USDC Cash Analysis:")
    print(f"  < 10k USDC intervals found: {len(lt10k_cash_intervals)}, total duration: {total_lt10k_hours:.2f} hours")
    for z in lt10k_cash_intervals:
        print(f"    {z['start_utc']} -> {z['end_utc']}: {z['duration_hours']} hrs (blocks {z['start_block']}..{z['end_block']})")

    # Output to m1_market_timeline.jsonl
    with open(output_path, "w", encoding="utf-8") as f:
        # First write meta header
        f.write(json.dumps({
            "type": "META",
            "mUSDC_total_points": len(all_musdc_points),
            "mAERO_total_points": len(maero_points),
            "zero_cash_intervals": zero_cash_intervals,
            "total_zero_cash_hours": total_zero_hours,
            "lt10k_cash_intervals": lt10k_cash_intervals,
            "total_lt10k_cash_hours": total_lt10k_hours
        }) + "\n")
        
        for pt in all_musdc_points:
            pt_copy = dict(pt)
            pt_copy["type"] = "mUSDC"
            f.write(json.dumps(pt_copy) + "\n")
            
        for pt in maero_points:
            pt_copy = dict(pt)
            pt_copy["type"] = "mAERO"
            f.write(json.dumps(pt_copy) + "\n")

    print(f"\nStage 4 completed successfully and saved to {output_path}!")

if __name__ == "__main__":
    base_dir = os.path.dirname(os.path.abspath(__file__))
    out_file = os.path.join(base_dir, "m1_market_timeline.jsonl")
    log_file = os.path.join(base_dir, "rpc_log.jsonl")
    cache_file = os.path.join(base_dir, "rpc_cache.jsonl")
    
    rpc = RPCClient(log_path=log_file, cache_path=cache_file)
    run_stage4(out_file, rpc)
