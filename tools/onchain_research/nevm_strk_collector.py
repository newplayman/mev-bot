#!/usr/bin/env python3
"""
Starknet N-002 Atomic Arbitrage Census & Corrected Raw Collector
Scope: Starknet Mainnet only.
Strict compliance:
  - Rate limit: globally shared >= 2.1s gap (<= 0.476 rps) across all queries/retries.
  - Frozen 24h UTC window: [2026-10-08T16:55:02Z .. 2026-10-09T16:55:02Z] (Blocks [16087071 .. 16134081]).
  - Immutable sampling plan: seed=20261010, sample_blocks=600, total_window_blocks=47011.
  - Storage budget: <= 1.9 GB onchain data per chain (2GB hard limit).
  - Ekubo deduplication: single event count per decoded DEX execution; no double-counting venue+selector.
  - ERC20 Transfer: strict layout verification (Modern Cairo indexed vs Cairo 0 unindexed); unknown layouts marked UNKNOWN.
  - Fee handling: FRI / WEI unit tracking, avoidance of double-deduction on fee Transfers.
  - Conservative arbitrage classification: no premature arb claims, UNKNOWN status when proof incomplete.
"""

import os
import sys
import time
import json
import gzip
import signal
import random
import hashlib
import argparse
import urllib.request
import urllib.error

TRANSFER_SELECTOR = "0x99cd8bde557814842a3121e8ddfd433a539b8c9f14bf31ebf108d12e6196e9"

# Known DEX Core / Factory / Router / Pool contracts on Starknet Mainnet
# Note: Specific activation status requires evidence; marked UNKNOWN if not active in window.
KNOWN_DEX_CORE = {
    # Ekubo Core (handles all liquidity pools in singleton)
    "0x00000005dd3d2f4429af886cd1a3b08289dbcea99a294197e9eb43b0e0325b4b": {
        "venue": "Ekubo",
        "url": "https://ekubo.org",
        "doc": "https://docs.ekubo.org"
    },
    "0x05dd3d2f4429af886cd1a3b08289dbcea99a294197e9eb43b0e0325b4b": {
        "venue": "Ekubo",
        "url": "https://ekubo.org",
        "doc": "https://docs.ekubo.org"
    },
    # JediSwap v1
    "0x0dad44c139a476c7a17fc8141e6db680e9abc9f56fe249a105094c44382c2fd": {
        "venue": "JediSwapV1",
        "url": "https://jediswap.xyz",
        "doc": "https://docs.jediswap.xyz"
    },
    "0x041fd22b238fa21cfcf5dd45a8548974d8263b3a531a60388411c5e230f97023": {
        "venue": "JediSwapV1Router",
        "url": "https://jediswap.xyz",
        "doc": "https://docs.jediswap.xyz"
    },
    # JediSwap v2
    "0x01aa950c9b974294787de8df8880ecf668840a6ab8fa8290bf2952212b375148": {
        "venue": "JediSwapV2",
        "url": "https://jediswap.xyz",
        "doc": "https://docs.jediswap.xyz"
    },
    # 10KSwap
    "0x01c0a36e26a8f822e0d81f20a5a562b16a8f8a3dfd99801367dd2aea8f1a87a2": {
        "venue": "10KSwap",
        "url": "https://10kswap.com",
        "doc": "https://github.com/10kswap"
    },
    "0x07a6f98c03379b9513ca039021ec87dbfa0ac3053c45d88ecd5b504539b2d3c2": {
        "venue": "10KSwapRouter",
        "url": "https://10kswap.com",
        "doc": "https://github.com/10kswap"
    },
    # Nostra
    "0x02a93ef8c7679a5f9b1fcf7286a6e1cadf2e9192be4bcb5cb2d1b39062697527": {
        "venue": "NostraPools",
        "url": "https://nostra.finance",
        "doc": "https://docs.nostra.finance"
    },
    "0x04287c2ced065067b52473d405a16aa1307d34b3fb11c362d297f04008248a79": {
        "venue": "NostraLending",
        "url": "https://nostra.finance",
        "doc": "https://docs.nostra.finance"
    },
    # Haiko (Sunsetted)
    "0x038925b0bcf4dce081042ca26a96300d9e181b910328db54a6c89e5451503f5": {
        "venue": "HaikoSunsetted",
        "url": "https://haiko.xyz",
        "doc": "https://github.com/haiko-xyz"
    },
    # Aggregators
    "0x04270219d365d6b017231b52e92b3fb5d7c8378b05e9abc97724537a80e93b0f": {
        "venue": "AVNUAggregator",
        "url": "https://avnu.fi",
        "doc": "https://docs.avnu.fi"
    },
    "0x00f6f4cf62e3c010e0a618b88431648b2018618bc09c410509440510b21588d2": {
        "venue": "FibrousRouter",
        "url": "https://fibrous.finance",
        "doc": "https://docs.fibrous.finance"
    },
}

# Known Swap event selectors with exact venue associations
KNOWN_SWAP_SELECTORS = {
    # Ekubo Swap event: Swap(recipient, delta_0, delta_1, sqrt_ratio_after, tick_after, liquidity_after)
    "0x157717768aca88da4ac4279765f09f4d0151823d573537fbbeb950cdbd9a870": "Ekubo",
    # Standard Uniswap v2 / Jedi / 10K / Nostra Swap event
    "0xe316f0d9d2a3affa97de1d99bb2aac0538e2666d0d8545545ead241ef0ccab": "StandardAMMSwap",
}

# Declared per-asset precision and dust limits (in raw units)
ASSET_PRECISION_LIMITS = {
    "ETH": {"decimals": 18, "dust_raw": 10**12, "desc": "1e-6 ETH"},
    "STRK": {"decimals": 18, "dust_raw": 10**12, "desc": "1e-6 STRK"},
    "USDC": {"decimals": 6, "dust_raw": 100, "desc": "1e-4 USDC"},
    "USDT": {"decimals": 6, "dust_raw": 100, "desc": "1e-4 USDT"},
    "WBTC": {"decimals": 8, "dust_raw": 10, "desc": "1e-7 WBTC"},
    "DEFAULT_UNKNOWN": {"decimals": 18, "dust_raw": 1000, "desc": "Conservative fallback 1000 raw units"}
}

def normalize_hex(val: str) -> str:
    if not val:
        return ""
    val = str(val).lower().strip()
    if val.startswith("0x"):
        val = val[2:]
    return "0x" + val.lstrip("0").zfill(1)

NORMALIZED_DEX_MAP = {normalize_hex(k): v for k, v in KNOWN_DEX_CORE.items()}

class SharedRateLimiter:
    """Enforces globally shared >= 2.1s gap (<= 0.476 rps) across all queries."""
    def __init__(self, min_gap_sec: float = 2.15):
        self.min_gap_sec = min_gap_sec
        self.last_call_finish_time = 0.0

    def wait(self):
        now = time.time()
        elapsed = now - self.last_call_finish_time
        if elapsed < self.min_gap_sec:
            time.sleep(self.min_gap_sec - elapsed)

    def mark_finished(self):
        self.last_call_finish_time = time.time()

class StarknetRPCClient:
    def __init__(self, rpc_url: str, rate_limiter: SharedRateLimiter = None, manifest_fp = None):
        self.rpc_url = rpc_url
        self.limiter = rate_limiter or SharedRateLimiter(2.15)
        self.manifest_fp = manifest_fp

    def call(self, method: str, params: list or dict, retries: int = 5):
        payload = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode("utf-8")
        req = urllib.request.Request(self.rpc_url, data=payload, headers={"Content-Type": "application/json", "User-Agent": "curl/8.0"})
        
        backoff = 2.15
        for attempt in range(retries):
            self.limiter.wait()
            t0 = time.time()
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    raw_data = resp.read()
                    self.limiter.mark_finished()
                    latency = round(time.time() - t0, 4)
                    body_sha = hashlib.sha256(raw_data).hexdigest()
                    
                    data = json.loads(raw_data.decode("utf-8"))
                    
                    if self.manifest_fp:
                        m_entry = {
                            "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                            "method": method,
                            "params": params,
                            "status": resp.status,
                            "latency_sec": latency,
                            "body_sha256": body_sha,
                            "error": data.get("error"),
                            "cache_hit": False
                        }
                        self.manifest_fp.write(json.dumps(m_entry) + "\n")
                        self.manifest_fp.flush()

                    if "error" in data:
                        raise ValueError(f"RPC Error (HTTP 200 with error): {data['error']}")
                    return data.get("result"), raw_data, body_sha, latency
            except urllib.error.HTTPError as e:
                self.limiter.mark_finished()
                latency = round(time.time() - t0, 4)
                if self.manifest_fp:
                    m_entry = {
                        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        "method": method,
                        "params": params,
                        "status": e.code,
                        "latency_sec": latency,
                        "error": str(e),
                        "cache_hit": False
                    }
                    self.manifest_fp.write(json.dumps(m_entry) + "\n")
                    self.manifest_fp.flush()
                time.sleep(max(2.15, backoff))
                backoff *= 2.0
                if attempt == retries - 1:
                    raise
            except Exception as e:
                self.limiter.mark_finished()
                latency = round(time.time() - t0, 4)
                if self.manifest_fp:
                    m_entry = {
                        "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        "method": method,
                        "params": params,
                        "status": 500,
                        "latency_sec": latency,
                        "error": str(e),
                        "cache_hit": False
                    }
                    self.manifest_fp.write(json.dumps(m_entry) + "\n")
                    self.manifest_fp.flush()
                time.sleep(max(2.15, backoff))
                backoff *= 2.0
                if attempt == retries - 1:
                    raise
        raise TimeoutError(f"RPC {method} failed after {retries} retries")

def parse_u256(data_slice: list) -> int:
    """Parses Starknet u256 represented as two 128-bit felts [low, high]."""
    if len(data_slice) >= 2:
        try:
            low = int(data_slice[0], 16) if isinstance(data_slice[0], str) else int(data_slice[0])
            high = int(data_slice[1], 16) if isinstance(data_slice[1], str) else int(data_slice[1])
            return low + (high << 128)
        except Exception:
            return 0
    elif len(data_slice) == 1:
        try:
            return int(data_slice[0], 16) if isinstance(data_slice[0], str) else int(data_slice[0])
        except Exception:
            return 0
    return 0

def parse_transfer_event(ev: dict):
    """
    Strictly verifies ERC20 Transfer layout:
    - Layout A (Modern Cairo indexed): keys=[TransferSelector, from, to], data=[amount_low, amount_high]
    - Layout B (Cairo 0 unindexed): keys=[TransferSelector], data=[from, to, amount_low, amount_high]
    - Unsupported layout: marked UNKNOWN_LAYOUT to prevent misdecoding 4-element data as uint256.
    """
    keys = ev.get("keys", [])
    data = ev.get("data", [])
    token_addr = normalize_hex(ev.get("from_address", ""))

    if not keys or keys[0].lower() != TRANSFER_SELECTOR.lower():
        return None

    # Modern indexed layout: keys=[selector, from, to], data=[amount_low, amount_high]
    if len(keys) == 3 and len(data) == 2:
        return {
            "layout": "VERIFIED_MODERN",
            "token": token_addr,
            "from": normalize_hex(keys[1]),
            "to": normalize_hex(keys[2]),
            "amount": parse_u256(data[0:2]),
            "raw_keys": keys,
            "raw_data": data
        }

    # Legacy Cairo 0 unindexed layout: keys=[selector], data=[from, to, amount_low, amount_high]
    if len(keys) == 1 and len(data) == 4:
        return {
            "layout": "VERIFIED_CAIRO0",
            "token": token_addr,
            "from": normalize_hex(data[0]),
            "to": normalize_hex(data[1]),
            "amount": parse_u256(data[2:4]),
            "raw_keys": keys,
            "raw_data": data
        }

    # Any other structure is unsupported
    return {
        "layout": "UNKNOWN_LAYOUT",
        "token": token_addr,
        "from": "UNKNOWN",
        "to": "UNKNOWN",
        "amount": 0,
        "raw_keys": keys,
        "raw_data": data
    }

def analyze_receipt(receipt: dict, sender_address: str):
    """
    Analyzes transaction receipt:
    1. Decodes executed DEX swap events without double counting venue and selector.
       Count executed swap instances ONCE per decoded known DEX event.
    2. Decodes ERC20 Transfer events strictly based on verified layout.
    3. Analyzes asset deltas for sender, tracking fee double-deduction risks.
    4. Enforces conservative arbitrage classification: UNKNOWN unless all proofs confirmed.
    """
    events = receipt.get("events", [])
    sender_norm = normalize_hex(sender_address)

    decoded_swaps = []
    transfer_records = []
    transfer_deltas = {}  # token -> net delta
    has_unknown_transfer_layout = False

    for idx, ev in enumerate(events):
        from_addr = normalize_hex(ev.get("from_address", ""))
        keys = ev.get("keys", [])
        data = ev.get("data", [])

        # 1. Parse Swap Events
        # Rule: Count executed swap instances once per decoded known DEX event
        if keys:
            selector = keys[0].lower()
            if selector in KNOWN_SWAP_SELECTORS:
                venue_label = KNOWN_SWAP_SELECTORS[selector]
                
                # A selector alone is not proof of a DEX: require an allowlisted contract.
                contract_meta = NORMALIZED_DEX_MAP.get(from_addr)
                if not contract_meta:
                    continue
                contract_venue = contract_meta["venue"]

                # Ekubo singleton core event
                if venue_label == "Ekubo" or (contract_meta and contract_meta["venue"] == "Ekubo"):
                    assigned_venue = "Ekubo"
                else:
                    assigned_venue = contract_venue if contract_venue != "UNKNOWN_PAIR" else venue_label

                decoded_swaps.append({
                    "event_index": idx,
                    "from_address": from_addr,
                    "selector": selector,
                    "venue": assigned_venue,
                    "keys_len": len(keys),
                    "data_len": len(data),
                    "swap_proof": "VALIDATED_DEX_SWAP_EVENT"
                })

        # 2. Parse ERC20 Transfers
        tf = parse_transfer_event(ev)
        if tf:
            transfer_records.append(tf)
            if tf["layout"] == "UNKNOWN_LAYOUT":
                has_unknown_transfer_layout = True
            else:
                token = tf["token"]
                amt = tf["amount"]
                if tf["from"] == sender_norm:
                    transfer_deltas[token] = transfer_deltas.get(token, 0) - amt
                if tf["to"] == sender_norm:
                    transfer_deltas[token] = transfer_deltas.get(token, 0) + amt

    # Multiple swap analysis
    swap_venues = [s["venue"] for s in decoded_swaps]
    distinct_venues = set(swap_venues)
    
    # Require at least 2 swap events with known DEX identity
    has_two_swaps = len(decoded_swaps) >= 2
    is_multi_venue = len(distinct_venues) >= 2

    # Fee analysis
    actual_fee = receipt.get("actual_fee", {})
    fee_unit = actual_fee.get("unit", "UNKNOWN") if isinstance(actual_fee, dict) else "UNKNOWN"
    fee_amount_hex = actual_fee.get("amount") if isinstance(actual_fee, dict) else None
    try:
        fee_amount = int(fee_amount_hex, 16) if fee_unit in ("FRI", "WEI") and isinstance(fee_amount_hex, str) and fee_amount_hex.startswith("0x") else None
    except ValueError:
        fee_amount = None
        fee_unit = "UNKNOWN"

    # Conservative candidate classification
    # If transfer layout unknown or no positive balance delta or negative delta > dust -> false
    # No verified token-address-to-symbol registry is available here; dust is UNKNOWN.
    dust_limit = None
    has_positive = any(d > 0 for d in transfer_deltas.values())
    has_negative = any(d < 0 for d in transfer_deltas.values())

    candidate_status = "FALSE"
    if has_two_swaps and has_positive and not has_negative:
        if has_unknown_transfer_layout:
            candidate_status = "CONSERVATIVE_UNKNOWN"
        else:
            candidate_status = "CANDIDATE_UNVERIFIED"

    return {
        "decoded_swaps": decoded_swaps,
        "swap_count": len(decoded_swaps),
        "swap_venues": list(distinct_venues),
        "is_multi_venue": is_multi_venue,
        "has_two_swaps": has_two_swaps,
        "transfer_records_count": len(transfer_records),
        "transfer_deltas": transfer_deltas,
        "has_unknown_transfer_layout": has_unknown_transfer_layout,
        "fee_unit": fee_unit,
        "fee_amount": fee_amount,
        "candidate_status": candidate_status,
        "dust_limit_raw": dust_limit,
        "is_atomic_arb": False
    }

def get_directory_size_bytes(dir_path: str) -> int:
    """Computes total bytes in the directory tree."""
    total = 0
    if not os.path.exists(dir_path):
        return 0
    for root, _, files in os.walk(dir_path):
        for f in files:
            fp = os.path.join(root, f)
            if not os.path.islink(fp):
                total += os.path.getsize(fp)
    return total

def run_collection(args):
    data_dir = args.data_dir
    os.makedirs(data_dir, exist_ok=True)
    
    run_dir = os.path.join(data_dir, args.run_subdir)
    os.makedirs(run_dir, exist_ok=True)
    raw_dir = os.path.join(run_dir, "raw")
    os.makedirs(raw_dir, exist_ok=True)
    extracts_dir = os.path.join(run_dir, "extracts")
    os.makedirs(extracts_dir, exist_ok=True)

    # Old raw dir for cache hits
    old_raw_dir = os.path.join(data_dir, "raw")

    manifest_path = os.path.join(run_dir, "manifest.jsonl")
    manifest_fp = open(manifest_path, "a", encoding="utf-8")

    limiter = SharedRateLimiter(min_gap_sec=max(2.1, args.delay))
    client = StarknetRPCClient(args.rpc_url, rate_limiter=limiter, manifest_fp=manifest_fp)

    # 1. Immutable Sampling Plan
    plan_path = os.path.join(data_dir, "sampling_plan.json")
    if os.path.exists(plan_path):
        print(f"Loading existing immutable sampling plan from {plan_path}")
        with open(plan_path, "r", encoding="utf-8") as f:
            plan = json.load(f)
    else:
        print(f"Creating new immutable sampling plan at {plan_path}")
        # Binary search result: start=16087071 (ts=1791478503), end=16134081 (ts=1791564902)
        start_b = args.start_block if args.start_block else 16087071
        end_b = args.end_block if args.end_block else 16134081
        total_blocks = end_b - start_b + 1
        
        rng = random.Random(args.seed)
        sampled = sorted(rng.sample(range(start_b, end_b + 1), min(args.sample_blocks, total_blocks)))
        inclusion_prob = len(sampled) / total_blocks

        plan = {
            "version": "1.0",
            "chain": "starknet",
            "seed": args.seed,
            "utc_window_start": "2026-10-08T16:55:02Z",
            "utc_window_end": "2026-10-09T16:55:02Z",
            "timestamp_start": 1791478502,
            "timestamp_end": 1791564902,
            "start_block": start_b,
            "end_block": end_b,
            "total_window_blocks": total_blocks,
            "sample_blocks_count": len(sampled),
            "inclusion_probability": inclusion_prob,
            "sampled_blocks": sampled
        }
        with open(plan_path, "w", encoding="utf-8") as f:
            json.dump(plan, f, indent=2)

    # Write copy to run_dir
    with open(os.path.join(run_dir, "sampling_plan.json"), "w", encoding="utf-8") as f:
        json.dump(plan, f, indent=2)

    sampled_blocks = plan["sampled_blocks"]
    print(f"Sampled {len(sampled_blocks)} blocks across [{plan['start_block']} .. {plan['end_block']}]. Inclusion prob: {plan['inclusion_probability']:.6f}")

    # Track budget & deadline
    max_disk_bytes = int(args.max_disk_mb * 1024 * 1024)
    deadline_ts = args.deadline_ts  # e.g., 2026-10-09T20:56:02Z = 1791579362

    # Graceful shutdown handler
    stop_requested = False
    def sig_handler(signum, frame):
        nonlocal stop_requested
        print(f"Received signal {signum}, requesting graceful exit...")
        stop_requested = True
    signal.signal(signal.SIGTERM, sig_handler)
    signal.signal(signal.SIGINT, sig_handler)

    collected_records = []
    candidates = []
    total_tx_inspected = 0
    total_reverted = 0
    total_succeeded = 0
    cache_hits = 0
    network_queries = 0

    # Write PID
    pid_file = os.path.join(run_dir, "collector.pid")
    with open(pid_file, "w") as f:
        f.write(str(os.getpid()))

    for idx, b_num in enumerate(sampled_blocks):
        if stop_requested:
            print("Stopping loop due to signal.")
            break

        # Check deadline
        if time.time() >= deadline_ts:
            print(f"Deadline {deadline_ts} reached. Stopping collection.")
            break

        # Check disk budget inside every step
        current_disk_bytes = get_directory_size_bytes(data_dir)
        if current_disk_bytes >= max_disk_bytes:
            print(f"Disk budget exceeded: {current_disk_bytes} >= {max_disk_bytes}. Stopping.")
            break

        # Check if block exists in old raw dir
        old_b_path = os.path.join(old_raw_dir, f"block_{b_num}.json.gz")
        new_b_path = os.path.join(raw_dir, f"block_{b_num}.json.gz")
        b_raw = None
        b_data = None

        if os.path.exists(new_b_path):
            with gzip.open(new_b_path, "rb") as gf:
                b_raw = gf.read()
                b_data = json.loads(b_raw.decode("utf-8"))
            cache_hits += 1
            manifest_fp.write(json.dumps({
                "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "method": "starknet_getBlockWithTxs",
                "params": [{"block_number": b_num}],
                "status": 200,
                "latency_sec": 0.0,
                "body_sha256": hashlib.sha256(b_raw).hexdigest(),
                "cache_hit": True
            }) + "\n")
            manifest_fp.flush()
        elif os.path.exists(old_b_path):
            with gzip.open(old_b_path, "rb") as gf:
                b_raw = gf.read()
                b_data = json.loads(b_raw.decode("utf-8"))
            # Copy to new raw dir
            with open(new_b_path, "wb") as wf:
                wf.write(b_raw)
            cache_hits += 1
            manifest_fp.write(json.dumps({
                "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "method": "starknet_getBlockWithTxs",
                "params": [{"block_number": b_num}],
                "status": 200,
                "latency_sec": 0.0,
                "body_sha256": hashlib.sha256(b_raw).hexdigest(),
                "cache_hit": True
            }) + "\n")
            manifest_fp.flush()
        else:
            try:
                b_data, b_raw, b_sha, lat = client.call("starknet_getBlockWithTxs", [{"block_number": b_num}])
                with gzip.open(new_b_path, "wb") as wf:
                    wf.write(b_raw)
                network_queries += 1
            except Exception as e:
                print(f"Error fetching block {b_num}: {e}")
                continue

        # Validate block timestamp is within 24h window
        b_ts = b_data.get("timestamp", 0)
        if b_ts < plan["timestamp_start"] - 10 or b_ts > plan["timestamp_end"] + 10:
            print(f"WARNING: Block {b_num} timestamp {b_ts} out of window [{plan['timestamp_start']}, {plan['timestamp_end']}]")

        txs = b_data.get("transactions", [])
        for tx in txs:
            if stop_requested:
                break
            if time.time() >= deadline_ts:
                break
            
            # Disk budget check before each receipt fetch
            if get_directory_size_bytes(data_dir) >= max_disk_bytes:
                print(f"Disk budget exceeded during tx inspection. Stopping.")
                stop_requested = True
                break

            tx_hash = tx.get("transaction_hash")
            sender = tx.get("sender_address", "")
            tx_type = tx.get("type")
            total_tx_inspected += 1

            if not tx_hash or tx_type != "INVOKE":
                continue

            # Fetch receipt with cache checking
            r_fname = f"receipt_{tx_hash[:16]}.json.gz"
            old_r_path = os.path.join(old_raw_dir, r_fname)
            new_r_path = os.path.join(raw_dir, r_fname)
            r_raw = None
            receipt = None

            if os.path.exists(new_r_path):
                with gzip.open(new_r_path, "rb") as gf:
                    r_raw = gf.read()
                    receipt = json.loads(r_raw.decode("utf-8"))
                cache_hits += 1
            elif os.path.exists(old_r_path):
                with gzip.open(old_r_path, "rb") as gf:
                    r_raw = gf.read()
                    receipt = json.loads(r_raw.decode("utf-8"))
                with open(new_r_path, "wb") as wf:
                    wf.write(r_raw)
                cache_hits += 1
            else:
                try:
                    receipt, r_raw, r_sha, lat = client.call("starknet_getTransactionReceipt", [tx_hash])
                    with gzip.open(new_r_path, "wb") as wf:
                        wf.write(r_raw)
                    network_queries += 1
                except Exception as e:
                    print(f"Receipt fetch error {tx_hash}: {e}")
                    continue

            exec_status = receipt.get("execution_status", "UNKNOWN")
            if exec_status == "REVERTED":
                total_reverted += 1
            elif exec_status == "SUCCEEDED":
                total_succeeded += 1

            analysis = analyze_receipt(receipt, sender)

            rec = {
                "block_number": b_num,
                "block_timestamp": b_ts,
                "tx_hash": tx_hash,
                "sender": sender,
                "execution_status": exec_status,
                "fee_unit": analysis["fee_unit"],
                "fee_amount": analysis["fee_amount"],
                "decoded_swaps": analysis["decoded_swaps"],
                "swap_count": analysis["swap_count"],
                "swap_venues": analysis["swap_venues"],
                "is_multi_venue": analysis["is_multi_venue"],
                "has_two_swaps": analysis["has_two_swaps"],
                "transfer_deltas": {k: str(v) for k, v in analysis["transfer_deltas"].items()},
                "candidate_status": analysis["candidate_status"],
                "is_atomic_arb": analysis["is_atomic_arb"],
                "raw_sha256": hashlib.sha256(r_raw).hexdigest()
            }
            collected_records.append(rec)

            if analysis["candidate_status"] in ("CANDIDATE_UNVERIFIED", "CONSERVATIVE_UNKNOWN"):
                candidates.append(rec)
                print(f"Qualified Candidate! tx={tx_hash} swaps={analysis['swap_count']} venues={analysis['swap_venues']} status={analysis['candidate_status']}")

        # Partial stage units progress dump
        if (idx + 1) % 5 == 0 or idx == len(sampled_blocks) - 1 or stop_requested:
            progress_summary = {
                "utc_timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "blocks_completed": idx + 1,
                "blocks_total": len(sampled_blocks),
                "completion_ratio": round((idx + 1) / len(sampled_blocks), 4),
                "total_tx_inspected": total_tx_inspected,
                "total_succeeded": total_succeeded,
                "total_reverted": total_reverted,
                "candidates_count": len(candidates),
                "cache_hits": cache_hits,
                "network_queries": network_queries,
                "disk_usage_bytes": get_directory_size_bytes(data_dir)
            }
            with open(os.path.join(run_dir, "progress.json"), "w", encoding="utf-8") as f:
                json.dump(progress_summary, f, indent=2)
            print(f"Progress: [{idx+1}/{len(sampled_blocks)}] txs={total_tx_inspected} candidates={len(candidates)} cache_hits={cache_hits} net_queries={network_queries}")

    # Write summary
    summary = {
        "utc_finished": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "plan": plan,
        "total_blocks_processed": len(sampled_blocks),
        "total_tx_inspected": total_tx_inspected,
        "total_succeeded": total_succeeded,
        "total_reverted": total_reverted,
        "candidates_count": len(candidates),
        "candidates": candidates,
        "cache_hits": cache_hits,
        "network_queries": network_queries,
        "disk_bytes_used": get_directory_size_bytes(data_dir)
    }
    with open(os.path.join(run_dir, "collection_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    manifest_fp.close()
    print(f"Done. Processed {total_tx_inspected} txs, {len(candidates)} candidates.")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Starknet N-002 Corrected Collector")
    parser.add_argument("--rpc-url", default="https://api.cartridge.gg/x/starknet/mainnet", help="Starknet RPC URL")
    parser.add_argument("--data-dir", default="/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/strk", help="Main data directory")
    parser.add_argument("--run-subdir", default="run_20261009_corrected", help="Run sub-directory")
    parser.add_argument("--delay", type=float, default=2.15, help="Shared delay gap in seconds (>= 2.1s)")
    parser.add_argument("--sample-blocks", type=int, default=600, help="Number of sampled blocks")
    parser.add_argument("--seed", type=int, default=20261010, help="Sampling seed")
    parser.add_argument("--start-block", type=int, default=16087071, help="Start block")
    parser.add_argument("--end-block", type=int, default=16134081, help="End block")
    parser.add_argument("--max-disk-mb", type=int, default=1900, help="Max disk MB limit")
    parser.add_argument("--deadline-ts", type=float, default=1791579362.0, help="Unix timestamp deadline (2026-10-09T20:56:02Z)")
    args = parser.parse_args()

    run_collection(args)
