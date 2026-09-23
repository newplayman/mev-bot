#!/usr/bin/env python3
"""
[RETIRED / HISTORICAL REFERENCE ONLY - Audit 8 WP3]
M1 Quote Pipeline:
Superseded by Rust accurate state replay engine (ats replay --profile READONLY_CAPTURE).
Retained strictly for historical regression and benchmark comparison.
DO NOT USE FOR LIVE DECISION MAKING OR REALIZED SAMPLES.
"""

import json
import glob
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

TARGET_POOLS = {
    "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca": {
        "name": "Uniswap V3 WETH/USDG (0.01%)",
        "venue": "Uniswap V3",
        "factory": "0x1f7d7550b1b028f7571e69a784071f0205fd2efa",
        "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73", # WETH
        "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168", # USDG
        "token0_symbol": "WETH",
        "token1_symbol": "USDG",
        "token0_decimals": 18,
        "token1_decimals": 6,
        "fee_pips": 100, # 0.01%
        "tick_spacing": 1
    },
    "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a": {
        "name": "Uniswap V3 WETH/USDG (0.05%)",
        "venue": "Uniswap V3",
        "factory": "0x1f7d7550b1b028f7571e69a784071f0205fd2efa",
        "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73", # WETH
        "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168", # USDG
        "token0_symbol": "WETH",
        "token1_symbol": "USDG",
        "token0_decimals": 18,
        "token1_decimals": 6,
        "fee_pips": 500, # 0.05%
        "tick_spacing": 10
    },
    "0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0": {
        "name": "Alt DEX WETH/USDG (0.01%)",
        "venue": "Alt DEX",
        "factory": "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8",
        "token0": "0x0bd7d308f8e1639fab988df18a8011f41eacad73", # WETH
        "token1": "0x5fc5360d0400a0fd4f2af552add042d716f1d168", # USDG
        "token0_symbol": "WETH",
        "token1_symbol": "USDG",
        "token0_decimals": 18,
        "token1_decimals": 6,
        "fee_pips": 100, # 0.01%
        "tick_spacing": 1
    },
    "0xd4eb21209c4d6093f80b5b84f5c45cc093ea14a3": {
        "name": "Uniswap V3 USDG/NVDA (0.05%)",
        "venue": "Uniswap V3",
        "factory": "0x1f7d7550b1b028f7571e69a784071f0205fd2efa",
        "token0": "0x5fc5360d0400a0fd4f2af552add042d716f1d168", # USDG
        "token1": "0xd0601ce157db5bdc3162bbac2a2c8af5320d9eec", # NVDA
        "token0_symbol": "USDG",
        "token1_symbol": "NVDA",
        "token0_decimals": 6,
        "token1_decimals": 18,
        "fee_pips": 500,
        "tick_spacing": 10
    }
}

SWAP_TOPIC = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"

def run_m1_pipeline(run_id="continuous-smoke-900s", segments_dir=None, out_dir=None):
    if segments_dir is not None:
        segment_pattern = str(Path(segments_dir) / "segment_*.jsonl")
    else:
        cand1 = str(ROOT / f"data/raw_capture/{run_id}/segment_*.jsonl")
        if glob.glob(cand1):
            segment_pattern = cand1
        else:
            segment_pattern = str(ROOT / f"reports/m0_real_capture/{run_id}/segment_*.jsonl")

    segments = sorted(glob.glob(segment_pattern))
    if not segments:
        print(f"No segments found for run {run_id} at pattern {segment_pattern}")
        return None

    decoded_swaps = []
    pool_state_by_block = {}

    for seg in segments:
        with open(seg, "r") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                pjson = rec.get("payload_json")
                if not pjson or not isinstance(pjson, dict):
                    continue
                res = pjson.get("result")
                if not isinstance(res, list):
                    continue
                for log in res:
                    if not isinstance(log, dict):
                        continue
                    topics = log.get("topics") or []
                    addr = (log.get("address") or "").lower()
                    if topics and topics[0] == SWAP_TOPIC and addr in TARGET_POOLS:
                        info = TARGET_POOLS[addr]
                        data = (log.get("data") or "")[2:]
                        if len(data) >= 320:
                            amount0_raw = int(data[0:64], 16)
                            amount1_raw = int(data[64:128], 16)
                            sqrtPriceX96 = int(data[128:192], 16)
                            liquidity = int(data[192:256], 16)
                            tick_raw = int(data[256:320], 16)
                            tick = tick_raw if tick_raw < 2**255 else tick_raw - 2**256
                            b = int(log.get("blockNumber", "0"), 16)
                            tx = log.get("transactionHash")
                            log_idx = int(log.get("logIndex", "0"), 16)

                            # Calculate human price
                            # P = (sqrtPriceX96 / 2^96)^2 * 10^(d0 - d1)
                            d0 = info["token0_decimals"]
                            d1 = info["token1_decimals"]
                            price = (sqrtPriceX96 / (2**96)) ** 2 * (10 ** (d0 - d1))

                            swap_entry = {
                                "block_number": b,
                                "log_index": log_idx,
                                "tx_hash": tx,
                                "pool_address": addr,
                                "pool_name": info["name"],
                                "pair": f"{info['token0_symbol']}/{info['token1_symbol']}",
                                "fee_bps": info["fee_pips"] / 100.0,
                                "sqrt_price_x96": str(sqrtPriceX96),
                                "liquidity": str(liquidity),
                                "tick": tick,
                                "price": round(price, 6),
                                "provenance": f"{rec.get('segment_id', '')}:{rec.get('offset', 0)}"
                            }
                            decoded_swaps.append(swap_entry)

                            if b not in pool_state_by_block:
                                pool_state_by_block[b] = {}
                            pool_state_by_block[b][addr] = swap_entry

    # Calculate cross-pool arbitrage spreads on identical blocks
    spread_samples = []
    pool_a = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca" # Uni V3 0.01%
    pool_b = "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a" # Uni V3 0.05%
    pool_c = "0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0" # Alt DEX 0.01%

    for b, pools in pool_state_by_block.items():
        # Check Cross-DEX spread (A vs C)
        if pool_a in pools and pool_c in pools:
            pa = pools[pool_a]["price"]
            pc = pools[pool_c]["price"]
            spread_usd = pc - pa
            spread_bps = (spread_usd / pa) * 10000.0
            fee_total_bps = 2.0 # 1 bp + 1 bp
            net_bps = abs(spread_bps) - fee_total_bps
            spread_samples.append({
                "type": "CROSS_DEX_SPATIAL",
                "block_number": b,
                "pair": "WETH/USDG",
                "leg_a_pool": pools[pool_a]["pool_name"],
                "leg_a_price": pa,
                "leg_b_pool": pools[pool_c]["pool_name"],
                "leg_b_price": pc,
                "gross_spread_bps": round(spread_bps, 3),
                "total_fee_bps": fee_total_bps,
                "net_spread_bps": round(net_bps, 3),
                "is_profitable_gross": abs(spread_bps) > fee_total_bps,
                "tx_a": pools[pool_a]["tx_hash"],
                "tx_b": pools[pool_c]["tx_hash"]
            })

        # Check Cross-Fee-Tier spread (A vs B)
        if pool_a in pools and pool_b in pools:
            pa = pools[pool_a]["price"]
            pb = pools[pool_b]["price"]
            spread_usd = pb - pa
            spread_bps = (spread_usd / pa) * 10000.0
            fee_total_bps = 6.0 # 1 bp + 5 bps
            net_bps = abs(spread_bps) - fee_total_bps
            spread_samples.append({
                "type": "CROSS_FEE_TIER_SPATIAL",
                "block_number": b,
                "pair": "WETH/USDG",
                "leg_a_pool": pools[pool_a]["pool_name"],
                "leg_a_price": pa,
                "leg_b_pool": pools[pool_b]["pool_name"],
                "leg_b_price": pb,
                "gross_spread_bps": round(spread_bps, 3),
                "total_fee_bps": fee_total_bps,
                "net_spread_bps": round(net_bps, 3),
                "is_profitable_gross": abs(spread_bps) > fee_total_bps,
                "tx_a": pools[pool_a]["tx_hash"],
                "tx_b": pools[pool_b]["tx_hash"]
            })

    if out_dir is not None:
        output_dir = Path(out_dir)
    else:
        output_dir = ROOT / f"reports/m0_real_capture/{run_id}"
    output_dir.mkdir(parents=True, exist_ok=True)
    m1_quotes_path = output_dir / "M1_QUOTE_SAMPLES.json"

    # Also update VENUE_REGISTRY.json in reports/local
    registry_dir = ROOT / "reports/local"
    registry_dir.mkdir(parents=True, exist_ok=True)
    registry_path = registry_dir / "VENUE_REGISTRY.json"
    registry_data = {
        "schema_version": "ats-venues/1.1",
        "chain_id": 4663,
        "status": "VERIFIED_ONCHAIN",
        "venues": [
            {
                "name": "Uniswap V3",
                "factory": "0x1f7d7550b1b028f7571e69a784071f0205fd2efa",
                "status": "VERIFIED",
                "pools": [
                    { "address": "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca", "pair": "WETH/USDG", "fee": 100 },
                    { "address": "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a", "pair": "WETH/USDG", "fee": 500 },
                    { "address": "0xd4eb21209c4d6093f80b5b84f5c45cc093ea14a3", "pair": "USDG/NVDA", "fee": 500 }
                ]
            },
            {
                "name": "RamsesX V3 (UNMODELED_ADAPTER)",
                "factory": "0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8",
                "status": "VERIFIED",
                "pools": [
                    { "address": "0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0", "pair": "WETH/USDG", "fee": 100 }
                ]
            }
        ],
        "tokens": [
            { "symbol": "WETH", "address": "0x0bd7d308f8e1639fab988df18a8011f41eacad73", "decimals": 18 },
            { "symbol": "USDG", "address": "0x5fc5360d0400a0fd4f2af552add042d716f1d168", "decimals": 6 },
            { "symbol": "NVDA", "address": "0xd0601ce157db5bdc3162bbac2a2c8af5320d9eec", "decimals": 18 }
        ]
    }
    with open(registry_path, "w") as f:
        json.dump(registry_data, f, indent=2, ensure_ascii=False)
    print(f"VENUE_REGISTRY.json updated at {registry_path}")

    quote_report = {
        "run_id": run_id,
        "chain_id": 4663,
        "evidence_grade": "Q0_MIDPRICE_DISLOCATION",
        "not_an_opportunity": True,
        "status": "M1_SAMPLES_GENERATED",
        "market_ready": False,
        "live_pnl": None,
        "target_pools_tracked": len(TARGET_POOLS),
        "total_swaps_decoded": len(decoded_swaps),
        "same_block_spread_opportunities_evaluated": len(spread_samples),
        "target_pools": TARGET_POOLS,
        "sample_quotes": decoded_swaps[:50],
        "spread_evaluations": spread_samples
    }

    with open(m1_quotes_path, "w") as f:
        json.dump(quote_report, f, indent=2, ensure_ascii=False)

    print(f"M1 pipeline complete: {len(decoded_swaps)} swaps decoded, {len(spread_samples)} cross-pool spread opportunities evaluated.")
    print(f"Artifact written to {m1_quotes_path}")
    return quote_report

if __name__ == "__main__":
    run_m1_pipeline()
