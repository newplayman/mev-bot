#!/usr/bin/env python3
"""Offline ABI and accounting checks for the saved OP R014 quote artifacts.

This file performs no network calls. RPC raw files contain labels, target blocks,
request IDs and return data; calldata below is reconstructed from the saved sample
inputs because the original pool logger did not persist request calldata.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import median

from eth_abi import decode, encode
from eth_utils import keccak


WETH = "0x4200000000000000000000000000000000000006"
QUOTER_V2 = "0x61fFE014bA17989E743c5F6cB21bF9697530B21e"
VELO_ROUTER = "0xa062aE8A9c5e11aaA026fc2670B0D65cCc8B2858"
VELO_FACTORY = "0xF1046053aa5682b4F9a81b5481394DA16BE5FF5a"


def selector(signature: str) -> bytes:
    return keccak(text=signature)[:4]


def v3_path(token_in: str, fee: int, token_out: str) -> bytes:
    return (bytes.fromhex(token_in[2:]) + fee.to_bytes(3, "big")
            + bytes.fromhex(token_out[2:]))


def quoter_v2_exact_input_data(token_in: str, fee: int, token_out: str,
                               amount_in: int) -> bytes:
    sig = "quoteExactInput(bytes,uint256)"
    return selector(sig) + encode(["bytes", "uint256"],
                                  [v3_path(token_in, fee, token_out), amount_in])


def quoter_v2_exact_input_single_data(token_in: str, token_out: str,
                                      amount_in: int, fee: int) -> bytes:
    sig = "quoteExactInputSingle((address,address,uint256,uint24,uint160))"
    args = (token_in, token_out, amount_in, fee, 0)
    return selector(sig) + encode(["(address,address,uint256,uint24,uint160)"], [args])


def uniswap_router_exact_input_data(token_in: str, fee: int, token_out: str,
                                    amount_in: int, recipient: str,
                                    deadline: int, min_out: int = 0) -> bytes:
    """Router execution ABI model; not invoked in this read-only research."""
    sig = "exactInput((bytes,address,uint256,uint256,uint256))"
    params = (v3_path(token_in, fee, token_out), recipient, deadline,
              amount_in, min_out)
    return selector(sig) + encode(["(bytes,address,uint256,uint256,uint256)"], [params])


def uniswap_router_exact_input_single_data(token_in: str, token_out: str,
                                           fee: int, recipient: str,
                                           deadline: int, amount_in: int,
                                           min_out: int = 0,
                                           sqrt_price_limit_x96: int = 0) -> bytes:
    """SwapRouter exactInputSingle execution ABI; not invoked."""
    sig = "exactInputSingle((address,address,uint24,address,uint256,uint256,uint256,uint160))"
    params = (token_in, token_out, fee, recipient, deadline, amount_in,
              min_out, sqrt_price_limit_x96)
    return selector(sig) + encode(
        ["(address,address,uint24,address,uint256,uint256,uint256,uint160)"],
        [params])


def velo_get_amounts_out_data(amount_in: int,
                              routes: list[tuple[str, str, bool]]) -> bytes:
    """Velodrome Route[]=(from,to,stable,factory), including multi-hop quotes."""
    sig = "getAmountsOut(uint256,(address,address,bool,address)[])"
    route_array = [(token_in, token_out, stable, VELO_FACTORY)
                   for token_in, token_out, stable in routes]
    return selector(sig) + encode(["uint256", "(address,address,bool,address)[]"],
                                  [amount_in, route_array])


def fee_wei(receipt: dict) -> int | None:
    """Receipt total fee; l1Fee is included once, missing fields stay unknown."""
    required = ("gasUsed", "effectiveGasPrice", "l1Fee")
    if any(receipt.get(k) is None for k in required):
        return None
    return int(receipt["gasUsed"], 16) * int(receipt["effectiveGasPrice"], 16) + int(receipt["l1Fee"], 16)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw-dir", type=Path, default=Path(
        "/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r014"))
    args = ap.parse_args()
    raw = args.raw_dir
    strata = json.loads((raw / "stratified_probe_raw_v3.json").read_text())
    alt = json.loads((raw / "alternate_routes_raw.json").read_text())
    multi = json.loads((raw / "unknown_multihop_raw.json").read_text())

    # Reconstruct and verify one saved QuoterV2 request: result/request ID stay
    # linked via the saved rank/stratum/fee label; block comes from its sample.
    s = next(x for x in strata["samples"]
             if x["rank"] == 1 and x["stratum"] == "start_sample")
    fee500 = next(x for x in s["tested_v3"] if x["fee"] == 500)
    q = next(x for x in strata["queries"]
             if x["label"] == "v3_quote_r1_start_sample_fee500")
    decoded = decode(["uint256", "uint160[]", "uint32[]", "uint256"],
                     bytes.fromhex(q["result"][2:]))
    assert decoded[0] == int(fee500["amountOut_WETH_raw"])
    calldata = quoter_v2_exact_input_data(
        s["asset"], 500, WETH, int(s["previewRedeem_raw"]))

    # Independent known fee check and nullable behavior.
    assert fee_wei(s["receipt"]) == int(s["receipt_fee_total_wei"])
    assert fee_wei({"gasUsed": "0x1", "effectiveGasPrice": "0x2"}) is None
    assert all(r["best_tested_quote_WETH_raw"] is None
               and all(not p["route_present"] for p in r["velodrome_paths"])
               for r in multi["results"])

    # ABI encode/decode round trips for Velodrome's static Route tuple-array and
    # the two V3 router execution tuple shapes. These are local checks only.
    velo_data = velo_get_amounts_out_data(123, [(s["asset"], WETH, False)])
    velo_decoded = decode(["uint256", "(address,address,bool,address)[]"],
                          velo_data[4:])
    expected_route = (s["asset"].lower(), WETH.lower(), False, VELO_FACTORY.lower())
    got_route = tuple(x.lower() if isinstance(x, str) else x for x in velo_decoded[1][0])
    assert velo_decoded[0] == 123 and got_route == expected_route
    two_hop = velo_get_amounts_out_data(123, [(s["asset"], "0x0b2c639c533813f4aa9d7837caf62653d097ff85", False),
                                               ("0x0b2c639c533813f4aa9d7837caf62653d097ff85", WETH, True)])
    two_hop_decoded = decode(["uint256", "(address,address,bool,address)[]"], two_hop[4:])
    assert len(two_hop_decoded[1]) == 2
    assert quoter_v2_exact_input_single_data(s["asset"], WETH, 123, 500)[:4] == selector(
        "quoteExactInputSingle((address,address,uint256,uint24,uint160))")
    assert uniswap_router_exact_input_data(s["asset"], 500, WETH, 123,
                                           QUOTER_V2, 1)[:4] == selector(
        "exactInput((bytes,address,uint256,uint256,uint256))")
    assert uniswap_router_exact_input_single_data(s["asset"], WETH, 500,
        QUOTER_V2, 1, 123)[:4] == selector(
        "exactInputSingle((address,address,uint24,address,uint256,uint256,uint256,uint160))")

    # Keep unknown distinct from zero and show the deterministic n=3 summary.
    summary = []
    rep = {x["rank"]: x for x in alt["results"]}
    # Latest-representative receipts: ranks 2–9 from receipt_quote_probe_raw.json;
    # rank1 and rank10 from their saved receipt/token-transfer detail artifacts.
    representative_fee = {1: 25514003621, 2: 28400281673,
        3: 110550438496, 5: 14977200750, 6: 239535845691,
        9: 7310764582, 10: 143264746012}
    for rank in (1, 2, 3, 5, 6, 9, 10):
        rows = [x for x in strata["samples"] if x["rank"] == rank]
        r = rep[rank]
        gross_values = [int(x["gross_WETH_raw"]) for x in rows]
        fee_net = [int(x["net_proxy_WETH_raw"]) for x in rows]
        latest_gross = (int(r["gross_vs_event_input_WETH_raw"])
                        if r.get("gross_vs_event_input_WETH_raw") is not None
                        else int(r["amountOut_raw"]) - int(r["event_amountIn_WETH_raw"]))
        latest_fee = representative_fee[rank]
        summary.append({"rank": rank, "n": len(rows) + 1,
                        "gross_median_sample_wei": int(median(gross_values + [latest_gross])),
                        "net_proxy_median_sample_wei": int(median(
                            fee_net + [latest_gross-latest_fee]))})
    print(json.dumps({
        "offline_only": True,
        "reconstructed_request": {"request_id": fee500["request_id"],
            "block": s["block"], "to": QUOTER_V2,
            "method": "quoteExactInput(bytes,uint256)",
            "calldata": "0x" + calldata.hex(),
            "decoded_amountOut_WETH": str(decoded[0]),
            "raw_return_matches": True},
        "selectors": {"quoter_exact_input": "0x" + selector("quoteExactInput(bytes,uint256)").hex(),
            "quoter_exact_input_single": "0x" + selector("quoteExactInputSingle((address,address,uint256,uint24,uint160))").hex(),
            "velo_getAmountsOut": "0x" + selector("getAmountsOut(uint256,(address,address,bool,address)[])").hex()},
        "fee_check_wei": fee_wei(s["receipt"]),
        "unknown_routes_null_preserved": True,
        "n3_pair_summary": summary,
    }, indent=2))


if __name__ == "__main__":
    main()
