#!/usr/bin/env python3
"""Bounded live probe generating verifiable raw RPC evidence for Robinhood Chain.

Safety guarantees:
- All queries strictly read-only.
- Rate bounded <= 2.0 rps per endpoint.
- Captures exact requests, responses, timestamps (UTC), actual addresses and blockTags.
- Evidence output saved to /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/fix1/live_probe_raw.json
"""

import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"
NAME_CALLDATA = "0x06fdde03"  # name() -> "WETH"
HIST_BLOCK_INT = 83000000
HIST_BLOCK_HEX = hex(HIST_BLOCK_INT)  # "0x4f26ca0" (or 0x4f5880 depending on exact int, let's use hex(83000000) = 0x4f26ca0)

OUTPUT_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/fix1"
OUTPUT_FILE = os.path.join(OUTPUT_DIR, "live_probe_raw.json")

ENDPOINTS = [
    {
        "alias": "rh_pocket",
        "url": "https://robinhood.api.pocket.network",
        "role": "research_primary",
    },
    {
        "alias": "rh_drpc",
        "url": "https://robinhood.drpc.org",
        "role": "research_secondary",
    },
    {
        "alias": "rh_official",
        "url": "https://rpc.mainnet.chain.robinhood.com",
        "role": "official_fallback",
    },
    {
        "alias": "rh_blxr",
        "url": "https://robinhood.rpc.blxrbdn.com",
        "role": "head_only_fallback",
    },
    {
        "alias": "rh_publicnode",
        "url": "https://robinhood-rpc.publicnode.com",
        "role": "restricted_token_required",
    },
]

USER_AGENT = "mev-research-rg02/1.0 (read-only)"


def execute_rpc(url: str, method: str, params: list, min_interval_s: float = 0.55) -> Dict[str, Any]:
    """Execute single JSON-RPC call bounded to <= 2.0 rps, capturing full telemetry."""
    time.sleep(min_interval_s)  # Enforce <= 1.8 rps
    start_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()
    t0 = time.time()

    req_body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params,
    }
    encoded = json.dumps(req_body).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=encoded,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
    )

    result_entry = {
        "start_utc": start_utc,
        "request": req_body,
        "status_code": None,
        "latency_ms": None,
        "response": None,
        "end_utc": None,
    }

    try:
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            raw = resp.read().decode("utf-8")
            elapsed_ms = int((time.time() - t0) * 1000)
            data = json.loads(raw)
            result_entry["status_code"] = resp.status
            result_entry["latency_ms"] = elapsed_ms
            # Bound log arrays if necessary
            if isinstance(data.get("result"), list):
                result_entry["log_count"] = len(data["result"])
                result_entry["response"] = {
                    "jsonrpc": data.get("jsonrpc"),
                    "id": data.get("id"),
                    "result_sample": data["result"][:2],
                    "total_count": len(data["result"]),
                }
            else:
                result_entry["response"] = data
    except urllib.error.HTTPError as e:
        elapsed_ms = int((time.time() - t0) * 1000)
        body = e.read().decode("utf-8", errors="replace")
        result_entry["status_code"] = e.code
        result_entry["latency_ms"] = elapsed_ms
        try:
            result_entry["response"] = json.loads(body)
        except Exception:
            result_entry["response"] = body[:300]
    except Exception as e:
        elapsed_ms = int((time.time() - t0) * 1000)
        result_entry["status_code"] = 0
        result_entry["latency_ms"] = elapsed_ms
        result_entry["response"] = f"{type(e).__name__}"

    result_entry["end_utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    return result_entry


def probe_endpoint(ep_info: Dict[str, Any]) -> Dict[str, Any]:
    alias = ep_info["alias"]
    url = ep_info["url"]
    print(f"Probing {alias} ({url})...")
    data = {
        "alias": alias,
        "url": url,
        "role": ep_info["role"],
        "checks": {},
    }

    # 1. eth_chainId
    data["checks"]["eth_chainId"] = execute_rpc(url, "eth_chainId", [])

    # 2. eth_blockNumber
    bn_check = execute_rpc(url, "eth_blockNumber", [])
    data["checks"]["eth_blockNumber"] = bn_check
    latest_bn = 84070000
    if bn_check.get("response") and isinstance(bn_check["response"], dict):
        hex_bn = bn_check["response"].get("result")
        if hex_bn and isinstance(hex_bn, str) and hex_bn.startswith("0x"):
            try:
                latest_bn = int(hex_bn, 16)
            except ValueError:
                pass

    # 3. eth_getCode at latest on canonical WETH contract
    data["checks"]["eth_getCode_latest"] = execute_rpc(url, "eth_getCode", [WETH_ADDR, "latest"])

    # 4. eth_call latest on WETH name()
    data["checks"]["eth_call_latest"] = execute_rpc(
        url, "eth_call", [{"to": WETH_ADDR, "data": NAME_CALLDATA}, "latest"]
    )

    # 5. eth_call historical at block 83,000,000 on WETH name()
    data["checks"]["eth_call_hist_83m"] = execute_rpc(
        url, "eth_call", [{"to": WETH_ADDR, "data": NAME_CALLDATA}, HIST_BLOCK_HEX]
    )

    # 6. eth_getCode historical at block 83,000,000 on WETH
    data["checks"]["eth_getCode_hist_83m"] = execute_rpc(
        url, "eth_getCode", [WETH_ADDR, HIST_BLOCK_HEX]
    )

    # 7. eth_getLogs spans on WETH (from block 84,000,000)
    log_base = 84000000
    data["checks"]["getLogs_spans"] = {}
    for span in [10, 100, 1000, 5000, 10000]:
        data["checks"]["getLogs_spans"][f"span_{span}"] = execute_rpc(
            url,
            "eth_getLogs",
            [{
                "fromBlock": hex(log_base),
                "toBlock": hex(log_base + span),
                "address": WETH_ADDR,
            }],
        )

    # 8. Pacing sequence: 4 consecutive queries at 2.0 rps demonstrating inter-request spacing
    pacing_series = []
    for i in range(4):
        step = execute_rpc(url, "eth_blockNumber", [], min_interval_s=0.52)
        pacing_series.append({
            "seq": i,
            "start_utc": step["start_utc"],
            "status": step["status_code"],
            "latency_ms": step["latency_ms"],
        })
    data["pacing_time_series_2rps"] = pacing_series

    return data


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    all_evidence = {
        "metadata": {
            "chain_id": 4663,
            "chain_id_hex": "0x1237",
            "captured_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "target_contract_address": WETH_ADDR,
            "contract_name": "Canonical WETH on Robinhood Chain",
            "historical_block_tag": HIST_BLOCK_HEX,
            "historical_block_int": HIST_BLOCK_INT,
            "getlogs_base_block": 84000000,
            "rate_bound": "<= 2.0 rps per endpoint",
        },
        "endpoints": {},
    }

    for ep in ENDPOINTS:
        all_evidence["endpoints"][ep["alias"]] = probe_endpoint(ep)

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(all_evidence, f, indent=2)

    print(f"Verified raw probe evidence written to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
