"""Base Morpho Blue Liquidation Adjacency to Oracle Updates Measurement.

Measures intra-block adjacency (tx_index delta) between liquidation transactions
and the corresponding market oracle feed AnswerUpdated transactions.
Evaluates two independent datasets:
1. BASE_RECALL (170+ long-tail liquidations on 10/16-10/18)
2. BASE_HF_GT (100 crash-day liquidations on 10/08)
"""

from __future__ import annotations

import json
import math
import os
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Import Scheme A Oracle Resolver & Decoder
SCHEME_A_DIR = Path(__file__).resolve().parent.parent / "BASE_SCHEME_A"
sys.path.insert(0, str(SCHEME_A_DIR))
from scheme_a_evaluator import MarketOracleResolver, AnswerUpdatedDecoder, ANSWER_UPDATED_TOPIC

HERE = Path(__file__).resolve().parent
RECALL_FILE = HERE.parent / "BASE_RECALL" / "base_liquidations.jsonl"
HF_GT_FILE = HERE.parent / "BASE_HF_GT" / "hf_ground_truth.jsonl"
ADJACENCY_JSONL = HERE / "adjacency_rows.jsonl"
REPORT_MD = HERE / "REPORT_BASE_ADJ_CN.md"
RPC_LOG_PATH = HERE / "rpc_log.jsonl"
BLOCK_CACHE_PATH = HERE / "block_cache.json"

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko)"

# Multi-endpoint RPC pool configuration with strict per-endpoint rate limits
RPC_ENDPOINTS = [
    {"url": "https://mainnet.base.org", "min_interval": 0.30},
    {"url": "https://base.meowrpc.com", "min_interval": 0.30},
    {"url": "https://1rpc.io/base", "min_interval": 0.35},
    {"url": "https://gateway.tenderly.co/public/base", "min_interval": 0.35},
    {"url": "https://base-pokt.nodies.app", "min_interval": 0.35},
    {"url": "https://base.drpc.org", "min_interval": 0.50},
]


class RateLimitedRpcPool:
    """Manages multi-endpoint RPC calls with per-endpoint rate limits, cooldown, and rotation."""

    def __init__(self, endpoints: List[Dict[str, Any]], log_path: Path):
        self.endpoints = endpoints
        self.log_path = log_path
        self.last_used = {ep["url"]: 0.0 for ep in endpoints}
        self.cooldown_until = {ep["url"]: 0.0 for ep in endpoints}
        self.ep_index = 0
        self.total_requests = 0

    def _wait_for_slot(self, ep: Dict[str, Any]) -> None:
        min_int = ep.get("min_interval", 0.3)
        now = time.time()
        elapsed = now - self.last_used[ep["url"]]
        if elapsed < min_int:
            time.sleep(min_int - elapsed)
        self.last_used[ep["url"]] = time.time()

    def call(self, method: str, params: list, max_retries: int = 10) -> Any:
        attempts = 0
        last_err = None

        while attempts < max_retries:
            now = time.time()
            candidate_eps = [ep for ep in self.endpoints if self.cooldown_until[ep["url"]] <= now]
            if not candidate_eps:
                time.sleep(1.0)
                continue

            ep = candidate_eps[self.ep_index % len(candidate_eps)]
            self.ep_index += 1
            attempts += 1
            self.total_requests += 1

            self._wait_for_slot(ep)
            payload = json.dumps({"jsonrpc": "2.0", "id": self.total_requests, "method": method, "params": params}).encode()
            req = urllib.request.Request(
                ep["url"],
                data=payload,
                headers={"Content-Type": "application/json", "User-Agent": USER_AGENT}
            )
            t0 = time.time()
            try:
                with urllib.request.urlopen(req, timeout=8.0) as resp:
                    resp_bytes = resp.read()
                    elapsed = round(time.time() - t0, 3)
                    body = json.loads(resp_bytes)

                if "result" in body:
                    self._log_rpc(ep["url"], method, params, "OK", elapsed, None)
                    return body["result"]
                else:
                    err = body.get("error")
                    self._log_rpc(ep["url"], method, params, "RPC_ERROR", elapsed, str(err)[:200])
                    last_err = RuntimeError(f"RPC error from {ep['url']}: {err}")
                    self.cooldown_until[ep["url"]] = time.time() + 15.0
                    time.sleep(0.3)
            except urllib.error.HTTPError as he:
                elapsed = round(time.time() - t0, 3)
                self._log_rpc(ep["url"], method, params, f"HTTP_{he.code}", elapsed, str(he))
                last_err = he
                if he.code in (429, 403, 503, 520, 521, 525):
                    self.cooldown_until[ep["url"]] = time.time() + 20.0
                    time.sleep(0.5)
                else:
                    time.sleep(0.3)
            except Exception as ex:
                elapsed = round(time.time() - t0, 3)
                self._log_rpc(ep["url"], method, params, "EXC", elapsed, str(ex))
                self.cooldown_until[ep["url"]] = time.time() + 15.0
                last_err = ex
                time.sleep(0.3)

        raise RuntimeError(f"All retries failed for {method}. Last error: {last_err}")

    def _log_rpc(self, url: str, method: str, params: list, status: str, elapsed: float, err: Optional[str]) -> None:
        entry = {
            "time": datetime.now(timezone.utc).isoformat(),
            "url": url,
            "method": method,
            "status": status,
            "elapsed_s": elapsed,
        }
        if err:
            entry["error"] = err
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def compute_quantiles(values: List[float]) -> Dict[str, Any]:
    """Compute distribution statistics: min, P10, P25, median (P50), P75, P90, max, avg."""
    if not values:
        return {
            "count": 0,
            "min": None,
            "p10": None,
            "p25": None,
            "median": None,
            "p75": None,
            "p90": None,
            "max": None,
            "mean": None,
        }
    sorted_v = sorted(values)
    n = len(sorted_v)

    def quantile(p: float) -> float:
        if n == 1:
            return sorted_v[0]
        pos = p * (n - 1)
        idx = int(pos)
        rem = pos - idx
        if idx + 1 < n:
            return round(sorted_v[idx] * (1 - rem) + sorted_v[idx + 1] * rem, 4)
        return round(float(sorted_v[idx]), 4)

    return {
        "count": n,
        "min": round(sorted_v[0], 4),
        "p10": quantile(0.10),
        "p25": quantile(0.25),
        "median": quantile(0.50),
        "p75": quantile(0.75),
        "p90": quantile(0.90),
        "max": round(sorted_v[-1], 4),
        "mean": round(sum(sorted_v) / n, 4),
    }


def main():
    print("=== Starting Base Liquidation Adjacency Measurement ===")
    rpc_pool = RateLimitedRpcPool(RPC_ENDPOINTS, RPC_LOG_PATH)

    # 1. Load Datasets
    print(f"Loading RECALL from {RECALL_FILE}")
    recall_rows = []
    with open(RECALL_FILE, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                recall_rows.append(json.loads(line))
    print(f"Loaded {len(recall_rows)} RECALL rows")

    print(f"Loading HF_GT from {HF_GT_FILE}")
    hf_gt_rows = []
    with open(HF_GT_FILE, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                hf_gt_rows.append(json.loads(line))
    print(f"Loaded {len(hf_gt_rows)} HF_GT rows")

    # 2. Collect all distinct block numbers
    recall_blocks = set(r["block_number"] for r in recall_rows)
    hf_gt_blocks = set(r.get("block", r.get("block_number")) for r in hf_gt_rows)
    all_blocks = sorted(list(recall_blocks | hf_gt_blocks))
    print(f"Total distinct blocks to inspect: {len(all_blocks)} (RECALL: {len(recall_blocks)}, HF_GT: {len(hf_gt_blocks)})")

    # 3. Load or initialize block cache
    block_cache = {}
    if BLOCK_CACHE_PATH.exists():
        try:
            with open(BLOCK_CACHE_PATH, "r", encoding="utf-8") as f:
                block_cache = json.load(f)
            print(f"Loaded {len(block_cache)} blocks from cache")
        except Exception as e:
            print(f"Cache load failed: {e}, re-fetching")
            block_cache = {}

    # 4. Fetch missing blocks & AnswerUpdated logs
    missing_blocks = [b for b in all_blocks if str(b) not in block_cache]
    print(f"Blocks needing RPC fetch: {len(missing_blocks)}")

    for i, b in enumerate(missing_blocks):
        b_hex = hex(b)
        print(f"[{i+1}/{len(missing_blocks)}] Fetching block {b} ({b_hex})...")
        # eth_getBlockByNumber (fullTx=False to get tx hashes)
        block_data = rpc_pool.call("eth_getBlockByNumber", [b_hex, False])
        tx_hashes = [tx.lower() for tx in block_data.get("transactions", [])]
        total_txs = len(tx_hashes)

        # eth_getLogs for AnswerUpdated
        logs_data = rpc_pool.call(
            "eth_getLogs",
            [{
                "fromBlock": b_hex,
                "toBlock": b_hex,
                "topics": [ANSWER_UPDATED_TOPIC]
            }]
        )

        decoded_au_logs = []
        for l in logs_data:
            addr = l.get("address", "").lower()
            tx_idx = int(l.get("transactionIndex", "0x0"), 16)
            tx_hash = l.get("transactionHash", "").lower()
            try:
                dec = AnswerUpdatedDecoder.decode(l)
                decoded_au_logs.append({
                    "address": addr,
                    "tx_index": tx_idx,
                    "tx_hash": tx_hash,
                    "current_price_raw": dec.get("current_price_raw"),
                    "round_id": dec.get("round_id"),
                    "updated_at": dec.get("updated_at"),
                })
            except Exception:
                decoded_au_logs.append({
                    "address": addr,
                    "tx_index": tx_idx,
                    "tx_hash": tx_hash,
                    "current_price_raw": None,
                })

        block_cache[str(b)] = {
            "block_number": b,
            "total_txs": total_txs,
            "tx_hashes": tx_hashes,
            "answer_updated_logs": decoded_au_logs,
        }

        # Save cache every 10 blocks
        if (i + 1) % 10 == 0:
            with open(BLOCK_CACHE_PATH, "w", encoding="utf-8") as f:
                json.dump(block_cache, f)

    # Final save of block cache
    with open(BLOCK_CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(block_cache, f)
    print("Block cache complete.")

    # 5. Process RECALL Dataset
    print("\nProcessing RECALL Dataset...")
    processed_recall = []
    for r in recall_rows:
        b = r["block_number"]
        b_info = block_cache[str(b)]
        total_txs = b_info["total_txs"]
        liq_tx_hash = r["tx_hash"].lower()

        # Confirm tx_index
        if liq_tx_hash in b_info["tx_hashes"]:
            liq_tx_index = b_info["tx_hashes"].index(liq_tx_hash)
        else:
            liq_tx_index = r.get("tx_index", 0)

        mid = r.get("market_id", "").lower()
        res = MarketOracleResolver.resolve(mid)
        feed_addrs = res.get("feed_addresses", set())
        is_chainlink = res.get("is_chainlink", False)

        matching_au = [l for l in b_info["answer_updated_logs"] if l["address"] in feed_addrs]

        has_oracle_tx = len(matching_au) > 0
        oracle_tx_index = None
        oracle_tx_hash = None
        adjacency = None
        oracle_current_price = None
        trigger_analysis = ""

        if not is_chainlink:
            has_oracle_tx = False
            trigger_analysis = "UNKNOWN_NON_CHAINLINK_OR_UNREGISTERED_ORACLE"
        elif not matching_au:
            has_oracle_tx = False
            trigger_analysis = "NO_SAME_BLOCK_ORACLE_UPDATE (Accumulated prior block price or external)"
        else:
            # Pick the oracle update closest to (and ideally preceding) the liquidation
            preceding_au = [l for l in matching_au if l["tx_index"] <= liq_tx_index]
            if preceding_au:
                chosen_au = max(preceding_au, key=lambda x: x["tx_index"])
                trigger_analysis = "TRIGGERED_OR_PRECEDED_BY_SAME_BLOCK_FEED_UPDATE"
            else:
                # All oracle updates occurred after liquidation
                chosen_au = min(matching_au, key=lambda x: x["tx_index"])
                trigger_analysis = "SAME_BLOCK_FEED_UPDATE_POST_DATES_LIQUIDATION"

            oracle_tx_index = chosen_au["tx_index"]
            oracle_tx_hash = chosen_au["tx_hash"]
            oracle_current_price = chosen_au.get("current_price_raw")
            adjacency = liq_tx_index - oracle_tx_index

        rel_pos = round(liq_tx_index / total_txs, 6) if total_txs > 0 else 0.0

        row_out = {
            "dataset": "RECALL_LONG_TAIL",
            "block_number": b,
            "liq_tx_hash": liq_tx_hash,
            "liq_tx_index": liq_tx_index,
            "total_txs_in_block": total_txs,
            "liq_relative_pos": rel_pos,
            "market_id": mid,
            "market_name": f"{r.get('collateral_symbol')}/{r.get('loan_symbol')}",
            "is_chainlink_oracle": is_chainlink,
            "has_same_block_oracle_tx": has_oracle_tx,
            "oracle_tx_index": oracle_tx_index,
            "oracle_tx_hash": oracle_tx_hash,
            "adjacency": adjacency,
            "oracle_current_price": oracle_current_price,
            "matching_oracle_events_count": len(matching_au),
            "trigger_analysis": trigger_analysis,
            "borrower": r.get("borrower", "").lower(),
            "caller": r.get("caller", "").lower(),
            "priority_fee_gwei": r.get("priority_fee_per_gas_gwei"),
        }
        processed_recall.append(row_out)

    # 6. Process HF_GT Dataset
    print("Processing HF_GT Dataset...")
    processed_hf_gt = []
    for r in hf_gt_rows:
        b = r.get("block", r.get("block_number"))
        b_info = block_cache[str(b)]
        total_txs = b_info["total_txs"]
        liq_tx_hash = r.get("tx", "").lower()

        if liq_tx_hash in b_info["tx_hashes"]:
            liq_tx_index = b_info["tx_hashes"].index(liq_tx_hash)
        else:
            liq_tx_index = None

        mid = r.get("market_id", "").lower()
        res = MarketOracleResolver.resolve(mid)
        feed_addrs = res.get("feed_addresses", set())
        is_chainlink = res.get("is_chainlink", False)

        matching_au = [l for l in b_info["answer_updated_logs"] if l["address"] in feed_addrs]

        has_oracle_tx = len(matching_au) > 0
        oracle_tx_index = None
        oracle_tx_hash = None
        adjacency = None
        oracle_current_price = None
        trigger_analysis = ""

        if not is_chainlink:
            has_oracle_tx = False
            trigger_analysis = "UNKNOWN_NON_CHAINLINK_ORACLE"
        elif not matching_au:
            has_oracle_tx = False
            # Check HF_GT prior block status
            ch = r.get("scheme_a_trigger_channel")
            if ch == "prior_block_b_minus_1":
                trigger_analysis = "PRIOR_BLOCK_B_MINUS_1_TRIGGER (Oracle updated in block B-1, liquidatable entering B)"
            else:
                trigger_analysis = "NO_SAME_BLOCK_ORACLE_UPDATE (In-block trigger from non-feed tx or external push)"
        else:
            preceding_au = [l for l in matching_au if liq_tx_index is not None and l["tx_index"] <= liq_tx_index]
            if preceding_au:
                chosen_au = max(preceding_au, key=lambda x: x["tx_index"])
                trigger_analysis = "TRIGGERED_OR_PRECEDED_BY_SAME_BLOCK_FEED_UPDATE"
            else:
                chosen_au = min(matching_au, key=lambda x: x["tx_index"])
                trigger_analysis = "SAME_BLOCK_FEED_UPDATE_POST_DATES_LIQUIDATION"

            oracle_tx_index = chosen_au["tx_index"]
            oracle_tx_hash = chosen_au["tx_hash"]
            oracle_current_price = chosen_au.get("current_price_raw")
            if liq_tx_index is not None:
                adjacency = liq_tx_index - oracle_tx_index

        rel_pos = round(liq_tx_index / total_txs, 6) if (liq_tx_index is not None and total_txs > 0) else None

        row_out = {
            "dataset": "HF_GT_CRASH_DAY",
            "index": r.get("index"),
            "block_number": b,
            "liq_tx_hash": liq_tx_hash,
            "liq_tx_index": liq_tx_index,
            "total_txs_in_block": total_txs,
            "liq_relative_pos": rel_pos,
            "market_id": mid,
            "market_name": r.get("market_name"),
            "is_chainlink_oracle": is_chainlink,
            "has_same_block_oracle_tx": has_oracle_tx,
            "oracle_tx_index": oracle_tx_index,
            "oracle_tx_hash": oracle_tx_hash,
            "adjacency": adjacency,
            "oracle_current_price": oracle_current_price,
            "matching_oracle_events_count": len(matching_au),
            "trigger_analysis": trigger_analysis,
            "scheme_a_trigger_channel": r.get("scheme_a_trigger_channel"),
            "morpho_gt_b_status": r.get("morpho_gt_b_status"),
            "final_classification": r.get("final_classification"),
            "borrower": r.get("borrower", "").lower(),
        }
        processed_hf_gt.append(row_out)

    # 7. Write adjacency_rows.jsonl
    print(f"Writing all rows to {ADJACENCY_JSONL}")
    with open(ADJACENCY_JSONL, "w", encoding="utf-8") as f:
        for r in processed_recall:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
        for r in processed_hf_gt:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"Saved {len(processed_recall) + len(processed_hf_gt)} rows to {ADJACENCY_JSONL}")

    # 8. Compute Statistics Separately
    def analyze_group(name: str, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        total = len(rows)
        with_oracle = [r for r in rows if r["has_same_block_oracle_tx"] and r["adjacency"] is not None]
        without_oracle = [r for r in rows if not r["has_same_block_oracle_tx"]]

        adj_values = [r["adjacency"] for r in with_oracle]
        adj_positive = [v for v in adj_values if v >= 0]

        rel_pos_values = [r["liq_relative_pos"] for r in rows if r["liq_relative_pos"] is not None]
        total_txs_values = [r["total_txs_in_block"] for r in rows]
        liq_index_values = [r["liq_tx_index"] for r in rows if r["liq_tx_index"] is not None]

        # Adjacency thresholds on the subset that has same-block oracle updates
        n_with = len(with_oracle)
        le_1 = sum(1 for v in adj_positive if v <= 1)
        le_3 = sum(1 for v in adj_positive if v <= 3)
        le_10 = sum(1 for v in adj_positive if v <= 10)

        # Also as proportion of total sample
        return {
            "name": name,
            "total_samples": total,
            "with_same_block_oracle_count": n_with,
            "with_same_block_oracle_pct": round(n_with / total * 100, 2) if total else 0,
            "without_same_block_oracle_count": len(without_oracle),
            "without_same_block_oracle_pct": round(len(without_oracle) / total * 100, 2) if total else 0,
            "adjacency_stats": compute_quantiles(adj_values),
            "adjacency_positive_stats": compute_quantiles(adj_positive),
            "le_1_count": le_1,
            "le_1_pct_of_with_oracle": round(le_1 / n_with * 100, 2) if n_with else 0,
            "le_1_pct_of_total": round(le_1 / total * 100, 2) if total else 0,
            "le_3_count": le_3,
            "le_3_pct_of_with_oracle": round(le_3 / n_with * 100, 2) if n_with else 0,
            "le_3_pct_of_total": round(le_3 / total * 100, 2) if total else 0,
            "le_10_count": le_10,
            "le_10_pct_of_with_oracle": round(le_10 / n_with * 100, 2) if n_with else 0,
            "le_10_pct_of_total": round(le_10 / total * 100, 2) if total else 0,
            "relative_pos_stats": compute_quantiles(rel_pos_values),
            "total_txs_stats": compute_quantiles(total_txs_values),
            "liq_index_stats": compute_quantiles(liq_index_values),
        }

    stats_recall = analyze_group("RECALL_LONG_TAIL", processed_recall)
    stats_hf_gt = analyze_group("HF_GT_CRASH_DAY", processed_hf_gt)

    print("\n=== RECALL STATS ===")
    print(json.dumps(stats_recall, indent=2))

    print("\n=== HF_GT STATS ===")
    print(json.dumps(stats_hf_gt, indent=2))

    # Return stats for report generation
    return stats_recall, stats_hf_gt, processed_recall, processed_hf_gt


if __name__ == "__main__":
    main()
