#!/usr/bin/env python3
"""Probe remaining 3 exit depth curves on U26D and merge into full depth_curves.json."""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from route_quote_producer import (
    CHAIN_ID,
    SerializedRpc,
    QuoteProducer,
    WETH,
    USDC,
    UNI_QUOTER,
    SLIP_QUOTER,
    AERO_FACTORY,
)

RPC_URL = "https://mainnet.base.org"
MAX_RPS = 1.0
SCALES_USD = [1000, 5000, 20000, 50000, 200000]
REF_SCALE_USD = 10

EURC = "0x60a3E35Cc302bFA44Cb288Bc5a4F316Fdb1adb42".lower()
RETH = "0xB6fe221Fe9EeF5aBa221c348bA20A1Bf5e73624c".lower()
WSTETH = "0xc1CBa3fCea344f92D9239c08C0568f6F2F0ee452".lower()


def compute_linear_depth(scale_slippage: List[Tuple[float, Optional[float]]]) -> float:
    threshold = 0.01
    if not scale_slippage:
        return 0.0
    s0, slip0 = scale_slippage[0]
    if slip0 is None or slip0 > threshold:
        if slip0 is None or slip0 <= 0:
            return 0.0
        return float(s0 * (threshold / slip0))

    prev_s = 0.0
    prev_slip = 0.0
    for s, slip in scale_slippage:
        curr_slip = 1.0 if slip is None else slip
        if curr_slip <= threshold:
            prev_s = s
            prev_slip = curr_slip
        else:
            ratio = (threshold - prev_slip) / (curr_slip - prev_slip)
            return float(prev_s + ratio * (s - prev_s))
    return float(scale_slippage[-1][0])


def main():
    base_dir = Path(__file__).resolve().parent
    markets_path = base_dir / "approved_markets_30.json"
    checkpoint_path = base_dir / "depth_checkpoint_14.json"
    pool_cache_path = base_dir / "pool_cache.json"
    out_path = base_dir / "depth_curves.json"

    with open(markets_path, "r", encoding="utf-8") as f:
        markets: List[Dict[str, Any]] = json.load(f)
    with open(checkpoint_path, "r", encoding="utf-8") as f:
        completed_pairs: Dict[str, Any] = json.load(f)

    print(f"[INIT] Loaded {len(completed_pairs)} pairs from checkpoint.")

    rpc = SerializedRpc(RPC_URL, max_rps=MAX_RPS)
    producer = QuoteProducer(
        rpc=rpc,
        runtime_dir=base_dir,
        registry_out=base_dir / "tmp_reg.json",
        quotes_out=base_dir / "tmp_quotes.jsonl",
        pool_cache_path=pool_cache_path,
        pool_ttl_s=86400 * 30,
    )

    block_num_hex = rpc.request("eth_blockNumber", [])
    current_block_number = int(block_num_hex, 16)
    current_block_tag = hex(current_block_number)
    producer.current_block_number = current_block_number
    producer.current_block_tag = current_block_tag

    weth_usdc = producer.quote_uni_single(WETH, USDC, 10**18, 500, current_block_tag) or (2515 * 10**6)
    weth_usd_price = weth_usdc / 1e6
    reth_weth = producer.quote_uni_single(RETH, WETH, 10**18, 500, current_block_tag) or (int(1.08 * 10**18))
    reth_usd_price = (reth_weth / 1e18) * weth_usd_price
    wsteth_weth = producer.quote_slip_single(WSTETH, WETH, 10**18, 1, current_block_tag) or (int(1.24 * 10**18))
    wsteth_usd_price = (wsteth_weth / 1e18) * weth_usd_price

    print(f"Prices: WETH=${weth_usd_price:.2f}, rETH=${reth_usd_price:.2f}, wstETH=${wsteth_usd_price:.2f}")

    # Specific routes for the 3 remaining pairs:
    # 1) rETH -> WETH
    # 2) rETH -> USDC
    # 3) wstETH -> EURC
    remaining_targets = [
        {
            "key": "rETH_WETH",
            "c_tok": RETH, "l_tok": WETH, "csym": "rETH", "lsym": "WETH",
            "c_dec": 18, "l_dec": 18, "c_price": reth_usd_price,
            "routes": [
                {"venue": "univ3", "type": "uni_single", "fee": 500, "token_in": RETH, "token_out": WETH},
            ]
        },
        {
            "key": "rETH_USDC",
            "c_tok": RETH, "l_tok": USDC, "csym": "rETH", "lsym": "USDC",
            "c_dec": 18, "l_dec": 6, "c_price": reth_usd_price,
            "routes": [
                {"venue": "univ3", "type": "path", "quoter": UNI_QUOTER, "path": [RETH, WETH, USDC], "params": [500, 500]},
                {"venue": "univ3", "type": "path", "quoter": UNI_QUOTER, "path": [RETH, WETH, USDC], "params": [500, 3000]},
            ]
        },
        {
            "key": "wstETH_EURC",
            "c_tok": WSTETH, "l_tok": EURC, "csym": "wstETH", "lsym": "EURC",
            "c_dec": 18, "l_dec": 6, "c_price": wsteth_usd_price,
            "routes": [
                {"venue": "slipstream", "type": "path", "quoter": SLIP_QUOTER, "path": [WSTETH, WETH, EURC], "params": [1, 100]},
                {"venue": "univ3", "type": "path", "quoter": UNI_QUOTER, "path": [WSTETH, WETH, EURC], "params": [100, 500]},
            ]
        },
    ]

    for item in remaining_targets:
        k = item["key"]
        csym, lsym = item["csym"], item["lsym"]
        c_dec, c_price = item["c_dec"], item["c_price"]
        print(f"\n--- Probing {csym} -> {lsym} ---")

        # Ref $10
        ref_amt_collat = REF_SCALE_USD / c_price
        ref_in_raw = int(round(ref_amt_collat * (10**c_dec)))

        def quote_routes(amt_in):
            best_out = 0
            best_v = "none"
            for r in item["routes"]:
                try:
                    if r["type"] == "uni_single":
                        out = producer.quote_uni_single(r["token_in"], r["token_out"], amt_in, r["fee"], current_block_tag)
                    elif r["type"] == "path":
                        out = producer.quote_path(r["quoter"], "quoteExactInput(bytes,uint256)", r["path"], r["params"], amt_in, current_block_tag)
                    if out and out > best_out:
                        best_out = out
                        best_v = r["venue"]
                except Exception:
                    pass
            return best_out, best_v

        ref_out, _ = quote_routes(ref_in_raw)
        if not ref_out or ref_out <= 0:
            print("  No route for ref!")
            continue
        marginal_rate = ref_out / ref_in_raw
        print(f"  Ref ${REF_SCALE_USD}: in={ref_in_raw}, out={ref_out}, rate={marginal_rate:.6f}")

        scale_records = []
        for s in SCALES_USD:
            amt_in = int(round((s / c_price) * (10**c_dec)))
            out, v = quote_routes(amt_in)
            if out and out > 0:
                expected = amt_in * marginal_rate
                slip = max(0.0, (expected - out) / expected)
                slip_bps = slip * 10000.0
                print(f"  Scale ${s:>6}: out={out}, slip={slip_bps:6.2f} bps ({slip*100:.2f}%), venue={v}")
                scale_records.append({
                    "scale_usd": s,
                    "amount_in_raw": str(amt_in),
                    "amount_out_raw": str(out),
                    "slippage_ratio": round(slip, 6),
                    "slippage_bps": round(slip_bps, 2),
                    "best_venue": v,
                    "best_pools": [],
                })
            else:
                scale_records.append({
                    "scale_usd": s,
                    "amount_in_raw": str(amt_in),
                    "amount_out_raw": None,
                    "slippage_ratio": None,
                    "slippage_bps": None,
                    "best_venue": None,
                    "best_pools": [],
                })

        d_m = compute_linear_depth([(r["scale_usd"], r["slippage_ratio"]) for r in scale_records])
        print(f"  ==> Exit Depth D_m (slippage <= 1%): ${d_m:,.2f}")
        completed_pairs[k] = {
            "pair": f"{csym}->{lsym}",
            "collateral": csym,
            "loan": lsym,
            "depth_usd": round(d_m, 2),
            "marginal_rate": marginal_rate,
            "scale_records": scale_records,
        }

    # Map all 17 pairs back to 30 markets
    market_depths = {}
    for m in markets:
        mid = m["market_id"]
        csym = m["collateral_symbol"]
        lsym = m["loan_symbol"]
        k = f"{csym}_{lsym}"
        p_res = completed_pairs.get(k, {"depth_usd": 0.0, "scale_records": []})
        market_depths[mid] = {
            "market_id": mid,
            "collateral_symbol": csym,
            "loan_symbol": lsym,
            "depth_usd": p_res["depth_usd"],
            "max_repay_depth_cap": round(p_res["depth_usd"] / 3.0, 2),
            "scale_records": p_res.get("scale_records", []),
        }

    final_payload = {
        "metadata": {
            "block_number": current_block_number,
            "block_tag": current_block_tag,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "chain_id": CHAIN_ID,
            "scales_tested_usd": SCALES_USD,
            "notes": "Current block depth snapshot used as proxy for historical events; linear interpolation at 1% slippage threshold.",
        },
        "pair_results": completed_pairs,
        "market_depths": market_depths,
    }

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(final_payload, f, indent=2)

    print(f"\n[DONE] Full 17 pairs / 30 markets written to {out_path}!")


if __name__ == "__main__":
    main()
