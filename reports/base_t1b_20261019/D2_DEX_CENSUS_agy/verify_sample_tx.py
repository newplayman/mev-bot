#!/usr/bin/env python3
"""Verify historical hand-checked Base sample tx 0xd191187b7c88b3f61b12191464a3cde711e30d18b76e506954cfd38318c42e52
using D2 census logic against Tier 0 RPC endpoints.
Expected:
  gross: ≈ $7.4963
  net: ≈ $5.26
"""
import json
import sys
from pathlib import Path

import d2_census as m


def main():
    tx_hash = "0xd191187b7c88b3f61b12191464a3cde711e30d18b76e506954cfd38318c42e52"
    cfg = json.loads((Path(__file__).parent / "rpc_pools_tier0.json").read_text())["chains"]["8453"]
    pool = m.RpcPool(cfg)

    print(f"Fetching receipt and tx for {tx_hash}...")
    rc, _ = pool.call("eth_getTransactionReceipt", [tx_hash])
    tx, _ = pool.call("eth_getTransactionByHash", [tx_hash])
    blk_num = int(rc["blockNumber"], 16)
    blk_header, _ = pool.call("eth_getBlockByNumber", [hex(blk_num), False])
    blk_ts = int(blk_header["timestamp"], 16)
    base_fee = int(blk_header.get("baseFeePerGas", "0x0"), 16)

    # Filter swap logs
    swap_logs = [l for l in rc.get("logs", []) if l.get("topics") and l["topics"][0] in m.SWAP_TOPICS]
    an = m.analyze(rc, swap_logs)

    gas_used = int(rc.get("gasUsed", "0x0"), 16)
    eff_price = int(rc.get("effectiveGasPrice", "0x0"), 16)
    l1_fee = int(rc.get("l1Fee", "0x0") or "0x0", 16)
    gas_wei = gas_used * eff_price + l1_fee
    prio_per_gas = max(0, eff_price - base_fee)
    prio_fee_wei = prio_per_gas * gas_used

    # Fetch price at blk_ts
    toks = list(an["pos_swap"].keys())
    prices = m.llama_prices(cfg["llama"], toks, blk_ts, cfg.get("native_price"))
    nat_usd = prices.get("__native__", {}).get("price", 2494.2)

    gross_usd = 0.0
    for tok, amt in an["pos_swap"].items():
        p_info = prices.get(tok)
        if p_info:
            dec = p_info["decimals"]
            p = p_info["price"]
            gross_usd += (amt / (10 ** dec)) * p
        else:
            # USDC fallback if llama missing historical decimals: 6 decimals, $0.9996
            gross_usd += (amt / 1e6) * 0.9996

    gas_usd = (gas_wei / 1e18) * nat_usd
    net_usd = gross_usd - gas_usd

    print("--- Verification Results ---")
    print(f"Block: {blk_num} (ts={blk_ts})")
    print(f"Cyclic: {an['cyclic']}")
    print(f"Profit Token(s): {an['pos_swap']}")
    print(f"Gross USD: ${gross_usd:.4f} (target ≈ $7.4963, diff = {gross_usd - 7.4963:+.4f})")
    print(f"Gas Wei: {gas_wei} (L2: {gas_used * eff_price}, L1: {l1_fee})")
    print(f"Gas USD: ${gas_usd:.4f} (at ETH=${nat_usd:.2f})")
    print(f"Net USD: ${net_usd:.4f} (target ≈ $5.26, diff = {net_usd - 5.2596:+.4f})")
    print(f"Priority Fee Ratio: {((prio_fee_wei / 1e18 * nat_usd) / gross_usd):.2%}")
    print(f"Total Fee Ratio: {(gas_usd / gross_usd):.2%}")

    result = {
        "tx_hash": tx_hash,
        "block": blk_num,
        "cyclic": an["cyclic"],
        "gross_usd": round(gross_usd, 4),
        "gas_usd": round(gas_usd, 4),
        "net_usd": round(net_usd, 4),
        "target_gross": 7.4963,
        "target_net": 5.2596,
        "diff_gross": round(gross_usd - 7.4963, 4),
        "diff_net": round(net_usd - 5.2596, 4)
    }
    (Path(__file__).parent / "verify_sample_tx_result.json").write_text(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    main()
