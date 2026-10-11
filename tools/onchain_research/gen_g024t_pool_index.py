#!/usr/bin/env python3
"""G024T: Build reusable pool candidate & raw swap event index across accepted chains.

Supported chains: Ronin, Kaia, XDC, Fraxtal.
Offline only, no RPC/external network. Strict topic + shape validation for V2 / V3 Swap.
Outputs pools/events JSON & CSV, provenance mapping, and summary logs.
"""

from __future__ import annotations

import argparse
import csv
import datetime
import glob
import hashlib
import json
import os
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

# Pure-Python keccak256
_RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
_ROT = [
    [0, 36, 3, 41, 18],
    [1, 44, 10, 45, 2],
    [62, 6, 43, 15, 61],
    [28, 55, 25, 21, 56],
    [27, 20, 39, 8, 14],
]
_M = (1 << 64) - 1


def _rol(x: int, n: int) -> int:
    n %= 64
    return ((x << n) | (x >> (64 - n))) & _M if n else x


def _keccak_f(a: List[List[int]]) -> List[List[int]]:
    for rnd in range(24):
        c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
        a = [[a[x][y] ^ d[x] for y in range(5)] for x in range(5)]
        b = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                b[y][(2 * x + 3 * y) % 5] = _rol(a[x][y], _ROT[x][y])
        a = [[b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
        a[0][0] ^= _RC[rnd]
    return a


def keccak256(data: bytes) -> bytes:
    rate = 136
    msg = bytearray(data)
    msg.append(0x01)
    while len(msg) % rate:
        msg.append(0x00)
    msg[-1] |= 0x80
    state = [[0] * 5 for _ in range(5)]
    for off in range(0, len(msg), rate):
        block = msg[off:off + rate]
        for i in range(rate // 8):
            lane = int.from_bytes(block[i * 8:(i + 1) * 8], "little")
            x, y = i % 5, i // 5
            state[x][y] ^= lane
        state = _keccak_f(state)
    out = b""
    for i in range(4):
        x, y = i % 5, i // 5
        out += state[x][y].to_bytes(8, "little")
    return out[:32]


def compute_keccak_hex(text: str) -> str:
    return "0x" + keccak256(text.encode("utf-8")).hex()


# Runtime verified topic0 signatures
TOPIC_V2_SWAP = compute_keccak_hex("Swap(address,uint256,uint256,uint256,uint256,address)")
TOPIC_V3_SWAP = compute_keccak_hex("Swap(address,address,int256,int256,uint160,uint128,int24)")
TOPIC_TRANSFER = compute_keccak_hex("Transfer(address,address,uint256)")

DEFAULT_DATA_ROOT = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen"
DEFAULT_OUTPUT_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024t"

CHAIN_CONFIGS = [
    {
        "chain": "ronin",
        "tx_path": "g024l/ronin/transactions.jsonl",
        "raw_dir": "g024l/ronin/raw",
    },
    {
        "chain": "kaia",
        "tx_path": "g024l/kaia/transactions.jsonl",
        "raw_dir": "g024l/kaia/raw",
    },
    {
        "chain": "xdc",
        "tx_path": "g024o/xdc/transactions.jsonl",
        "raw_dir": "g024o/xdc/raw",
    },
    {
        "chain": "fraxtal",
        "tx_path": "g024k/fraxtal/transactions.jsonl",
        "raw_dir": "g024k/fraxtal/raw",
    },
]


def to_int(val: Any) -> Optional[int]:
    if val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        val_str = val.strip()
        if val_str.startswith("0x") or val_str.startswith("0X"):
            return int(val_str, 16)
        return int(val_str)
    return None


def to_signed_256(h: str) -> int:
    val = int(h, 16)
    return val if val < (1 << 255) else val - (1 << 256)


def to_signed_24(h: str) -> int:
    val = int(h, 16)
    return val if val < (1 << 23) else val - (1 << 24)


def classify_log_shape(topics: List[str], data_hex: str) -> str:
    """Classify log as V2, V3, or UNKNOWN based on topic0 and payload shape."""
    if not topics:
        return "UNKNOWN"
    t0 = topics[0].lower()
    raw_data = data_hex[2:] if data_hex.startswith("0x") or data_hex.startswith("0X") else data_hex
    byte_len = len(raw_data) // 2

    if t0 == TOPIC_V2_SWAP:
        # UniswapV2 Swap: 3 topics (Swap, sender, to), 128 bytes data (4 uint256)
        if len(topics) == 3 and byte_len == 128:
            return "V2"
        return "UNKNOWN"
    elif t0 == TOPIC_V3_SWAP:
        # UniswapV3 Swap: 3 topics (Swap, sender, recipient), 160 bytes data (2 int256, uint160, uint128, int24)
        if len(topics) == 3 and byte_len == 160:
            return "V3"
        return "UNKNOWN"
    return "UNKNOWN"


def parse_v2_amounts(data_hex: str) -> Dict[str, Any]:
    raw = data_hex[2:] if data_hex.startswith("0x") or data_hex.startswith("0X") else data_hex
    if len(raw) != 256:
        return {"error": "invalid_v2_len"}
    a0_in = int(raw[0:64], 16)
    a1_in = int(raw[64:128], 16)
    a0_out = int(raw[128:192], 16)
    a1_out = int(raw[192:256], 16)
    return {
        "amount0_in": str(a0_in),
        "amount1_in": str(a1_in),
        "amount0_out": str(a0_out),
        "amount1_out": str(a1_out),
    }


def parse_v3_amounts(data_hex: str) -> Dict[str, Any]:
    raw = data_hex[2:] if data_hex.startswith("0x") or data_hex.startswith("0X") else data_hex
    if len(raw) != 320:
        return {"error": "invalid_v3_len"}
    a0 = to_signed_256(raw[0:64])
    a1 = to_signed_256(raw[64:128])
    sqrtPriceX96 = int(raw[128:192], 16)
    liquidity = int(raw[192:256], 16)
    tick = to_signed_24(raw[256:320])
    return {
        "amount0": str(a0),
        "amount1": str(a1),
        "sqrtPriceX96": str(sqrtPriceX96),
        "liquidity": str(liquidity),
        "tick": tick,
    }


def build_receipt_raw_map(raw_dir: str) -> Dict[str, Tuple[str, str, Dict[str, Any]]]:
    """Scans .body files in raw_dir and indexes receipt by lower txHash -> (abs_path, sha256, res_dict)."""
    mapping: Dict[str, Tuple[str, str, Dict[str, Any]]] = {}
    if not os.path.exists(raw_dir):
        return mapping

    body_files = sorted(glob.glob(os.path.join(raw_dir, "*.body")))
    for rf in body_files:
        with open(rf, "rb") as f:
            content = f.read()
        body_sha = hashlib.sha256(content).hexdigest()
        try:
            parsed = json.loads(content.decode("utf-8"))
            res = parsed.get("result")
            if isinstance(res, dict) and "transactionHash" in res and "logs" in res:
                tx_h = res["transactionHash"].lower()
                mapping[tx_h] = (os.path.abspath(rf), body_sha, res)
        except Exception:
            continue
    return mapping


def process_chain(
    chain: str,
    tx_path: str,
    raw_dir: str,
    require_provenance: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[Tuple[str, str], Dict[str, Any]], Dict[str, Any]]:
    """Process a single chain dataset.
    Returns:
        (events, pool_candidates, chain_stats)
    """
    if not os.path.exists(tx_path):
        raise FileNotFoundError(f"transactions.jsonl not found at {tx_path}")

    with open(tx_path, "rb") as f:
        tx_file_sha = hashlib.sha256(f.read()).hexdigest()

    raw_receipt_map = build_receipt_raw_map(raw_dir)

    events: List[Dict[str, Any]] = []
    pool_candidates: Dict[Tuple[str, str], Dict[str, Any]] = {}
    seen_log_keys: Set[Tuple[str, str, int]] = set()

    total_tx_count = 0
    total_logs_count = 0
    matched_receipt_raw_count = 0

    with open(tx_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            total_tx_count += 1
            item = json.loads(line)
            tx_obj = item.get("tx", {})
            rcpt_obj = item.get("receipt", {})
            tx_h = (rcpt_obj.get("transactionHash") or tx_obj.get("hash") or "").lower()

            raw_info = raw_receipt_map.get(tx_h)
            if raw_info:
                matched_receipt_raw_count += 1
                source_receipt_path, source_body_sha, raw_rcpt = raw_info
            else:
                if require_provenance:
                    raise ValueError(f"Tx {tx_h} in {chain} missing raw receipt body provenance")
                source_receipt_path = "UNKNOWN"
                source_body_sha = "UNKNOWN"
                raw_rcpt = rcpt_obj

            # Receipts logs verification: logs in transactions.jsonl must match raw logs length
            rcpt_logs = rcpt_obj.get("logs", [])
            if raw_info:
                raw_logs = raw_rcpt.get("logs", [])
                if len(rcpt_logs) != len(raw_logs):
                    raise ValueError(
                        f"Logs length mismatch for tx {tx_h}: jsonl has {len(rcpt_logs)}, raw has {len(raw_logs)}"
                    )

            if raw_info and rcpt_logs != raw_rcpt.get("logs", []):
                raise ValueError(f"Logs content mismatch for tx {tx_h}")

            # Determine asof timestamp for this tx/block
            ts_val = tx_obj.get("blockTimestamp") or rcpt_obj.get("blockTimestamp")
            asof_utc = "UNKNOWN"
            if ts_val is not None:
                ts_int = to_int(ts_val)
                if ts_int is not None:
                    asof_utc = datetime.datetime.fromtimestamp(ts_int, datetime.timezone.utc).isoformat()

            bnum_int = to_int(rcpt_obj.get("blockNumber") or tx_obj.get("blockNumber"))
            tx_idx_int = to_int(rcpt_obj.get("transactionIndex") or tx_obj.get("transactionIndex"))

            # Process logs
            for log in rcpt_logs:
                total_logs_count += 1
                log_idx_int = to_int(log.get("logIndex"))
                if log_idx_int is None:
                    log_idx_int = -1

                dedup_key = (chain, tx_h, log_idx_int)
                if dedup_key in seen_log_keys:
                    continue
                seen_log_keys.add(dedup_key)

                topics = log.get("topics", [])
                t0 = topics[0].lower() if topics else ""
                data_hex = log.get("data", "0x")
                shape = classify_log_shape(topics, data_hex)

                pool_addr = log.get("address", "").lower()

                # If it's a Swap event (V2 or V3 shape verified)
                if shape in ("V2", "V3"):
                    parsed_amounts = parse_v2_amounts(data_hex) if shape == "V2" else parse_v3_amounts(data_hex)
                    evt = {
                        "chain": chain,
                        "txHash": tx_h,
                        "blockNumber": bnum_int,
                        "txIndex": tx_idx_int,
                        "logIndex": log_idx_int,
                        "address": pool_addr,
                        "topic0": t0,
                        "topics": topics,
                        "data": data_hex,
                        "event_type": shape,
                        "parsed_amounts": parsed_amounts,
                        "source_receipt_path": source_receipt_path,
                        "source_bodySHA": source_body_sha,
                        "asof_utc": asof_utc,
                    }
                    events.append(evt)

                    # Update pool candidates
                    pool_key = (chain, pool_addr)
                    if pool_key not in pool_candidates:
                        pool_candidates[pool_key] = {
                            "chain": chain,
                            "address": pool_addr,
                            "pool_type": shape,
                            "log_count": 0,
                            "tx_count": 0,
                            "tx_hashes": set(),
                            "first_block": bnum_int,
                            "last_block": bnum_int,
                            "first_asof_utc": asof_utc,
                            "last_asof_utc": asof_utc,
                            # Explicit unknowns
                            "token0": "UNKNOWN",
                            "token1": "UNKNOWN",
                            "decimals": "UNKNOWN",
                            "fee": "UNKNOWN",
                            "pool_reserves": "UNKNOWN",
                            "state": "UNKNOWN",
                            "balance": "UNKNOWN",
                            "current_liquidity": "UNKNOWN",
                        }
                    p_entry = pool_candidates[pool_key]
                    p_entry["log_count"] += 1
                    p_entry["tx_hashes"].add(tx_h)
                    p_entry["tx_count"] = len(p_entry["tx_hashes"])
                    if bnum_int is not None:
                        if p_entry["first_block"] is None or bnum_int < p_entry["first_block"]:
                            p_entry["first_block"] = bnum_int
                            if asof_utc != "UNKNOWN":
                                p_entry["first_asof_utc"] = asof_utc
                        if p_entry["last_block"] is None or bnum_int > p_entry["last_block"]:
                            p_entry["last_block"] = bnum_int
                            if asof_utc != "UNKNOWN":
                                p_entry["last_asof_utc"] = asof_utc

    chain_stats = {
        "chain": chain,
        "tx_file_path": os.path.abspath(tx_path),
        "tx_file_sha256": tx_file_sha,
        "total_tx": total_tx_count,
        "total_logs": total_logs_count,
        "matched_receipt_raw": matched_receipt_raw_count,
        "swap_events": len(events),
        "unique_pools": len(pool_candidates),
        "v2_pools": sum(1 for p in pool_candidates.values() if p["pool_type"] == "V2"),
        "v3_pools": sum(1 for p in pool_candidates.values() if p["pool_type"] == "V3"),
    }
    return events, pool_candidates, chain_stats


def run_pipeline(
    data_root: str = DEFAULT_DATA_ROOT,
    output_dir: str = DEFAULT_OUTPUT_DIR,
) -> Dict[str, Any]:
    """Execute pipeline for all 4 chains and export artifacts."""
    os.makedirs(output_dir, exist_ok=True)

    all_events: List[Dict[str, Any]] = []
    all_pools: List[Dict[str, Any]] = []
    chains_summary: List[Dict[str, Any]] = []
    manifest: List[Dict[str, Any]] = []

    for cfg in CHAIN_CONFIGS:
        chain = cfg["chain"]
        tx_path = os.path.join(data_root, cfg["tx_path"])
        raw_dir = os.path.join(data_root, cfg["raw_dir"])

        events, pools_dict, stats = process_chain(chain, tx_path, raw_dir, require_provenance=True)
        all_events.extend(events)

        # Convert set of tx_hashes to sorted list for JSON serialization
        for p in pools_dict.values():
            p_serializable = dict(p)
            p_serializable["tx_hashes"] = sorted(list(p_serializable["tx_hashes"]))
            all_pools.append(p_serializable)

        chains_summary.append(stats)

    # Sort events by chain, blockNumber, txIndex, logIndex
    all_events.sort(key=lambda x: (x["chain"], x["blockNumber"] or 0, x["txIndex"] or 0, x["logIndex"] or 0))
    # Sort pools by chain, address
    all_pools.sort(key=lambda x: (x["chain"], x["address"]))

    # Write events.json
    events_json_path = os.path.join(output_dir, "events.json")
    with open(events_json_path, "w", encoding="utf-8") as f:
        json.dump(all_events, f, indent=2)

    # Write events.csv
    events_csv_path = os.path.join(output_dir, "events.csv")
    with open(events_csv_path, "w", newline="", encoding="utf-8") as f:
        fieldnames = [
            "chain",
            "txHash",
            "blockNumber",
            "txIndex",
            "logIndex",
            "address",
            "topic0",
            "event_type",
            "parsed_amounts",
            "source_receipt_path",
            "source_bodySHA",
            "asof_utc",
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for e in all_events:
            row = dict(e)
            row["parsed_amounts"] = json.dumps(e["parsed_amounts"], separators=(",", ":"))
            writer.writerow(row)

    # Write pools.json
    pools_json_path = os.path.join(output_dir, "pools.json")
    with open(pools_json_path, "w", encoding="utf-8") as f:
        json.dump(all_pools, f, indent=2)

    # Write pools.csv
    pools_csv_path = os.path.join(output_dir, "pools.csv")
    with open(pools_csv_path, "w", newline="", encoding="utf-8") as f:
        fieldnames = [
            "chain",
            "address",
            "pool_type",
            "log_count",
            "tx_count",
            "first_block",
            "last_block",
            "first_asof_utc",
            "last_asof_utc",
            "token0",
            "token1",
            "decimals",
            "fee",
            "pool_reserves",
            "state",
            "balance",
            "current_liquidity",
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for p in all_pools:
            writer.writerow(p)

    # Build provenance & sourceSHA manifest
    def get_file_sha256(path: str) -> str:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    manifest_data = {
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "input_sources": chains_summary,
        "output_artifacts": {
            "events_json": {
                "path": events_json_path,
                "sha256": get_file_sha256(events_json_path),
                "count": len(all_events),
            },
            "events_csv": {
                "path": events_csv_path,
                "sha256": get_file_sha256(events_csv_path),
                "count": len(all_events),
            },
            "pools_json": {
                "path": pools_json_path,
                "sha256": get_file_sha256(pools_json_path),
                "count": len(all_pools),
            },
            "pools_csv": {
                "path": pools_csv_path,
                "sha256": get_file_sha256(pools_csv_path),
                "count": len(all_pools),
            },
        },
        "totals": {
            "total_chains": len(chains_summary),
            "total_tx": sum(c["total_tx"] for c in chains_summary),
            "total_logs": sum(c["total_logs"] for c in chains_summary),
            "total_events": len(all_events),
            "total_pools": len(all_pools),
        },
    }

    manifest_path = os.path.join(output_dir, "provenance_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest_data, f, indent=2)

    return manifest_data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="G024T Pool & Event Indexer")
    parser.add_argument("--data-root", default=DEFAULT_DATA_ROOT, help="Base path to gen data")
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR, help="Output directory")
    args = parser.parse_args()

    result = run_pipeline(data_root=args.data_root, output_dir=args.output_dir)
    print(json.dumps(result, indent=2))
