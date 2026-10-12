#!/usr/bin/env python3
"""Probe exit depth curves across 30 approved Morpho Phase 1 markets on Base mainnet.

Specs:
- Read-only; no signing/transactions/keys.
- Runs on U26D connecting to https://mainnet.base.org.
- Max 1 rps, serialized, max 1200 requests, pauses on 429.
- Scales: $1k, $5k, $20k, $50k, $200k (with $10 zero-slippage reference).
- D_m = max scale with slippage <= 1% (linear interpolation).
- Output: depth_curves.json.
"""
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
    GateTrip,
    RpcFailure,
    WETH,
    USDC,
    UNI_QUOTER,
    SLIP_QUOTER,
    AERO_FACTORY,
)
import host_rpc_guard

RPC_URL = "https://mainnet.base.org"
MAX_RPS = 1.0
MAX_RPC_CALLS = 1200
SCALES_USD = [1000, 5000, 20000, 50000, 200000]
REF_SCALE_USD = 10

EURC = "0x60a3E35Cc302bFA44Cb288Bc5a4F316Fdb1adb42".lower()
CBBTC = "0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf".lower()


class BudgetedSerializedRpc(SerializedRpc):
    def __init__(self, url: str, max_rps: float = 1.0, max_calls: int = MAX_RPC_CALLS):
        super().__init__(url, max_rps=max_rps)
        self.call_count = 0
        self.max_calls = max_calls

    def request(self, method: str, params: list[Any]) -> Any:
        if self.call_count >= self.max_calls:
            raise RuntimeError(f"Strict RPC budget limit reached ({self.call_count}/{self.max_calls})")
        self.call_count += 1
        if self.call_count % 25 == 0:
            print(f"[RPC] Used {self.call_count}/{self.max_calls} calls (rps limit {1.0/self.min_gap:.1f})")
            sys.stdout.flush()
        return super().request(method, params)


def quote_candidate_route(
    producer: QuoteProducer,
    candidate: Dict[str, Any],
    amount_in: int,
    block_tag: str,
) -> Optional[int]:
    """Execute quote for a specific candidate route at a given amount_in."""
    venue = candidate["venue"]
    pools = candidate["pool_addresses"]
    params = candidate["pool_parameters"]
    path = candidate.get("token_path")
    if not path:
        return None

    try:
        if venue == "univ3":
            if len(pools) == 1:
                return producer.quote_uni_single(path[0], path[1], amount_in, params[0], block_tag)
            elif len(pools) == 2:
                return producer.quote_path(
                    UNI_QUOTER,
                    "quoteExactInput(bytes,uint256)",
                    path,
                    params,
                    amount_in,
                    block_tag,
                )
        elif venue == "slipstream":
            if len(pools) == 1:
                return producer.quote_slip_single(path[0], path[1], amount_in, params[0], block_tag)
            elif len(pools) == 2:
                return producer.quote_path(
                    SLIP_QUOTER,
                    "quoteExactInput(bytes,uint256)",
                    path,
                    params,
                    amount_in,
                    block_tag,
                )
        elif venue == "aero_v2":
            if len(pools) == 1:
                routes = [(path[0], path[1], bool(params[0]), AERO_FACTORY)]
                outs = producer.quote_aero(routes, amount_in, block_tag)
                return outs[-1] if outs and outs[-1] > 0 else None
            elif len(pools) == 2:
                routes = [
                    (path[0], path[1], bool(params[0]), AERO_FACTORY),
                    (path[1], path[2], bool(params[1]), AERO_FACTORY),
                ]
                outs = producer.quote_aero(routes, amount_in, block_tag)
                return outs[-1] if outs and outs[-1] > 0 else None
    except Exception:
        return None
    return None


def compute_linear_depth(scale_slippage: List[Tuple[float, Optional[float]]]) -> float:
    """Compute D_m = max scale where slippage <= 1% using linear interpolation.
    
    scale_slippage is list of (scale_usd, slippage_ratio) sorted by scale_usd.
    slippage_ratio is in [0, 1+], e.g. 0.005 is 0.5%, 0.01 is 1%.
    None or > 1.0 indicates revert / no route.
    """
    threshold = 0.01  # 1%
    if not scale_slippage:
        return 0.0

    s0, slip0 = scale_slippage[0]
    if slip0 is None or slip0 > threshold:
        if slip0 is None or slip0 <= 0:
            return 0.0
        # Interpolate between (0, 0) and (s0, slip0)
        return float(s0 * (threshold / slip0))

    prev_s = 0.0
    prev_slip = 0.0

    for s, slip in scale_slippage:
        curr_slip = 1.0 if slip is None else slip
        if curr_slip <= threshold:
            prev_s = s
            prev_slip = curr_slip
        else:
            # Crosses threshold between prev_s and s
            ratio = (threshold - prev_slip) / (curr_slip - prev_slip)
            return float(prev_s + ratio * (s - prev_s))

    # All scales <= 1% slippage; cap at maximum tested scale
    return float(scale_slippage[-1][0])


def main():
    base_dir = Path(__file__).resolve().parent
    markets_path = base_dir / "approved_markets_30.json"
    pool_cache_path = base_dir / "pool_cache.json"
    out_path = base_dir / "depth_curves.json"

    if not markets_path.exists():
        print(f"[ERROR] Markets file not found: {markets_path}")
        sys.exit(1)

    with open(markets_path, "r", encoding="utf-8") as f:
        markets: List[Dict[str, Any]] = json.load(f)

    print(f"[INIT] Loaded {len(markets)} approved markets.")
    sys.stdout.flush()

    rpc = BudgetedSerializedRpc(RPC_URL, max_rps=MAX_RPS, max_calls=MAX_RPC_CALLS)
    producer = QuoteProducer(
        rpc=rpc,
        runtime_dir=base_dir,
        registry_out=base_dir / "tmp_reg.json",
        quotes_out=base_dir / "tmp_quotes.jsonl",
        pool_cache_path=pool_cache_path,
        pool_ttl_s=86400 * 30,  # Do not re-fetch pools from factories
    )

    # 1. Check chain & block
    chain_hex = rpc.request("eth_chainId", [])
    if int(chain_hex, 16) != CHAIN_ID:
        raise RuntimeError("Connected RPC is not Base mainnet")
    block_num_hex = rpc.request("eth_blockNumber", [])
    current_block_number = int(block_num_hex, 16)
    current_block_tag = hex(current_block_number)
    producer.current_block_number = current_block_number
    producer.current_block_tag = current_block_tag
    print(f"[START] Block {current_block_number} ({current_block_tag})")
    sys.stdout.flush()

    # 2. Baseline exchange rates for USD sizing
    print("[1/4] Probing baseline USD exchange rates...")
    # 1 WETH -> USDC
    weth_usdc = producer.quote_uni_single(WETH, USDC, 10**18, 500, current_block_tag)
    if not weth_usdc:
        weth_usdc = 2550 * 10**6
    weth_usd_price = weth_usdc / 1e6
    print(f"  WETH USD price: ${weth_usd_price:.2f}")

    # 1 cbBTC -> USDC
    cbbtc_usdc = producer.quote_slip_single(CBBTC, USDC, 10**8, 100, current_block_tag)
    if not cbbtc_usdc:
        cbbtc_usdc = 83000 * 10**6
    cbbtc_usd_price = cbbtc_usdc / 1e6
    print(f"  cbBTC USD price: ${cbbtc_usd_price:.2f}")

    # 1 WETH -> EURC
    weth_eurc = producer.quote_uni_single(WETH, EURC, 10**18, 500, current_block_tag)
    if not weth_eurc:
        weth_eurc = int((weth_usd_price / 1.10) * 1e6)
    eurc_usd_price = (weth_usd_price / (weth_eurc / 1e6))
    print(f"  EURC USD price: ${eurc_usd_price:.4f}")

    token_prices_usd = {
        WETH.lower(): weth_usd_price,
        USDC.lower(): 1.0,
        EURC.lower(): eurc_usd_price,
        CBBTC.lower(): cbbtc_usd_price,
    }

    # Fetch other collateral prices in WETH / USDC via quote_pair for best route
    for sym, addr in [
        ("cbETH", "0x2Ae3F1Ec7F1F5012CFEab0185bfc7aa3cf0DEc22".lower()),
        ("wstETH", "0xc1CBa3fCea344f92D9239c08C0568f6F2F0ee452".lower()),
        ("rETH", "0xB6fe221Fe9EeF5aBa221c348bA20A1Bf5e73624c".lower()),
        ("weETH", "0x04C0599Ae5A44757c0af6F9eC3b93da8976c150A".lower()),
    ]:
        dummy_q = {
            "market_id": f"price_{sym}",
            "market_params": {"collateral_token": addr, "loan_token": WETH},
            "quote_amount_raw": str(10**18),
            "quote_amount_source": "price_probe",
        }
        res = producer.quote_pair(dummy_q, current_block_tag)
        out_raw = int(res["amount_out_raw"]) if res.get("amount_out_raw") else None
        if out_raw and out_raw > 0:
            ratio = out_raw / 1e18
        else:
            ratio = 1.15
        token_prices_usd[addr] = ratio * weth_usd_price
        print(f"  {sym} USD price: ${token_prices_usd[addr]:.2f} (ratio to WETH: {ratio:.4f})")
    sys.stdout.flush()

    # 3. Unique token pairs
    unique_pairs = {}
    for m in markets:
        key = (m["collateral_token"].lower(), m["loan_token"].lower())
        if key not in unique_pairs:
            unique_pairs[key] = {
                "collateral_symbol": m["collateral_symbol"],
                "loan_symbol": m["loan_symbol"],
                "collateral_decimals": m["collateral_decimals"],
                "loan_decimals": m["loan_decimals"],
                "market_ids": [],
            }
        unique_pairs[key]["market_ids"].append(m["market_id"])

    print(f"\n[2/4] Testing {len(unique_pairs)} unique token pairs across {len(markets)} markets.")
    sys.stdout.flush()

    # 4. Measure depth curves
    pair_results = {}
    for idx, ((c_tok, l_tok), pinfo) in enumerate(unique_pairs.items(), 1):
        csym, lsym = pinfo["collateral_symbol"], pinfo["loan_symbol"]
        c_dec, l_dec = pinfo["collateral_decimals"], pinfo["loan_decimals"]
        c_price = token_prices_usd.get(c_tok, weth_usd_price)
        l_price = token_prices_usd.get(l_tok, 1.0)

        print(f"\n--- [{idx}/{len(unique_pairs)}] Probing {csym} -> {lsym} ---")
        sys.stdout.flush()

        # Ref scale ($10) for marginal price and route discovery
        ref_amt_collat = REF_SCALE_USD / c_price
        ref_in_raw = int(round(ref_amt_collat * (10**c_dec)))
        if ref_in_raw <= 0:
            ref_in_raw = 1000

        dummy_market_ref = {
            "market_id": "ref",
            "market_params": {"collateral_token": c_tok, "loan_token": l_tok},
            "quote_amount_raw": str(ref_in_raw),
            "quote_amount_source": "ref_10usd",
        }
        ref_q = producer.quote_pair(dummy_market_ref, current_block_tag)
        ref_out_raw = int(ref_q["amount_out_raw"]) if ref_q.get("amount_out_raw") else None

        if not ref_out_raw or ref_out_raw <= 0:
            print(f"  [WARN] No route quote for reference {csym}->{lsym}!")
            pair_results[(c_tok, l_tok)] = {
                "pair": f"{csym}->{lsym}",
                "collateral": csym,
                "loan": lsym,
                "depth_usd": 0.0,
                "scale_records": [],
                "error": "no_ref_quote",
            }
            continue

        marginal_rate = ref_out_raw / ref_in_raw
        print(f"  Ref ${REF_SCALE_USD}: in={ref_in_raw}, out={ref_out_raw}, rate={marginal_rate:.6f}, venue={ref_q.get('best_venue')}")
        sys.stdout.flush()

        # Extract top viable candidate routes from reference quote
        raw_candidates = ref_q.get("candidate_quotes", [])
        valid_candidates = [c for c in raw_candidates if int(c.get("amount_out_raw", 0)) > 0]
        # Sort descending by output
        valid_candidates.sort(key=lambda x: int(x["amount_out_raw"]), reverse=True)
        # Select top 3 distinct routes to preserve RPC budget
        top_candidates = valid_candidates[:3]

        scale_records = []
        for scale in SCALES_USD:
            amt_collat = scale / c_price
            amt_in_raw = int(round(amt_collat * (10**c_dec)))

            best_out_raw = 0
            best_cand = None

            for cand in top_candidates:
                out = quote_candidate_route(producer, cand, amt_in_raw, current_block_tag)
                if out and out > best_out_raw:
                    best_out_raw = out
                    best_cand = cand

            if best_out_raw > 0:
                expected_out = amt_in_raw * marginal_rate
                slip = max(0.0, (expected_out - best_out_raw) / expected_out)
                slip_bps = slip * 10000.0
                venue = best_cand["venue"] if best_cand else "unknown"
                pools = best_cand["pool_addresses"] if best_cand else []
                print(f"  Scale ${scale:>6}: out={best_out_raw}, slip={slip_bps:6.2f} bps ({slip*100:.2f}%), venue={venue}")
                scale_records.append({
                    "scale_usd": scale,
                    "amount_in_raw": str(amt_in_raw),
                    "amount_out_raw": str(best_out_raw),
                    "slippage_ratio": round(slip, 6),
                    "slippage_bps": round(slip_bps, 2),
                    "best_venue": venue,
                    "best_pools": pools,
                })
            else:
                print(f"  Scale ${scale:>6}: REVERT / NO ROUTE")
                scale_records.append({
                    "scale_usd": scale,
                    "amount_in_raw": str(amt_in_raw),
                    "amount_out_raw": None,
                    "slippage_ratio": None,
                    "slippage_bps": None,
                    "best_venue": None,
                    "best_pools": [],
                })
            sys.stdout.flush()

        # Calculate D_m with linear interpolation
        scale_slips = [(r["scale_usd"], r["slippage_ratio"]) for r in scale_records]
        d_m = compute_linear_depth(scale_slips)
        print(f"  ==> Exit Depth D_m (slippage <= 1%): ${d_m:,.2f}")
        sys.stdout.flush()

        pair_results[(c_tok, l_tok)] = {
            "pair": f"{csym}->{lsym}",
            "collateral": csym,
            "loan": lsym,
            "depth_usd": round(d_m, 2),
            "marginal_rate": marginal_rate,
            "scale_records": scale_records,
        }

    # Map back to 30 markets
    market_depths = {}
    for m in markets:
        mid = m["market_id"]
        key = (m["collateral_token"].lower(), m["loan_token"].lower())
        p_res = pair_results.get(key, {"depth_usd": 0.0, "scale_records": []})
        market_depths[mid] = {
            "market_id": mid,
            "collateral_symbol": m["collateral_symbol"],
            "loan_symbol": m["loan_symbol"],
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
            "rpc_calls_used": rpc.call_count,
            "max_rpc_budget": MAX_RPC_CALLS,
            "scales_tested_usd": SCALES_USD,
            "notes": "Current block depth snapshot used as proxy for historical events; linear interpolation at 1% slippage threshold.",
        },
        "pair_results": {f"{k[0]}_{k[1]}": v for k, v in pair_results.items()},
        "market_depths": market_depths,
    }

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(final_payload, f, indent=2)

    print(f"\n[DONE] Depth curves written to {out_path} ({rpc.call_count} RPC calls used)")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
