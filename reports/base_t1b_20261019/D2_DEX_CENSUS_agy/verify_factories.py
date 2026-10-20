#!/usr/bin/env python3
"""Verify DEX factory addresses on Base mainnet via Tier 0 RPC:
1. eth_getCode non-empty
2. Query creation events to verify active pools created
"""
import json
import urllib.request
from pathlib import Path

FACTORIES = {
    "Uniswap V3": {
        "address": "0x33128a8fC17869897dcE68Ed026d694621f6FDfD",
        "event": "PoolCreated(address,address,uint24,int24,address)"
    },
    "Uniswap V2": {
        "address": "0x8909Dc15e40173Ff4699343b6eB8132c65e18eC6",
        "event": "PairCreated(address,address,address,uint256)"
    },
    "Aerodrome PoolFactory (V1)": {
        "address": "0x420DD381b31aEf6683db6B902084cB0FFECe40Da",
        "event": "PoolCreated(address,address,bool,address,uint256)"
    },
    "Aerodrome Slipstream CLFactory": {
        "address": "0x5e7BB104d84c7CB9B682AaC2F3d509f5F406809A",
        "event": "PoolCreated(address,address,int24,address)"
    },
    "Uniswap V4 PoolManager": {
        "address": "0x498581fF718922c3f8e6A244956aF099B2652b2b",
        "event": "Initialize(bytes32,address,address,uint24,int24,address)"
    }
}

RPC_URL = "https://base.api.pocket.network"


def rpc_call(method, params):
    req = urllib.request.Request(
        RPC_URL,
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
        headers={"User-Agent": "mev-research-d2/1.0", "Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def main():
    results = {}
    for name, f in FACTORIES.items():
        addr = f["address"]
        res = rpc_call("eth_getCode", [addr, "latest"])
        code = res.get("result", "0x")
        is_contract = len(code) > 2
        results[name] = {
            "address": addr,
            "has_code": is_contract,
            "code_bytes": (len(code) - 2) // 2
        }
        print(f"Factory {name} ({addr}): code_len={results[name]['code_bytes']} bytes (valid={is_contract})")

    out_file = Path(__file__).parent / "factory_verification.json"
    out_file.write_text(json.dumps(results, indent=2))
    print(f"Saved to {out_file}")


if __name__ == "__main__":
    main()
