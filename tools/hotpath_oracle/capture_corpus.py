#!/usr/bin/env python3
"""
capture_corpus.py - Tool 1 for rh-hotpath P1-B.

Captures an ordered log corpus from a Nitro node using ONLY eth_blockNumber and eth_getLogs.
Topic filter topic0 OR-list:
  - V2 Sync: 0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1
  - V2 Swap: 0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822
  - V3 Swap: 0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67
  - V3 Swap variant: 0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83
  - V4 Swap: 0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f
  - V3 Mint: 0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde
  - V3 Burn: 0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c
  - V4 ModifyLiquidity: 0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec
  - Ramses V3 FeeAdjustment: 0x0cba87189055d3b5ab05c96fbd641bc766576c9e7cf0d195bdfb58a0c6a6df24
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

# Exact topic0 constants consumed by the a6ba740 pipeline
TOPIC_V2_SYNC = "0x1c411e9a96e071241c2f21f7726b17ae89e3cab4c78be50e062b03a9fffbbad1"
TOPIC_V2_SWAP = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
TOPIC_V3_SWAP = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
TOPIC_V3_SWAP_VARIANT = "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83"
TOPIC_V4_SWAP = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
TOPIC_V3_MINT = "0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde"
TOPIC_V3_BURN = "0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c"
TOPIC_V4_MODIFY_LIQUIDITY = "0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec"
TOPIC_RAMSES_V3_FEE_ADJUSTMENT = "0x0cba87189055d3b5ab05c96fbd641bc766576c9e7cf0d195bdfb58a0c6a6df24"

CORPUS_TOPICS: List[str] = [
    TOPIC_V2_SYNC,
    TOPIC_V2_SWAP,
    TOPIC_V3_SWAP,
    TOPIC_V3_SWAP_VARIANT,
    TOPIC_V4_SWAP,
    TOPIC_V3_MINT,
    TOPIC_V3_BURN,
    TOPIC_V4_MODIFY_LIQUIDITY,
    TOPIC_RAMSES_V3_FEE_ADJUSTMENT,
]

ALLOWED_RPC_METHODS = ("eth_blockNumber", "eth_getLogs")


def rpc_request(rpc_url: str, method: str, params: list, req_id: int = 1) -> Any:
    """Dispatches a JSON-RPC request. Only eth_blockNumber and eth_getLogs are allowed."""
    if method not in ALLOWED_RPC_METHODS:
        raise ValueError(f"RPC method forbidden: {method}")

    payload = json.dumps({
        "jsonrpc": "2.0",
        "id": req_id,
        "method": method,
        "params": params,
    }).encode("utf-8")

    req = urllib.request.Request(
        rpc_url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "rh-hotpath-capture/1.0"},
    )
    with urllib.request.urlopen(req, timeout=30.0) as resp:
        resp_data = json.loads(resp.read().decode("utf-8"))
        if "error" in resp_data:
            raise RuntimeError(f"RPC error from {method}: {resp_data['error']}")
        return resp_data.get("result")


def extract_rpc_host(rpc_url: str) -> str:
    """Extracts host without path, query or credentials."""
    parsed = urllib.parse.urlsplit(rpc_url)
    host = parsed.hostname or "127.0.0.1"
    if parsed.port:
        return f"{host}:{parsed.port}"
    return host


def log_sort_key(log: Dict[str, Any]) -> Tuple[int, int]:
    """Sort logs by numerical (blockNumber, logIndex)."""
    blk_raw = log.get("blockNumber", 0)
    blk = int(blk_raw, 16) if isinstance(blk_raw, str) and blk_raw.startswith("0x") else int(blk_raw or 0)
    idx_raw = log.get("logIndex", 0)
    idx = int(idx_raw, 16) if isinstance(idx_raw, str) and idx_raw.startswith("0x") else int(idx_raw or 0)
    return (blk, idx)


def parse_args(argv: List[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Capture real, ordered log corpus for differential testing.")
    parser.add_argument(
        "--rpc-url",
        type=str,
        default="http://127.0.0.1:8547",
        help="Nitro node JSON-RPC URL (default http://127.0.0.1:8547, plain URL, no secrets).",
    )
    parser.add_argument(
        "--addresses-file",
        type=Path,
        required=True,
        help="Path to JSON file containing list of 0x contract addresses (<= 1000).",
    )
    parser.add_argument("--from-block", type=int, default=None, help="Start block number (inclusive).")
    parser.add_argument("--to-block", type=int, default=None, help="End block number (inclusive).")
    parser.add_argument(
        "--last-n-blocks",
        type=int,
        default=None,
        help="Number of blocks relative to latest eth_blockNumber.",
    )
    parser.add_argument(
        "--chunk-blocks",
        type=int,
        default=200,
        help="Number of blocks per eth_getLogs chunk request (default 200).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Output corpus path ending with .jsonl.gz (refuses if file already exists).",
    )
    return parser.parse_args(argv)


def load_addresses(addresses_file: Path) -> Tuple[List[str], str]:
    """Loads and validates up to 1000 addresses from a JSON file, returning (sorted addresses, sha256)."""
    if not addresses_file.is_file():
        raise FileNotFoundError(f"--addresses-file not found: {addresses_file}")
    with open(addresses_file, "r", encoding="utf-8") as f:
        raw_addrs = json.load(f)
    if not isinstance(raw_addrs, list):
        raise ValueError("--addresses-file must contain a JSON array of addresses")
    if len(raw_addrs) > 1000:
        raise ValueError(f"--addresses-file exceeds 1000 address limit: got {len(raw_addrs)}")

    addresses: List[str] = []
    for a in raw_addrs:
        if not isinstance(a, str) or not a.startswith("0x"):
            raise ValueError(f"Invalid address format: {a}")
        addresses.append(a.lower())

    sorted_addrs = sorted(addresses)
    addrs_sha256 = hashlib.sha256(json.dumps(sorted_addrs).encode("utf-8")).hexdigest()
    return sorted_addrs, addrs_sha256


def fetch_logs(
    rpc_url: str,
    from_block: int,
    to_block: int,
    addresses: List[str],
    req_id: int = 1,
) -> List[Dict[str, Any]]:
    """Fetches logs for the given block range and addresses filter using eth_getLogs."""
    filter_params = {
        "fromBlock": hex(from_block),
        "toBlock": hex(to_block),
        "address": addresses,
        "topics": [CORPUS_TOPICS],
    }
    logs_chunk = rpc_request(rpc_url, "eth_getLogs", [filter_params], req_id=req_id)
    return logs_chunk if isinstance(logs_chunk, list) else []


def run_capture(args: argparse.Namespace) -> Path:
    out_path = Path(args.out)
    if not str(out_path).endswith(".jsonl.gz"):
        raise ValueError(f"--out must end with .jsonl.gz: got {out_path}")
    if out_path.exists():
        raise FileExistsError(f"Output file already exists, refusing to overwrite: {out_path}")

    # Load and validate addresses
    addresses, addrs_sha256 = load_addresses(args.addresses_file)

    # Determine block range
    req_id = 1
    if args.last_n_blocks is not None:
        if args.last_n_blocks <= 0:
            raise ValueError("--last-n-blocks must be > 0")
        res_blk = rpc_request(args.rpc_url, "eth_blockNumber", [], req_id=req_id)
        req_id += 1
        latest_blk = int(res_blk, 16) if isinstance(res_blk, str) else int(res_blk)
        to_block = latest_blk
        from_block = max(0, latest_blk - args.last_n_blocks + 1)
    else:
        if args.from_block is None:
            raise ValueError("Must provide either --from-block or --last-n-blocks")
        from_block = int(args.from_block)
        if args.to_block is None:
            res_blk = rpc_request(args.rpc_url, "eth_blockNumber", [], req_id=req_id)
            req_id += 1
            to_block = int(res_blk, 16) if isinstance(res_blk, str) else int(res_blk)
        else:
            to_block = int(args.to_block)

    if from_block > to_block:
        raise ValueError(f"Invalid block range: from_block ({from_block}) > to_block ({to_block})")

    chunk_size = max(1, int(args.chunk_blocks))
    all_logs: List[Dict[str, Any]] = []

    cur_start = from_block
    while cur_start <= to_block:
        cur_end = min(cur_start + chunk_size - 1, to_block)
        logs_chunk = fetch_logs(args.rpc_url, cur_start, cur_end, addresses, req_id=req_id)
        req_id += 1
        all_logs.extend(logs_chunk)
        cur_start = cur_end + 1

    # Sort strictly by (blockNumber, logIndex)
    all_logs.sort(key=log_sort_key)

    rpc_host = extract_rpc_host(args.rpc_url)
    created_utc = datetime.now(timezone.utc).isoformat()

    header = {
        "_corpus_meta": {
            "rpc_host": rpc_host,
            "from_block": from_block,
            "to_block": to_block,
            "block_range": [from_block, to_block],
            "log_count": len(all_logs),
            "addresses_count": len(addresses),
            "addresses_sha256": addrs_sha256,
            "created_utc": created_utc,
        }
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out_path, "wt", encoding="utf-8") as gz:
        gz.write(json.dumps(header, separators=(",", ":")) + "\n")
        for log in all_logs:
            gz.write(json.dumps(log, separators=(",", ":")) + "\n")

    return out_path


def main(argv: List[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        out_path = run_capture(args)
        print(f"Captured {out_path}")
        return 0
    except Exception as e:
        print(f"[!] ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
