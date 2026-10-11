#!/usr/bin/env python3
"""G024V: Build comprehensive topic0 raw inventory & event catalog across accepted chains.

Supported chains: Ronin, Kaia, XDC, Fraxtal.
Offline only, zero network/RPC. Strict runtime topic0 keccak256 calculation + shape validation.
Indexes all 2922 receipt logs across 113 transactions, deduplicates by (chain, txHash, logIndex),
and classifies known event families (Swap V2/V3, Transfer, Approval, Sync, WETH Deposit/Withdrawal)
vs unknown topic0 events. Bounded scanning of checked-in local ABIs.
Outputs topic_inventory JSON/CSV, events JSON/CSV, provenance manifest, and stdout logs.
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
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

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


DEFAULT_DATA_ROOT = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen"
DEFAULT_OUTPUT_DIR = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024v"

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


def get_standard_event_specs() -> Dict[str, Dict[str, Any]]:
    """Define standard event specifications with runtime computed keccak256 topic0 and strict shape validator."""
    specs = {
        compute_keccak_hex("Swap(address,uint256,uint256,uint256,uint256,address)"): {
            "family": "Swap",
            "variant": "V2",
            "signature": "Swap(address,uint256,uint256,uint256,uint256,address)",
            "expected_shape": "topics=3, data=128 bytes",
            "validator": lambda topics, b_len: len(topics) == 3 and b_len == 128,
        },
        compute_keccak_hex("Swap(address,address,int256,int256,uint160,uint128,int24)"): {
            "family": "Swap",
            "variant": "V3",
            "signature": "Swap(address,address,int256,int256,uint160,uint128,int24)",
            "expected_shape": "topics=3, data=160 bytes",
            "validator": lambda topics, b_len: len(topics) == 3 and b_len == 160,
        },
        compute_keccak_hex("Transfer(address,address,uint256)"): {
            "family": "Transfer",
            "variant": "ERC20_or_ERC721",
            "signature": "Transfer(address,address,uint256)",
            "expected_shape": "ERC-20 (topics=3, data=32 bytes) or ERC-721 (topics=4, data=0 bytes)",
            "validator": lambda topics, b_len: (len(topics) == 3 and b_len == 32) or (len(topics) == 4 and b_len == 0),
        },
        compute_keccak_hex("Approval(address,address,uint256)"): {
            "family": "Approval",
            "variant": "ERC20",
            "signature": "Approval(address,address,uint256)",
            "expected_shape": "topics=3, data=32 bytes",
            "validator": lambda topics, b_len: len(topics) == 3 and b_len == 32,
        },
        compute_keccak_hex("Sync(uint112,uint112)"): {
            "family": "Sync",
            "variant": "V2",
            "signature": "Sync(uint112,uint112)",
            "expected_shape": "topics=1, data=64 bytes",
            "validator": lambda topics, b_len: len(topics) == 1 and b_len == 64,
        },
        compute_keccak_hex("Deposit(address,uint256)"): {
            "family": "Deposit",
            "variant": "WETH",
            "signature": "Deposit(address,uint256)",
            "expected_shape": "topics=2, data=32 bytes",
            "validator": lambda topics, b_len: len(topics) == 2 and b_len == 32,
        },
        compute_keccak_hex("Withdrawal(address,uint256)"): {
            "family": "Withdrawal",
            "variant": "WETH",
            "signature": "Withdrawal(address,uint256)",
            "expected_shape": "topics=2, data=32 bytes",
            "validator": lambda topics, b_len: len(topics) == 2 and b_len == 32,
        },
    }
    return specs


def format_abi_param_type(inp: Dict[str, Any]) -> str:
    """Format ABI parameter type canonical string, correctly supporting tuples and nested arrays."""
    t = inp.get("type", "")
    if t.startswith("tuple"):
        components = inp.get("components", [])
        sub = "(" + ",".join(format_abi_param_type(c) for c in components) + ")"
        suffix = t[5:]  # captures '[]' or '[N]' etc.
        return sub + suffix
    return t


def scan_local_abis(workspace_root: str, max_files: int = 200) -> Dict[str, Dict[str, Any]]:
    """Bounded scan of checked-in *.json files in the workspace to extract canonical event signatures."""
    local_abi_specs: Dict[str, Dict[str, Any]] = {}
    scanned_count = 0
    excluded_dirs = {".git", "node_modules", "target", ".venv", "tmp", "scratch"}

    candidate_files = []
    for root, dirs, files in os.walk(workspace_root):
        dirs[:] = [d for d in dirs if d not in excluded_dirs]
        for f in files:
            if f.endswith(".json") and ("abi" in f.lower() or "abi" in root.lower() or root.endswith("/build")):
                candidate_files.append(os.path.join(root, f))

    candidate_files = sorted(candidate_files)
    for p in candidate_files:
        if scanned_count >= max_files:
            break
        scanned_count += 1
        try:
            with open(p, "rb") as fb:
                content = fb.read()
            file_sha256 = hashlib.sha256(content).hexdigest()
            parsed = json.loads(content.decode("utf-8"))
            abi_list = parsed.get("abi", parsed) if isinstance(parsed, dict) else parsed
            if not isinstance(abi_list, list):
                continue
            for item in abi_list:
                if isinstance(item, dict) and item.get("type") == "event":
                    name = item.get("name")
                    if not name:
                        continue
                    inputs = item.get("inputs", [])
                    param_types = [format_abi_param_type(inp) for inp in inputs]
                    canonical_sig = f"{name}({','.join(param_types)})"
                    t0 = compute_keccak_hex(canonical_sig)
                    if t0 not in local_abi_specs:
                        local_abi_specs[t0] = {
                            "family": name,
                            "signature": canonical_sig,
                            "source_type": "LOCAL_ABI",
                            "file_path": os.path.abspath(p),
                            "file_sha256": file_sha256,
                            "inputs": inputs,
                        }
        except Exception:
            continue

    return local_abi_specs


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


def classify_log_entry(
    topics: List[str],
    data_hex: str,
    standard_specs: Dict[str, Dict[str, Any]],
    local_abi_specs: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """Classify a single log entry against standard specs and local ABIs with strict shape verification."""
    raw_data = data_hex[2:] if (data_hex.startswith("0x") or data_hex.startswith("0X")) else data_hex
    byte_len = len(raw_data) // 2

    # Anonymous log (0 topics)
    if not topics:
        return {
            "topic0": "UNKNOWN_ANONYMOUS",
            "event_family": "UNKNOWN",
            "canonical_signature": "UNKNOWN",
            "shape_status": "ANONYMOUS",
            "signature_source": "UNKNOWN",
            "abi_source_path": "UNKNOWN",
            "abi_source_sha256": "UNKNOWN",
            "shape_details": "0_topics_anonymous",
        }

    t0 = topics[0].lower()

    # Check standard specs
    if t0 in standard_specs:
        spec = standard_specs[t0]
        if spec["validator"](topics, byte_len):
            return {
                "topic0": t0,
                "event_family": spec["family"],
                "canonical_signature": spec["signature"],
                "shape_status": "VALID_SHAPE",
                "signature_source": "STANDARD_SPEC",
                "abi_source_path": "UNKNOWN",
                "abi_source_sha256": "UNKNOWN",
                "shape_details": f"valid_{spec['variant']}",
            }
        else:
            return {
                "topic0": t0,
                "event_family": "UNKNOWN",
                "canonical_signature": "UNKNOWN",
                "shape_status": "SHAPE_MISMATCH",
                "signature_source": "UNKNOWN",
                "abi_source_path": "UNKNOWN",
                "abi_source_sha256": "UNKNOWN",
                "shape_details": f"shape_mismatch: expected {spec['expected_shape']}, got topics={len(topics)}, data={byte_len} bytes",
            }

    # Check local ABI specs
    if t0 in local_abi_specs:
        labi = local_abi_specs[t0]
        return {
            "topic0": t0,
            "event_family": labi["family"],
            "canonical_signature": labi["signature"],
            "shape_status": "VALID_SHAPE",
            "signature_source": "LOCAL_ABI",
            "abi_source_path": labi["file_path"],
            "abi_source_sha256": labi["file_sha256"],
            "shape_details": "matched_local_abi",
        }

    # Unknown topic
    return {
        "topic0": t0,
        "event_family": "UNKNOWN",
        "canonical_signature": "UNKNOWN",
        "shape_status": "UNKNOWN_TOPIC",
        "signature_source": "UNKNOWN",
        "abi_source_path": "UNKNOWN",
        "abi_source_sha256": "UNKNOWN",
        "shape_details": "unrecognized_topic0",
    }


def process_chain_inventory(
    chain: str,
    tx_path: str,
    raw_dir: str,
    standard_specs: Dict[str, Dict[str, Any]],
    local_abi_specs: Dict[str, Dict[str, Any]],
    require_provenance: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], int]:
    """Process a single chain dataset for G024V topic inventory.
    Returns:
        (events, chain_stats, duplicate_logs_count)
    """
    if not os.path.exists(tx_path):
        raise FileNotFoundError(f"transactions.jsonl not found at {tx_path}")

    with open(tx_path, "rb") as f:
        tx_file_sha = hashlib.sha256(f.read()).hexdigest()

    raw_receipt_map = build_receipt_raw_map(raw_dir)

    events: List[Dict[str, Any]] = []
    seen_log_keys: Set[Tuple[str, str, int]] = set()

    total_tx_count = 0
    total_logs_count = 0
    duplicate_logs_count = 0
    matched_receipt_raw_count = 0

    valid_shape_count = 0
    shape_mismatch_count = 0
    unknown_topic_count = 0
    anonymous_count = 0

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

            rcpt_logs = rcpt_obj.get("logs", [])
            if raw_info:
                raw_logs = raw_rcpt.get("logs", [])
                if len(rcpt_logs) != len(raw_logs):
                    raise ValueError(
                        f"Logs length mismatch for tx {tx_h}: jsonl has {len(rcpt_logs)}, raw has {len(raw_logs)}"
                    )
                if rcpt_logs != raw_logs:
                    raise ValueError(f"Logs content mismatch for tx {tx_h}")

            ts_val = tx_obj.get("blockTimestamp") or rcpt_obj.get("blockTimestamp")
            asof_utc = "UNKNOWN"
            if ts_val is not None:
                ts_int = to_int(ts_val)
                if ts_int is not None:
                    asof_utc = datetime.datetime.fromtimestamp(ts_int, datetime.timezone.utc).isoformat()

            bnum_int = to_int(rcpt_obj.get("blockNumber") or tx_obj.get("blockNumber"))
            tx_idx_int = to_int(rcpt_obj.get("transactionIndex") or tx_obj.get("transactionIndex"))

            for log in rcpt_logs:
                total_logs_count += 1
                log_idx_int = to_int(log.get("logIndex"))
                if log_idx_int is None:
                    log_idx_int = -1

                dedup_key = (chain, tx_h, log_idx_int)
                if dedup_key in seen_log_keys:
                    duplicate_logs_count += 1
                    continue
                seen_log_keys.add(dedup_key)

                topics = log.get("topics", [])
                data_hex = log.get("data", "0x")
                emitter_addr = log.get("address", "").lower()

                classification = classify_log_entry(topics, data_hex, standard_specs, local_abi_specs)

                if classification["shape_status"] == "VALID_SHAPE":
                    valid_shape_count += 1
                elif classification["shape_status"] == "SHAPE_MISMATCH":
                    shape_mismatch_count += 1
                elif classification["shape_status"] == "ANONYMOUS":
                    anonymous_count += 1
                else:
                    unknown_topic_count += 1

                evt_entry = {
                    "chain": chain,
                    "txHash": tx_h,
                    "blockNumber": bnum_int,
                    "txIndex": tx_idx_int,
                    "logIndex": log_idx_int,
                    "address": emitter_addr,
                    "topic0": classification["topic0"],
                    "topics": topics,
                    "data": data_hex,
                    "event_family": classification["event_family"],
                    "canonical_signature": classification["canonical_signature"],
                    "shape_status": classification["shape_status"],
                    "signature_source": classification["signature_source"],
                    "abi_source_path": classification["abi_source_path"],
                    "abi_source_sha256": classification["abi_source_sha256"],
                    "shape_details": classification["shape_details"],
                    "source_receipt_path": source_receipt_path,
                    "source_body_sha": source_body_sha,
                    "asof_utc": asof_utc,
                }
                events.append(evt_entry)

    chain_stats = {
        "chain": chain,
        "tx_file_path": os.path.abspath(tx_path),
        "tx_file_sha256": tx_file_sha,
        "total_tx": total_tx_count,
        "total_logs": total_logs_count,
        "duplicate_logs": duplicate_logs_count,
        "deduplicated_logs": len(events),
        "matched_receipt_raw": matched_receipt_raw_count,
        "valid_shape_supported": valid_shape_count,
        "shape_mismatch": shape_mismatch_count,
        "unknown_topic": unknown_topic_count,
        "anonymous": anonymous_count,
        "total_unknown": shape_mismatch_count + unknown_topic_count + anonymous_count,
    }

    return events, chain_stats, duplicate_logs_count


def aggregate_topic_inventory(
    events: List[Dict[str, Any]],
    standard_specs: Dict[str, Dict[str, Any]],
    local_abi_specs: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Aggregate deduplicated events by topic0 into topic inventory entries."""
    grouped: Dict[str, Dict[str, Any]] = {}

    for evt in events:
        t0 = evt["topic0"]
        if t0 not in grouped:
            if t0 in standard_specs:
                fam = standard_specs[t0]["family"]
                sig = standard_specs[t0]["signature"]
                sig_src = "STANDARD_SPEC"
                abi_p = "UNKNOWN"
                abi_sha = "UNKNOWN"
            elif t0 in local_abi_specs:
                fam = local_abi_specs[t0]["family"]
                sig = local_abi_specs[t0]["signature"]
                sig_src = "LOCAL_ABI"
                abi_p = local_abi_specs[t0]["file_path"]
                abi_sha = local_abi_specs[t0]["file_sha256"]
            else:
                fam = "UNKNOWN"
                sig = "UNKNOWN"
                sig_src = "UNKNOWN"
                abi_p = "UNKNOWN"
                abi_sha = "UNKNOWN"

            grouped[t0] = {
                "topic0": t0,
                "event_family": fam,
                "canonical_signature": sig,
                "signature_source": sig_src,
                "abi_source_path": abi_p,
                "abi_source_sha256": abi_sha,
                "log_count": 0,
                "unique_txs": set(),
                "unique_chains": set(),
                "unique_emitters": set(),
                "shape_status_counts": {"VALID_SHAPE": 0, "SHAPE_MISMATCH": 0, "UNKNOWN_TOPIC": 0, "ANONYMOUS": 0},
                "sample_chain": evt["chain"],
                "sample_txHash": evt["txHash"],
                "sample_blockNumber": evt["blockNumber"],
                "sample_txIndex": evt["txIndex"],
                "sample_logIndex": evt["logIndex"],
                "sample_topics": evt["topics"],
                "sample_data": evt["data"],
                "sample_source_path": evt["source_receipt_path"],
                "sample_source_body_sha": evt["source_body_sha"],
            }

        entry = grouped[t0]
        entry["log_count"] += 1
        entry["unique_txs"].add(evt["txHash"])
        entry["unique_chains"].add(evt["chain"])
        if evt["address"]:
            entry["unique_emitters"].add(evt["address"])
        entry["shape_status_counts"][evt["shape_status"]] += 1

    inventory_list: List[Dict[str, Any]] = []
    for t0, data in sorted(grouped.items(), key=lambda x: -x[1]["log_count"]):
        status_counts = data["shape_status_counts"]
        if status_counts["VALID_SHAPE"] > 0 and status_counts["SHAPE_MISMATCH"] == 0:
            overall_shape_status = "VALID_SHAPE"
        elif status_counts["SHAPE_MISMATCH"] > 0 and status_counts["VALID_SHAPE"] == 0:
            overall_shape_status = "SHAPE_MISMATCH"
        elif status_counts["SHAPE_MISMATCH"] > 0 and status_counts["VALID_SHAPE"] > 0:
            overall_shape_status = "PARTIAL_SHAPE_MISMATCH"
        elif status_counts["ANONYMOUS"] > 0:
            overall_shape_status = "ANONYMOUS"
        else:
            overall_shape_status = "UNKNOWN_TOPIC"

        inv_item = {
            "topic0": t0,
            "event_family": data["event_family"],
            "canonical_signature": data["canonical_signature"],
            "shape_status": overall_shape_status,
            "signature_source": data["signature_source"],
            "abi_source_path": data["abi_source_path"],
            "abi_source_sha256": data["abi_source_sha256"],
            "log_count": data["log_count"],
            "unique_tx_count": len(data["unique_txs"]),
            "unique_chains": sorted(list(data["unique_chains"])),
            "chains_count": len(data["unique_chains"]),
            "emitter_count": len(data["unique_emitters"]),
            "emitter_sample": sorted(list(data["unique_emitters"]))[:5],
            "sample_chain": data["sample_chain"],
            "sample_txHash": data["sample_txHash"],
            "sample_blockNumber": data["sample_blockNumber"],
            "sample_txIndex": data["sample_txIndex"],
            "sample_logIndex": data["sample_logIndex"],
            "sample_topics": data["sample_topics"],
            "sample_data": data["sample_data"],
            "sample_source_path": data["sample_source_path"],
            "sample_source_body_sha": data["sample_source_body_sha"],
        }
        inventory_list.append(inv_item)

    return inventory_list


def write_csv_inventory(inventory: List[Dict[str, Any]], filepath: str) -> None:
    fields = [
        "topic0",
        "event_family",
        "canonical_signature",
        "shape_status",
        "signature_source",
        "log_count",
        "unique_tx_count",
        "chains_count",
        "unique_chains",
        "emitter_count",
        "emitter_sample",
        "sample_chain",
        "sample_txHash",
        "sample_blockNumber",
        "sample_logIndex",
        "sample_source_path",
        "sample_source_body_sha",
    ]
    with open(filepath, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for item in inventory:
            row = {
                "topic0": item["topic0"],
                "event_family": item["event_family"],
                "canonical_signature": item["canonical_signature"],
                "shape_status": item["shape_status"],
                "signature_source": item["signature_source"],
                "log_count": item["log_count"],
                "unique_tx_count": item["unique_tx_count"],
                "chains_count": item["chains_count"],
                "unique_chains": ",".join(item["unique_chains"]),
                "emitter_count": item["emitter_count"],
                "emitter_sample": ",".join(item["emitter_sample"][:3]),
                "sample_chain": item["sample_chain"],
                "sample_txHash": item["sample_txHash"],
                "sample_blockNumber": item["sample_blockNumber"],
                "sample_logIndex": item["sample_logIndex"],
                "sample_source_path": item["sample_source_path"],
                "sample_source_body_sha": item["sample_source_body_sha"],
            }
            writer.writerow(row)


def write_csv_events(events: List[Dict[str, Any]], filepath: str) -> None:
    fields = [
        "chain",
        "txHash",
        "blockNumber",
        "txIndex",
        "logIndex",
        "address",
        "topic0",
        "event_family",
        "canonical_signature",
        "shape_status",
        "signature_source",
        "source_receipt_path",
        "source_body_sha",
        "asof_utc",
    ]
    with open(filepath, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for evt in events:
            row = {
                "chain": evt["chain"],
                "txHash": evt["txHash"],
                "blockNumber": evt["blockNumber"],
                "txIndex": evt["txIndex"],
                "logIndex": evt["logIndex"],
                "address": evt["address"],
                "topic0": evt["topic0"],
                "event_family": evt["event_family"],
                "canonical_signature": evt["canonical_signature"],
                "shape_status": evt["shape_status"],
                "signature_source": evt["signature_source"],
                "source_receipt_path": evt["source_receipt_path"],
                "source_body_sha": evt["source_body_sha"],
                "asof_utc": evt["asof_utc"],
            }
            writer.writerow(row)


def run_pipeline(
    data_root: str = DEFAULT_DATA_ROOT,
    output_dir: str = DEFAULT_OUTPUT_DIR,
    workspace_root: str = ".",
    max_scan_abi: int = 200,
    require_provenance: bool = True,
) -> Dict[str, Any]:
    """Execute complete G024V topic inventory pipeline."""
    os.makedirs(output_dir, exist_ok=True)

    print("=== G024V: Starting Topic Inventory Pipeline ===")
    print(f"Data Root: {data_root}")
    print(f"Output Directory: {output_dir}")
    print(f"Workspace Root: {workspace_root}")

    # 1. Initialize specs and scan local ABIs
    standard_specs = get_standard_event_specs()
    print(f"Initialized {len(standard_specs)} standard event specifications.")

    local_abi_specs = scan_local_abis(workspace_root, max_files=max_scan_abi)
    print(f"Scanned local ABIs: extracted {len(local_abi_specs)} canonical event signatures.")

    all_events: List[Dict[str, Any]] = []
    chain_stats_list: List[Dict[str, Any]] = []
    total_duplicates = 0

    for cfg in CHAIN_CONFIGS:
        chain_name = cfg["chain"]
        tx_p = os.path.join(data_root, cfg["tx_path"])
        raw_p = os.path.join(data_root, cfg["raw_dir"])

        print(f"Processing chain: {chain_name} ...")
        evts, cstats, dups = process_chain_inventory(
            chain=chain_name,
            tx_path=tx_p,
            raw_dir=raw_p,
            standard_specs=standard_specs,
            local_abi_specs=local_abi_specs,
            require_provenance=require_provenance,
        )
        all_events.extend(evts)
        chain_stats_list.append(cstats)
        total_duplicates += dups
        print(
            f"  {chain_name}: tx={cstats['total_tx']}, logs={cstats['total_logs']}, "
            f"dedup={cstats['deduplicated_logs']}, valid_shape={cstats['valid_shape_supported']}, "
            f"shape_mismatch={cstats['shape_mismatch']}, unknown_topic={cstats['unknown_topic']}"
        )

    # 2. Aggregate topic inventory
    inventory = aggregate_topic_inventory(all_events, standard_specs, local_abi_specs)
    print(f"Aggregated {len(inventory)} unique topic0 entries across {len(all_events)} events.")

    # 3. Write outputs
    events_json_path = os.path.join(output_dir, "events.json")
    events_csv_path = os.path.join(output_dir, "events.csv")
    topic_json_path = os.path.join(output_dir, "topic_inventory.json")
    topic_csv_path = os.path.join(output_dir, "topic_inventory.csv")
    provenance_path = os.path.join(output_dir, "provenance_manifest.json")

    with open(events_json_path, "w", encoding="utf-8") as f:
        json.dump(all_events, f, indent=2)

    write_csv_events(all_events, events_csv_path)

    with open(topic_json_path, "w", encoding="utf-8") as f:
        json.dump(inventory, f, indent=2)

    write_csv_inventory(inventory, topic_csv_path)

    def file_sha(p: str) -> str:
        with open(p, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()

    # Calculate family breakdown
    family_counts: Dict[str, int] = {}
    for evt in all_events:
        fam = evt["event_family"]
        family_counts[fam] = family_counts.get(fam, 0) + 1

    totals = {
        "total_chains": len(chain_stats_list),
        "total_tx": sum(c["total_tx"] for c in chain_stats_list),
        "total_logs": sum(c["total_logs"] for c in chain_stats_list),
        "total_duplicate_logs": total_duplicates,
        "deduplicated_logs": len(all_events),
        "valid_shape_supported": sum(c["valid_shape_supported"] for c in chain_stats_list),
        "shape_mismatch": sum(c["shape_mismatch"] for c in chain_stats_list),
        "unknown_topic": sum(c["unknown_topic"] for c in chain_stats_list),
        "anonymous": sum(c["anonymous"] for c in chain_stats_list),
        "total_unknown": sum(c["total_unknown"] for c in chain_stats_list),
        "unique_topic0_count": len(inventory),
        "standard_topic0_count": sum(1 for item in inventory if item["signature_source"] == "STANDARD_SPEC"),
        "unknown_topic0_count": sum(1 for item in inventory if item["signature_source"] == "UNKNOWN"),
        "family_breakdown": family_counts,
    }

    manifest = {
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "input_sources": chain_stats_list,
        "scanned_local_abis": [
            {"topic0": t0, "signature": v["signature"], "file_path": v["file_path"], "file_sha256": v["file_sha256"]}
            for t0, v in sorted(local_abi_specs.items())
        ],
        "output_artifacts": {
            "topic_inventory_json": {
                "path": os.path.abspath(topic_json_path),
                "sha256": file_sha(topic_json_path),
                "count": len(inventory),
            },
            "topic_inventory_csv": {
                "path": os.path.abspath(topic_csv_path),
                "sha256": file_sha(topic_csv_path),
                "count": len(inventory),
            },
            "events_json": {
                "path": os.path.abspath(events_json_path),
                "sha256": file_sha(events_json_path),
                "count": len(all_events),
            },
            "events_csv": {
                "path": os.path.abspath(events_csv_path),
                "sha256": file_sha(events_csv_path),
                "count": len(all_events),
            },
        },
        "totals": totals,
    }

    with open(provenance_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    print("=== Pipeline Complete ===")
    print(json.dumps(totals, indent=2))
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="G024V Topic Inventory Pipeline")
    parser.add_argument("--data-root", default=DEFAULT_DATA_ROOT, help="Base path for onchain data")
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR, help="Output directory")
    parser.add_argument("--workspace-root", default=".", help="Workspace root for ABI scan")
    parser.add_argument("--max-scan-abi", type=int, default=200, help="Max ABI files to scan")
    parser.add_argument(
        "--no-require-provenance", action="store_true", help="Do not require strict raw receipt match"
    )

    args = parser.parse_args()
    run_pipeline(
        data_root=args.data_root,
        output_dir=args.output_dir,
        workspace_root=args.workspace_root,
        max_scan_abi=args.max_scan_abi,
        require_provenance=not args.no_require_provenance,
    )


if __name__ == "__main__":
    main()
