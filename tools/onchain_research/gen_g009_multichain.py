#!/usr/bin/env python3
"""G-009 Multichain standard ERC-20 transfer flow collector and analyzer.

Supports HyperEVM, Sonic, and Monad with verified public HTTP endpoints,
exact UTC midnight block boundaries, shared SQLite rate pacing, union coverage,
zero/burn address mapping, and top-20 flow classification.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import heapq
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
ZERO_ADDRESS = "0x" + "0" * 40
DEAD_ADDRESS = "0x000000000000000000000000000000000000dead"
DECIMAL_PRECISION = 160
DEFAULT_PACING_DB = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/pacing.db"
DEFAULT_DATA_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g009"

CHAINS_CONFIG: Dict[str, Dict[str, Any]] = {
    "hyperevm": {
        "name": "HyperEVM",
        "chain_id": 999,
        "chain_id_hex": "0x3e7",
        "alias": "hyperevm_official",
        "endpoint": "https://rpc.hyperliquid.xyz/evm",
        "native_gas_symbol": "HYPE",
        "default_span": 50,
        "block_time_s": 1.0,
        "network_identity": "Hyperliquid L1 EVM (HyperEVM, ChainID 999)"
    },
    "sonic": {
        "name": "Sonic",
        "chain_id": 146,
        "chain_id_hex": "0x92",
        "alias": "sonic_official",
        "endpoint": "https://rpc.soniclabs.com",
        "native_gas_symbol": "S",
        "default_span": 500,
        "block_time_s": 1.6,
        "network_identity": "Sonic Labs (ChainID 146, Fantom upgrade)"
    },
    "monad": {
        "name": "Monad",
        "chain_id": 143,
        "chain_id_hex": "0x8f",
        "alias": "monad_official",
        "endpoint": "https://rpc.monad.xyz",
        "native_gas_symbol": "MON",
        "default_span": 50,
        "block_time_s": 0.3,
        "network_identity": "Monad EVM (ChainID 143; unverified mainnet status, non-canonical mainnet claim barred)"
    }
}


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def as_int(val: Any) -> int:
    return int(val, 16) if isinstance(val, str) and val.startswith("0x") else int(val)


def topic_address(topic: str) -> str:
    if not isinstance(topic, str) or len(topic) != 66 or not topic.startswith("0x"):
        raise ValueError("malformed indexed address")
    if not all(c in "0123456789abcdefABCDEF" for c in topic[2:]):
        raise ValueError("non-hex indexed address")
    if topic[2:26].lower() != "0" * 24:
        raise ValueError("non-zero high padding in indexed address")
    return "0x" + topic[-40:].lower()


def is_standard_erc20_transfer(log: Dict[str, Any]) -> bool:
    """Validate standard 3-topic Transfer event shape.
    
    Excludes ERC-721 (which has 4 topics: Transfer(from, to, tokenId)).
    Excludes non-standard events, re-orged/removed logs, and malformed addresses/data.
    
    NOTE ON ERC-20 IDENTITY:
    Matching 3 topics and 32-byte data verifies the standard event syntactic shape only.
    It does NOT guarantee that the emitting contract is a compliant ERC-20 token (e.g.
    custom non-standard implementations, fee-on-transfer, rebasing, or non-token contracts
    emitting an identical event signature).
    """
    topics = log.get("topics", [])
    if log.get("removed") is True or len(topics) != 3 or str(topics[0]).lower() != TRANSFER_TOPIC:
        return False
    try:
        topic_address(topics[1])
        topic_address(topics[2])
    except (TypeError, ValueError):
        return False
    addr, data = log.get("address"), log.get("data")
    return (isinstance(addr, str) and len(addr) == 42 and addr.startswith("0x")
            and all(c in "0123456789abcdefABCDEF" for c in addr[2:])
            and isinstance(data, str) and len(data) == 66 and data.startswith("0x")
            and all(c in "0123456789abcdefABCDEF" for c in data[2:]))


class SharedEndpointPacer:
    """Shared SQLite-backed rate pacer enforcing <= 2.0 rps hard cap with 429 backoff."""

    def __init__(self, db_path: str = DEFAULT_PACING_DB, hard_cap_rps: float = 2.0, timeout_s: float = 5.0):
        self.db_path = db_path
        self.hard_cap_rps = min(float(hard_cap_rps), 2.0)
        self.timeout_s = float(timeout_s)
        self._init_sqlite()

    def _init_sqlite(self) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        with sqlite3.connect(self.db_path, timeout=self.timeout_s) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS endpoint_state (
                    alias TEXT PRIMARY KEY,
                    last_request_time REAL NOT NULL,
                    cooldown_until REAL NOT NULL DEFAULT 0.0,
                    consecutive_errors INTEGER NOT NULL DEFAULT 0
                );
            """)
            conn.commit()

    def wait_and_mark(self, alias: str, target_rps: float = 1.8) -> float:
        effective_rps = min(float(target_rps), self.hard_cap_rps)
        if effective_rps <= 0:
            effective_rps = 1.0
        gap_s = 1.0 / effective_rps

        conn = None
        scheduled_time = None
        try:
            conn = sqlite3.connect(self.db_path, timeout=self.timeout_s)
            conn.isolation_level = None
            cur = conn.cursor()
            cur.execute("BEGIN EXCLUSIVE")
            now = time.time()
            cur.execute("SELECT last_request_time, cooldown_until FROM endpoint_state WHERE alias = ?", (alias,))
            row = cur.fetchone()
            if row:
                last_time, cooldown_until = float(row[0]), float(row[1])
                scheduled_time = max(now, last_time + gap_s, cooldown_until)
            else:
                scheduled_time = now

            cur.execute("""
                INSERT INTO endpoint_state (alias, last_request_time, cooldown_until, consecutive_errors)
                VALUES (?, ?, 0.0, 0)
                ON CONFLICT(alias) DO UPDATE SET last_request_time = excluded.last_request_time
            """, (alias, scheduled_time))
            cur.execute("COMMIT")
        finally:
            if conn:
                conn.close()

        sleep_d = scheduled_time - time.time()
        if sleep_d > 0:
            time.sleep(sleep_d)
        return scheduled_time

    def record_error(self, alias: str, is_429: bool = False) -> None:
        cooldown_add = 5.0 if is_429 else 1.0
        try:
            with sqlite3.connect(self.db_path, timeout=self.timeout_s) as conn:
                conn.isolation_level = None
                cur = conn.cursor()
                cur.execute("BEGIN EXCLUSIVE")
                now = time.time()
                cur.execute("SELECT consecutive_errors FROM endpoint_state WHERE alias = ?", (alias,))
                row = cur.fetchone()
                errs = (int(row[0]) + 1) if row else 1
                cooldown_until = now + (cooldown_add * (2 ** min(errs - 1, 4)))
                cur.execute("""
                    INSERT INTO endpoint_state (alias, last_request_time, cooldown_until, consecutive_errors)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(alias) DO UPDATE SET
                        cooldown_until = excluded.cooldown_until,
                        consecutive_errors = excluded.consecutive_errors
                """, (alias, now, cooldown_until, errs))
                cur.execute("COMMIT")
        except Exception:
            pass


RATE_LIMIT_PATTERN = re.compile(
    r"\b(?:rate[- ]?limits?|rate[- ]?limited|too many requests|request rate)\b",
    re.IGNORECASE
)


class RpcRateLimitError(RuntimeError):
    """Exception raised when an RPC endpoint returns a rate limit response (HTTP 429 or JSON-RPC -32005 rate limited)."""

    def __init__(
        self,
        message: str,
        code: Optional[int] = None,
        rpc_message: Optional[str] = None,
        raw_body: Optional[str] = None,
        response_utc: Optional[str] = None,
        attempt: int = 1,
        max_retries: int = 3,
        alias: Optional[str] = None,
    ):
        super().__init__(message)
        self.code = code
        self.rpc_message = rpc_message
        self.raw_body = raw_body
        self.response_utc = response_utc
        self.attempt = attempt
        self.max_retries = max_retries
        self.alias = alias

    def to_audit_dict(self) -> Dict[str, Any]:
        return {
            "error_type": "RpcRateLimitError",
            "code": self.code,
            "message": self.rpc_message,
            "raw_body": self.raw_body,
            "response_utc": self.response_utc,
            "attempt": self.attempt,
            "max_retries": self.max_retries,
            "alias": self.alias,
        }


def is_rpc_rate_limit_error(error_val: Any) -> bool:
    """Classify whether a JSON-RPC error indicates rate limiting.

    Identifies HTTP 200 JSON-RPC rate limits (e.g., -32005 'rate limited')
    strictly based on code and explicit word boundaries ('rate limited', 'too many requests',
    'request rate'), strictly distinguishing from query range limits (-32005 with
    'block range limit exceeded' or 'query returned more than 10000 results'),
    timeouts, and unauthorized errors.
    """
    if not error_val:
        return False

    code = None
    msg_parts = []
    if isinstance(error_val, dict):
        code = error_val.get("code")
        if "message" in error_val:
            msg_parts.append(str(error_val["message"]))
        if "data" in error_val:
            msg_parts.append(str(error_val["data"]))
    else:
        msg_parts.append(str(error_val))

    full_text = " ".join(msg_parts)
    text_lower = full_text.lower()

    # Negative exclusion: log count or block range limits are query-size errors, not rate limits
    if any(q in text_lower for q in ["block range", "response size", "too many results", "more than", "maximum block"]):
        return False

    # Negative exclusion: auth / timeout / revert
    if any(q in text_lower for q in ["unauthorized", "timed out", "timeout", "execution reverted", "forbidden"]):
        return False

    if code == 429:
        return True

    if RATE_LIMIT_PATTERN.search(full_text):
        return True

    return False


class MultichainRpcClient:
    def __init__(self, chain_key: str, pacer: SharedEndpointPacer):
        if chain_key not in CHAINS_CONFIG:
            raise ValueError(f"unknown chain key: {chain_key}")
        self.cfg = CHAINS_CONFIG[chain_key]
        self.alias = self.cfg["alias"]
        self.endpoint = self.cfg["endpoint"]
        self.pacer = pacer

    def call(self, method: str, params: List[Any], max_retries: int = 3) -> Dict[str, Any]:
        req_body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode("utf-8")
        last_exc: Optional[Exception] = None
        for attempt in range(max_retries):
            self.pacer.wait_and_mark(self.alias, target_rps=1.8)
            req = urllib.request.Request(
                self.endpoint,
                data=req_body,
                headers={"Content-Type": "application/json", "User-Agent": "mev-research/g009"}
            )
            try:
                t0 = utc_now()
                with urllib.request.urlopen(req, timeout=10) as resp:
                    t1 = utc_now()
                    body = resp.read()
                    raw_text = body.decode("utf-8")
                    payload = json.loads(raw_text)

                    # Check for HTTP 200 JSON-RPC rate limit error
                    if isinstance(payload, dict) and "error" in payload:
                        rpc_err = payload["error"]
                        if is_rpc_rate_limit_error(rpc_err):
                            self.pacer.record_error(self.alias, is_429=True)
                            err_code = rpc_err.get("code") if isinstance(rpc_err, dict) else None
                            err_msg = rpc_err.get("message") if isinstance(rpc_err, dict) else str(rpc_err)
                            last_exc = RpcRateLimitError(
                                f"RPC rate limited: code={err_code}, message={err_msg}, attempt={attempt + 1}/{max_retries}",
                                code=err_code,
                                rpc_message=err_msg,
                                raw_body=raw_text,
                                response_utc=t1,
                                attempt=attempt + 1,
                                max_retries=max_retries,
                                alias=self.alias
                            )
                            if attempt < max_retries - 1:
                                time.sleep(2.0 * (attempt + 1))
                            continue

                    return {"request_utc": t0, "response_utc": t1, "payload": payload}
            except urllib.error.HTTPError as he:
                is_429 = (he.code == 429)
                self.pacer.record_error(self.alias, is_429=is_429)
                try:
                    raw_err_body = he.read().decode("utf-8")
                except Exception:
                    raw_err_body = str(he)
                if is_429:
                    last_exc = RpcRateLimitError(
                        f"HTTP 429 Too Many Requests: attempt={attempt + 1}/{max_retries}",
                        code=429,
                        rpc_message="Too Many Requests",
                        raw_body=raw_err_body,
                        response_utc=utc_now(),
                        attempt=attempt + 1,
                        max_retries=max_retries,
                        alias=self.alias
                    )
                else:
                    last_exc = he
                if attempt < max_retries - 1:
                    time.sleep(2.0 * (attempt + 1))
            except Exception as exc:
                self.pacer.record_error(self.alias, is_429=False)
                last_exc = exc
                if attempt < max_retries - 1:
                    time.sleep(1.0 * (attempt + 1))

        if isinstance(last_exc, RpcRateLimitError):
            raise last_exc
        raise RuntimeError(f"RPC call failed after {max_retries} attempts: {last_exc}") from last_exc


def binary_search_boundary(client: MultichainRpcClient, target_ts: int, lo: int, hi: int,
                           header_cache: Dict[int, Dict[str, Any]]) -> int:
    """Find the earliest block whose timestamp >= target_ts."""
    while lo < hi:
        mid = (lo + hi) // 2
        hdr = get_cached_header(client, mid, header_cache)
        ts = as_int(hdr["timestamp"])
        if ts < target_ts:
            lo = mid + 1
        else:
            hi = mid
    return lo


def get_cached_header(client: MultichainRpcClient, block_num: int,
                      header_cache: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
    if block_num in header_cache:
        return header_cache[block_num]
    res = client.call("eth_getBlockByNumber", [hex(block_num), False])
    hdr = res["payload"].get("result")
    if not isinstance(hdr, dict):
        raise ValueError(f"failed to fetch block {block_num}")
    header_cache[block_num] = hdr
    return hdr


def freeze_3day_window(chain_key: str, client: MultichainRpcClient, out_dir: Path) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Freeze exact 3-day window and UTC midnight boundaries using actual headers."""
    header_cache: Dict[int, Dict[str, Any]] = {}
    bn_res = client.call("eth_blockNumber", [])
    head_block = as_int(bn_res["payload"]["result"])
    head_hdr = get_cached_header(client, head_block, header_cache)
    head_ts = as_int(head_hdr["timestamp"])
    head_utc = dt.datetime.fromtimestamp(head_ts, dt.timezone.utc).isoformat()

    # 3-day cutoff
    cutoff_ts = head_ts - 3 * 86400
    cutoff_utc = dt.datetime.fromtimestamp(cutoff_ts, dt.timezone.utc).isoformat()

    block_time = client.cfg["block_time_s"]
    est_blocks = int(259200 / block_time)
    search_lo = max(0, head_block - int(est_blocks * 1.2))
    start_block = binary_search_boundary(client, cutoff_ts, search_lo, head_block, header_cache)
    start_hdr = get_cached_header(client, start_block, header_cache)
    start_ts = as_int(start_hdr["timestamp"])
    start_utc = dt.datetime.fromtimestamp(start_ts, dt.timezone.utc).isoformat()

    window = {
        "chain": chain_key,
        "chain_id": client.cfg["chain_id"],
        "head_block": head_block,
        "head_timestamp": head_ts,
        "head_utc": head_utc,
        "cutoff_timestamp": cutoff_ts,
        "cutoff_utc": cutoff_utc,
        "start_block": start_block,
        "start_timestamp": start_ts,
        "start_utc": start_utc,
        "block_span": head_block - start_block + 1
    }
    (out_dir / "window.json").write_text(json.dumps(window, indent=2) + "\n")

    # Find daily midnights
    start_dt = dt.datetime.fromtimestamp(start_ts, dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    if int(start_dt.timestamp()) < start_ts:
        start_dt += dt.timedelta(days=1)
    end_dt = dt.datetime.fromtimestamp(head_ts, dt.timezone.utc)

    midnights = []
    curr = start_dt
    while curr <= end_dt:
        midnights.append(curr)
        curr += dt.timedelta(days=1)

    boundaries = []
    daily_ranges = []
    prev_boundary_block = start_block
    for m in midnights:
        m_ts = int(m.timestamp())
        b_num = binary_search_boundary(client, m_ts, start_block, head_block, header_cache)
        b_hdr = get_cached_header(client, b_num, header_cache)
        b_prev_hdr = get_cached_header(client, b_num - 1, header_cache)
        boundaries.append({
            "utc_midnight": m.isoformat(),
            "target_timestamp": m_ts,
            "first_block_at_or_after": b_num,
            "header_timestamp": as_int(b_hdr["timestamp"]),
            "header_timestamp_utc": dt.datetime.fromtimestamp(as_int(b_hdr["timestamp"]), dt.timezone.utc).isoformat(),
            "previous_header": {
                "block_number": b_num - 1,
                "timestamp": as_int(b_prev_hdr["timestamp"]),
                "timestamp_utc": dt.datetime.fromtimestamp(as_int(b_prev_hdr["timestamp"]), dt.timezone.utc).isoformat()
            }
        })
        if b_num > prev_boundary_block:
            day_str = (m - dt.timedelta(days=1)).strftime("%Y-%m-%d")
            daily_ranges.append({
                "utc_date": day_str,
                "from_block": prev_boundary_block,
                "to_block": b_num - 1
            })
            prev_boundary_block = b_num

    # final partial day to head
    if head_block >= prev_boundary_block:
        day_str = end_dt.strftime("%Y-%m-%d")
        daily_ranges.append({
            "utc_date": day_str,
            "from_block": prev_boundary_block,
            "to_block": head_block
        })

    daily_data = {
        "source_window": window,
        "boundaries": boundaries,
        "daily_block_ranges": daily_ranges,
        "cached_header_count": len(header_cache)
    }
    (out_dir / "daily_boundaries.json").write_text(json.dumps(daily_data, indent=2) + "\n")

    # Save cached headers
    manifest_headers = out_dir / "headers.jsonl"
    with manifest_headers.open("w", encoding="utf-8") as f:
        for b_num, hdr in sorted(header_cache.items()):
            f.write(json.dumps({"block_number": b_num, "timestamp": as_int(hdr["timestamp"]), "hash": hdr.get("hash")}) + "\n")

    return window, daily_data


def owned_pieces(records: List[Dict[str, Any]]) -> List[Tuple[Dict[str, Any], List[Tuple[int, int]]]]:
    """Assign overlapping log chunks to unique block pieces."""
    owned: List[Tuple[Dict[str, Any], List[Tuple[int, int]]]] = []
    covered: List[Tuple[int, int]] = []
    for record in sorted((r for r in records if r.get("leaf_success")), key=lambda r: (r["from_block"], r["to_block"])):
        lo, hi = int(record["from_block"]), int(record["to_block"])
        pieces = []
        cursor = lo
        for a, b in sorted(covered):
            if b < cursor:
                continue
            if a > hi:
                break
            if a > cursor:
                pieces.append((cursor, min(a - 1, hi)))
            cursor = max(cursor, b + 1)
            if cursor > hi:
                break
        if cursor <= hi:
            pieces.append((cursor, hi))
        if pieces:
            owned.append((record, pieces))
            covered.extend(pieces)
    return owned


def contains_block(pieces: List[Tuple[int, int]], block: int) -> bool:
    return any(lo <= block <= hi for lo, hi in pieces)


def compute_union_coverage(spans: List[Tuple[int, int]], start_block: int, head_block: int) -> Dict[str, Any]:
    merged: List[List[int]] = []
    for lo, hi in sorted(spans):
        lo = max(lo, start_block)
        hi = min(hi, head_block)
        if lo > hi:
            continue
        if not merged or lo > merged[-1][1] + 1:
            merged.append([lo, hi])
        else:
            merged[-1][1] = max(merged[-1][1], hi)

    gaps = []
    cursor = start_block
    for lo, hi in merged:
        if lo > cursor:
            gaps.append([cursor, lo - 1])
        cursor = max(cursor, hi + 1)
    if cursor <= head_block:
        gaps.append([cursor, head_block])

    covered_blocks = sum(hi - lo + 1 for lo, hi in merged)
    total_blocks = head_block - start_block + 1
    return {
        "covered_blocks": covered_blocks,
        "total_blocks": total_blocks,
        "coverage_fraction": (covered_blocks / total_blocks if total_blocks else 0.0),
        "full_window_complete": (covered_blocks == total_blocks and not gaps),
        "gap_ranges": gaps,
        "merged_covered_ranges": merged
    }
def is_query_size_exceeded_error(err_msg: str) -> bool:
    """Detect RPC errors caused by log count or block range limits, strictly excluding rate limit errors."""
    if is_rpc_rate_limit_error(err_msg):
        return False
    msg = str(err_msg).lower()
    if "429" in msg or "too many requests" in msg or "rate limited" in msg or "rate limit" in msg or "request rate" in msg:
        return False
    return any(p in msg for p in ["too many results", "too big", "limit exceeded", "exceed", "block range", "response size", "more than", "maximum"])


def collect_slices(chain_key: str, client: MultichainRpcClient, out_dir: Path,
                   slices: List[Tuple[int, int]], max_split_depth: int = 4) -> List[Dict[str, Any]]:
    """Collect block ranges of ERC-20 transfers with bounded size splitting and NO splitting on HTTP errors."""
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    manifest_file = out_dir / "manifest.jsonl"

    collected = []
    for lo, hi in slices:
        sub_ranges = [(lo, hi, 0)]
        while sub_ranges:
            curr_lo, curr_hi, depth = sub_ranges.pop(0)
            span = curr_hi - curr_lo + 1
            filter_params = [{"fromBlock": hex(curr_lo), "toBlock": hex(curr_hi), "topics": [TRANSFER_TOPIC]}]
            try:
                res = client.call("eth_getLogs", filter_params)
                logs = res["payload"].get("result")
                if not isinstance(logs, list):
                    err_msg = str(res["payload"].get("error"))
                    if is_query_size_exceeded_error(err_msg) and span > 10 and depth < max_split_depth:
                        mid = (curr_lo + curr_hi) // 2
                        sub_ranges.insert(0, (mid + 1, curr_hi, depth + 1))
                        sub_ranges.insert(0, (curr_lo, mid, depth + 1))
                        continue
                    else:
                        raise RuntimeError(f"eth_getLogs error: {err_msg}")

                ts_slug = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                unique_suffix = f"{os.getpid()}_{int(time.time() * 1000) % 10000}"
                raw_filename = f"{ts_slug}_{client.alias}_{curr_lo}_{curr_hi}_{unique_suffix}.json.gz"
                raw_path = raw_dir / raw_filename
                raw_payload = {
                    "request_utc": res["request_utc"],
                    "response_utc": res["response_utc"],
                    "endpoint_alias": client.alias,
                    "method": "eth_getLogs",
                    "params": filter_params,
                    "response": res["payload"]
                }
                with gzip.open(raw_path, "wt", encoding="utf-8") as gf:
                    json.dump(raw_payload, gf)

                entry = {
                    "from_block": curr_lo,
                    "to_block": curr_hi,
                    "span_blocks": span,
                    "request_utc": res["request_utc"],
                    "endpoint_alias": client.alias,
                    "ok": True,
                    "leaf_success": True,
                    "log_count": len(logs),
                    "raw_path": str(raw_path)
                }
                with manifest_file.open("a", encoding="utf-8") as mf:
                    mf.write(json.dumps(entry) + "\n")
                collected.append(entry)
            except Exception as e:
                err_str = str(e)
                if is_query_size_exceeded_error(err_str) and span > 10 and depth < max_split_depth:
                    mid = (curr_lo + curr_hi) // 2
                    sub_ranges.insert(0, (mid + 1, curr_hi, depth + 1))
                    sub_ranges.insert(0, (curr_lo, mid, depth + 1))
                    continue
                # HTTP 429, timeouts, network disconnections: DO NOT SPLIT INFINITELY.
                # Record bounded failure entry and allow retry via resume gaps.
                entry = {
                    "from_block": curr_lo,
                    "to_block": curr_hi,
                    "span_blocks": span,
                    "request_utc": utc_now(),
                    "endpoint_alias": client.alias,
                    "ok": False,
                    "leaf_success": False,
                    "error": err_str
                }
                with manifest_file.open("a", encoding="utf-8") as mf:
                    mf.write(json.dumps(entry) + "\n")
                collected.append(entry)
    return collected


def get_uncovered_gaps(run_dir: Path) -> List[List[int]]:
    """Compute uncovered block gaps within the frozen window using owned pieces."""
    window = json.loads((run_dir / "window.json").read_text())
    manifest_path = run_dir / "manifest.jsonl"
    manifest_rows = []
    if manifest_path.exists():
        manifest_rows = [json.loads(line) for line in manifest_path.read_text().splitlines() if line.strip()]
    selected = owned_pieces(manifest_rows)
    coverage_ranges = [span for _, spans in selected for span in spans]
    cov = compute_union_coverage(coverage_ranges, int(window["start_block"]), int(window["head_block"]))
    return cov["gap_ranges"]


def collect_gap_batches(chain_key: str, client: MultichainRpcClient, run_dir: Path,
                         max_batches: int = 5, batch_span: Optional[int] = None) -> List[Dict[str, Any]]:
    """Resume collection on remaining gaps with bounded batch span and count."""
    span = batch_span or CHAINS_CONFIG[chain_key]["default_span"]
    gaps = get_uncovered_gaps(run_dir)
    batches: List[Tuple[int, int]] = []
    for g_lo, g_hi in gaps:
        cur = g_lo
        while cur <= g_hi and len(batches) < max_batches:
            b_hi = min(cur + span - 1, g_hi)
            batches.append((cur, b_hi))
            cur = b_hi + 1
        if len(batches) >= max_batches:
            break
    if not batches:
        return []
    return collect_slices(chain_key, client, run_dir, batches)


def analyze_chain_run(chain_key: str, run_dir: Path, out_dir: Path) -> Dict[str, Any]:
    """Parse raw logs, map zero/burn, and extract sample observed inbound flows with exact arithmetic."""
    window = json.loads((run_dir / "window.json").read_text())
    manifest_rows = [json.loads(line) for line in (run_dir / "manifest.jsonl").read_text().splitlines() if line.strip()]
    selected = owned_pieces(manifest_rows)
    coverage_ranges = [span for _, spans in selected for span in spans]
    coverage = compute_union_coverage(coverage_ranges, int(window["start_block"]), int(window["head_block"]))

    out_dir.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(out_dir / "balances.sqlite3")
    cur = db.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS asset_net (
            token TEXT,
            address TEXT,
            delta TEXT,
            gross_in TEXT,
            gross_out TEXT,
            sample_amount TEXT,
            sample_tx TEXT,
            PRIMARY KEY(token, address)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS burn_events (
            token TEXT,
            burner TEXT,
            burn_type TEXT,
            amount TEXT,
            tx_hash TEXT,
            block_number INTEGER
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS log_keys (
            block_hash TEXT,
            log_index INTEGER,
            PRIMARY KEY(block_hash, log_index)
        ) WITHOUT ROWID
    """)
    db.commit()

    conn_funcs = db
    conn_funcs.create_function("big_add", 2, lambda a, b: str(int(a or 0) + int(b or 0)))
    conn_funcs.create_function("big_gt", 2, lambda a, b: int(a or 0) > int(b or 0))

    total_logs_analyzed = 0
    standard_erc20_logs = 0
    erc721_excluded_logs = 0
    burn_logs_count = 0

    for record, pieces in selected:
        raw_path = Path(record["raw_path"])
        with gzip.open(raw_path, "rt", encoding="utf-8") as stream:
            payload = json.load(stream)
        rpc_logs = payload.get("response", {}).get("result", [])
        
        local_deltas: Dict[Tuple[str, str], Dict[str, Any]] = {}
        burn_rows: List[Tuple[str, str, str, str, str, int]] = []

        for log in rpc_logs:
            total_logs_analyzed += 1
            block = as_int(log["blockNumber"])
            if not contains_block(pieces, block):
                continue
            topics = log.get("topics", [])
            # ERC-721 has 4 topics (Transfer(address,address,uint256 indexed))
            if len(topics) == 4 and str(topics[0]).lower() == TRANSFER_TOPIC:
                erc721_excluded_logs += 1
                continue
            if not is_standard_erc20_transfer(log):
                continue

            standard_erc20_logs += 1
            token = log["address"].lower()
            src = "0x" + topics[1][-40:].lower()
            dst = "0x" + topics[2][-40:].lower()
            amount = as_int(log["data"])
            tx_hash = log["transactionHash"].lower()

            # Zero / Burn mapping
            is_burn = (dst == ZERO_ADDRESS or dst == DEAD_ADDRESS)
            is_mint = (src == ZERO_ADDRESS)

            if is_burn:
                burn_logs_count += 1
                burn_type = "zero_address" if dst == ZERO_ADDRESS else "dead_address"
                burn_rows.append((token, src, burn_type, str(amount), tx_hash, block))

            if not is_mint and src != DEAD_ADDRESS:
                row = local_deltas.setdefault((token, src), {"delta": 0, "gross_in": 0, "gross_out": 0, "sample_amount": 0, "sample_tx": ""})
                row["delta"] -= amount
                row["gross_out"] += amount

            if not is_burn:
                row = local_deltas.setdefault((token, dst), {"delta": 0, "gross_in": 0, "gross_out": 0, "sample_amount": 0, "sample_tx": ""})
                row["delta"] += amount
                row["gross_in"] += amount
                if amount > row["sample_amount"]:
                    row["sample_amount"] = amount
                    row["sample_tx"] = tx_hash

        for (token, addr), row in local_deltas.items():
            cur.execute("""
                INSERT INTO asset_net (token, address, delta, gross_in, gross_out, sample_amount, sample_tx)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(token, address) DO UPDATE SET
                    delta = big_add(asset_net.delta, excluded.delta),
                    gross_in = big_add(asset_net.gross_in, excluded.gross_in),
                    gross_out = big_add(asset_net.gross_out, excluded.gross_out),
                    sample_tx = CASE WHEN big_gt(excluded.sample_amount, asset_net.sample_amount) THEN excluded.sample_tx ELSE asset_net.sample_tx END,
                    sample_amount = CASE WHEN big_gt(excluded.sample_amount, asset_net.sample_amount) THEN excluded.sample_amount ELSE asset_net.sample_amount END
            """, (token, addr, str(row["delta"]), str(row["gross_in"]), str(row["gross_out"]), str(row["sample_amount"]), row["sample_tx"]))

        if burn_rows:
            cur.executemany("INSERT INTO burn_events VALUES (?, ?, ?, ?, ?, ?)", burn_rows)
        db.commit()

    # Extract sample observed positive net inbound flows
    cur.execute("""
        SELECT address, token, delta, gross_in, gross_out, sample_amount, sample_tx
        FROM asset_net
        WHERE substr(delta, 1, 1) != '-' AND delta != '0'
    """)
    all_pos_rows = cur.fetchall()

    # Sort using exact integer arithmetic (avoid CAST AS REAL precision loss)
    all_pos_rows.sort(key=lambda r: int(r[2]), reverse=True)

    sample_observed_slices = []
    seen_addresses = set()
    for addr, tok, delta, g_in, g_out, s_amt, s_tx in all_pos_rows:
        if addr in seen_addresses:
            continue
        seen_addresses.add(addr)
        sample_observed_slices.append({
            "slice_index": len(sample_observed_slices) + 1,
            "address": addr,
            "token": tok,
            "net_inbound_raw": delta,
            "gross_inbound_raw": g_in,
            "gross_outbound_raw": g_out,
            "largest_inbound_tx": s_tx,
            "mechanism_classification": classify_address(chain_key, addr, tok),
            "cross_token_comparability": "UNKNOWN (Raw uint only; cross-token decimals and pricing unnormalized; accounting deferred to Luna medium)",
            "flow_vs_profit_caveat": "Observed ERC-20 transfer flow in partial sample only; does not infer PnL or net trading profit (omits entry costs, native gas, and off-path liabilities)"
        })
        if len(sample_observed_slices) >= 20:
            break

    summary = {
        "chain": chain_key,
        "chain_id": CHAINS_CONFIG[chain_key]["chain_id"],
        "network_identity": CHAINS_CONFIG[chain_key]["network_identity"],
        "window": window,
        "coverage": coverage,
        "total_rpc_logs_analyzed": total_logs_analyzed,
        "standard_erc20_transfer_logs": standard_erc20_logs,
        "erc721_excluded_logs": erc721_excluded_logs,
        "burn_events_mapped": burn_logs_count,
        "distinct_tokens_observed": cur.execute("SELECT COUNT(DISTINCT token) FROM asset_net").fetchone()[0],
        "distinct_addresses_observed": cur.execute("SELECT COUNT(DISTINCT address) FROM asset_net").fetchone()[0],
        "sample_observed_inbound_slices": sample_observed_slices,
        "ranking_status": "PARTIAL_SAMPLE_ONLY: Strictly not a global Top 20 ranking. Coverage is incomplete (full_window_complete=False). Cross-token raw uint amounts are unnormalized. Comprehensive valuation & PnL accounting is deferred to Luna medium.",
        "erc20_identity_status": "STANDARD_SHAPE_ONLY: 3 topics + 32-byte data confirms standard Transfer event shape; does NOT guarantee compliant ERC-20 token implementation identity.",
        "valuation_policy": "NO_UNSUPPORTED_VALUATION: Raw token units preserved without arbitrary or unsynchronized USD price multiplier.",
        "native_gas_flows": "UNKNOWN: Native/internal L1 gas fee transfers not tracked by ERC-20 Transfer topic.",
        "rebase_internal_flows": "UNKNOWN: Non-Transfer rebasing and internal balance state changes not reflected in log receipts.",
        "cheapest_followup": f"Run bounded collect-gaps across remaining gaps or fetch transaction receipts/traces for bytecode and state verification."
    }

    (out_dir / "analysis.json").write_text(json.dumps(summary, indent=2) + "\n")
    db.close()
    return summary


def classify_address(chain_key: str, address: str, token: str) -> Dict[str, Any]:
    """Classify address mechanism strictly based on verified on-chain evidence."""
    return {
        "category": "UNKNOWN",
        "sub_type": "UNKNOWN",
        "previously_researched": False,
        "details": "UNKNOWN: Unverified on-chain mechanism; bytecode trace and contract verification required before any AMM/vault classification."
    }


def main():
    parser = argparse.ArgumentParser(description="G-009 Multichain Transfer Census")
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_freeze = subparsers.add_parser("freeze")
    p_freeze.add_argument("--chain", required=True, choices=["hyperevm", "sonic", "monad"])
    p_freeze.add_argument("--out-dir", default=None)

    p_collect = subparsers.add_parser("collect")
    p_collect.add_argument("--chain", required=True, choices=["hyperevm", "sonic", "monad"])
    p_collect.add_argument("--run-dir", default=None)
    p_collect.add_argument("--slices", type=int, default=5, help="Number of contiguous sample slices")
    p_collect.add_argument("--span", type=int, default=None, help="Block span per slice")

    p_gaps = subparsers.add_parser("gaps")
    p_gaps.add_argument("--chain", required=True, choices=["hyperevm", "sonic", "monad"])
    p_gaps.add_argument("--run-dir", default=None)

    p_collect_gaps = subparsers.add_parser("collect-gaps")
    p_collect_gaps.add_argument("--chain", required=True, choices=["hyperevm", "sonic", "monad"])
    p_collect_gaps.add_argument("--run-dir", default=None)
    p_collect_gaps.add_argument("--max-batches", type=int, default=5, help="Maximum number of gap batches to collect")
    p_collect_gaps.add_argument("--batch-span", type=int, default=None, help="Block span per batch")

    p_analyze = subparsers.add_parser("analyze")
    p_analyze.add_argument("--chain", required=True, choices=["hyperevm", "sonic", "monad"])
    p_analyze.add_argument("--run-dir", default=None)
    p_analyze.add_argument("--out-dir", default=None)

    p_run = subparsers.add_parser("run-chain")
    p_run.add_argument("--chain", required=True, choices=["hyperevm", "sonic", "monad"])
    p_run.add_argument("--slices", type=int, default=5)
    p_run.add_argument("--span", type=int, default=None)

    args = parser.parse_args()
    pacer = SharedEndpointPacer()

    if args.command == "freeze":
        chain_dir = Path(args.out_dir or f"{DEFAULT_DATA_DIR}/{args.chain}")
        chain_dir.mkdir(parents=True, exist_ok=True)
        client = MultichainRpcClient(args.chain, pacer)
        w, d = freeze_3day_window(args.chain, client, chain_dir)
        print(f"Frozen window for {args.chain}: blocks {w['start_block']} -> {w['head_block']} ({w['block_span']} blocks)")

    elif args.command == "collect":
        chain_dir = Path(args.run_dir or f"{DEFAULT_DATA_DIR}/{args.chain}")
        client = MultichainRpcClient(args.chain, pacer)
        window = json.loads((chain_dir / "window.json").read_text())
        span = args.span or CHAINS_CONFIG[args.chain]["default_span"]
        head_block = int(window["head_block"])
        start_block = int(window["start_block"])
        
        slices = []
        step = (head_block - start_block) // max(args.slices, 1)
        for i in range(args.slices):
            s_lo = start_block + i * step
            s_hi = min(s_lo + span - 1, head_block)
            slices.append((s_lo, s_hi))
        
        records = collect_slices(args.chain, client, chain_dir, slices)
        print(f"Collected {len(records)} log slices for {args.chain}")

    elif args.command == "gaps":
        chain_dir = Path(args.run_dir or f"{DEFAULT_DATA_DIR}/{args.chain}")
        gaps = get_uncovered_gaps(chain_dir)
        total_gap_blocks = sum(hi - lo + 1 for lo, hi in gaps)
        print(f"[{args.chain}] Uncovered gaps: {len(gaps)} segments, {total_gap_blocks} blocks remaining.")
        for lo, hi in gaps[:5]:
            print(f"  gap: [{lo}, {hi}] ({hi - lo + 1} blocks)")
        if len(gaps) > 5:
            print(f"  ... and {len(gaps) - 5} more segments")

    elif args.command == "collect-gaps":
        chain_dir = Path(args.run_dir or f"{DEFAULT_DATA_DIR}/{args.chain}")
        client = MultichainRpcClient(args.chain, pacer)
        records = collect_gap_batches(args.chain, client, chain_dir, max_batches=args.max_batches, batch_span=args.batch_span)
        print(f"[{args.chain}] Collected {len(records)} gap batch slices.")

    elif args.command == "analyze":
        chain_dir = Path(args.run_dir or f"{DEFAULT_DATA_DIR}/{args.chain}")
        out_dir = Path(args.out_dir or str(chain_dir / "analysis"))
        res = analyze_chain_run(args.chain, chain_dir, out_dir)
        print(f"Analysis complete for {args.chain}: {res['standard_erc20_transfer_logs']} standard transfers analyzed across {res['coverage']['covered_blocks']} covered blocks (full_window_complete={res['coverage']['full_window_complete']}).")

    elif args.command == "run-chain":
        chain_dir = Path(f"{DEFAULT_DATA_DIR}/{args.chain}")
        chain_dir.mkdir(parents=True, exist_ok=True)
        client = MultichainRpcClient(args.chain, pacer)
        print(f"[{args.chain}] 1. Freezing 3-day window and actual midnight headers...")
        w, d = freeze_3day_window(args.chain, client, chain_dir)
        
        span = args.span or CHAINS_CONFIG[args.chain]["default_span"]
        head_block = int(w["head_block"])
        start_block = int(w["start_block"])
        step = (head_block - start_block) // max(args.slices, 1)
        slices = []
        for i in range(args.slices):
            s_lo = start_block + i * step
            s_hi = min(s_lo + span - 1, head_block)
            slices.append((s_lo, s_hi))
        slices.append((max(start_block, head_block - span + 1), head_block))

        print(f"[{args.chain}] 2. Collecting {len(slices)} sample slices of ERC-20 Transfer logs...")
        records = collect_slices(args.chain, client, chain_dir, slices)

        print(f"[{args.chain}] 3. Running stream analysis and sample observed flow extraction...")
        out_dir = chain_dir / "analysis"
        res = analyze_chain_run(args.chain, chain_dir, out_dir)
        print(f"[{args.chain}] Done: {res['standard_erc20_transfer_logs']} ERC-20 transfers analyzed (full_window_complete={res['coverage']['full_window_complete']}).")


if __name__ == "__main__":
    main()
