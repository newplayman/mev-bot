#!/usr/bin/env python3
"""G-004: Token transfer restrictions, oracle status, and scoped Uniswap V3 pool inspection on HyperEVM.
Strictly read-only; obeys <=1 rps rate limit.
"""
import json
import os
import sys
import time
import urllib.request

RPC = "https://rpc.hyperliquid.xyz/evm"
RAW_OUT = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g004/fix1"

TOKENS = [
    {"symbol": "AVLT", "addr": "0xd0Ee0CF300DFB598270cd7F4D0c6E0D8F6e13f29"},
    {"symbol": "USDt0", "addr": "0xB8CE59FC3717ada4C02eaDF9682A9e934F625ebb"},
]

ORACLE_ADDR = "0xf3fAf23D8485bC0B37e15E3CF28E178330F05b0a"
UNISWAP_V3_FACTORY = "0x2dc0ec0f0db8baf250ecccf268d7dfbf59346e5e"
WHYPE_ADDR = "0x5555555555555555555555555555555555555555"

def eth_call(to, data):
    req = urllib.request.Request(
        RPC,
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_call", "params": [{"to": to, "data": data}, "latest"]}).encode(),
        headers={"Content-Type": "application/json"}
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            res = json.loads(resp.read())
            res["call_duration_s"] = round(time.time() - t0, 3)
            return res
    except Exception as e:
        return {"error": str(e), "call_duration_s": round(time.time() - t0, 3)}

def inspect_all():
    os.makedirs(RAW_OUT, exist_ok=True)
    logs = {"inspected_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "calls": []}

    print("=== 1. Token State Inspection (paused / owner / totalSupply) ===")
    for t in TOKENS:
        addr = t["addr"]
        sym = t["symbol"]
        print(f"Token {sym} ({addr}):")
        time.sleep(1.2)
        # paused() 0x5c975abb
        paused_res = eth_call(addr, "0x5c975abb")
        logs["calls"].append({"to": addr, "method": "paused()", "selector": "0x5c975abb", "response": paused_res})
        is_paused = None
        if "result" in paused_res and paused_res["result"]:
            is_paused = (int(paused_res["result"], 16) != 0)
        print(f"  paused(): raw={paused_res.get('result')}, interpreted_paused={is_paused}")
        print("  NOTE: paused() == false proves only that Pausable is not active; does NOT prove unrestricted transferability.")

        time.sleep(1.2)
        # owner() 0x8da5cb5b
        owner_res = eth_call(addr, "0x8da5cb5b")
        logs["calls"].append({"to": addr, "method": "owner()", "selector": "0x8da5cb5b", "response": owner_res})
        owner_addr = None
        if "result" in owner_res and len(owner_res["result"]) >= 66:
            owner_addr = "0x" + owner_res["result"][-40:]
        print(f"  owner(): {owner_addr}")

        time.sleep(1.2)
        # totalSupply() 0x18160ddd
        ts_res = eth_call(addr, "0x18160ddd")
        logs["calls"].append({"to": addr, "method": "totalSupply()", "selector": "0x18160ddd", "response": ts_res})
        ts_val = int(ts_res["result"], 16) if ts_res.get("result") else None
        print(f"  totalSupply: {ts_val}")

    print("\n=== 2. Oracle Inspection ===")
    time.sleep(1.2)
    # price() 0xa035b1fe
    price_res = eth_call(ORACLE_ADDR, "0xa035b1fe")
    logs["calls"].append({"to": ORACLE_ADDR, "method": "price()", "selector": "0xa035b1fe", "response": price_res})
    px_val = int(price_res["result"], 16) if price_res.get("result") else None
    print(f"Oracle {ORACLE_ADDR} price(): raw={price_res.get('result')}, val={px_val}")
    print("  NOTE: Recent successful price() result proves only current block non-revert; does NOT prove historical oracle never reverted.")

    print("\n=== 3. Scoped Uniswap V3 Factory getPool Inspection ===")
    print(f"Inspecting Factory: {UNISWAP_V3_FACTORY}")
    pairs = [
        ("AVLT/USDt0", TOKENS[0]["addr"], TOKENS[1]["addr"]),
        ("AVLT/WHYPE", TOKENS[0]["addr"], WHYPE_ADDR),
    ]
    fee_tiers = [100, 500, 3000, 10000]

    factory_results = {}
    for pair_name, t0, t1 in pairs:
        factory_results[pair_name] = {}
        for fee in fee_tiers:
            time.sleep(1.2)
            # getPool(address,address,uint24) -> 0x1698ee82
            # address padded to 32 bytes, uint24 padded to 32 bytes
            a0 = t0.lower().replace("0x", "").rjust(64, "0")
            a1 = t1.lower().replace("0x", "").rjust(64, "0")
            f_hex = hex(fee)[2:].rjust(64, "0")
            calldata = "0x1698ee82" + a0 + a1 + f_hex
            call_res = eth_call(UNISWAP_V3_FACTORY, calldata)
            pool_addr = None
            if "result" in call_res and len(call_res["result"]) >= 66:
                pool_addr = "0x" + call_res["result"][-40:]
            factory_results[pair_name][str(fee)] = {
                "calldata": calldata,
                "pool": pool_addr,
                "raw_result": call_res.get("result"),
                "error": call_res.get("error"),
            }
            logs["calls"].append({
                "to": UNISWAP_V3_FACTORY,
                "method": f"getPool({pair_name}, fee={fee})",
                "calldata": calldata,
                "response": call_res,
                "interpreted_pool": pool_addr
            })
            print(f"  {pair_name} fee {fee:<5}: pool = {pool_addr}")

    print("\nSCOPE OF ABSENCE DEFINITION:")
    print("  Evidence covers strictly: UniswapV3 Factory 0x2dc0ec0f0db8baf250ecccf268d7dfbf59346e5e")
    print("  Pairs inspected: AVLT/USDt0 and AVLT/WHYPE at fee tiers [100, 500, 3000, 10000] (8 getPool calls).")
    print("  LIMITATION: Does NOT prove zero DEX depth across all HyperEVM venues or alternative DEX protocols.")
    print("  Actual transferable collateral may have other venues or off-chain/issuer redemption pathways.")

    out_file = os.path.join(RAW_OUT, "hyperevm_dex_raw.json")
    with open(out_file, "w") as f:
        json.dump(logs, f, indent=2)
    print(f"\nWrote full raw RPC call log to {out_file}")

if __name__ == "__main__":
    inspect_all()
