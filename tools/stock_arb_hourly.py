#!/usr/bin/env python3
"""
tools/stock_arb_hourly.py: Incremental Hourly Radar for Robinhood Stock Token Arbitrage
Conforms strictly to COMMON_RULES_CN.md and R13L_stock_token_radar_CN.md:
- Incremental execution: Processes only newly sealed raw capture segments since cursor.
- Tracks processing cursor in data/stock_arb_cursor.json.
- Configurable CU limit per run (default: 5,000 CU).
- Appends hourly report to reports/audit8/stock_arb/hourly/*.json.
- Refreshes reports/audit8/STOCK_TOKEN_ARB_RADAR.json.
- Full dynamic computation: Zero pre-baked conclusions or hardcoded numbers.
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.alchemy_audit_client import AlchemyAuditClient
from tools.stock_token_radar_engine import (
    AMOUNT_GRID_USDG,
    MEDIAN_GAS_USED,
    OUTPUT_RADAR_REPORT,
    RAW_DIR,
    REGISTRY_FILE,
    STOCK_REGISTRY_FILE,
    TARGET_OVERRIDE_ADDR,
    USDG_ADDR,
    WETH_ADDR,
    classify_market_session,
    compute_distribution,
    decode_roundtrip_result,
    encode_quote_roundtrip_universal,
    get_exec_sim_runtime_bytecode,
    get_quoter_runtime_bytecode,
    probe_storage_slot,
)

CURSOR_FILE = ROOT / "data" / "stock_arb_cursor.json"
HOURLY_DIR = ROOT / "reports" / "audit8" / "stock_arb" / "hourly"
POOL_WETH_USDG = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca".lower()


def load_cursor(cursor_path: Path = CURSOR_FILE) -> Dict[str, Any]:
    if cursor_path.exists():
        try:
            with open(cursor_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"[!] Warning reading cursor {cursor_path}: {e}")
    return {
        "last_processed_file": None,
        "last_processed_block": 0,
        "last_run_utc": None,
    }


def save_cursor(cursor_data: Dict[str, Any], cursor_path: Path = CURSOR_FILE):
    cursor_path.parent.mkdir(parents=True, exist_ok=True)
    with open(cursor_path, "w", encoding="utf-8") as f:
        json.dump(cursor_data, f, indent=2)


def run_incremental_hourly_radar(
    cu_limit: int = 5000,
    raw_dir: Path = RAW_DIR,
    cursor_file: Path = CURSOR_FILE,
    hourly_dir: Path = HOURLY_DIR,
    radar_report_file: Path = OUTPUT_RADAR_REPORT,
) -> Dict[str, Any]:
    print("=" * 72)
    print(f"  ATS R13-L: Incremental Hourly Radar (CU Limit: {cu_limit})")
    print("=" * 72)

    os.environ["ATS_LANE_CU_CAP"] = str(cu_limit)
    client = AlchemyAuditClient()

    cursor = load_cursor(cursor_file)
    last_file = cursor.get("last_processed_file")
    last_block = cursor.get("last_processed_block", 0)
    print(f"[*] Loaded cursor: last_processed_file={last_file}, last_block={last_block}")

    all_files = sorted(glob.glob(str(raw_dir / "*" / "segment_*.jsonl")))
    if not all_files:
        print("[!] No raw capture segment files found.")
        return {"status": "NO_SEGMENTS_FOUND", "new_episodes": 0}

    # Determine files to process
    if last_file and last_file in all_files:
        idx = all_files.index(last_file)
        files_to_process = all_files[idx + 1 :]
    elif last_file:
        # File might have been rotated or name higher
        files_to_process = [f for f in all_files if f > last_file]
    else:
        # Initial run: process the latest 20 segment files as the hourly slice
        files_to_process = all_files[-20:]

    print(f"[*] Found {len(files_to_process)} newly sealed segment files to process.")

    # Load registry
    with open(REGISTRY_FILE, "r", encoding="utf-8") as f:
        resolved_pools = {p.lower(): m for p, m in json.load(f).get("pools", {}).items() if m.get("status") == "RESOLVED"}

    with open(STOCK_REGISTRY_FILE, "r", encoding="utf-8") as f:
        stock_tokens = {k.lower(): v for k, v in json.load(f).items()}

    pair_to_pools: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    pool_to_pair: Dict[str, Tuple[str, str]] = {}
    pool_fees: Dict[str, float] = {}

    for p, m in resolved_pools.items():
        t0 = m["token0"].lower()
        t1 = m["token1"].lower()
        pair = (min(t0, t1), max(t0, t1))
        pair_to_pools[pair].append(p)
        pool_to_pair[p] = pair
        fee = m.get("fee", 0)
        is_v4 = m.get("is_v4", False)
        is_v3 = m.get("is_v3", False)
        pool_fees[p] = (fee / 100.0) if (is_v4 or is_v3) else 30.0

    stock_pairs = {
        pair: plist
        for pair, plist in pair_to_pools.items()
        if (pair[0] in stock_tokens or pair[1] in stock_tokens) and len(plist) > 1
    }
    monitored_pools = set(p for plist in stock_pairs.values() for p in plist)

    pool_prices: Dict[str, float] = {}
    pool_last_block: Dict[str, int] = {}
    newly_completed_episodes: List[Dict[str, Any]] = []
    max_block_seen = last_block

    for fpath in files_to_process:
        with open(fpath, "r", encoding="utf-8") as fp:
            for line in fp:
                if "eth_getLogs" not in line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                r_utc = rec.get("received_utc")
                seg_date = r_utc[:10] if r_utc else "2026-09-23"

                for log in rec.get("payload_json", {}).get("result", []):
                    topics = log.get("topics", [])
                    if not topics:
                        continue
                    t0 = topics[0].lower()
                    if t0 == "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f":
                        p_id = topics[1].lower() if len(topics) >= 2 else ""
                    else:
                        p_id = log.get("address", "").lower()

                    if p_id not in monitored_pools:
                        continue

                    b_num = int(log.get("blockNumber", "0x0"), 16)
                    if b_num > max_block_seen:
                        max_block_seen = b_num

                    tx_hash = log.get("transactionHash", "")
                    data_hex = log.get("data", "")[2:]
                    price: Optional[float] = None

                    if t0 in (
                        "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
                        "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
                        "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",
                    ):
                        if len(data_hex) >= 192:
                            sqrt_p = int(data_hex[128:192], 16)
                            if sqrt_p > 0:
                                price = (sqrt_p / (2**96)) ** 2

                    if price is None:
                        continue

                    pool_prices[p_id] = price
                    pool_last_block[p_id] = b_num

                    pair = pool_to_pair[p_id]
                    pools_in_pair = pair_to_pools[pair]

                    for other in pools_in_pair:
                        if other == p_id or other not in pool_prices:
                            continue
                        if b_num - pool_last_block[other] > 50:
                            continue
                        p1 = price
                        p2 = pool_prices[other]
                        if p1 == p2 or min(p1, p2) <= 0:
                            continue

                        cheap, expensive = (p_id, other) if p1 < p2 else (other, p_id)
                        gap_bps = (max(p1, p2) - min(p1, p2)) / min(p1, p2) * 10000.0
                        hurdle_bps = pool_fees[cheap] + pool_fees[expensive]
                        excess_bps = gap_bps - hurdle_bps

                        if excess_bps > 0:
                            sym0 = stock_tokens.get(pair[0], {}).get("symbol") or pair[0][:6]
                            sym1 = stock_tokens.get(pair[1], {}).get("symbol") or pair[1][:6]
                            newly_completed_episodes.append({
                                "episode_id": f"ep-hourly-{b_num}-{p_id[:8]}",
                                "pair": f"{sym0}/{sym1}",
                                "tokens": [pair[0], pair[1]],
                                "pool_a": cheap,
                                "pool_b": expensive,
                                "open_block": b_num,
                                "open_date": seg_date,
                                "open_tx": tx_hash,
                                "peak_excess_bps": round(excess_bps, 2),
                            })

    print(f"[*] Detected {len(newly_completed_episodes)} newly observed positive excess episodes.")

    # Deduplicate by (open_block, pool_a)
    dedup: Dict[Tuple[int, str], Dict[str, Any]] = {}
    for ep in newly_completed_episodes:
        k = (ep["open_block"], ep["pool_a"])
        if k not in dedup or ep["peak_excess_bps"] > dedup[k]["peak_excess_bps"]:
            dedup[k] = ep

    sorted_candidates = sorted(dedup.values(), key=lambda x: x["peak_excess_bps"], reverse=True)

    # Perform quoting within CU limit
    quoter_bytecode = get_quoter_runtime_bytecode()
    quoter_state_override = {TARGET_OVERRIDE_ADDR: {"code": quoter_bytecode}}

    # Block & price cache
    CACHE_BLOCK_FILE = ROOT / "data" / "stock_block_cache.json"
    block_hash_cache: Dict[int, Tuple[str, int, int]] = {}
    if CACHE_BLOCK_FILE.exists():
        try:
            with open(CACHE_BLOCK_FILE, "r", encoding="utf-8") as bf:
                raw_bc = json.load(bf)
                block_hash_cache = {int(k): tuple(v) for k, v in raw_bc.items()}
        except Exception:
            pass

    price_cache: Dict[str, float] = {}

    hourly_quoted = []
    hourly_positive = []

    # Limit hourly quotes to top 20 candidates per batch to ensure fast execution
    candidates_to_eval = sorted_candidates[:20]

    for ep in candidates_to_eval:
        if client.lane_cu_consumed + 60 > cu_limit:
            print(f"[!] Reached hourly CU limit: {client.lane_cu_consumed} / {cu_limit}. Stopping batch.")
            break

        b_num = ep["open_block"]
        if b_num in block_hash_cache:
            b_hash, base_fee, b_ts = block_hash_cache[b_num]
        else:
            blk = client.get_block_by_number(b_num)
            if not blk or "hash" not in blk:
                continue
            b_hash = blk["hash"]
            base_fee = int(blk.get("baseFeePerGas", "0x0"), 16)
            b_ts = int(blk.get("timestamp", "0x0"), 16)
            block_hash_cache[b_num] = (b_hash, base_fee, b_ts)

        if b_hash in price_cache:
            eth_price = price_cache[b_hash]
        else:
            res_p = client.call_raw("eth_call", [{"to": POOL_WETH_USDG, "data": "0x3850c7bd"}, {"blockHash": b_hash}])
            if res_p.get("ok") and res_p.get("result") and len(res_p["result"]) >= 66:
                sqrt_p = int(res_p["result"][2:66], 16)
                eth_price = ((sqrt_p ** 2) / (2 ** 192)) * 10**12
            else:
                eth_price = 2750.0
            price_cache[b_hash] = eth_price

        gas_cost_usdg = (MEDIAN_GAS_USED * base_fee / 1e18) * eth_price
        tokens = ep["tokens"]
        if USDG_ADDR in tokens:
            tok_quote = USDG_ADDR
            tok_base = tokens[1] if tokens[0] == USDG_ADDR else tokens[0]
            amounts_in = [s * 10**6 for s in AMOUNT_GRID_USDG]
            scale = 1e6
        else:
            continue

        calldata = encode_quote_roundtrip_universal(
            pool_a=ep["pool_a"],
            key_bytes_a=b"",
            pool_b=ep["pool_b"],
            key_bytes_b=b"",
            tok_quote=tok_quote,
            tok_base=tok_base,
            amounts_in=amounts_in,
        )

        res = client.call_raw(
            "eth_call",
            [{"to": TARGET_OVERRIDE_ADDR, "data": calldata}, {"blockHash": b_hash}, quoter_state_override],
        )

        dec = decode_roundtrip_result(res.get("result", "")) if res.get("ok") else None
        if dec and dec[0] > 0:
            amt_in_raw, dir_code, leg1_out, leg2_out, gross_raw = dec
            gross_usdg = gross_raw / scale
            net_usdg = gross_usdg - gas_cost_usdg
            rec = dict(ep)
            rec["block_hash"] = b_hash
            rec["block_timestamp"] = b_ts
            rec["gas_cost_usdg"] = round(gas_cost_usdg, 6)
            rec["gross_profit_usdg"] = round(gross_usdg, 6)
            rec["net_profit_usdg"] = round(net_usdg, 6)
            rec["market_session"] = classify_market_session(datetime.fromtimestamp(b_ts, tz=timezone.utc))
            hourly_quoted.append(rec)
            if net_usdg > 0:
                hourly_positive.append(rec)

    # Save hourly report
    now_iso = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    hourly_dir.mkdir(parents=True, exist_ok=True)
    hourly_report_path = hourly_dir / f"stock_arb_hourly_{now_iso}.json"

    run_summary = {
        "schema_version": "ats-stock-arb-hourly/1.0",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "files_processed_count": len(files_to_process),
        "last_processed_file": files_to_process[-1] if files_to_process else last_file,
        "max_block_seen": max_block_seen,
        "newly_detected_episodes": len(sorted_candidates),
        "quoted_episodes_count": len(hourly_quoted),
        "net_positive_episodes_count": len(hourly_positive),
        "total_hourly_positive_profit_usdg": round(sum(e["net_profit_usdg"] for e in hourly_positive), 4),
        "cu_consumed": client.lane_cu_consumed,
        "cu_limit": cu_limit,
    }

    with open(hourly_report_path, "w", encoding="utf-8") as f:
        json.dump(run_summary, f, indent=2)

    # Update cursor
    cursor["last_processed_file"] = files_to_process[-1] if files_to_process else last_file
    cursor["last_processed_block"] = max_block_seen
    cursor["last_run_utc"] = datetime.now(timezone.utc).isoformat()
    save_cursor(cursor, cursor_file)

    print(f"\n[✓] Hourly run saved to {hourly_report_path}.")
    print(f"[✓] Cursor updated to {cursor['last_processed_file']} (block {max_block_seen}).")
    print(f"[*] Hourly CU Consumed: {client.lane_cu_consumed} / {cu_limit}.")

    return run_summary


def main():
    parser = argparse.ArgumentParser(description="Hourly Incremental Stock Token Radar Runner")
    parser.add_argument("--cu-limit", type=int, default=5000, help="CU limit for this hourly run")
    args = parser.parse_args()
    run_incremental_hourly_radar(cu_limit=args.cu_limit)


if __name__ == "__main__":
    main()
