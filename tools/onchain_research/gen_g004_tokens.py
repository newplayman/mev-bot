#!/usr/bin/env python3
"""G-004: Investigate token transfer restrictions and paused states."""
import json
import os
import urllib.request

TOKENS = [
    {"chain": "hyperevm", "rpc": "https://rpc.hyperliquid.xyz/evm", "symbol": "AVLT", "addr": "0xd0Ee0CF300DFB598270cd7F4D0c6E0D8F6e13f29"},
    {"chain": "hyperevm", "rpc": "https://rpc.hyperliquid.xyz/evm", "symbol": "USDt0", "addr": "0xB8CE59FC3717ada4C02eaDF9682A9e934F625ebb"},
]

def eth_call(rpc, to, data):
    req = urllib.request.Request(rpc,
        data=json.dumps({"jsonrpc":"2.0","id":1,"method":"eth_call","params":[{"to":to,"data":data},"latest"]}).encode(),
        headers={"Content-Type":"application/json"})
    try:
        res = json.loads(urllib.request.urlopen(req, timeout=10).read())
        return res
    except Exception as e:
        return {"error": str(e)}

def check_token(t):
    rpc = t["rpc"]
    addr = t["addr"]
    print(f"\nChecking {t['symbol']} on {t['chain']} ({addr})...")
    # paused: 0x5c975abb
    paused = eth_call(rpc, addr, "0x5c975abb")
    print("  paused():", paused.get("result") or paused.get("error"))
    # owner: 0x8da5cb5b
    owner = eth_call(rpc, addr, "0x8da5cb5b")
    print("  owner():", owner.get("result") or owner.get("error"))
    # totalSupply: 0x18160ddd
    ts = eth_call(rpc, addr, "0x18160ddd")
    if "result" in ts and ts["result"]:
        print("  totalSupply:", int(ts["result"], 16))

if __name__ == "__main__":
    for t in TOKENS:
        check_token(t)
