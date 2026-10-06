#!/usr/bin/env python3
"""
tools/chain_census/collect.py: Full-chain log collector & on-chain snapshot taker for Robinhood Chain.
Conforms strictly to:
- Batched eth_getLogs fetching for V2 Sync/Swap, V3 Swap/Initialize/Mint/Burn,
  V4 Swap/Initialize/ModifyLiquidity, and V2/V3 factory PairCreated/PoolCreated events.
- Compressed JSONL shard storage (logs_{shard_start}_{shard_end}.jsonl.gz).
- Resumable downloading with strict integrity validation (gzip readable + count matches .done).
- Atomic file writes with fsync (flush + fsync file + rename + fsync dir).
- RPC error handling with inclusive binary search splitting on limit/range errors.
- Result type checking (raises if result is not a list).
- Thread-safe global rate-limiting (--max-rps, default 30).
- Process priority lowering (os.nice(19)) invoked only in CLI main.
- On-chain snapshot command (pinned to block B, verifying B >= head - 100).
- Zero network in test mode (supports injected/mock RPC client).
"""

from __future__ import annotations

import argparse
import gzip
import http.client
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple
import urllib.request
import urllib.error

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Crypto.Hash import keccak


def compute_keccak_topic(signature: str) -> str:
    k = keccak.new(digest_bits=256)
    k.update(signature.encode("utf-8"))
    return "0x" + k.hexdigest()


# Event topic definitions
TOPIC_V2_SYNC = compute_keccak_topic("Sync(uint112,uint112)")
TOPIC_V2_SWAP = compute_keccak_topic("Swap(address,uint256,uint256,uint256,uint256,address)")
TOPIC_V3_SWAP = compute_keccak_topic("Swap(address,address,int256,int256,uint160,uint128,int24)")
TOPIC_PANCAKE_V3_SWAP = compute_keccak_topic("Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)")
TOPIC_V3_INITIALIZE = compute_keccak_topic("Initialize(uint160,int24)")
TOPIC_V3_MINT = compute_keccak_topic("Mint(address,address,int24,int24,uint128,uint256,uint256)")
TOPIC_V3_BURN = compute_keccak_topic("Burn(address,int24,int24,uint128,uint256,uint256)")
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
    TOPIC_V3_INITIALIZE,
    TOPIC_V3_MINT,
    TOPIC_V3_BURN,
    TOPIC_V4_SWAP,
    TOPIC_V4_INITIALIZE,
    TOPIC_V4_MODIFY_LIQUIDITY,
    TOPIC_V2_PAIR_CREATED,
    TOPIC_V3_POOL_CREATED,
]


def set_low_process_priority(niceness: int = 19) -> bool:
    """Sets process niceness to yield CPU to real-time engine."""
    try:
        os.nice(niceness)
        return True
    except Exception:
        return False


class RateLimiter:
    """Thread-safe rate limiter."""

    def __init__(self, max_rps: float = 30.0):
        self.max_rps = max(0.1, float(max_rps))
        self.interval = 1.0 / self.max_rps
        self.last_call = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            elapsed = now - self.last_call
            if elapsed < self.interval:
                time.sleep(self.interval - elapsed)
            self.last_call = time.monotonic()


class HttpRpcClient:
    """Standard HTTP JSON-RPC client without external library dependencies."""

    def __init__(self, rpc_url: str, rate_limiter: Optional[RateLimiter] = None, timeout_sec: float = 30.0):
        self.rpc_url = rpc_url
        self.rate_limiter = rate_limiter or RateLimiter(30.0)
        self.timeout_sec = timeout_sec
        self.request_id = 0
        self._id_lock = threading.Lock()

    def call(self, method: str, params: List[Any], max_retries: int = 5) -> Dict[str, Any]:
        retriable_network_errors = (
            urllib.error.URLError,
            TimeoutError,
            ConnectionResetError,
            http.client.IncompleteRead,
            json.JSONDecodeError,
        )
        for attempt in range(max_retries):
            self.rate_limiter.wait()
            with self._id_lock:
                self.request_id += 1
                req_id = self.request_id

            payload = json.dumps({
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params,
            }).encode("utf-8")
            req = urllib.request.Request(
                self.rpc_url,
                data=payload,
                headers={"Content-Type": "application/json", "User-Agent": "wt-census-collector/2.0"},
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                    resp_body = resp.read()
                    data = json.loads(resp_body.decode("utf-8"))
                    if "error" in data:
                        err_obj = data["error"]
                        err_str = json.dumps(err_obj) if isinstance(err_obj, dict) else str(err_obj)
                        # Range / limit errors are raised directly so caller can binary-split
                        raise RpcRangeOrLimitError(f"RPC error response: {err_str}")
                    return data
            except RpcRangeOrLimitError:
                raise
            except retriable_network_errors as e:
                if attempt == max_retries - 1:
                    raise RuntimeError(f"Failed RPC {method} after {max_retries} attempts: {e}") from e
                time.sleep(0.5 * (2 ** attempt))
            except Exception as e:
                if attempt == max_retries - 1:
                    raise RuntimeError(f"Unexpected error RPC {method} after {max_retries} attempts: {e}") from e
                time.sleep(0.5 * (2 ** attempt))
        return {}


class RpcRangeOrLimitError(RuntimeError):
    """Raised when an RPC eth_getLogs request exceeds node block range or result count limits."""
    pass


def is_range_or_limit_error(msg: str) -> bool:
    low = msg.lower()
    keywords = [
        "limit", "too large", "exceed", "more than", "size", "range",
        "query returned more than", "block range", "-32005", "timeout",
    ]
    return any(k in low for k in keywords)


def _fsync_file(f: Any) -> None:
    f.flush()
    try:
        os.fsync(f.fileno())
    except (AttributeError, io.UnsupportedOperation, OSError):
        pass


def _fsync_dir(dir_path: Path) -> None:
    try:
        dir_fd = os.open(str(dir_path), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except Exception:
        pass


def fetch_logs_in_range(
    client: Any,
    from_block: int,
    to_block: int,
    batch_blocks: int = 50,
    topics: Optional[List[Any]] = None,
    addresses: Optional[List[str]] = None,
    progress_callback: Optional[Callable[[int, int, int], None]] = None,
) -> List[Dict[str, Any]]:
    """
    Fetches census logs from from_block to to_block inclusive.
    On range/limit RPC errors, recursively splits the block range (inclusive binary split).
    Raises RuntimeError if result is not a list.
    """
    if batch_blocks < 1:
        raise ValueError(f"batch_blocks must be >= 1, got {batch_blocks}")
    if from_block > to_block:
        raise ValueError(f"from_block ({from_block}) must be <= to_block ({to_block})")

    topics_to_use = topics if topics is not None else [CENSUS_TOPICS]

    def _fetch_chunk(start_b: int, end_b: int) -> List[Dict[str, Any]]:
        query_param: Dict[str, Any] = {
            "fromBlock": hex(start_b),
            "toBlock": hex(end_b),
            "topics": topics_to_use,
        }
        if addresses:
            query_param["address"] = addresses

        try:
            res = client.call("eth_getLogs", [query_param])
            if "result" not in res:
                raise RuntimeError(f"Malformed RPC response without 'result': {res}")
            logs = res.get("result")
            if not isinstance(logs, list):
                raise RuntimeError(f"eth_getLogs result is not a list: {type(logs)} (response: {res})")
            return logs
        except Exception as e:
            err_msg = str(e)
            if is_range_or_limit_error(err_msg):
                if start_b == end_b:
                    # Single block still exceeds limits: fatal error
                    raise RuntimeError(f"Single block {start_b} exceeded RPC getLogs limit: {err_msg}") from e
                mid = (start_b + end_b) // 2
                left_logs = _fetch_chunk(start_b, mid)
                right_logs = _fetch_chunk(mid + 1, end_b)
                return left_logs + right_logs
            raise

    all_logs: List[Dict[str, Any]] = []
    curr = from_block
    while curr <= to_block:
        end = min(curr + batch_blocks - 1, to_block)
        chunk_logs = _fetch_chunk(curr, end)
        all_logs.extend(chunk_logs)
        if progress_callback:
            progress_callback(curr, end, len(chunk_logs))
        curr = end + 1

    return all_logs


def verify_shard_file(shard_file: Path, expected_count: Optional[int] = None) -> Tuple[bool, int]:
    """
    Verifies that a shard gzip file can be completely decompressed and read without corruption.
    Returns (is_valid, record_count).
    """
    if not shard_file.exists() or shard_file.stat().st_size == 0:
        return False, 0
    count = 0
    try:
        with gzip.open(shard_file, "rt", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    count += 1
    except Exception:
        return False, 0

    if expected_count is not None and count != expected_count:
        return False, count
    return True, count


def atomic_write_shard(
    out_dir: Path,
    shard_file: Path,
    done_file: Path,
    logs: List[Dict[str, Any]],
    from_block: int,
    to_block: int,
) -> None:
    """
    Atomically writes shard gzip and .done completion marker:
    1. Write tmp gzip -> flush -> fsync -> rename to shard_file.
    2. fsync directory.
    3. Write tmp .done -> flush -> fsync -> rename to done_file.
    4. fsync directory.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_shard = out_dir / f".tmp_{shard_file.name}_{os.getpid()}_{time.time_ns()}"
    with gzip.open(tmp_shard, "wt", encoding="utf-8") as gz:
        for log in logs:
            gz.write(json.dumps(log) + "\n")
        gz.flush()
        try:
            os.fsync(gz.fileno())
        except Exception:
            pass

    tmp_shard.replace(shard_file)
    _fsync_dir(out_dir)

    done_data = {
        "from_block": from_block,
        "to_block": to_block,
        "log_count": len(logs),
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    tmp_done = out_dir / f".tmp_{done_file.name}_{os.getpid()}_{time.time_ns()}"
    with open(tmp_done, "w", encoding="utf-8") as df:
        json.dump(done_data, df, indent=2)
        df.flush()
        try:
            os.fsync(df.fileno())
        except Exception:
            pass

    tmp_done.replace(done_file)
    _fsync_dir(out_dir)


def collect_census_shards(
    rpc_client: Any,
    from_block: int,
    to_block: int,
    out_dir: Path,
    batch_blocks: int = 50,
    shard_blocks: int = 1000,
    topics: Optional[List[Any]] = None,
    addresses: Optional[List[str]] = None,
    verbose: bool = True,
    head_block: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Collects logs broken down into shards of size shard_blocks.
    Supports resuming: skips shard only if .done exists, gzip is valid, and line count matches .done record.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if batch_blocks < 1:
        raise ValueError(f"batch_blocks must be >= 1, got {batch_blocks}")
    if from_block > to_block:
        raise ValueError(f"from_block ({from_block}) must be <= to_block ({to_block})")
    if head_block is not None and to_block > head_block:
        raise ValueError(f"to_block ({to_block}) exceeds chain head ({head_block})")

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
        is_cached = False
        cached_count = 0
        if done_file.exists() and shard_file.exists():
            try:
                with open(done_file, "r", encoding="utf-8") as df:
                    done_info = json.load(df)
                    cached_count = done_info.get("log_count", 0)
                valid, actual_count = verify_shard_file(shard_file, expected_count=cached_count)
                if valid:
                    is_cached = True
            except Exception:
                is_cached = False

        if is_cached:
            if verbose:
                print(f"[SKIP] Shard {curr_shard_start}..{curr_shard_end} already done: {shard_file.name}")
            skipped_shards += 1
            total_logs_collected += cached_count
            shard_manifest.append({
                "from_block": curr_shard_start,
                "to_block": curr_shard_end,
                "file": str(shard_file),
                "log_count": cached_count,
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
            topics=topics,
            addresses=addresses,
        )

        atomic_write_shard(
            out_dir=out_dir,
            shard_file=shard_file,
            done_file=done_file,
            logs=shard_logs,
            from_block=curr_shard_start,
            to_block=curr_shard_end,
        )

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


def collect_pool_history_logs(
    rpc_client: Any,
    pool_addresses: Sequence[str],
    from_block: int,
    to_block: int,
    out_dir: Path,
    batch_addrs: int = 50,
    batch_blocks: int = 500,
    shard_blocks: int = 5000,
    verbose: bool = True,
) -> Dict[str, Any]:
    """
    Collects creation-to-window historical liquidity logs for given pools in address batches (<= 50 addrs).
    """
    pool_list = sorted({p.lower() for p in pool_addresses})
    all_manifests = []
    total_logs = 0

    for i in range(0, len(pool_list), batch_addrs):
        sub_addrs = pool_list[i : i + batch_addrs]
        sub_dir = out_dir / f"batch_{i // batch_addrs}"
        res = collect_census_shards(
            rpc_client=rpc_client,
            from_block=from_block,
            to_block=to_block,
            out_dir=sub_dir,
            batch_blocks=batch_blocks,
            shard_blocks=shard_blocks,
            addresses=sub_addrs,
            verbose=verbose,
        )
        total_logs += res["total_logs"]
        all_manifests.append(res)

    return {
        "pools_count": len(pool_list),
        "total_logs": total_logs,
        "sub_batches": len(all_manifests),
    }


def take_onchain_snapshot(
    rpc_client: Any,
    pools_meta: Dict[str, Dict[str, Any]],
    block_number: int,
    out_file: Path,
    head_block: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Takes an on-chain snapshot at block B.
    Mandatory correctness gate requirement:
    - Block B must be >= head - 100. If B < head - 100, raises RuntimeError.
    - Captures V2 reserves via getReserves(), V3 state via init_v3_window, V4 state via init_v4_window.
    """
    if head_block is None:
        try:
            head_res = rpc_client.call("eth_blockNumber", [])
            head_block = int(head_res["result"], 16)
        except Exception as e:
            raise RuntimeError(f"Could not determine chain head block: {e}") from e

    if block_number < head_block - 100:
        raise RuntimeError(
            f"Snapshot block {block_number} is too far in the past: "
            f"head is {head_block}, required B >= head - 100 ({head_block - 100})"
        )

    from tools.shadow.local_state import LocalStateStore

    store = LocalStateStore()
    snapshot: Dict[str, Any] = {
        "block_number": block_number,
        "head_block": head_block,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "pools": {},
    }

    SEL_GET_RESERVES = "0x0902f1ac"

    for pool_key, meta in pools_meta.items():
        venue = meta.get("venue", "v2").lower()
        pool_addr = meta.get("pool", pool_key).lower()
        if venue == "v2":
            # Call getReserves() pinned to block_number
            try:
                res = rpc_client.call("eth_call", [
                    {"to": pool_addr, "data": SEL_GET_RESERVES},
                    hex(block_number),
                ])
                ret_hex = res.get("result", "").replace("0x", "")
                if len(ret_hex) >= 128:
                    r0 = int(ret_hex[0:64], 16)
                    r1 = int(ret_hex[64:128], 16)
                    snapshot["pools"][pool_key] = {
                        "venue": "v2",
                        "reserve0": r0,
                        "reserve1": r1,
                        "status": "OK",
                    }
                else:
                    snapshot["pools"][pool_key] = {"venue": "v2", "status": "CALL_FAILED", "error": ret_hex}
            except Exception as e:
                snapshot["pools"][pool_key] = {"venue": "v2", "status": "ERROR", "error": str(e)}

        elif venue == "v3":
            ts = meta.get("tickSpacing") or meta.get("tick_spacing") or 1
            fee = meta.get("fee", 3000)
            try:
                win = store.init_v3_window(
                    client=rpc_client,
                    pool_addr=pool_addr,
                    tick_spacing=ts,
                    fee_pips=fee,
                    block_ref=hex(block_number),
                    current_block=block_number,
                )
                snapshot["pools"][pool_key] = {
                    "venue": "v3",
                    "sqrt_price_x96": win.sqrt_price_x96,
                    "tick": win.tick,
                    "liquidity": win.liquidity,
                    "ticks": {str(k): v for k, v in win.ticks.items()},
                    "status": "OK",
                }
            except Exception as e:
                snapshot["pools"][pool_key] = {"venue": "v3", "status": "ERROR", "error": str(e)}

        elif venue == "v4":
            ts = meta.get("tickSpacing") or meta.get("tick_spacing") or 1
            fee = meta.get("fee", 3000)
            pool_id = meta.get("pool_id") or pool_key
            pm_addr = meta.get("factory") or "0x8366a39cc670b4001a1121b8f6a443a643e40951"
            try:
                win = store.init_v4_window(
                    client=rpc_client,
                    pool_id_hex=pool_id,
                    pool_manager_addr=pm_addr,
                    tick_spacing=ts,
                    fee_pips=fee,
                    block_ref=hex(block_number),
                    current_block=block_number,
                )
                snapshot["pools"][pool_key] = {
                    "venue": "v4",
                    "sqrt_price_x96": win.sqrt_price_x96,
                    "tick": win.tick,
                    "liquidity": win.liquidity,
                    "ticks": {str(k): v for k, v in win.ticks.items()},
                    "status": "OK",
                }
            except Exception as e:
                snapshot["pools"][pool_key] = {"venue": "v4", "status": "ERROR", "error": str(e)}

    out_file = Path(out_file)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, indent=2)

    return snapshot


def parse_args():
    parser = argparse.ArgumentParser(description="Full-chain census log collector & snapshot taker")
    subparsers = parser.add_subparsers(dest="subcommand")

    # collect subcommand (default if no subcommand given)
    p_collect = subparsers.add_parser("collect", help="Collect logs into compressed shards")
    p_collect.add_argument("--rpc", type=str, default="http://172.31.19.150:8547", help="Read-only JSON-RPC endpoint")
    p_collect.add_argument("--from-block", type=int, required=True, help="Start block number (inclusive)")
    p_collect.add_argument("--to-block", type=int, required=True, help="End block number (inclusive)")
    p_collect.add_argument("--out", type=Path, default=Path("data/census"), help="Output directory for shards")
    p_collect.add_argument("--batch-blocks", type=int, default=50, help="Blocks per eth_getLogs call")
    p_collect.add_argument("--shard-blocks", type=int, default=1000, help="Blocks per compressed shard")
    p_collect.add_argument("--max-rps", type=float, default=30.0, help="Maximum JSON-RPC requests per second")

    # snapshot subcommand
    p_snap = subparsers.add_parser("snapshot", help="Take on-chain pool snapshot at block B")
    p_snap.add_argument("--rpc", type=str, default="http://172.31.19.150:8547", help="Read-only JSON-RPC endpoint")
    p_snap.add_argument("--block", type=int, required=True, help="Snapshot block number B")
    p_snap.add_argument("--pools", type=Path, required=True, help="Path to universe/pools JSON file")
    p_snap.add_argument("--out", type=Path, default=Path("data/snapshot_gate.json"), help="Output snapshot JSON")
    p_snap.add_argument("--max-rps", type=float, default=30.0, help="Maximum JSON-RPC requests per second")

    return parser.parse_args()


def main():
    args = parse_args()
    set_low_process_priority(19)

    subcmd = getattr(args, "subcommand", None) or "collect"

    if subcmd == "collect":
        rate_limiter = RateLimiter(max_rps=args.max_rps)
        client = HttpRpcClient(rpc_url=args.rpc, rate_limiter=rate_limiter)
        head_block = None
        try:
            head_res = client.call("eth_blockNumber", [])
            head_block = int(head_res["result"], 16)
        except Exception:
            pass

        summary = collect_census_shards(
            rpc_client=client,
            from_block=args.from_block,
            to_block=args.to_block,
            out_dir=args.out,
            batch_blocks=args.batch_blocks,
            shard_blocks=args.shard_blocks,
            head_block=head_block,
        )
        print(f"Collection complete: {summary['total_logs']} logs across {summary['total_blocks']} blocks.")

    elif subcmd == "snapshot":
        rate_limiter = RateLimiter(max_rps=args.max_rps)
        client = HttpRpcClient(rpc_url=args.rpc, rate_limiter=rate_limiter)
        with open(args.pools, "r", encoding="utf-8") as f:
            pools_data = json.load(f)
        pools_meta = pools_data.get("pools", pools_data)
        snap = take_onchain_snapshot(
            rpc_client=client,
            pools_meta=pools_meta,
            block_number=args.block,
            out_file=args.out,
        )
        print(f"Snapshot taken at block {args.block} for {len(snap['pools'])} pools saved to {args.out}.")


if __name__ == "__main__":
    main()
