#!/usr/bin/env python3
"""Sei N-001 public endpoint probe and raw evidence collector.

Strictly read-only. Stdlib only.
Queries documented public endpoints for Sei (Chain ID 1329 / 0x531):
- eth_chainId
- eth_blockNumber
- eth_getBlockByNumber (latest, ~6h historical, ~24h historical)
- eth_getLogs (address-less with AMM swap topics)

Saves raw gzipped responses and manifest to output directory.
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

UA = "evm-arb-census/0.1 (sei-probe; read-only)"
TOPIC_V2 = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
TOPIC_V3 = "0xc42079f94a6350d7e6235f29174924f9d5fb2017f2e83bc290d5c8256cf6a7ec"

CANDIDATES = [
    {
        "alias": "sei_official",
        "name": "Sei Official Public RPC",
        "url": "https://evm-rpc.sei-apis.com",
        "doc_url": "https://docs.sei.io/learn/dev-chains",
        "doc_limit": "UNKNOWN (undocumented in official docs; rate limits apply)",
        "safe_rps": 0.5,
    },
    {
        "alias": "sei_swiftnodes",
        "name": "Swiftnodes Public RPC",
        "url": "https://rpc.swiftnodes.io/rpc/sei",
        "doc_url": "https://chainlist.org/chain/1329",
        "doc_limit": "UNKNOWN (undocumented on public gateway; unknown limit capped at <=0.5 rps)",
        "safe_rps": 0.5,
    },
    {
        "alias": "sei_stakeme",
        "name": "StakeMe Public RPC",
        "url": "https://sei-evm-rpc.stakeme.pro",
        "doc_url": "https://chainlist.org/chain/1329",
        "doc_limit": "UNKNOWN (undocumented on public gateway; unknown limit capped at <=0.5 rps)",
        "safe_rps": 0.5,
    },
    {
        "alias": "sei_pocket",
        "name": "Pocket Network Public RPC",
        "url": "https://sei.api.pocket.network",
        "doc_url": "https://chainlist.org/chain/1329",
        "doc_limit": "UNKNOWN (requires address parameter on eth_getLogs)",
        "safe_rps": 0.5,
    },
    {
        "alias": "sei_drpc",
        "name": "dRPC Public Gateway",
        "url": "https://sei.drpc.org",
        "doc_url": "https://chainlist.org/chain/1329",
        "doc_limit": "UNKNOWN (anonymous gateway returns 403 on getLogs)",
        "safe_rps": 0.5,
    },
]


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


def http_rpc(url: str, method: str, params: list, timeout: float = 35.0, max_retries: int = 2) -> dict:
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": UA},
    )

    last_exc = None
    for attempt in range(max_retries):
        t0 = time.time()
        start_utc = utc_now()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_bytes = resp.read()
                latency_ms = (time.time() - t0) * 1000.0
                status_code = resp.status
                sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
                parsed = json.loads(raw_bytes.decode("utf-8", "replace"))
                return {
                    "ok": True,
                    "method": method,
                    "params": params,
                    "http_method": "POST",
                    "http_status": status_code,
                    "latency_ms": round(latency_ms, 2),
                    "utc_start": start_utc,
                    "raw_bytes": raw_bytes,
                    "raw_sha256": sha256_hex,
                    "response": parsed,
                }
        except urllib.error.HTTPError as e:
            latency_ms = (time.time() - t0) * 1000.0
            raw_err = e.read() if hasattr(e, "read") else b""
            sha256_hex = hashlib.sha256(raw_err).hexdigest() if raw_err else None
            parsed = None
            try:
                parsed = json.loads(raw_err.decode("utf-8", "replace"))
            except Exception:
                pass
            if e.code == 429 and attempt < max_retries - 1:
                time.sleep(5.0 * (attempt + 1))
                continue
            return {
                "ok": False,
                "method": method,
                "params": params,
                "http_method": "POST",
                "http_status": e.code,
                "latency_ms": round(latency_ms, 2),
                "utc_start": start_utc,
                "raw_bytes": raw_err,
                "raw_sha256": sha256_hex,
                "error": f"HTTP {e.code}: {e.reason}",
                "response": parsed,
            }
        except Exception as e:
            latency_ms = (time.time() - t0) * 1000.0
            last_exc = e
            if attempt < max_retries - 1:
                time.sleep(3.0)
                continue
            return {
                "ok": False,
                "method": method,
                "params": params,
                "http_method": "POST",
                "http_status": None,
                "latency_ms": round(latency_ms, 2),
                "utc_start": start_utc,
                "raw_bytes": b"",
                "raw_sha256": None,
                "error": f"{type(e).__name__}: {str(e)}",
                "response": None,
            }
    return {
        "ok": False,
        "method": method,
        "params": params,
        "http_method": "POST",
        "http_status": None,
        "latency_ms": 0.0,
        "utc_start": utc_now(),
        "raw_bytes": b"",
        "raw_sha256": None,
        "error": f"Retries exhausted: {last_exc}",
        "response": None,
    }


def run_probe(out_dir: Path) -> dict:
    raw_dir = out_dir / "raw_probes"
    raw_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "probe_time_utc": utc_now(),
        "chain_id_target": 1329,
        "chain_id_hex": "0x531",
        "endpoints": {},
    }

    for ep in CANDIDATES:
        alias = ep["alias"]
        url = ep["url"]
        print(f"[*] Probing {alias} ({url})...", flush=True)

        ep_results = {
            "meta": ep,
            "calls": [],
        }

        # 1. eth_chainId
        c_id = http_rpc(url, "eth_chainId", [])
        ep_results["calls"].append(c_id)
        time.sleep(2.0)

        # 2. eth_blockNumber
        c_bn = http_rpc(url, "eth_blockNumber", [])
        ep_results["calls"].append(c_bn)
        time.sleep(2.0)

        latest_bn = None
        if c_bn["ok"] and isinstance(c_bn.get("response"), dict):
            res = c_bn["response"].get("result")
            if isinstance(res, str) and res.startswith("0x"):
                latest_bn = int(res, 16)

        if latest_bn is not None:
            # 3. eth_getBlockByNumber (latest)
            c_blk_latest = http_rpc(url, "eth_getBlockByNumber", [hex(latest_bn), False])
            ep_results["calls"].append(c_blk_latest)
            time.sleep(2.0)

            # 4. eth_getBlockByNumber (~6h ago: ~48,000 blocks)
            bn_6h = max(1, latest_bn - 48000)
            c_blk_6h = http_rpc(url, "eth_getBlockByNumber", [hex(bn_6h), False])
            ep_results["calls"].append(c_blk_6h)
            time.sleep(2.0)

            # 5. eth_getBlockByNumber (~24h ago: ~190,000 blocks)
            bn_24h = max(1, latest_bn - 190000)
            c_blk_24h = http_rpc(url, "eth_getBlockByNumber", [hex(bn_24h), False])
            ep_results["calls"].append(c_blk_24h)
            time.sleep(2.0)

            # 6. eth_getLogs (address-less over 50 blocks)
            c_logs_50 = http_rpc(
                url,
                "eth_getLogs",
                [{"fromBlock": hex(latest_bn - 50), "toBlock": hex(latest_bn), "topics": [[TOPIC_V2, TOPIC_V3]]}],
            )
            ep_results["calls"].append(c_logs_50)
            time.sleep(2.0)

            # 7. eth_getLogs (address-less over 1000 blocks)
            c_logs_1000 = http_rpc(
                url,
                "eth_getLogs",
                [{"fromBlock": hex(latest_bn - 1000), "toBlock": hex(latest_bn), "topics": [TOPIC_V2]}],
            )
            ep_results["calls"].append(c_logs_1000)
            time.sleep(2.0)

        # Save gzipped raw responses for this endpoint
        ep_manifest_calls = []
        for idx, call_record in enumerate(ep_results["calls"]):
            raw_data = call_record["raw_bytes"]
            sha = call_record["raw_sha256"]
            method = call_record["method"]
            fname = f"{alias}_{idx}_{method}.json.gz"
            fpath = raw_dir / fname
            with gzip.open(fpath, "wb") as gz_f:
                gz_f.write(raw_data)

            # clean record for json manifest (drop raw bytes)
            cleaned = {k: v for k, v in call_record.items() if k != "raw_bytes"}
            cleaned["raw_file"] = str(fpath)
            ep_manifest_calls.append(cleaned)

        manifest["endpoints"][alias] = {
            "meta": ep,
            "calls": ep_manifest_calls,
        }

    manifest_path = raw_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    print(f"[✓] Probe complete. Manifest saved to: {manifest_path}", flush=True)
    return manifest


if __name__ == "__main__":
    if len(sys.argv) > 1:
        target_dir = Path(sys.argv[1])
    else:
        target_dir = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sei")
    run_probe(target_dir)
