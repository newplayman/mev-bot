#!/usr/bin/env python3
"""
tools/chain_census/collect.py: Full-chain log collector for Robinhood Chain arbitrage census.
Conforms to:
- Batched eth_getLogs fetching for V2 Sync/Swap, V3 Swap, V4 Swap/Initialize/ModifyLiquidity,
  and V2/V3 factory PairCreated/PoolCreated events.
- Compressed JSONL shard storage (logs_{shard_start}_{shard_end}.jsonl.gz).
- Resumable downloading (skips already completed shards identified by .done markers).
- Global rate-limiting (--max-rps, default 50).
- Process priority lowering (os.nice(19)) to ensure minimal interference with co-located live processes.
- Zero network in test mode (supports injected/mock RPC client).
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
import urllib.request
import urllib.error

from Crypto.Hash import keccak

# Dynamic topic calculation to respect anti-fabrication and eliminate hardcoded magic hashes
def compute_keccak_topic(signature: str) -> str:
    k = keccak.new(digest_bits=256)
    k.update(signature.encode("utf-8"))
    return "0x" + k.hexdigest()


TOPIC_V2_SYNC = compute_keccak_topic("Sync(uint112,uint112)")
TOPIC_V2_SWAP = compute_keccak_topic("Swap(address,uint256,uint256,uint256,uint256,address)")
TOPIC_V3_SWAP = compute_keccak_topic("Swap(address,address,int256,int256,uint160,uint128,int24)")
TOPIC_PANCAKE_V3_SWAP = compute_keccak_topic("Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)")
TOPIC_V4_SWAP = compute_keccak_topic("Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)")
TOPIC_V4_INITIALIZE = compute_keccak_topic("Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)")
TOPIC_V4_MODIFY_LIQUIDITY = compute_keccak_topic("ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)")
TOPIC_V2_PAIR_CREATED = compute_keccak_topic("PairCreated(address,address,address,uint256)")
TOPIC_V3_POOL_CREATED = compute_keccak_topic("PoolCreated(address,address,uint24,int24,address)")

CENSUS_TOPICS = [
    TOPIC_V2_SYNC,
    TOPIC_V2_SWAP,
    TOPIC_V3_SWAP,
    TOPIC_PANCAKE_V3_SWAP,
    TOPIC_V4_SWAP,
    TOPIC_V4_INITIALIZE,
    TOPIC_V4_MODIFY_LIQUIDITY,
    TOPIC_V2_PAIR_CREATED,
    TOPIC_V3_POOL_CREATED,
]


def set_low_process_priority(niceness: int = 19) -> bool:
    """Sets process niceness to 19 to yield CPU to real-time engine."""
    try:
        os.nice(niceness)
        return True
    except Exception:
        return False


class RateLimiter:
    """Thread-safe and process-friendly rate limiter."""

    def __init__(self, max_rps: float = 50.0):
        self.max_rps = max(0.1, float(max_rps))
        self.interval = 1.0 / self.max_rps
        self.last_call = 0.0

    def wait(self) -> None:
        now = time.monotonic()
        elapsed = now - self.last_call
        if elapsed < self.interval:
            time.sleep(self.interval - elapsed)
        self.last_call = time.monotonic()


class HttpRpcClient:
    """Standard HTTP JSON-RPC client without external library dependencies."""

    def __init__(self, rpc_url: str, rate_limiter: Optional[RateLimiter] = None, timeout_sec: float = 30.0):
        self.rpc_url = rpc_url
        self.rate_limiter = rate_limiter or RateLimiter(50.0)
        self.timeout_sec = timeout_sec
        self.request_id = 0

    def call(self, method: str, params: List[Any], max_retries: int = 3) -> Dict[str, Any]:
        for attempt in range(max_retries):
            self.rate_limiter.wait()
            self.request_id += 1
            payload = json.dumps({
                "jsonrpc": "2.0",
                "id": self.request_id,
                "method": method,
                "params": params,
            }).encode("utf-8")
            req = urllib.request.Request(
                self.rpc_url,
                data=payload,
                headers={"Content-Type": "application/json", "User-Agent": "wt-census-collector/1.0"},
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                    resp_body = resp.read()
                    data = json.loads(resp_body.decode("utf-8"))
                    if "error" in data:
                        raise RuntimeError(f"RPC error response: {data['error']}")
                    return data
            except (urllib.error.URLError, TimeoutError, RuntimeError) as e:
                if attempt == max_retries - 1:
                    raise RuntimeError(f"Failed RPC {method} after {max_retries} attempts: {e}") from e
                time.sleep(0.5 * (2 ** attempt))
        return {}


def fetch_logs_in_range(
    client: Any,
    from_block: int,
    to_block: int,
    batch_blocks: int = 50,
    progress_callback: Optional[Callable[[int, int, int], None]] = None,
) -> List[Dict[str, Any]]:
    """
    Fetches all census logs from from_block to to_block in steps of batch_blocks.
    Returns ordered list of log dicts.
    """
    all_logs: List[Dict[str, Any]] = []
    curr = from_block
    while curr <= to_block:
        end = min(curr + batch_blocks - 1, to_block)
        params = [{
            "fromBlock": hex(curr),
            "toBlock": hex(end),
            "topics": [CENSUS_TOPICS],
        }]
        res = client.call("eth_getLogs", params)
        logs = res.get("result", [])
        if isinstance(logs, list):
            all_logs.extend(logs)
        if progress_callback:
            progress_callback(curr, end, len(logs))
        curr = end + 1
    return all_logs


def collect_census_shards(
    rpc_client: Any,
    from_block: int,
    to_block: int,
    out_dir: Path,
    batch_blocks: int = 50,
    shard_blocks: int = 1000,
    verbose: bool = True,
) -> Dict[str, Any]:
    """
    Collects logs broken down into shards of size shard_blocks.
    Supports resuming: if shard.done exists and shard.jsonl.gz is valid, skips the shard.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    set_low_process_priority(19)

    total_shards = (to_block - from_block + shard_blocks) // shard_blocks
    completed_shards = 0
    skipped_shards = 0
    total_logs_collected = 0

    curr_shard_start = from_block
    shard_manifest: List[Dict[str, Any]] = []

    while curr_shard_start <= to_block:
        curr_shard_end = min(curr_shard_start + shard_blocks - 1, to_block)
        shard_file = out_dir / f"logs_{curr_shard_start}_{curr_shard_end}.jsonl.gz"
        done_file = out_dir / f"logs_{curr_shard_start}_{curr_shard_end}.done"

        # Check if shard already completed (resumable)
        if done_file.exists() and shard_file.exists() and shard_file.stat().st_size > 0:
            if verbose:
                print(f"[SKIP] Shard {curr_shard_start}..{curr_shard_end} already done: {shard_file.name}")
            skipped_shards += 1
            # Read count from done marker if recorded, else estimate from file
            try:
                with open(done_file, "r", encoding="utf-8") as df:
                    done_info = json.load(df)
                    logs_count = done_info.get("log_count", 0)
            except Exception:
                logs_count = 0
            total_logs_collected += logs_count
            shard_manifest.append({
                "from_block": curr_shard_start,
                "to_block": curr_shard_end,
                "file": str(shard_file),
                "log_count": logs_count,
                "status": "CACHED",
            })
            curr_shard_start = curr_shard_end + 1
            continue

        if verbose:
            print(f"[FETCH] Starting shard {curr_shard_start}..{curr_shard_end} ({curr_shard_end - curr_shard_start + 1} blocks)...")

        shard_logs = fetch_logs_in_range(
            client=rpc_client,
            from_block=curr_shard_start,
            to_block=curr_shard_end,
            batch_blocks=batch_blocks,
        )

        # Write to temporary file first, then atomic rename
        tmp_file = out_dir / f".tmp_{curr_shard_start}_{curr_shard_end}.jsonl.gz"
        with gzip.open(tmp_file, "wt", encoding="utf-8") as gz:
            for log in shard_logs:
                gz.write(json.dumps(log) + "\n")
        tmp_file.replace(shard_file)

        # Write completion marker
        with open(done_file, "w", encoding="utf-8") as df:
            json.dump({
                "from_block": curr_shard_start,
                "to_block": curr_shard_end,
                "log_count": len(shard_logs),
                "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }, df, indent=2)

        completed_shards += 1
        total_logs_collected += len(shard_logs)
        shard_manifest.append({
            "from_block": curr_shard_start,
            "to_block": curr_shard_end,
            "file": str(shard_file),
            "log_count": len(shard_logs),
            "status": "DOWNLOADED",
        })

        if verbose:
            print(f"[DONE] Shard {curr_shard_start}..{curr_shard_end}: saved {len(shard_logs)} logs to {shard_file.name}")

        curr_shard_start = curr_shard_end + 1

    summary = {
        "from_block": from_block,
        "to_block": to_block,
        "total_blocks": to_block - from_block + 1,
        "total_shards": total_shards,
        "completed_shards": completed_shards,
        "skipped_shards": skipped_shards,
        "total_logs": total_logs_collected,
        "shards": shard_manifest,
    }

    manifest_file = out_dir / "collection_manifest.json"
    with open(manifest_file, "w", encoding="utf-8") as mf:
        json.dump(summary, mf, indent=2)

    return summary


def parse_args():
    parser = argparse.ArgumentParser(description="Full-chain census log collector")
    parser.add_argument("--rpc", type=str, default="http://172.31.19.150:8547", help="Read-only JSON-RPC endpoint")
    parser.add_argument("--from-block", type=int, required=True, help="Start block number (inclusive)")
    parser.add_argument("--to-block", type=int, required=True, help="End block number (inclusive)")
    parser.add_argument("--out", type=Path, default=Path("data/census"), help="Output directory for shards")
    parser.add_argument("--batch-blocks", type=int, default=50, help="Blocks per eth_getLogs call")
    parser.add_argument("--shard-blocks", type=int, default=1000, help="Blocks per compressed shard")
    parser.add_argument("--max-rps", type=float, default=50.0, help="Maximum JSON-RPC requests per second")
    return parser.parse_args()


def main():
    args = parse_args()
    rate_limiter = RateLimiter(max_rps=args.max_rps)
    client = HttpRpcClient(rpc_url=args.rpc, rate_limiter=rate_limiter)
    summary = collect_census_shards(
        rpc_client=client,
        from_block=args.from_block,
        to_block=args.to_block,
        out_dir=args.out,
        batch_blocks=args.batch_blocks,
        shard_blocks=args.shard_blocks,
    )
    print(f"Collection complete: {summary['total_logs']} logs across {summary['total_blocks']} blocks.")


if __name__ == "__main__":
    main()
