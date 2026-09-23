#!/usr/bin/env python3
"""
BSC MEV Radar: Phase 0 Preflight & RPC Probe
Probes Alchemy BSC endpoints (Chain ID: 56) for:
1. eth_chainId (expected 56 / 0x38)
2. eth_blockNumber & latency
3. eth_call (WBNB contract 0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c)
4. State override support
5. eth_getLogs bounded range
"""

import json
import time
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = ROOT / "reports"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

KEYS = {
    "key1": "alch_G0nA8s77Uw-FNgihrAKvf",
    "key2": "alch_B-tEqf4cVmVUi-Zp9_DjS",
    "key3": "WykEMBsfv6eBq0DDEYyBi",
}

WBNB_ADDRESS = "0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c"
PANCAKE_V3_FACTORY = "0x0BFbCF9fa4f9C56B0F40a671Ad40E0805A091865"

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
        headers={"Content-Type": "application/json", "User-Agent": "BSC-MEV-Radar-Probe/1.0"}
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            lat = (time.time() - t0) * 1000.0
            data = json.loads(resp.read().decode("utf-8"))
            return {"ok": True, "latency_ms": lat, "result": data.get("result"), "error": data.get("error")}
    except urllib.error.HTTPError as e:
        lat = (time.time() - t0) * 1000.0
        return {"ok": False, "latency_ms": lat, "http_status": e.code, "error": str(e)}
    except Exception as e:
        lat = (time.time() - t0) * 1000.0
        return {"ok": False, "latency_ms": lat, "error": str(e)}

def run_preflight():
    results = {}
    for name, key in KEYS.items():
        url = f"https://bnb-mainnet.g.alchemy.com/v2/{key}"
        print(f"[*] Probing BSC on {name}...")

        # 1. Chain ID
        r_cid = rpc_call(url, "eth_chainId", [])
        cid = int(r_cid.get("result", "0x0"), 16) if r_cid.get("ok") else None

        # 2. Block Number
        r_bn = rpc_call(url, "eth_blockNumber", [])
        bn = int(r_bn.get("result", "0x0"), 16) if r_bn.get("ok") else None

        # 3. Call WBNB totalSupply
        r_call = rpc_call(url, "eth_call", [{"to": WBNB_ADDRESS, "data": "0x18160ddd"}, "latest"])

        # 4. State Override
        r_override = rpc_call(url, "eth_call", [
            {"to": "0x0000000000000000000000000000000000000000", "data": "0x"},
            "latest",
            {"0x0000000000000000000000000000000000000000": {"balance": "0xde0b6b3a7640000"}}
        ])

        # 5. Small logs probe (5 blocks)
        if bn:
            r_logs = rpc_call(url, "eth_getLogs", [{
                "fromBlock": hex(bn - 5),
                "toBlock": hex(bn),
                "address": PANCAKE_V3_FACTORY,
            }])
        else:
            r_logs = {"ok": False, "error": "NO_BLOCK_NUMBER"}

        results[name] = {
            "chain_id": cid,
            "chain_match": (cid == 56),
            "block_number": bn,
            "latency_ms": round(r_bn.get("latency_ms", 0), 1),
            "call_ok": r_call.get("ok") and r_call.get("error") is None,
            "state_override_supported": r_override.get("ok") and r_override.get("error") is None,
            "logs_probe_ok": r_logs.get("ok"),
        }

    report = {
        "schema_version": "bsc-radar-preflight/1.0",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "chain_id": 56,
        "target_chain": "BNB Smart Chain (BSC)",
        "endpoints_probed": len(KEYS),
        "all_endpoints_healthy": all(v["chain_match"] and v["call_ok"] for v in results.values()),
        "endpoints": results,
    }

    out_file = REPORTS_DIR / "BSC_PREFLIGHT_REPORT.json"
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"\n[+] BSC Preflight Complete. Report saved to {out_file}")
    print(json.dumps(report, indent=2))
    return report

if __name__ == "__main__":
    run_preflight()
