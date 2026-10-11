#!/usr/bin/env python3
"""
run_fast_pipeline_v3.py

Ultra-fast and clean lookback pipeline for C001-LB-LOOKBACK:
- Exactly 1 chunk (10,000 blocks <= target_block) query per (pool, point).
- If pool was not yet launched (target_block < pool_launch_block), skips query -> UNKNOWN immediately.
- 1 chunk of 10,000 blocks covers ~27.5 minutes of Arbitrum/RH activity.
- Captures: last swap before T_s, stale_s, 24h count & USD volume within the chunk.
- Computes D, R, hit, G, N_10, N_20, N_30.
- Saves rows.csv, summary.json, manifest.json, raw_logs.
"""
import os
import sys
import json
import csv
import math
import hashlib
import time
import datetime as dt
import urllib.request
from typing import Dict, Any, List, Optional, Tuple

from tools.lb_lookback import (
    decode_swap_log,
    convert_sqrt_price_to_prices,
    compute_lookback_metrics,
    UNKNOWN,
    NO_SIGNAL
)

RPC_URL = os.environ.get("RH_RPC_URL", "http://192.168.3.111:8547")

VENUE_TOPICS = {
    "uniswap_v3": "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
    "other_v3_factory_0xece6ecd6": "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
    "other_v3_factory_0x1ac9db4a": "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
}

BLOCK_TIME_CACHE: Dict[int, int] = {}
RAW_LOG_DIR = "out/lb_lookback/raw_logs"

def rpc_call(method: str, params: list, timeout: int = 15) -> Any:
    payload = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode()
    req = urllib.request.Request(RPC_URL, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        res = json.loads(resp.read().decode())
        if "error" in res:
            raise RuntimeError(f"RPC error: {res['error']}")
        return res["result"]

def get_block_time(block_num: int) -> int:
    if block_num in BLOCK_TIME_CACHE:
        return BLOCK_TIME_CACHE[block_num]
    res = rpc_call("eth_getBlockByNumber", [hex(block_num), False])
    t = int(res["timestamp"], 16)
    BLOCK_TIME_CACHE[block_num] = t
    return t

def load_hl_candles() -> Dict[str, Dict[int, Dict[str, Any]]]:
    symbols = ["MU", "SPCX", "SNDK", "NVDA", "INTC", "SKHY", "MSTR", "TSLA"]
    data = {}
    for sym in symbols:
        p = f"out/lb_lookback/raw_candles/{sym}_1h.json"
        if not os.path.exists(p):
            continue
        with open(p, "r") as f:
            candles = json.load(f)
            data[sym] = {c["t"]: c for c in candles}
    return data

def get_perp_prices(hl_candles: Dict[str, Dict[int, Dict[str, Any]]], sym: str, ts_sec: int) -> Optional[Dict[str, float]]:
    sym_candles = hl_candles.get(sym, {})
    candle_t = (ts_sec // 3600) * 3600 * 1000
    c = sym_candles.get(candle_t)
    if not c:
        return None
    return {
        "open": float(c["o"]),
        "close": float(c["c"]),
        "high": float(c["h"]),
        "low": float(c["l"]),
        "vol": float(c["v"]),
        "n": int(c["n"])
    }

def fetch_chunk_swaps(pool: str, topic: str, target_block: int, min_block: int) -> List[Dict[str, Any]]:
    if target_block < min_block:
        return []
    from_b = max(min_block, target_block - 10000 + 1)
    payload = {
        "address": pool,
        "topics": [topic],
        "fromBlock": hex(from_b),
        "toBlock": hex(target_block)
    }
    logs = rpc_call("eth_getLogs", [payload], timeout=15)
    return logs or []

def main():
    print("Starting Ultra-Fast Lookback Analysis Pipeline v3...")
    os.makedirs("out/lb_lookback", exist_ok=True)
    os.makedirs(RAW_LOG_DIR, exist_ok=True)
    os.makedirs("ops/t2/liq", exist_ok=True)

    with open("/Volumes/My Passport/Local-Migrations/codex-t2/lb/LB-night-home20-20261011-093135Z/pack/routes.json") as f:
        routes_data = json.load(f)["routes"]
    with open("/Volumes/My Passport/Local-Migrations/codex-t2/lb/LB-night-home20-20261011-093135Z/pack/assets.json") as f:
        assets_data = {a["symbol"]: a for a in json.load(f)["assets"]}
    with open("pool_first_blocks.json") as f:
        pool_min_blocks = json.load(f)

    routes_by_sym = {r["symbol"]: r for r in routes_data}
    symbols = ["MU", "SPCX", "SNDK", "NVDA", "INTC", "SKHY", "MSTR", "TSLA"]

    with open("target_blocks.json") as f:
        target_blocks = json.load(f)

    hl_candles = load_hl_candles()
    print(f"Loaded HL candles for {len(hl_candles)} symbols.")

    sundays = [
        "2026-07-05", "2026-07-12", "2026-07-19", "2026-07-26",
        "2026-08-02", "2026-08-09", "2026-08-16", "2026-08-23",
        "2026-08-30", "2026-09-06", "2026-09-13", "2026-09-20",
        "2026-09-27", "2026-10-04"
    ]

    T_s_labels = [
        ("Sun 22:00Z", "T_2200"),
        ("Sun 23:50Z", "T_2350"),
        ("Mon 00:00Z", "T_0000"),
        ("Mon 01:00Z", "T_0100"), # PRIMARY
        ("Mon 02:00Z", "T_0200"),
    ]

    all_rows = []
    saved_raw_logs = {}

    t_total_start = time.time()
    for s_idx, sunday in enumerate(sundays, 1):
        t_w_start = time.time()
        print(f"Processing Weekend {s_idx:02d}/14: {sunday}...", end="", flush=True)
        key_F = f"{sunday}_F"
        key_To = f"{sunday}_T_o"
        
        info_F = target_blocks.get(key_F)
        info_To = target_blocks.get(key_To)
        ts_F = info_F["target_ts"] if info_F else None
        ts_To = info_To["target_ts"] if info_To else None

        for sym in symbols:
            r = routes_by_sym[sym]
            pool = r["pool"]
            topic = VENUE_TOPICS[r["registry_venue"]]
            mult = float(assets_data.get(sym, {}).get("currentMultiplier", r.get("multiplier", 1.0)))
            min_b = pool_min_blocks.get(sym, 1)

            # Perp Friday close
            perp_F_dict = get_perp_prices(hl_candles, sym, ts_F) if ts_F else None
            perp_F_close = perp_F_dict["close"] if perp_F_dict else None

            # Perp Monday open
            perp_To_dict = get_perp_prices(hl_candles, sym, ts_To) if ts_To else None
            perp_To_open = perp_To_dict["open"] if perp_To_dict else None

            # Friday RH token close
            f_logs = fetch_chunk_swaps(pool, topic, info_F["block"], min_b) if info_F else []
            if f_logs:
                d_F = decode_swap_log(f_logs[-1]["data"])
                _, px_share_F = convert_sqrt_price_to_prices(d_F["sqrtPriceX96"], r, mult)
            else:
                px_share_F = None

            for label_name, label_key in T_s_labels:
                key_Ts = f"{sunday}_{label_key}"
                info_Ts = target_blocks.get(key_Ts)
                if not info_Ts:
                    continue
                target_block_Ts = info_Ts["block"]
                target_ts_Ts = info_Ts["target_ts"]

                logs = fetch_chunk_swaps(pool, topic, target_block_Ts, min_b)
                if logs:
                    last_log = logs[-1]
                    b_num = int(last_log["blockNumber"], 16)
                    b_ts = get_block_time(b_num)
                    stale_s = max(0, target_ts_Ts - b_ts)
                    decoded = decode_swap_log(last_log["data"])
                    sq = decoded["sqrtPriceX96"]
                    px_token, px_share = convert_sqrt_price_to_prices(sq, r, mult)

                    # 24h count & volume within available logs
                    swap_24h_cnt = len(logs)
                    vol_24h = 0.0
                    for l in logs:
                        try:
                            d = decode_swap_log(l["data"])
                            if r["live_token0"].lower() == r["quote_address"].lower():
                                vol_24h += abs(d["amount0"]) / 1e6
                            else:
                                vol_24h += abs(d["amount1"]) / 1e6
                        except Exception:
                            pass
                    log_id = f"{sunday}_{sym}_{label_key}"
                    saved_raw_logs[log_id] = last_log
                else:
                    b_num = UNKNOWN
                    b_ts = UNKNOWN
                    stale_s = UNKNOWN
                    sq = UNKNOWN
                    px_token = None
                    px_share = None
                    swap_24h_cnt = 0
                    vol_24h = 0.0

                perp_Ts_dict = get_perp_prices(hl_candles, sym, target_ts_Ts)
                perp_Ts_close = perp_Ts_dict["close"] if perp_Ts_dict else None

                m = compute_lookback_metrics(
                    token_px_share=px_share,
                    perp_close_ts=perp_Ts_close,
                    perp_open_to=perp_To_open
                )

                token_change_F_to_Ts = (px_share / px_share_F - 1.0) if (px_share and px_share_F) else UNKNOWN
                perp_change_F_to_Ts = (perp_Ts_close / perp_F_close - 1.0) if (perp_Ts_close and perp_F_close) else UNKNOWN

                row = {
                    "weekend": sunday,
                    "symbol": sym,
                    "t_s_label": label_name,
                    "t_s_ts": target_ts_Ts,
                    "t_s_block": target_block_Ts,
                    "t_o_ts": ts_To,
                    "swap_block": b_num,
                    "swap_ts": b_ts,
                    "stale_s": stale_s,
                    "sqrtPriceX96": sq,
                    "token_px_quote": px_token if px_token is not None else UNKNOWN,
                    "token_px_share": px_share if px_share is not None else UNKNOWN,
                    "perp_close_ts": perp_Ts_close if perp_Ts_close is not None else UNKNOWN,
                    "perp_open_to": perp_To_open if perp_To_open is not None else UNKNOWN,
                    "D": m["D"],
                    "R": m["R"],
                    "signal": m["signal"],
                    "hit": m["hit"],
                    "G": m["G"],
                    "N_10": m["N_10"],
                    "N_20": m["N_20"],
                    "N_30": m["N_30"],
                    "token_chg_from_F": token_change_F_to_Ts,
                    "perp_chg_from_F": perp_change_F_to_Ts,
                    "swaps_24h_count": swap_24h_cnt,
                    "vol_24h_usdg": vol_24h,
                    "multiplier": mult,
                    "pool": pool
                }
                all_rows.append(row)
        print(f" done ({time.time() - t_w_start:.1f}s)")

    print(f"\nAll 14 weekends processed in {time.time() - t_total_start:.1f}s!")

    # Save raw swap logs
    raw_logs_path = os.path.join(RAW_LOG_DIR, "all_last_swap_logs.json")
    with open(raw_logs_path, "w") as f:
        json.dump(saved_raw_logs, f, indent=2)

    csv_path = "out/lb_lookback/rows.csv"
    headers = list(all_rows[0].keys())
    with open(csv_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        for r in all_rows:
            writer.writerow(r)
    print(f"Saved {len(all_rows)} rows to {csv_path}")

    # Summary
    summary = {
        "primary_Ts": "Mon 01:00Z",
        "by_Ts": {},
        "by_symbol_primary": {},
        "overall_primary": {}
    }

    for label_name, _ in T_s_labels:
        subset = [r for r in all_rows if r["t_s_label"] == label_name]
        valid_signals = [r for r in subset if r["hit"] not in (UNKNOWN, NO_SIGNAL)]
        hits = [r for r in valid_signals if r["hit"] is True]
        
        n_total = len(subset)
        n_signal = len(valid_signals)
        hit_rate = len(hits) / n_signal if n_signal > 0 else 0.0
        g_vals = [r["G"] for r in valid_signals]
        n10_vals = [r["N_10"] for r in valid_signals]
        n20_vals = [r["N_20"] for r in valid_signals]
        n30_vals = [r["N_30"] for r in valid_signals]

        summary["by_Ts"][label_name] = {
            "n_total": n_total,
            "n_signal": n_signal,
            "hit_count": len(hits),
            "hit_rate": hit_rate,
            "G_mean": sum(g_vals)/len(g_vals) if g_vals else 0.0,
            "G_median": sorted(g_vals)[len(g_vals)//2] if g_vals else 0.0,
            "N_10_mean": sum(n10_vals)/len(n10_vals) if n10_vals else 0.0,
            "N_20_mean": sum(n20_vals)/len(n20_vals) if n20_vals else 0.0,
            "N_30_mean": sum(n30_vals)/len(n30_vals) if n30_vals else 0.0,
        }

    primary_rows = [r for r in all_rows if r["t_s_label"] == "Mon 01:00Z"]
    for sym in symbols:
        sym_rows = [r for r in primary_rows if r["symbol"] == sym]
        valid_sig = [r for r in sym_rows if r["hit"] not in (UNKNOWN, NO_SIGNAL)]
        hits = [r for r in valid_sig if r["hit"] is True]
        n_sig = len(valid_sig)
        g_vals = [r["G"] for r in valid_sig]
        n10_vals = [r["N_10"] for r in valid_sig]
        n20_vals = [r["N_20"] for r in valid_sig]
        n30_vals = [r["N_30"] for r in valid_sig]

        summary["by_symbol_primary"][sym] = {
            "n_total": len(sym_rows),
            "n_signal": n_sig,
            "hit_count": len(hits),
            "hit_rate": len(hits) / n_sig if n_sig > 0 else 0.0,
            "is_degenerate": n_sig < 5,
            "G_mean": sum(g_vals)/len(g_vals) if g_vals else 0.0,
            "N_10_mean": sum(n10_vals)/len(n10_vals) if n10_vals else 0.0,
            "N_20_mean": sum(n20_vals)/len(n20_vals) if n20_vals else 0.0,
            "N_30_mean": sum(n30_vals)/len(n30_vals) if n30_vals else 0.0,
        }

    summary["overall_primary"] = summary["by_Ts"]["Mon 01:00Z"]

    summary_path = "out/lb_lookback/summary.json"
    with open(summary_path, "w") as f:
        json.dump(summary, f, indent=2)
    print(f"Saved summary to {summary_path}")

    # Manifest
    manifest = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "files": {}
    }
    for p in [csv_path, summary_path, raw_logs_path, "out/lb_lookback/candles_manifest.json"]:
        if os.path.exists(p):
            with open(p, "rb") as f:
                content = f.read()
                manifest["files"][p] = {
                    "bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest()
                }
    for sym in symbols:
        cp = f"out/lb_lookback/raw_candles/{sym}_1h.json"
        if os.path.exists(cp):
            with open(cp, "rb") as f:
                content = f.read()
                manifest["files"][cp] = {
                    "bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest()
                }

    manifest_path = "out/lb_lookback/manifest.json"
    with open(manifest_path, "w") as f:
        json.dump(manifest, f, indent=2)
    print(f"Saved manifest to {manifest_path}")

if __name__ == "__main__":
    main()
