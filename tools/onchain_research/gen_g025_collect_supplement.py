import urllib.request
import urllib.error
import json
import time
import hashlib
import os

OUT_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g025/repair-high-result"
RAW_DIR = os.path.join(OUT_DIR, "raw")
os.makedirs(RAW_DIR, exist_ok=True)

HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
}

supplement_manifest = []

def rpc_call(url, method, params, name):
    req_body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params
    }
    payload_bytes = json.dumps(req_body).encode("utf-8")
    req = urllib.request.Request(url, data=payload_bytes, headers=HEADERS)
    
    # Strict rate limit: <= 2 rps (sleep 0.6s)
    time.sleep(0.6)
    
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read()
            status_code = resp.status
    except urllib.error.HTTPError as e:
        status_code = e.code
        body = e.read()
        print(f"HTTP Error {status_code} on {name}")
        if status_code == 429:
            print("Encountered HTTP 429! Stopping immediately as per spec.")
            # Record 429 evidence and abort
            sha = hashlib.sha256(body).hexdigest()
            filepath = os.path.join(RAW_DIR, f"{name}_429.json")
            with open(filepath, "wb") as f:
                f.write(body)
            supplement_manifest.append({
                "name": name,
                "source_url": url,
                "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "http_status": 429,
                "sha256": sha,
                "raw_path": filepath,
                "request": req_body
            })
            raise SystemExit("Aborting due to 429 rate limit as mandated.")
        raise
    
    sha = hashlib.sha256(body).hexdigest()
    filename = f"{name}.json"
    filepath = os.path.join(RAW_DIR, filename)
    with open(filepath, "wb") as f:
        f.write(body)
    
    meta = {
        "name": name,
        "source_url": url,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "http_status": status_code,
        "sha256": sha,
        "raw_path": filepath,
        "request": req_body
    }
    supplement_manifest.append(meta)
    return json.loads(body), sha

def main():
    print("=== G025 Supplement Collector: 21 Read-Only Calls ===")
    eth_rpc = "https://ethereum.publicnode.com"
    arb_rpc = "https://arb1.arbitrum.io/rpc"
    
    # 1. Fetch Boundary Block Headers for Timestamp Proofs
    print("1. Fetching ETH sample boundary block headers (26159592, 26164592)...")
    b1, _ = rpc_call(eth_rpc, "eth_getBlockByNumber", ["0x18f29e8", False], "eth_block_26159592")
    ts1 = int(b1["result"]["timestamp"], 16) if b1.get("result") else None
    print(f"  ETH block 26159592 timestamp: {ts1}")
    
    b2, _ = rpc_call(eth_rpc, "eth_getBlockByNumber", ["0x18f3d70", False], "eth_block_26164592")
    ts2 = int(b2["result"]["timestamp"], 16) if b2.get("result") else None
    print(f"  ETH block 26164592 timestamp: {ts2}")
    
    print("2. Fetching Arbitrum boundary block headers (511410201, 513624752)...")
    a1, _ = rpc_call(arb_rpc, "eth_getBlockByNumber", ["0x1e7b8019", False], "arb_block_511410201")
    ats1 = int(a1["result"]["timestamp"], 16) if a1.get("result") else None
    print(f"  Arb block 511410201 timestamp: {ats1}")
    
    a2, _ = rpc_call(arb_rpc, "eth_getBlockByNumber", ["0x1e9d4ab0", False], "arb_block_513624752")
    ats2 = int(a2["result"]["timestamp"], 16) if a2.get("result") else None
    print(f"  Arb block 513624752 timestamp: {ats2}")
    
    # 2. Fetch the remaining 17 Liquity Redemption transactions
    # Load original 41 logs to get exact tx hashes
    orig_logs_path = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g025/raw/liquity_v2_weth_redemptions_sample.json"
    with open(orig_logs_path) as f:
        orig_data = json.load(f)
    all_txs = sorted(list(set(l["transactionHash"] for l in orig_data["result"])))
    print(f"Total unique transactions in Liquity sample: {len(all_txs)}")
    
    # Skip tx1 and tx2 which are already collected in parent raw
    existing_txs = {
        "0xc31ec6a07fe9ef0e3345fb22aa7c2f31f991c58a3ffa1a9b0dc5b9bc8866b2aa",
        "0x549feba670d8e9303de97855c08cc69d3b81394291407ada1c698aab2667fe59"
    }
    needed_txs = [tx for tx in all_txs if tx not in existing_txs]
    print(f"Transactions to fetch: {len(needed_txs)}")
    
    for idx, tx_hash in enumerate(needed_txs):
        name = f"tx_extra_{idx+1}_{tx_hash[:10]}"
        print(f"  Fetching tx ({idx+1}/{len(needed_txs)}): {tx_hash}...")
        rpc_call(eth_rpc, "eth_getTransactionByHash", [tx_hash], name)
    
    manifest_out = os.path.join(OUT_DIR, "supplement_manifest.json")
    with open(manifest_out, "w") as f:
        json.dump(supplement_manifest, f, indent=2)
    print(f"Supplement collection complete! Recorded {len(supplement_manifest)} items to {manifest_out}")

if __name__ == "__main__":
    main()
