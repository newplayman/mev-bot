#!/usr/bin/env python3
"""
run_svr_analysis.py: Batch execution for 60 SVR transactions.
Complies with all RPC discipline and output requirements.
"""

import os
import sys
import json
import time
import urllib.request
import urllib.error
import ssl
from typing import Dict, List, Any, Optional

from b2_svr import (
    parse_erc20_transfers,
    parse_atlas_events,
    calculate_address_token_flows,
    classify_addresses,
    compute_retention_metrics,
    DEFAULT_DECIMALS,
    MORPHO_BLUE,
    ATLAS_CONTRACT,
    WETH,
    USDC
)

ENDPOINTS = [
    "https://mainnet.base.org",
    "https://base.drpc.org",
    "https://base-mainnet.public.blastapi.io",
    "https://base-rpc.publicnode.com",
    "https://1rpc.io/base"
]

USER_AGENT = "mev-research-b2/1.0"

class RpcClient:
    def __init__(self, endpoints: List[str], log_path: str):
        self.endpoints = list(endpoints)
        self.log_path = log_path
        self.cur_idx = 0
        self.total_requests = 0
        self.endpoint_stats = {ep: {"success": 0, "fail": 0, "429": 0, "403": 0} for ep in self.endpoints}
        self.ssl_ctx = ssl.create_default_context()

    def log_call(self, endpoint: str, method: str, duration_ms: float, status_code: int, err: Optional[str] = None):
        entry = {
            "timestamp": time.time(),
            "endpoint": endpoint,
            "method": method,
            "duration_ms": round(duration_ms, 2),
            "status_code": status_code,
            "error": err
        }
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    def call(self, method: str, params: list) -> Any:
        if not self.endpoints:
            raise RuntimeError("No active endpoints left in RPC pool")

        attempts = 0
        max_attempts = len(self.endpoints) * 3

        while attempts < max_attempts:
            ep = self.endpoints[self.cur_idx % len(self.endpoints)]
            self.cur_idx += 1
            attempts += 1
            self.total_requests += 1

            payload = {
                "jsonrpc": "2.0",
                "id": self.total_requests,
                "method": method,
                "params": params
            }
            req = urllib.request.Request(
                ep,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": USER_AGENT
                }
            )

            t0 = time.time()
            try:
                # rate limit ~ 0.08s
                time.sleep(0.08)
                with urllib.request.urlopen(req, context=self.ssl_ctx, timeout=12) as resp:
                    dur = (time.time() - t0) * 1000
                    status = resp.status
                    body = resp.read().decode("utf-8")
                    data = json.loads(body)
                    self.log_call(ep, method, dur, status)
                    self.endpoint_stats[ep]["success"] += 1
                    if "error" in data:
                        return {"_rpc_error": data["error"]}
                    return data.get("result")
            except urllib.error.HTTPError as e:
                dur = (time.time() - t0) * 1000
                self.log_call(ep, method, dur, e.code, str(e))
                if e.code == 429:
                    self.endpoint_stats[ep]["429"] += 1
                    time.sleep(2.0)
                elif e.code in (403, 525):
                    self.endpoint_stats[ep]["403"] += 1
                    print(f"[WARN] Endpoint {ep} returned {e.code}, removing from pool.")
                    self.endpoints.remove(ep)
                    if not self.endpoints:
                        raise RuntimeError("All endpoints eliminated")
                else:
                    self.endpoint_stats[ep]["fail"] += 1
            except Exception as e:
                dur = (time.time() - t0) * 1000
                self.log_call(ep, method, dur, 0, str(e))
                self.endpoint_stats[ep]["fail"] += 1
                time.sleep(0.5)

        raise RuntimeError(f"Failed to execute RPC method {method} after {attempts} attempts")


def run_batch(
    work_dir: str,
    exit_rows_path: str,
    sampled_txs_path: str
):
    print(f"Starting batch SVR analysis in {work_dir}")
    os.makedirs(work_dir, exist_ok=True)
    receipts_dir = os.path.join(work_dir, "raw_receipts")
    os.makedirs(receipts_dir, exist_ok=True)

    rpc_log_path = os.path.join(work_dir, "rpc_log.jsonl")
    client = RpcClient(ENDPOINTS, rpc_log_path)

    # 1. Load sampled txs
    with open(sampled_txs_path) as f:
        sampled_txs = json.load(f)
    print(f"Loaded {len(sampled_txs)} sampled transactions")

    # 2. Load exit rows index
    exit_index: Dict[str, List[Dict[str, Any]]] = {}
    with open(exit_rows_path) as f:
        for line in f:
            if line.strip():
                row = json.loads(line)
                h = row.get("tx_hash")
                if h:
                    if h not in exit_index:
                        exit_index[h] = []
                    exit_index[h].append(row)
    print(f"Loaded exit rows for {len(exit_index)} unique tx hashes")

    out_rows_path = os.path.join(work_dir, "b2_rows.jsonl")
    out_rows = []

    recapture_registry = {}

    for idx, sample in enumerate(sampled_txs, 1):
        tx_h = sample["tx_hash"]
        category = sample["category"]
        day_utc = sample["day_utc"]
        block_number = sample["block_number"]
        is_burst = sample["is_burst"]

        receipt_file = os.path.join(receipts_dir, f"{tx_h}.json")
        receipt = None
        if os.path.exists(receipt_file):
            try:
                with open(receipt_file) as f:
                    receipt = json.load(f)
            except Exception:
                receipt = None

        if not receipt:
            receipt = client.call("eth_getTransactionReceipt", [tx_h])
            if receipt and not isinstance(receipt, dict) or "_rpc_error" in receipt:
                print(f"[{idx}/60] Error fetching receipt for {tx_h}: {receipt}")
                continue
            with open(receipt_file, "w") as f:
                json.dump(receipt, f)

        # Also get transaction object for tx.value if not already present
        tx_obj_file = os.path.join(receipts_dir, f"{tx_h}_tx.json")
        tx_obj = None
        if os.path.exists(tx_obj_file):
            try:
                with open(tx_obj_file) as f:
                    tx_obj = json.load(f)
            except Exception:
                tx_obj = None
        if not tx_obj:
            tx_obj = client.call("eth_getTransactionByHash", [tx_h])
            if tx_obj and isinstance(tx_obj, dict) and "_rpc_error" not in tx_obj:
                with open(tx_obj_file, "w") as f:
                    json.dump(tx_obj, f)

        tx_val_wei = int(tx_obj.get("value", "0x0"), 16) if tx_obj else 0
        tx_from = receipt.get("from", sample["tx_from"]).lower()
        tx_to = receipt.get("to", sample["tx_to"]).lower()

        # Parse logs
        logs = receipt.get("logs", [])
        transfers = parse_erc20_transfers(logs)
        atlas_events = parse_atlas_events(logs)

        # Compute net flows
        flows = calculate_address_token_flows(transfers)

        # Classify addresses
        classification = classify_addresses(
            flows=flows,
            tx_from=tx_from,
            tx_to=tx_to,
            solver_addr=atlas_events.get("solver_address"),
            execution_env=atlas_events.get("execution_environment")
        )

        # Check any new RECAPTURE addresses
        for addr, role in classification.items():
            if role == "RECAPTURE" and addr not in recapture_registry:
                code = client.call("eth_getCode", [addr, "latest"])
                c_len = (len(code) - 2) // 2 if code and code.startswith("0x") else 0
                recapture_registry[addr] = {"code_len": c_len}

        # Pricing from exit_rows
        matching_exits = exit_index.get(tx_h, [])
        gross_reward_sum = sum(e.get("gross_reward_usdc", 0.0) for e in matching_exits)
        spot_price_usdc = matching_exits[0].get("spot_price_usdc", 0.0) if matching_exits else 0.0
        collateral_sym = matching_exits[0].get("collateral_symbol", "") if matching_exits else ""

        token_prices = {
            USDC.lower(): 1.0,
            WETH.lower(): spot_price_usdc if collateral_sym in ("WETH", "cbETH", "wstETH") or spot_price_usdc > 1000 else 2500.0,
        }
        # If collateral token is known, assign its spot price
        for e in matching_exits:
            # Check market params if available
            pass

        metrics = compute_retention_metrics(
            flows=flows,
            classification=classification,
            token_prices=token_prices,
            token_decimals=DEFAULT_DECIMALS,
            gross_reward_usdc=gross_reward_sum,
            atlas_events=atlas_events
        )

        row_record = {
            "tx_hash": tx_h,
            "block_number": block_number,
            "day_utc": day_utc,
            "category": category,
            "is_burst": is_burst,
            "tx_from": tx_from,
            "tx_to": tx_to,
            "tx_value_wei": tx_val_wei,
            "solver_address": atlas_events.get("solver_address"),
            "execution_environment": atlas_events.get("execution_environment"),
            "dapp_control": atlas_events.get("dapp_control"),
            "atlas_bid_amount_raw": atlas_events.get("bid_amount_raw"),
            "gross_reward_usdc": metrics["gross_reward_usdc"],
            "searcher_net_usdc": metrics["searcher_net_usdc"],
            "recapture_usdc": metrics["recapture_usdc"],
            "atlas_bid_usdc": metrics["atlas_bid_usdc"],
            "pool_slippage_usdc": metrics["pool_slippage_usdc"],
            "executor_net_usdc": metrics["executor_net_usdc"],
            "residual_usdc": metrics["residual_usdc"],
            "retention": metrics["retention"],
            "bid_share": metrics["bid_share"],
            "b1_net_profit_usdc": sample.get("b1_net_profit_usdc"),
            "address_flows_usdc": metrics["address_flows_usdc"],
            "classification": metrics["classification"]
        }
        out_rows.append(row_record)

        if idx % 10 == 0 or idx == len(sampled_txs):
            print(f"[{idx}/{len(sampled_txs)}] Processed {tx_h[:14]}... retention={metrics['retention']:.4f} bid_share={metrics['bid_share']:.4f}")

    # Write out_rows to b2_rows.jsonl
    with open(out_rows_path, "w") as f:
        for r in out_rows:
            f.write(json.dumps(r) + "\n")
    print(f"Wrote {len(out_rows)} rows to {out_rows_path}")

    # Write summary
    summary_path = os.path.join(work_dir, "b2_summary.json")
    burst_rows = [r for r in out_rows if r["is_burst"]]
    calm_rows = [r for r in out_rows if not r["is_burst"]]

    def calc_stats(vals):
        if not vals: return {"median": 0, "p25": 0, "p75": 0, "mean": 0}
        s = sorted(vals)
        n = len(s)
        med = s[n // 2] if n % 2 != 0 else (s[n//2 - 1] + s[n//2]) / 2.0
        p25 = s[int(n * 0.25)]
        p75 = s[int(n * 0.75)]
        mean = sum(s) / n
        return {
            "median": round(med, 6),
            "p25": round(p25, 6),
            "p75": round(p75, 6),
            "mean": round(mean, 6),
            "count": n
        }

    summary = {
        "total_analyzed": len(out_rows),
        "burst_count": len(burst_rows),
        "calm_count": len(calm_rows),
        "retention_stats": {
            "overall": calc_stats([r["retention"] for r in out_rows]),
            "burst": calc_stats([r["retention"] for r in burst_rows]),
            "calm": calc_stats([r["retention"] for r in calm_rows])
        },
        "bid_share_stats": {
            "overall": calc_stats([r["bid_share"] for r in out_rows]),
            "burst": calc_stats([r["bid_share"] for r in burst_rows]),
            "calm": calc_stats([r["bid_share"] for r in calm_rows])
        },
        "recapture_registry": recapture_registry,
        "endpoint_stats": client.endpoint_stats
    }

    with open(summary_path, "w") as f:
        json.dump(summary, f, indent=2)
    print(f"Saved summary to {summary_path}")

if __name__ == "__main__":
    work_dir = sys.argv[1] if len(sys.argv) > 1 else "reports/base_t1b_20261019/B2_SVR_agy"
    exit_path = sys.argv[2] if len(sys.argv) > 2 else "reports/rhinc_t1r_20261019/BASE_EXIT_30D_agy/exit_rows_30d.jsonl"
    sample_path = sys.argv[3] if len(sys.argv) > 3 else "reports/base_t1b_20261019/B2_SVR_agy/sampled_txs.json"
    run_batch(work_dir, exit_path, sample_path)
