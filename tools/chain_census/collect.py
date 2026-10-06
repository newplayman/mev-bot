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
import hashlib
import fcntl
from itertools import islice
import http.client
import io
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


class SharedP5RateLimiter:
    """Cross-process hard ceiling for all P5 RPC traffic on this host."""
    GLOBAL_MAX_RPS = 25.0

    def __init__(self, max_rps: float, state_file: Optional[Path] = None):
        value = float(max_rps)
        if value <= 0 or value > self.GLOBAL_MAX_RPS:
            raise ValueError(f"P5 max-rps must be in (0,{self.GLOBAL_MAX_RPS:g}], got {value}")
        self.local = RateLimiter(value)
        self.state_file = Path(state_file or "/tmp/chain_census_p5_rpc_bucket.state")
        self.lock_file = self.state_file.with_suffix(self.state_file.suffix + ".lock")

    def wait(self) -> None:
        self.local.wait()
        self.lock_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.lock_file, "a+", encoding="ascii") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                try:
                    last = float(self.state_file.read_text().strip() or "0")
                except (FileNotFoundError, ValueError):
                    last = 0.0
                now = time.monotonic()
                wait_s = max(0.0, 1.0 / self.GLOBAL_MAX_RPS - (now - last))
                if wait_s:
                    time.sleep(wait_s)
                self.state_file.write_text(str(time.monotonic()))
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


class RpcStats:
    """Thread-safe per-method RPC statistics. Every HTTP attempt (including retries) counts as a call."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.methods: Dict[str, Dict[str, float]] = {}
        self.t_start = time.monotonic()

    def record(self, method: str, retry: bool, error: bool, nbytes: int, secs: float) -> None:
        with self._lock:
            m = self.methods.setdefault(
                method, {"calls": 0, "retries": 0, "errors": 0, "resp_bytes": 0, "secs": 0.0})
            m["calls"] += 1
            m["retries"] += 1 if retry else 0
            m["errors"] += 1 if error else 0
            m["resp_bytes"] += nbytes
            m["secs"] += secs

    def total_calls(self) -> int:
        with self._lock:
            return int(sum(m["calls"] for m in self.methods.values()))

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {k: dict(v) for k, v in self.methods.items()}


class HttpRpcClient:
    """Standard HTTP JSON-RPC client without external library dependencies."""

    def __init__(self, rpc_url: str, rate_limiter: Optional[RateLimiter] = None, timeout_sec: float = 30.0,
                 stats: Optional["RpcStats"] = None):
        self.stats = stats if stats is not None else RpcStats()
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
            t_req = time.monotonic()
            nbytes = 0
            failed = True
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                    resp_body = resp.read()
                    nbytes = len(resp_body)
                    data = json.loads(resp_body.decode("utf-8"))
                    if "error" in data:
                        err_obj = data["error"]
                        err_str = json.dumps(err_obj) if isinstance(err_obj, dict) else str(err_obj)
                        # Range / limit errors are raised directly so caller can binary-split
                        raise RpcRangeOrLimitError(f"RPC error response: {err_str}")
                    failed = False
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
            finally:
                self.stats.record(method, attempt > 0, failed, nbytes, time.monotonic() - t_req)
        return {}


class StopRequested(Exception):
    """Raised inside a shard fetch when the stop-file appeared; carries logs fetched so far."""

    def __init__(self, logs: List[Dict[str, Any]], covered_to: int):
        super().__init__(f"stop requested; covered up to block {covered_to}")
        self.logs = logs
        self.covered_to = covered_to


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
    stop_check: Optional[Callable[[], bool]] = None,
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
        if stop_check is not None and stop_check():
            raise StopRequested(all_logs, curr - 1)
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
    stop_file: Optional[Path] = None,
    to_block_arg: Optional[str] = None,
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
    status = "COMPLETE"
    last_block = from_block - 1
    stop_check = (lambda: Path(stop_file).exists()) if stop_file else None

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
            last_block = curr_shard_end
            continue

        if verbose:
            print(f"[FETCH] Starting shard {curr_shard_start}..{curr_shard_end} ({curr_shard_end - curr_shard_start + 1} blocks)...")

        try:
            shard_logs = fetch_logs_in_range(
                client=rpc_client,
                from_block=curr_shard_start,
                to_block=curr_shard_end,
                batch_blocks=batch_blocks,
                topics=topics,
                addresses=addresses,
                stop_check=stop_check,
            )
        except StopRequested as sr:
            status = "STOPPED"
            if sr.covered_to >= curr_shard_start:
                p_end = sr.covered_to
                atomic_write_shard(
                    out_dir=out_dir,
                    shard_file=out_dir / f"logs_{curr_shard_start}_{p_end}.jsonl.gz",
                    done_file=out_dir / f"logs_{curr_shard_start}_{p_end}.done",
                    logs=sr.logs, from_block=curr_shard_start, to_block=p_end,
                )
                total_logs_collected += len(sr.logs)
                last_block = p_end
                shard_manifest.append({
                    "from_block": curr_shard_start, "to_block": p_end,
                    "file": str(out_dir / f"logs_{curr_shard_start}_{p_end}.jsonl.gz"),
                    "log_count": len(sr.logs), "status": "PARTIAL_STOPPED",
                })
            break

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
        last_block = curr_shard_end

    summary = {
        "status": status,
        "last_block": last_block,
        "to_block_arg": to_block_arg if to_block_arg is not None else str(to_block),
        "from_block": from_block,
        "to_block": to_block,
        "total_blocks": last_block - from_block + 1 if status == "STOPPED" else to_block - from_block + 1,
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


SWAP_TOPICS_FOR_TXMETA = {TOPIC_V2_SWAP.lower(), TOPIC_V3_SWAP.lower(), TOPIC_PANCAKE_V3_SWAP.lower(),
                          TOPIC_V4_SWAP.lower()}


LIQUIDITY_TOPICS_FOR_TXMETA = {compute_keccak_topic(s).lower() for s in (
    "Mint(address,address,int24,int24,uint128,uint256,uint256)",
    "Burn(address,int24,int24,uint128,uint256,uint256)",
    "ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)",
)}


def find_multi_swap_txs(shards_dir: Path, pool_meta: Optional[Dict[str, Any]] = None,
                        min_swaps: int = 2, include_liquidity: bool = False) -> List[str]:
    """Tx hashes meeting min_swaps (plus optional liquidity events). Cycle prefiltering only applies at >=2 swaps;
    a requested single-swap census must retain non-cyclic single swaps. With pool metadata and fully decoded legs,
    multi-swap candidates must close a cycle; undecodable candidates are retained."""
    from tools.chain_census.universe import iter_logs_from_shards
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for log in iter_logs_from_shards(shards_dir):
        topics = log.get("topics") or []
        if topics and (topics[0].lower() in SWAP_TOPICS_FOR_TXMETA or
                       (include_liquidity and topics[0].lower() in LIQUIDITY_TOPICS_FOR_TXMETA)):
            h = (log.get("transactionHash") or "").lower()
            if h:
                groups.setdefault(h, []).append(log)
    out = []
    for h, logs in sorted(groups.items()):
        swap_count = sum(1 for log in logs if (log.get("topics") or [""])[0].lower() in SWAP_TOPICS_FOR_TXMETA)
        if swap_count < min_swaps and not (include_liquidity and any(
                (log.get("topics") or [""])[0].lower() in LIQUIDITY_TOPICS_FOR_TXMETA for log in logs)):
            continue
        if pool_meta and swap_count >= 2:
            from tools.chain_census.attribution import parse_swap_leg
            legs = [parse_swap_leg(l, pool_meta_map=pool_meta) for l in logs]
            if all(legs):
                legs.sort(key=lambda x: x["log_index"])
                if legs[0]["token_in"] != legs[-1]["token_out"]:
                    continue
        out.append(h)
    return out


def _hex_int(v: Any) -> Optional[int]:
    if v is None:
        return None
    try:
        return int(v, 16) if isinstance(v, str) else int(v)
    except (TypeError, ValueError):
        return None


TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
WETH_DEPOSIT_TOPIC = compute_keccak_topic("Deposit(address,uint256)").lower()
WETH_WITHDRAWAL_TOPIC = compute_keccak_topic("Withdrawal(address,uint256)").lower()


def receipt_transfers(rc: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """ERC20 Transfer logs of a receipt (3 topics; ERC721 has 4 and is skipped).  None when the receipt has no
    `logs` list at all (cannot validate)."""
    logs = rc.get("logs")
    if not isinstance(logs, list):
        return None
    out = []
    for l in logs:
        t = l.get("topics") or []
        topic0 = str(t[0]).lower() if t else ""
        if len(t) == 3 and topic0 == TRANSFER_TOPIC:
            try:
                val = int(l.get("data") or "0x0", 16)
            except ValueError:
                continue
            out.append({"address": str(l.get("address") or "").lower(), "from": "0x" + str(t[1])[-40:].lower(),
                        "to": "0x" + str(t[2])[-40:].lower(), "value": str(val)})
        elif len(t) == 2 and topic0 in (WETH_DEPOSIT_TOPIC, WETH_WITHDRAWAL_TOPIC):
            try:
                val = int(l.get("data") or "0x0", 16)
            except ValueError:
                continue
            account = "0x" + str(t[1])[-40:].lower(); zero = "0x" + "0" * 40
            out.append({"address": "native_eth", "from": account if topic0 == WETH_DEPOSIT_TOPIC else zero,
                        "to": zero if topic0 == WETH_DEPOSIT_TOPIC else account, "value": str(val),
                        "source_event": "WETH_DEPOSIT" if topic0 == WETH_DEPOSIT_TOPIC else "WETH_WITHDRAWAL"})
    return out


def build_txmeta_record(tx_hash: str, tx: Optional[Dict[str, Any]], rc: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not tx or not rc:
        return {"hash": tx_hash, "error": "TX_OR_RECEIPT_NOT_FOUND"}
    rec = {
        "hash": tx_hash,
        "from": (tx.get("from") or "").lower(),
        "to": (tx.get("to") or "").lower() or None,
        "nonce": _hex_int(tx.get("nonce")),
        "gasPrice": _hex_int(tx.get("gasPrice")),
        "maxFeePerGas": _hex_int(tx.get("maxFeePerGas")),
        "maxPriorityFeePerGas": _hex_int(tx.get("maxPriorityFeePerGas")),
        "gasUsed": _hex_int(rc.get("gasUsed")),
        "effectiveGasPrice": _hex_int(rc.get("effectiveGasPrice")),
        "transactionIndex": _hex_int(rc.get("transactionIndex")),
        "blockNumber": _hex_int(rc.get("blockNumber")),
        "status": _hex_int(rc.get("status")),
    }
    # Keep the historical record schema byte-for-byte when older RPC fixtures omit
    # these optional transaction/receipt values.
    for key, source in (("value", tx), ("l1Fee", rc), ("l1GasUsed", rc), ("l1GasPrice", rc)):
        if source.get(key) is not None:
            rec[key] = _hex_int(source.get(key))
    if tx.get("input") is not None:
        rec["input"] = tx["input"]
    tr = receipt_transfers(rc)
    if tr is not None:
        rec["transfers"] = tr
    return rec


def stratified_sample_blocks(start: int, end: int, frac: float, strata: int = 144, seed: int = 5091) -> List[int]:
    """Deterministically sample each equal-width block stratum, rounding half up."""
    if start < 0 or end < start or strata < 1 or not 0 < frac <= 1:
        raise ValueError("invalid block range, strata, or sample-frac")
    count = end - start + 1
    rng = __import__("random").Random(seed)
    selected: List[int] = []
    for i in range(strata):
        lo = start + (count * i) // strata
        hi = start + (count * (i + 1)) // strata
        if hi <= lo:
            continue
        width = hi - lo
        n = min(width, max(1, int(width * frac + 0.5)))
        selected.extend(rng.sample(range(lo, hi), n))
    return sorted(selected)


class BlockReceiptRpc:
    ALLOWED = frozenset({"eth_blockNumber", "eth_getBlockByNumber", "eth_getBlockReceipts", "eth_getTransactionReceipt"})
    def __init__(self, client: Any, pause_file: Optional[Path] = None, stop_file: Optional[Path] = None,
                 health_url: Optional[str] = None, max_calls: Optional[int] = None, pacer: Any = None):
        self.client, self.pause_file, self.stop_file = client, pause_file, stop_file
        self.health = HttpRpcClient(health_url, rate_limiter=client.rate_limiter) if health_url and pacer is None else None
        self.calls, self.max_calls = 0, max_calls
        self.pacer = pacer
    def call(self, method: str, params: List[Any]) -> Dict[str, Any]:
        if method not in self.ALLOWED:
            raise PermissionError(f"RPC method denied: {method}")
        if self.pacer and method not in ("eth_blockNumber", "eth_getBlockByNumber"):
            while self.pacer.tick() != "RUN":
                if self.stop_file and Path(self.stop_file).exists(): raise InterruptedError("stop-file requested")
                time.sleep(.5)
        while self.pause_file and Path(self.pause_file).exists():
            if self.stop_file and Path(self.stop_file).exists(): raise InterruptedError("stop-file requested")
            time.sleep(.5)
        if self.stop_file and Path(self.stop_file).exists(): raise InterruptedError("stop-file requested")
        if self.health and method not in ("eth_blockNumber", "eth_getBlockByNumber"):
            while True:
                head = int(self.health.call("eth_blockNumber", []) ["result"], 16)
                block = self.health.call("eth_getBlockByNumber", [hex(head), False])["result"]
                if time.time() - int(block["timestamp"], 16) <= 2: break
                time.sleep(.5)
                if self.stop_file and Path(self.stop_file).exists(): raise InterruptedError("stop-file requested")
        if self.max_calls is not None and self.calls >= self.max_calls:
            raise RuntimeError(f"actual RPC call would exceed --max-calls {self.max_calls}")
        self.calls += 1
        return self.client.call(method, params)


def collect_block_receipts(rpc: Any, start: int, end: int, out: Path, manifest_path: Path,
                           frac: float = .1, strata: int = 144, seed: int = 5091,
                           with_tx: bool = True, max_calls: int = 1000000,
                           dry_run: bool = False) -> Dict[str, Any]:
    blocks = stratified_sample_blocks(start, end, frac, strata, seed)
    progress_path = Path(manifest_path).with_suffix(Path(manifest_path).suffix + ".progress.json")
    done = set(json.loads(progress_path.read_text()).get("completed_blocks", [])) if progress_path.exists() else set()
    calls_per_block = 2 if with_tx else 1
    expected = len([b for b in blocks if b not in done]) * calls_per_block
    realized_frac = len(blocks) / (end-start+1)
    plan = {"from_block": start, "to_block": end, "sample_frac": realized_frac, "requested_sample_frac": frac, "strata": strata, "seed": seed,
            "sampled_blocks": len(blocks), "remaining_blocks": len(blocks)-len(done),
            "expected_calls": expected, "estimated_seconds": expected / 20.0,
            "sampled_blocks_sha256": hashlib.sha256(json.dumps(blocks, separators=(",", ":")).encode()).hexdigest()}
    if expected > max_calls: raise ValueError(f"planned calls {expected} exceed --max-calls {max_calls}")
    if dry_run: return plan
    out, manifest_path = Path(out), Path(manifest_path)
    manifest = dict(plan, actual_calls=0, response_bytes=0, compressed_bytes=0, tx_count_distribution={}, completed_blocks=sorted(done))
    counts: Dict[str, int] = dict(json.loads(progress_path.read_text()).get("tx_count_distribution", {})) if progress_path.exists() else {}
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2)+"\n")
    started = time.monotonic()
    for block_number in blocks:
        if block_number in done: continue
        tag = hex(block_number)
        try:
            result = rpc.call("eth_getBlockReceipts", [tag]).get("result")
            if not isinstance(result, list): raise ValueError("eth_getBlockReceipts result must be a list")
            manifest["actual_calls"] += 1
        except Exception as exc:
            error_text = str(exc).lower()
            if not ("method not found" in error_text or "not supported" in error_text
                    or "does not exist" in error_text or "is not available" in error_text
                    or "-32601" in error_text): raise
            block = rpc.call("eth_getBlockByNumber", [tag, False]).get("result")
            if not block: raise ValueError(f"block not found: {block_number}")
            call_cap = getattr(rpc, "max_calls", None)
            if call_cap is not None and rpc.calls + len(block.get("transactions", [])) + (1 if with_tx else 0) > call_cap:
                raise RuntimeError(f"fallback would exceed --max-calls {call_cap}")
            result = [rpc.call("eth_getTransactionReceipt", [tx["hash"]]).get("result") for tx in block.get("transactions", [])]
            manifest["actual_calls"] += 1 + len(result)
        tx_block = rpc.call("eth_getBlockByNumber", [tag, True]).get("result") if with_tx else None
        if with_tx: manifest["actual_calls"] += 1
        txs = {str(t.get("hash", "")).lower(): t for t in (tx_block or {}).get("transactions", []) if isinstance(t, dict)}
        rows = []
        for receipt in result:
            if not isinstance(receipt, dict): continue
            h = str(receipt.get("transactionHash") or "").lower()
            row = build_txmeta_record(h, txs.get(h) or {"from": receipt.get("from")}, receipt)
            if "error" not in row:
                row["logs"] = receipt.get("logs", [])
                row["sample_frac"] = realized_frac
                rows.append(row)
        out.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(out, "at", encoding="utf8") as stream:
            for row in rows: stream.write(json.dumps(row, separators=(",", ":")) + "\n")
        done.add(block_number); counts[str(len(rows))] = counts.get(str(len(rows)), 0) + 1
        manifest["completed_blocks"] = sorted(done); manifest["tx_count_distribution"] = counts
        manifest["response_bytes"] = sum(x.get("resp_bytes", 0) for x in getattr(getattr(rpc, "client", rpc), "stats", RpcStats()).snapshot().values())
        rpc_client = getattr(rpc, "client", None)
        rpc_stats = getattr(rpc_client, "stats", None)
        if rpc_stats is not None:
            manifest["actual_calls"] = sum(int(x.get("calls", 0)) for x in rpc_stats.snapshot().values())
        else:
            manifest["actual_calls"] = getattr(rpc, "calls", manifest["actual_calls"])
        manifest["compressed_bytes"] = out.stat().st_size
        progress_path.write_text(json.dumps({"completed_blocks": sorted(done), "tx_count_distribution": counts}, indent=2)+"\n")
        manifest_path.write_text(json.dumps(manifest, indent=2)+"\n")
    manifest["elapsed_seconds"] = round(time.monotonic()-started, 3)
    manifest["compressed_bytes"] = out.stat().st_size if out.exists() else 0
    manifest_path.write_text(json.dumps(manifest, indent=2)+"\n")
    return manifest


def collect_txmeta(rpc_client: Any, shards_dir: Path, out_file: Path, flush_every: int = 200,
                   stop_file: Optional[Path] = None, pool_meta: Optional[Dict[str, Any]] = None,
                   max_txs: int = 200000, min_swaps: int = 2, include_liquidity: bool = False,
                   pause_file: Optional[Path] = None, health_url: Optional[str] = None) -> Dict[str, Any]:
    """Fetches eth_getTransactionByHash + eth_getTransactionReceipt for cycle-candidate txs (see find_multi_swap_txs).
    Resumable: hashes with a successful record in out_file are skipped (records holding "error" are retried);
    out_file is rewritten atomically, also on exceptions (try/finally).  A per-tx RPC error is recorded and the
    run continues.  At most max_txs candidates are processed (the rest is reported as truncated)."""
    if flush_every < 1:
        raise ValueError("flush_every must be >= 1")
    if max_txs < 0:
        raise ValueError("max_txs must be >= 0")
    if min_swaps < 1:
        raise ValueError("min_swaps must be >= 1")
    out_file = Path(out_file)
    completed: set[str] = set()
    if out_file.exists():
        with gzip.open(out_file, "rt", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    if "error" not in r:
                        completed.add(r["hash"])
    candidates = find_multi_swap_txs(shards_dir, pool_meta, min_swaps, include_liquidity)
    max_txs_reached = max_txs >= 0 and len(candidates) >= max_txs
    truncated = max(0, len(candidates) - max_txs)
    kept_count = min(len(candidates), max_txs)
    todo_count = sum(1 for h in islice(candidates, max_txs) if h not in completed)

    def flush() -> None:
        if not pending:
            return
        out_file.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(out_file, "at", encoding="utf-8") as g:
            for record in pending:
                g.write(json.dumps(record) + "\n")
        pending.clear()

    fetched = errors = 0
    stopped = False
    pending: list[Dict[str, Any]] = []
    health_client = HttpRpcClient(health_url, rate_limiter=rpc_client.rate_limiter) if health_url else None
    try:
        for h in islice(candidates, max_txs):
            if h in completed:
                continue
            if stop_file and Path(stop_file).exists():
                stopped = True
                break
            while pause_file and Path(pause_file).exists() and not (stop_file and Path(stop_file).exists()):
                time.sleep(1)
            if stop_file and Path(stop_file).exists():
                stopped = True
                break
            if health_client:
                while True:
                    health = health_client.call("eth_blockNumber", [])
                    head = int(health["result"], 16)
                    block = health_client.call("eth_getBlockByNumber", [hex(head), False])["result"]
                    if time.time() - int(block["timestamp"], 16) <= 2:
                        break
                    time.sleep(1)
                    if stop_file and Path(stop_file).exists():
                        stopped = True
                        break
                if stopped: break
            try:
                tx = rpc_client.call("eth_getTransactionByHash", [h]).get("result")
                rc = rpc_client.call("eth_getTransactionReceipt", [h]).get("result")
                record = build_txmeta_record(h, tx, rc)
            except Exception as e:
                record = {"hash": h, "error": f"{type(e).__name__}: {e}"}
                errors += 1
            pending.append(record)
            if "error" not in record:
                completed.add(h)
            fetched += 1
            if fetched % flush_every == 0:
                flush()
    finally:
        flush()
    return {"candidates": kept_count, "candidate_count_before_cap": len(candidates),
            "max_txs": max_txs, "max_txs_reached": max_txs_reached,
            "truncated": truncated > 0, "truncated_by_max_txs": truncated,
            "already_done": kept_count - todo_count,
            "fetched": fetched, "errors": errors, "stopped": stopped, "out": str(out_file)}


def write_stats(out_dir: Path, stats: RpcStats, wall_s: float, summary: Dict[str, Any]) -> Dict[str, Any]:
    out_dir = Path(out_dir)
    gz_bytes = sum(f.stat().st_size for f in out_dir.glob("logs_*.jsonl.gz"))
    calls = stats.total_calls()
    res = {
        "wall_time_s": round(wall_s, 3),
        "blocks": summary.get("total_blocks"),
        "logs": summary.get("total_logs"),
        "gz_bytes_total": gz_bytes,
        "rpc_calls_total": calls,
        "actual_rps": round(calls / wall_s, 3) if wall_s > 0 else None,
        "by_method": stats.snapshot(),
    }
    with open(out_dir / "stats.json", "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2, sort_keys=True)
    return res


def _to_block_arg(v: str) -> str:
    if v == "head":
        return v
    int(v)
    return v


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Full-chain census log collector, tx metadata fetcher, gate wrapper")
    subparsers = parser.add_subparsers(dest="subcommand")

    p_collect = subparsers.add_parser("collect", help="Collect logs into compressed shards")
    p_collect.add_argument("--rpc", type=str, default="http://172.31.19.150:8547", help="Read-only JSON-RPC endpoint")
    p_collect.add_argument("--from-block", type=int, required=True, help="Start block number (inclusive)")
    p_collect.add_argument("--to-block", type=_to_block_arg, required=True, help="End block (inclusive) or 'head'")
    p_collect.add_argument("--out", type=Path, default=Path("data/census"), help="Output directory for shards")
    p_collect.add_argument("--batch-blocks", type=int, default=50, help="Blocks per eth_getLogs call")
    p_collect.add_argument("--shard-blocks", type=int, default=1000, help="Blocks per compressed shard")
    p_collect.add_argument("--max-rps", type=float, default=30.0, help="Maximum JSON-RPC requests per second")
    p_collect.add_argument("--stop-file", type=Path, default=None, help="If this file exists, finish and exit with code 3")

    p_tx = subparsers.add_parser("txmeta", help="Fetch tx+receipt metadata of multi-swap txs")
    p_tx.add_argument("--rpc", type=str, default="http://172.31.19.150:8547")
    p_tx.add_argument("--shards-dir", type=Path, required=True)
    p_tx.add_argument("--out", type=Path, required=True, help="txmeta jsonl.gz (resumable)")
    p_tx.add_argument("--max-rps", type=float, default=20.0)
    p_tx.add_argument("--stop-file", type=Path, default=None)
    p_tx.add_argument("--pause-file", type=Path, default=None)
    p_tx.add_argument("--health-url", type=str, default=None)
    p_tx.add_argument("--min-swaps", type=int, default=2)
    p_tx.add_argument("--include-liquidity", action="store_true")
    p_tx.add_argument("--max-txs", type=int, default=200000, help="cap on candidate txs fetched")
    p_tx.add_argument("--watchlist", type=Path, default=None, help="pool meta to pre-filter non-cycle txs (first choice)")
    p_tx.add_argument("--registry", type=Path, default=None, help="pool meta for the cycle pre-filter when no --watchlist is given; with neither, every >=2-swap tx is fetched")

    p_br = subparsers.add_parser("block-receipts", help="Stratified block sample receipt collection")
    p_br.add_argument("--rpc", default="http://127.0.0.1:8547"); p_br.add_argument("--from-block", type=int, required=True)
    p_br.add_argument("--to-block", type=int, required=True); p_br.add_argument("--sample-frac", type=float, default=.1)
    p_br.add_argument("--strata", type=int, default=144); p_br.add_argument("--seed", type=int, default=5091)
    p_br.add_argument("--with-tx", action=argparse.BooleanOptionalAction, default=True)
    p_br.add_argument("--max-rps", type=float, default=20); p_br.add_argument("--max-calls", type=int, default=1000000)
    p_br.add_argument("--out", type=Path, required=True); p_br.add_argument("--manifest", type=Path, required=True)
    p_br.add_argument("--pause-file", type=Path); p_br.add_argument("--stop-file", type=Path); p_br.add_argument("--health-url")
    p_br.add_argument("--dry-run", action="store_true")

    p_snap = subparsers.add_parser("snapshot", help="Run the end-state gate (alias of tools.chain_census.gate)")
    p_snap.add_argument("--rpc", type=str, default="http://172.31.19.150:8547")
    p_snap.add_argument("--final-state", type=Path, required=True, help="engine final_state.json.gz")
    p_snap.add_argument("--out", type=Path, default=Path("gate_result.json"))
    p_snap.add_argument("--max-rps", type=float, default=30.0)

    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    set_low_process_priority(19)
    subcmd = getattr(args, "subcommand", None)
    if subcmd is None:
        print("usage: collect {collect,txmeta,block-receipts,snapshot} ...", file=sys.stderr)
        return 2

    if subcmd == "snapshot":
        from tools.chain_census import gate
        return gate.main(["--rpc", args.rpc, "--final-state", str(args.final_state),
                          "--out", str(args.out), "--max-rps", str(args.max_rps)])

    if subcmd == "txmeta":
        if args.max_rps > SharedP5RateLimiter.GLOBAL_MAX_RPS or args.max_rps <= 0:
            raise ValueError(f"--max-rps must be in (0,{SharedP5RateLimiter.GLOBAL_MAX_RPS:g}]")
    stats = RpcStats()
    limiter = SharedP5RateLimiter(args.max_rps) if subcmd == "txmeta" else RateLimiter(max_rps=args.max_rps)
    client = HttpRpcClient(rpc_url=args.rpc, rate_limiter=limiter, stats=stats)

    if subcmd == "txmeta":
        meta = None
        if args.watchlist or args.registry:
            from tools.chain_census.attribution import load_pool_meta
            meta = load_pool_meta(args.watchlist, args.registry)
        res = collect_txmeta(client, args.shards_dir, args.out, stop_file=args.stop_file, pool_meta=meta,
                             max_txs=args.max_txs, min_swaps=args.min_swaps,
                             include_liquidity=args.include_liquidity, pause_file=args.pause_file,
                             health_url=args.health_url)
        print(json.dumps(res))
        return 3 if res["stopped"] else 0

    if subcmd == "block-receipts":
        if args.max_rps <= 0 or args.max_rps > 20: raise ValueError("--max-rps must be in (0,20]")
        plan_blocks = stratified_sample_blocks(args.from_block, args.to_block, args.sample_frac, args.strata, args.seed)
        done_path = args.manifest.with_suffix(args.manifest.suffix + ".progress.json")
        done = set(json.loads(done_path.read_text()).get("completed_blocks", [])) if done_path.exists() else set()
        calls = (len(plan_blocks)-len(done)) * (2 if args.with_tx else 1)
        plan = {"sampled_blocks":len(plan_blocks),"expected_calls":calls,"estimated_seconds":calls/args.max_rps}
        print(json.dumps(plan))
        if calls > args.max_calls: raise ValueError(f"planned calls {calls} exceed --max-calls {args.max_calls}")
        if args.dry_run: return 0
        from tools.chain_census.onchain_quoter import BucketLimiter, MeteredClient, Pacer, TokenBucket
        bucket = TokenBucket(args.max_rps)
        class CombinedP5Limiter:
            def __init__(self, local: Any, shared: Any): self.local, self.shared = local, shared
            def wait(self) -> None:
                self.local.wait()
                self.shared.wait()
        limiter = CombinedP5Limiter(BucketLimiter(bucket), SharedP5RateLimiter(args.max_rps))
        stats = RpcStats()
        client = HttpRpcClient(args.rpc, limiter, stats=stats)
        health_client = HttpRpcClient(args.health_url or args.rpc, limiter, stats=stats)
        pacer = Pacer(bucket, MeteredClient(health_client, bucket, take=False), args.max_rps, args.max_rps,
                      None, args.pause_file, 2.0, 10.0)
        rpc = BlockReceiptRpc(client, args.pause_file, args.stop_file, args.health_url or args.rpc, args.max_calls, pacer)
        result = collect_block_receipts(rpc,args.from_block,args.to_block,args.out,args.manifest,args.sample_frac,args.strata,args.seed,args.with_tx,args.max_calls)
        print(json.dumps(result)); return 0

    t0 = time.monotonic()
    head_res = client.call("eth_blockNumber", [])
    head_block = int(head_res["result"], 16)
    to_block = head_block if args.to_block == "head" else int(args.to_block)
    summary = collect_census_shards(
        rpc_client=client, from_block=args.from_block, to_block=to_block, out_dir=args.out,
        batch_blocks=args.batch_blocks, shard_blocks=args.shard_blocks, head_block=head_block,
        stop_file=args.stop_file, to_block_arg=args.to_block,
    )
    write_stats(args.out, stats, time.monotonic() - t0, summary)
    print(f"Collection {summary['status']}: {summary['total_logs']} logs across {summary['total_blocks']} blocks.")
    return 3 if summary["status"] == "STOPPED" else 0


if __name__ == "__main__":
    sys.exit(main())
