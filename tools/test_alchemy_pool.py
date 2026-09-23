#!/usr/bin/env python3
"""
Test Alchemy Keys for RH (Chain ID 4663) and BSC (Chain ID 56).
Validates connectivity, chainId, blockNumber, and eth_call state override capabilities.
"""

import json
import time
import urllib.request
import urllib.error

KEYS = {
    "key1": "alch_G0nA8s77Uw-FNgihrAKvf",
    "key2": "alch_B-tEqf4cVmVUi-Zp9_DjS",
    "key3": "WykEMBsfv6eBq0DDEYyBi",
}

NETWORKS = {
    "RH": {
        "expected_chain_id": 4663,
        "url_template": "https://robinhood-mainnet.g.alchemy.com/v2/{key}",
        "call_contract": "0x4200000000000000000000000000000000000006", # WETH on RH/OP-stack
    },
    "BSC": {
        "expected_chain_id": 56,
        "url_template": "https://bnb-mainnet.g.alchemy.com/v2/{key}",
        "call_contract": "0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c", # WBNB on BSC
    },
}

def rpc_call(url: str, method: str, params: list, req_id: int = 1) -> dict:
    payload = json.dumps({
        "jsonrpc": "2.0",
        "id": req_id,
        "method": method,
        "params": params,
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "ATS-RPC-Tester/1.0"}
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            latency = (time.time() - t0) * 1000
            data = json.loads(resp.read().decode("utf-8"))
            return {"status": "ok", "latency_ms": latency, "result": data.get("result"), "error": data.get("error")}
    except urllib.error.HTTPError as e:
        latency = (time.time() - t0) * 1000
        err_msg = e.read().decode("utf-8", errors="replace")
        return {"status": f"HTTP {e.code}", "latency_ms": latency, "error": err_msg}
    except Exception as e:
        latency = (time.time() - t0) * 1000
        return {"status": "error", "latency_ms": latency, "error": str(e)}

def test_key(key_name: str, key_val: str):
    print(f"\n==========================================")
    print(f"Testing {key_name} (token: ...{key_val[-6:]})")
    print(f"==========================================")
    results = {}
    for net_name, net_info in NETWORKS.items():
        url = net_info["url_template"].format(key=key_val)
        print(f"  [{net_name}] URL: {url.split('/v2/')[0]}/v2/...{key_val[-6:]}")
        
        # 1. eth_chainId
        chain_res = rpc_call(url, "eth_chainId", [])
        if chain_res["status"] == "ok" and chain_res["result"]:
            chain_id = int(chain_res["result"], 16)
            chain_match = (chain_id == net_info["expected_chain_id"])
            print(f"    - eth_chainId: {chain_id} (Expected {net_info['expected_chain_id']}) -> {'PASS' if chain_match else 'MISMATCH'}")
        else:
            chain_match = False
            print(f"    - eth_chainId: FAIL -> {chain_res}")

        # 2. eth_blockNumber
        block_res = rpc_call(url, "eth_blockNumber", [])
        if block_res["status"] == "ok" and block_res["result"]:
            block_num = int(block_res["result"], 16)
            print(f"    - eth_blockNumber: {block_num:,} (Latency: {block_res['latency_ms']:.1f}ms)")
        else:
            block_num = None
            print(f"    - eth_blockNumber: FAIL -> {block_res}")

        # 3. eth_call (totalSupply 0x18160ddd)
        call_res = rpc_call(url, "eth_call", [{"to": net_info["call_contract"], "data": "0x18160ddd"}, "latest"])
        if call_res["status"] == "ok" and call_res["result"]:
            print(f"    - eth_call (totalSupply): SUCCESS (Latency: {call_res['latency_ms']:.1f}ms)")
        else:
            print(f"    - eth_call: FAIL -> {call_res}")

        # 4. eth_call with State Override
        override_res = rpc_call(url, "eth_call", [
            {"to": "0x0000000000000000000000000000000000000000", "data": "0x"},
            "latest",
            {"0x0000000000000000000000000000000000000000": {"balance": "0xde0b6b3a7640000"}}
        ])
        state_override_ok = (override_res["status"] == "ok" and override_res.get("error") is None)
        print(f"    - eth_call (State Override): {'SUPPORTED' if state_override_ok else 'UNSUPPORTED'} (Latency: {override_res['latency_ms']:.1f}ms)")

        results[net_name] = {
            "chain_match": chain_match,
            "block_number": block_num,
            "call_ok": call_res.get("status") == "ok",
            "state_override": state_override_ok,
            "latency_ms": round(block_res.get("latency_ms", 0), 1),
        }
    return results

if __name__ == "__main__":
    summary = {}
    for name, key in KEYS.items():
        summary[name] = test_key(name, key)
    
    print("\n\n================ FINAL SUMMARY ================")
    print(json.dumps(summary, indent=2))
