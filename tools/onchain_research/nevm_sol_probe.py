#!/usr/bin/env python3
"""
Solana Public Endpoint Prober and Artifact Collector for N-001-SOL
Probes official and community public RPC endpoints, records exact latency, status,
raw response SHA256, and saves gzipped raw responses into the research data directory.
"""

import os
import sys
import json
import time
import gzip
import hashlib
import datetime
import urllib.request
import urllib.error

DATA_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/sol"
PROBES_DIR = os.path.join(DATA_DIR, "probes")
SOURCES_DIR = os.path.join(DATA_DIR, "sources")

def ensure_dirs():
    os.makedirs(PROBES_DIR, exist_ok=True)
    os.makedirs(SOURCES_DIR, exist_ok=True)

def post_rpc(endpoint, method, params=None, timeout=30, custom_headers=None):
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params if params is not None else []
    }
    body_bytes = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
    }
    if custom_headers:
        headers.update(custom_headers)

    req = urllib.request.Request(endpoint, data=body_bytes, headers=headers)
    t0 = time.time()
    utc_start = datetime.datetime.now(datetime.timezone.utc).isoformat()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp_bytes = resp.read()
            lat_ms = (time.time() - t0) * 1000
            status = resp.status
            resp_headers = dict(resp.headers)
            sha = hashlib.sha256(resp_bytes).hexdigest()
            return {
                "endpoint": endpoint,
                "method": method,
                "params": params,
                "utc_timestamp": utc_start,
                "status_code": status,
                "latency_ms": round(lat_ms, 2),
                "sha256": sha,
                "raw_bytes": resp_bytes,
                "headers": resp_headers,
                "error": None
            }
    except urllib.error.HTTPError as e:
        lat_ms = (time.time() - t0) * 1000
        resp_bytes = e.read()
        sha = hashlib.sha256(resp_bytes).hexdigest()
        return {
            "endpoint": endpoint,
            "method": method,
            "params": params,
            "utc_timestamp": utc_start,
            "status_code": e.code,
            "latency_ms": round(lat_ms, 2),
            "sha256": sha,
            "raw_bytes": resp_bytes,
            "headers": dict(e.headers),
            "error": f"HTTPError {e.code}"
        }
    except Exception as e:
        lat_ms = (time.time() - t0) * 1000
        return {
            "endpoint": endpoint,
            "method": method,
            "params": params,
            "utc_timestamp": utc_start,
            "status_code": None,
            "latency_ms": round(lat_ms, 2),
            "sha256": None,
            "raw_bytes": b"",
            "headers": {},
            "error": str(e)
        }

def save_probe(name, probe_result, manifest):
    filename = f"{name}.json.gz"
    filepath = os.path.join(PROBES_DIR, filename)
    with gzip.open(filepath, "wb") as f:
        f.write(probe_result["raw_bytes"])
    
    # Store manifest entry without large raw_bytes
    entry = dict(probe_result)
    del entry["raw_bytes"]
    entry["file"] = filename
    entry["bytes_length"] = len(probe_result["raw_bytes"])
    manifest.append(entry)
    print(f"Saved {name}: status={entry['status_code']}, lat={entry['latency_ms']}ms, size={entry['bytes_length']} bytes, sha256={entry['sha256']}")
    return entry

def download_source(name, url):
    filepath = os.path.join(SOURCES_DIR, f"{name}.md")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            content = resp.read()
            with open(filepath, "wb") as f:
                f.write(content)
            sha = hashlib.sha256(content).hexdigest()
            print(f"Downloaded source {name}: {len(content)} bytes, sha256={sha}")
            return {
                "name": name,
                "url": url,
                "bytes": len(content),
                "sha256": sha,
                "file": f"{name}.md"
            }
    except Exception as e:
        print(f"Failed to download source {name} from {url}: {e}")
        return None

def main():
    ensure_dirs()
    manifest = []
    sources = []

    print("=== Downloading Official Documentation Sources ===")
    s1 = download_source(
        "solana_official_clusters",
        "https://raw.githubusercontent.com/solana-foundation/developer-content/main/docs/core/clusters.md"
    )
    if s1:
        sources.append(s1)

    s2 = download_source(
        "jito_onchain_addresses",
        "https://raw.githubusercontent.com/jito-foundation/jito-programs/master/README.md"
    )
    if s2:
        sources.append(s2)

    print("\n=== Probing Solana Endpoints ===")
    # 1. Official endpoint health & basic calls
    official_ep = "https://api.mainnet-beta.solana.com"
    publicnode_ep = "https://solana-rpc.publicnode.com"
    ankr_ep = "https://rpc.ankr.com/solana"

    # Health probes
    res = post_rpc(official_ep, "getHealth")
    save_probe("official_getHealth", res, manifest)
    time.sleep(0.5)

    res = post_rpc(publicnode_ep, "getHealth")
    save_probe("publicnode_getHealth", res, manifest)
    time.sleep(0.5)

    res = post_rpc(ankr_ep, "getHealth")
    save_probe("ankr_getHealth", res, manifest)
    time.sleep(0.5)

    # Slot & epoch info on official
    res = post_rpc(official_ep, "getSlot", [{"commitment": "finalized"}])
    entry = save_probe("official_getSlot_finalized", res, manifest)
    slot_finalized = None
    if res["raw_bytes"]:
        try:
            slot_finalized = json.loads(res["raw_bytes"]).get("result")
        except:
            pass
    time.sleep(0.5)

    res = post_rpc(official_ep, "getEpochInfo")
    save_probe("official_getEpochInfo", res, manifest)
    time.sleep(0.5)

    res = post_rpc(official_ep, "getFirstAvailableBlock")
    save_probe("official_getFirstAvailableBlock", res, manifest)
    time.sleep(0.5)

    if slot_finalized:
        print(f"\nProbing recent block at slot {slot_finalized}...")
        # Recent block with maxSupportedTransactionVersion: 1
        res = post_rpc(official_ep, "getBlock", [
            slot_finalized,
            {
                "encoding": "json",
                "maxSupportedTransactionVersion": 1,
                "transactionDetails": "full",
                "rewards": False
            }
        ])
        save_probe(f"official_getBlock_recent_slot_{slot_finalized}", res, manifest)
        time.sleep(1.0)

        # Recent block with maxSupportedTransactionVersion: 0 (demonstrating version compatibility error)
        res_v0 = post_rpc(official_ep, "getBlock", [
            slot_finalized,
            {
                "encoding": "json",
                "maxSupportedTransactionVersion": 0,
                "transactionDetails": "full",
                "rewards": False
            }
        ])
        save_probe(f"official_getBlock_recent_v0_slot_{slot_finalized}", res_v0, manifest)
        time.sleep(1.0)

        # Historical block from ~24h ago
        # 24h = ~332,000 slots ago
        slot_24h = slot_finalized - 332000
        print(f"\nProbing historical block at slot {slot_24h} (~24h ago)...")
        # First query getBlocks around that range
        res_blocks = post_rpc(official_ep, "getBlocks", [slot_24h, slot_24h + 10])
        save_probe(f"official_getBlocks_24h_range_{slot_24h}", res_blocks, manifest)
        time.sleep(1.0)

        hist_slot = None
        if res_blocks["raw_bytes"]:
            try:
                b_list = json.loads(res_blocks["raw_bytes"]).get("result", [])
                if b_list:
                    hist_slot = b_list[0]
            except:
                pass
        
        if hist_slot:
            print(f"Found historical slot {hist_slot}, querying full getBlock...")
            res_hist = post_rpc(official_ep, "getBlock", [
                hist_slot,
                {
                    "encoding": "json",
                    "maxSupportedTransactionVersion": 1,
                    "transactionDetails": "full",
                    "rewards": False
                }
            ])
            save_probe(f"official_getBlock_24h_slot_{hist_slot}", res_hist, manifest)
            time.sleep(1.0)

    # Save manifest.json
    manifest_path = os.path.join(PROBES_DIR, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump({
            "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "probes": manifest,
            "sources": sources
        }, f, indent=2)
    print(f"\nManifest written to {manifest_path}")

if __name__ == "__main__":
    main()
