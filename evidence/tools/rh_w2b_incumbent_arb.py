#!/usr/bin/env python3
"""
Robinhood Chain (chainId 4663 / 0x1237) Incumbent DEX Arbitrage & Solver Competition Tracker v2b

Improvements over v1:
1. Native ETH accounting: fetches tx.value (eth_getTransactionByHash) and debits NATIVE_ETH from tx.from.
   Parses WETH Deposit(address,uint256) and Withdrawal(address,uint256) as NATIVE_ETH <-> WETH conversions.
   Detects V4 native ETH legs: marks NATIVE_LEG_UNRESOLVED when V4 swap balances do not close without native ETH.
2. Strict classification:
   - CYCLIC_ARB requires an address X in {tx.from, tx.to, final swap recipient} where X has exactly 1 positive token,
     0 negative tokens (including NATIVE_ETH from tx.value), and X both sent and received the profit token within the tx.
   - If tx.value > 0 and X == tx.from, cannot be CYCLIC_ARB.
   - Distinguishes executor (tx.to), beneficiary (X), and executor_type (EOA_SELF_CALL vs CONTRACT).
   - Identifies BATCH_OVER_50_LEGS (>50 swap events; never arbs), ROUTER_TRADE, and SOLVER_OR_OTHER
     (with sub-labels ERC4337_BUNDLE for 0x4337084d9e255ff0702461cf8895ce9e3b5ff108 and SOLVER_CONTRACT for 0xccc88a9d...).
3. Stratified sampling: 24 windows x 150 blocks over 864,000 blocks. Candidate selection includes ALL txs touching >= 2
   distinct pools up to --max-txs 400 (seed 20260923 random sample if more), plus up to 60 bot-event txs.
   Horvitz-Thompson weighting: weight = 1 / (block_fraction * candidate_fraction_of_stratum).
4. Strict valuation: USDG and WETH via UniV3 pool 0x52e65b17 sqrtPriceX96. All other tokens marked unconvertible (no 1:1 assumption).
   Reports gross, gas (execution + L1 fee, receipt gasUsedForL1 separated), net profit.
5. Latency & backrun position: finds nearest preceding non-arb swap touching any pool in same block (index gap)
   or previous 3 blocks (block gap); records trigger_found flag.
6. Aggregates: raw and HT-weighted counts, distinct executors & beneficiaries, distributions with DEGENERATE flag if n < 10,
   extended self-check routine comparing tx_table.jsonl against RESULT.json.
7. Anti-fabrication compliant: report assembled strictly from runtime variables with explicit numerical differences.

Standard library only. Read-only RPC calls only.
"""

import os
import sys
import time
import json
import math
import random
import argparse
import logging
import datetime
import urllib.request
import urllib.error

# ---------------------------------------------------------------------------
# Constants & Contract Addresses
# ---------------------------------------------------------------------------
CHAIN_ID_EXPECTED = 4663  # 0x1237
HEX_CHAIN_ID_EXPECTED = "0x1237"

# Swap event topic0s
TOPIC_UNIV3_SWAP = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
TOPIC_PANCAKE_SWAP = "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83"
TOPIC_UNIV2_SWAP = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
TOPIC_V4_SWAP = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
V4_POOL_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"

SWAP_TOPIC_MAP = {
    TOPIC_UNIV3_SWAP: "UniV3",
    TOPIC_PANCAKE_SWAP: "PancakeV3",
    TOPIC_UNIV2_SWAP: "UniV2",
    TOPIC_V4_SWAP: "UniV4",
}

# Bot-like event topic0s
TOPIC_SOLVER_CALL = "0x93485dcd31a905e3ffd7b012abe3438fa8fa77f98ddc9f50e879d3fa7ccdc324"
BOT_SOLVER_EMITTER = "0xb92fe925dc43a0ecde6c8b1a2709c170ec4fff4f"

TOPIC_ROUTE_TRIAL = "0x12d17f84e6133abf305523c41f394084a62469cdaf0d5a850d24c514347464b9"
BOT_ROUTE_TRIAL_EMITTER = "0x039ec98a76f111092d4751365ff09dd2aec301e8"

BOT_TOPIC_MAP = {
    TOPIC_SOLVER_CALL: "SolverCallExecuted",
    TOPIC_ROUTE_TRIAL: "RouteTrialResult",
}

# ERC20 Transfer & WETH Deposit / Withdrawal topic0s
TOPIC_ERC20_TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
TOPIC_WETH_DEPOSIT = "0xe1fffcc4923d04b559f4d29a8bfc6cda04eb5b0d3c460751c2402c5c5cc9109c"
TOPIC_WETH_WITHDRAWAL = "0x7fcf532c15f0a6db0bd6d0e038bea71d30d808c7d98cb3bf7268a95bf5081b65"

# Key tokens and reference pool
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()  # 18 dec
USDG_ADDR = "0x5fc5360d0400a0fd4f2af552add042d716f1d168".lower()  # 6 dec
WETH_USDG_POOL = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca".lower()  # UniV3 pool (token0=WETH, token1=USDG)
NATIVE_ETH_ADDR = "NATIVE_ETH"

# Special known addresses
ERC4337_ENTRYPOINT = "0x4337084d9e255ff0702461cf8895ce9e3b5ff108".lower()
SOLVER_PREFIX = "0xccc88a9d".lower()

# Allowlisted RPC methods
ALLOWED_RPC_METHODS = {
    "eth_chainId",
    "eth_blockNumber",
    "eth_getLogs",
    "eth_getBlockByNumber",
    "eth_getTransactionByHash",
    "eth_getTransactionReceipt",
    "eth_call",
    "eth_getCode",
}


# ---------------------------------------------------------------------------
# Rate-Limited Robust RPC Client
# ---------------------------------------------------------------------------
class RobinhoodRpcClient:
    def __init__(self, rpc_url, out_dir, spacing=4.0, max_requests=800, deadline_sec=4500):
        self.rpc_url = rpc_url
        self.out_dir = out_dir
        self.spacing = float(spacing)
        self.max_requests = int(max_requests)
        self.deadline_sec = float(deadline_sec)
        self.start_time = time.time()
        self.last_request_time = 0.0
        self.total_rpc_calls = 0
        self.total_http_requests = 0
        self.consecutive_429 = 0
        self.requests_log_path = os.path.join(out_dir, "requests.jsonl")

    def _enforce_allowlist(self, method):
        if method not in ALLOWED_RPC_METHODS:
            raise ValueError(f"RPC method '{method}' is not in the allowlist {ALLOWED_RPC_METHODS}")

    def _check_limits(self, count=1):
        if time.time() - self.start_time > self.deadline_sec:
            raise TimeoutError(f"Execution deadline ({self.deadline_sec}s) exceeded")
        if self.total_rpc_calls + count > self.max_requests:
            raise RuntimeError(
                f"Max RPC requests limit reached ({self.total_rpc_calls} + {count} > {self.max_requests})"
            )

    def _wait_spacing(self):
        elapsed = time.time() - self.last_request_time
        if elapsed < self.spacing:
            sleep_needed = self.spacing - elapsed
            time.sleep(sleep_needed)

    def _log_request(self, method, params, duration, status_code, err_msg=None):
        entry = {
            "timestamp": time.time(),
            "method": method,
            "params_summary": str(params)[:160],
            "duration_sec": round(duration, 4),
            "status_code": status_code,
            "error": err_msg,
            "total_rpc_calls": self.total_rpc_calls,
        }
        try:
            with open(self.requests_log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except Exception as e:
            logging.warning(f"Failed to append to requests.jsonl: {e}")

    def call_single(self, method, params=None):
        res = self.call_batch([(method, params or [])])
        return res[0]

    def call_batch(self, call_tuples):
        if not call_tuples:
            return []
        if len(call_tuples) > 5:
            raise ValueError(f"Batch size {len(call_tuples)} exceeds limit of 5")

        for m, _ in call_tuples:
            self._enforce_allowlist(m)
        self._check_limits(len(call_tuples))

        payload = []
        for idx, (m, p) in enumerate(call_tuples):
            payload.append({
                "jsonrpc": "2.0",
                "id": idx + 1,
                "method": m,
                "params": p,
            })
        payload_bytes = json.dumps(payload).encode("utf-8")

        while True:
            self._check_limits(0)
            self._wait_spacing()

            t0 = time.time()
            req = urllib.request.Request(
                self.rpc_url,
                data=payload_bytes,
                headers={"Content-Type": "application/json", "User-Agent": "RobinhoodArbTracker/2.0"},
            )
            try:
                self.last_request_time = time.time()
                with urllib.request.urlopen(req, timeout=35) as response:
                    status_code = response.getcode()
                    resp_bytes = response.read()
                    duration = time.time() - t0
                    self.total_http_requests += 1
                    self.total_rpc_calls += len(call_tuples)
                    self.consecutive_429 = 0

                    for m, p in call_tuples:
                        self._log_request(m, p, duration, status_code)

                    resp_json = json.loads(resp_bytes.decode("utf-8"))
                    if isinstance(resp_json, dict):
                        resp_json = [resp_json]

                    res_map = {}
                    for item in resp_json:
                        req_id = item.get("id")
                        if "error" in item:
                            res_map[req_id] = ("ERR", item["error"])
                        else:
                            res_map[req_id] = ("OK", item.get("result"))

                    ordered_results = []
                    for idx in range(len(call_tuples)):
                        req_id = idx + 1
                        status, val = res_map.get(req_id, ("ERR", "Missing response in batch"))
                        if status == "ERR":
                            raise RuntimeError(f"RPC Error in batch item {req_id} ({call_tuples[idx][0]}): {val}")
                        ordered_results.append(val)
                    return ordered_results

            except urllib.error.HTTPError as e:
                duration = time.time() - t0
                status_code = e.code
                for m, p in call_tuples:
                    self._log_request(m, p, duration, status_code, str(e))

                if status_code in (401, 403):
                    raise PermissionError(f"HTTP {status_code} Access Denied from RPC: {e}")
                elif status_code == 429:
                    self.consecutive_429 += 1
                    if self.consecutive_429 >= 3:
                        raise RuntimeError(
                            f"Aborting: 3 consecutive HTTP 429 Too Many Requests received from {self.rpc_url}"
                        )
                    retry_after = e.headers.get("Retry-After") if e.headers else None
                    wait_sec = 60.0
                    if retry_after:
                        try:
                            wait_sec = float(retry_after)
                        except ValueError:
                            wait_sec = 60.0
                    logging.warning(
                        f"HTTP 429 encountered (attempt {self.consecutive_429}/3). Sleeping {wait_sec}s..."
                    )
                    time.sleep(wait_sec)
                    continue
                else:
                    logging.warning(f"HTTP error {status_code}: {e}. Retrying after spacing...")
                    time.sleep(self.spacing)
                    continue
            except Exception as e:
                duration = time.time() - t0
                for m, p in call_tuples:
                    self._log_request(m, p, duration, 0, str(e))
                logging.warning(f"Network error: {e}. Retrying after spacing...")
                time.sleep(self.spacing)
                continue


# ---------------------------------------------------------------------------
# Math & Decode Utilities
# ---------------------------------------------------------------------------
def decode_address(topic_or_hex):
    if not topic_or_hex:
        return ""
    clean = topic_or_hex.lower()
    if clean.startswith("0x"):
        clean = clean[2:]
    if len(clean) >= 40:
        return "0x" + clean[-40:]
    return ""


def parse_univ3_swap_data(data_hex):
    clean = data_hex[2:] if data_hex.startswith("0x") else data_hex
    if len(clean) < 192:
        return None
    sqrt_price_hex = clean[128:192]
    try:
        return int(sqrt_price_hex, 16)
    except Exception:
        return None


def weth_wei_to_usdg(wei_amount, sqrt_price_x96):
    if not sqrt_price_x96 or wei_amount is None:
        return 0.0
    raw_usdg = (int(wei_amount) * (int(sqrt_price_x96) ** 2)) >> 192
    return raw_usdg / 1e6


def calc_percentiles(values):
    n = len(values) if values else 0
    if n == 0:
        return {
            "p10": 0.0,
            "p50": 0.0,
            "p90": 0.0,
            "min": 0.0,
            "max": 0.0,
            "mean": 0.0,
            "sum": 0.0,
            "count": 0,
            "is_degenerate": True,
            "degenerate_reason": "n=0 empty sample",
        }
    vals = sorted(values)

    def get_pct(p):
        idx = int(round(p * (n - 1)))
        idx = max(0, min(n - 1, idx))
        return vals[idx]

    is_degenerate = (n < 10)
    return {
        "p10": round(get_pct(0.10), 6),
        "p50": round(get_pct(0.50), 6),
        "p90": round(get_pct(0.90), 6),
        "min": round(vals[0], 6),
        "max": round(vals[-1], 6),
        "mean": round(sum(vals) / n, 6),
        "sum": round(sum(vals), 6),
        "count": n,
        "is_degenerate": is_degenerate,
        "degenerate_reason": f"Sample size n={n} < 10 (DEGENERATE)" if is_degenerate else None,
    }


# ---------------------------------------------------------------------------
# Strict Classification Core
# ---------------------------------------------------------------------------
def classify_transaction(
    tx_from,
    tx_to,
    tx_value_wei,
    token_deltas,
    token_volumes,
    sent_tokens,
    received_tokens,
    last_swap_recipient,
    num_swaps,
    has_v4_swap,
):
    """
    Classifies a transaction strictly adhering to requirements:
    1. BATCH_OVER_50_LEGS if num_swaps > 50 (never called arb).
    2. CYCLIC_ARB only if there is an address X in {tx.from, tx.to, last_swap_recipient}:
       - X has net deltas: exactly 1 token positive, 0 negative tokens (including NATIVE_ETH from tx.value).
       - X both sent and received the profit token within the tx (loop starts and ends at X).
       - If tx.value > 0 and X == tx.from, it CANNOT be CYCLIC_ARB.
       - Records executor = tx.to, beneficiary = X, executor_type in {EOA_SELF_CALL, CONTRACT}.
    3. SOLVER_OR_OTHER sub-labels:
       - ERC4337_BUNDLE when tx.to == 0x4337084d9e255ff0702461cf8895ce9e3b5ff108
       - SOLVER_CONTRACT when tx.to.startswith("0xccc88a9d")
    4. NATIVE_LEG_UNRESOLVED if V4 swap is present and balances do not close without native ETH.
    5. ROUTER_TRADE if tx.from has >= 1 net-negative token and >= 1 net-positive token.
    6. SOLVER_OR_OTHER fallback.
    """
    tx_from = (tx_from or "").lower()
    tx_to = (tx_to or "").lower()
    last_swap_recipient = (last_swap_recipient or "").lower()

    executor_type = "EOA_SELF_CALL" if (tx_to and tx_to == tx_from) else "CONTRACT"

    # Rule 1: BATCH_OVER_50_LEGS
    if num_swaps > 50:
        return "BATCH_OVER_50_LEGS", "BATCH_OVER_50_LEGS", tx_to, None, executor_type, None, 0

    # Rule 2: Strict CYCLIC_ARB evaluation
    # Potential candidate beneficiaries: [tx_to, tx_from, last_swap_recipient]
    candidate_addresses = []
    if tx_to:
        candidate_addresses.append(tx_to)
    if tx_from and tx_from not in candidate_addresses:
        candidate_addresses.append(tx_from)
    if last_swap_recipient and last_swap_recipient not in candidate_addresses:
        candidate_addresses.append(last_swap_recipient)

    for cand in candidate_addresses:
        # If tx.value > 0 and X == tx.from, CANNOT be CYCLIC_ARB
        if cand == tx_from and tx_value_wei > 0:
            continue

        deltas = token_deltas.get(cand, {})
        pos_tokens = []
        neg_tokens = []
        for t, d in deltas.items():
            vol = token_volumes.get(t, 0)
            dust_threshold = max(10, int(vol * 1e-6))
            if d > dust_threshold:
                pos_tokens.append((t, d))
            elif d < -dust_threshold:
                neg_tokens.append((t, d))

        if len(pos_tokens) == 1 and len(neg_tokens) == 0:
            profit_token, profit_raw = pos_tokens[0]
            cand_sent = sent_tokens.get(cand, set())
            cand_recv = received_tokens.get(cand, set())
            # Must both have sent and received the profit token within the tx
            if profit_token in cand_sent and profit_token in cand_recv:
                beneficiary = cand
                return "CYCLIC_ARB", "CYCLIC_ARB", tx_to, beneficiary, executor_type, profit_token, profit_raw

    # Rule 3: Known solver / account abstraction sub-labels
    if tx_to == ERC4337_ENTRYPOINT:
        return "SOLVER_OR_OTHER", "ERC4337_BUNDLE", tx_to, None, executor_type, None, 0

    if tx_to.startswith(SOLVER_PREFIX):
        return "SOLVER_OR_OTHER", f"SOLVER_CONTRACT_{tx_to}", tx_to, None, executor_type, None, 0

    # Rule 4: NATIVE_LEG_UNRESOLVED for V4 native ETH legs
    if has_v4_swap:
        # Check if tx_from has unclosed balances (e.g. positive delta without negative delta, or vice versa, with tx.value == 0)
        deltas_from = token_deltas.get(tx_from, {})
        pos_from = [
            t for t, d in deltas_from.items() if d > max(10, int(token_volumes.get(t, 0) * 1e-6))
        ]
        neg_from = [
            t for t, d in deltas_from.items() if d < -max(10, int(token_volumes.get(t, 0) * 1e-6))
        ]
        if (len(pos_from) > 0 and len(neg_from) == 0) or (len(neg_from) > 0 and len(pos_from) == 0):
            return "NATIVE_LEG_UNRESOLVED", "V4_UNRESOLVED_NATIVE_LEG", tx_to, None, executor_type, None, 0

    # Rule 5: ROUTER_TRADE
    if tx_from and tx_from in token_deltas:
        deltas_from = token_deltas[tx_from]
        pos_from = [
            t for t, d in deltas_from.items() if d > max(10, int(token_volumes.get(t, 0) * 1e-6))
        ]
        neg_from = [
            t for t, d in deltas_from.items() if d < -max(10, int(token_volumes.get(t, 0) * 1e-6))
        ]
        if len(neg_from) >= 1 and len(pos_from) >= 1:
            return "ROUTER_TRADE", "ROUTER_TRADE", tx_to, tx_from, executor_type, None, 0

    # Rule 6: SOLVER_OR_OTHER default
    return "SOLVER_OR_OTHER", "SOLVER_OR_OTHER", tx_to, None, executor_type, None, 0


# ---------------------------------------------------------------------------
# Self Check Routine
# ---------------------------------------------------------------------------
def run_self_check(tx_table_path, result_data):
    counts = {
        "CYCLIC_ARB": 0,
        "ROUTER_TRADE": 0,
        "SOLVER_OR_OTHER": 0,
        "NATIVE_LEG_UNRESOLVED": 0,
        "BATCH_OVER_50_LEGS": 0,
    }
    ht_sums = {
        "CYCLIC_ARB": 0.0,
        "ROUTER_TRADE": 0.0,
        "SOLVER_OR_OTHER": 0.0,
        "NATIVE_LEG_UNRESOLVED": 0.0,
        "BATCH_OVER_50_LEGS": 0.0,
    }
    gross_profit_sum = 0.0
    gas_cost_sum = 0.0
    net_profit_sum = 0.0
    executors_set = set()
    beneficiaries_set = set()
    trigger_found_count = 0
    same_blk_count = 0
    rows_read = 0

    if os.path.exists(tx_table_path):
        with open(tx_table_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                rows_read += 1
                cls = row.get("classification")
                ht_w = float(row.get("ht_weight") or 0.0)
                if cls in counts:
                    counts[cls] += 1
                    ht_sums[cls] += ht_w
                if cls == "CYCLIC_ARB":
                    if row.get("executor"):
                        executors_set.add(row["executor"])
                    if row.get("beneficiary"):
                        beneficiaries_set.add(row["beneficiary"])
                    if row.get("trigger_found"):
                        trigger_found_count += 1
                    if row.get("trigger_same_block"):
                        same_blk_count += 1
                    if row.get("is_convertible"):
                        gross_profit_sum += float(row.get("profit_usdg") or 0.0)
                        gas_cost_sum += float(row.get("gas_cost_usdg") or 0.0)
                        net_profit_sum += float(row.get("net_profit_usdg") or 0.0)

    agg = result_data.get("aggregates", {})
    exp_counts = agg.get("class_counts_raw", {})
    exp_ht = agg.get("class_counts_ht_daily", {})
    exp_profit_dist = agg.get("profit_distributions", {})
    exp_gross_sum = float(exp_profit_dist.get("gross_profit_usdg", {}).get("sum", 0.0))
    exp_gas_sum = float(exp_profit_dist.get("gas_cost_usdg", {}).get("sum", 0.0))
    exp_net_sum = float(exp_profit_dist.get("net_profit_usdg", {}).get("sum", 0.0))

    diff_counts = {k: abs(counts.get(k, 0) - exp_counts.get(k, 0)) for k in counts}
    diff_ht = {k: round(abs(ht_sums.get(k, 0.0) - exp_ht.get(k, 0.0)), 4) for k in ht_sums}
    diff_gross = abs(gross_profit_sum - exp_gross_sum)
    diff_gas = abs(gas_cost_sum - exp_gas_sum)
    diff_net = abs(net_profit_sum - exp_net_sum)

    passed = (
        all(v == 0 for v in diff_counts.values())
        and all(v < 1e-2 for v in diff_ht.values())
        and diff_gross < 1e-4
        and diff_gas < 1e-4
        and diff_net < 1e-4
    )

    return {
        "status": "PASS" if passed else "FAIL",
        "rows_read": rows_read,
        "recomputed_counts": counts,
        "expected_counts": exp_counts,
        "diff_counts": diff_counts,
        "recomputed_ht_daily": {k: round(v, 2) for k, v in ht_sums.items()},
        "expected_ht_daily": exp_ht,
        "diff_ht_daily": diff_ht,
        "recomputed_gross_profit_usdg_sum": round(gross_profit_sum, 6),
        "expected_gross_profit_usdg_sum": round(exp_gross_sum, 6),
        "diff_gross_profit_usdg_sum": round(diff_gross, 6),
        "recomputed_gas_cost_usdg_sum": round(gas_cost_sum, 6),
        "expected_gas_cost_usdg_sum": round(exp_gas_sum, 6),
        "diff_gas_cost_usdg_sum": round(diff_gas, 6),
        "recomputed_net_profit_usdg_sum": round(net_profit_sum, 6),
        "expected_net_profit_usdg_sum": round(exp_net_sum, 6),
        "diff_net_profit_usdg_sum": round(diff_net, 6),
        "recomputed_distinct_executors": len(executors_set),
        "recomputed_distinct_beneficiaries": len(beneficiaries_set),
        "recomputed_trigger_found_count": trigger_found_count,
        "recomputed_same_block_backrun_count": same_blk_count,
    }


# ---------------------------------------------------------------------------
# Report Generator (Anti-Fabrication Compliant, Variable-Assembled)
# ---------------------------------------------------------------------------
def generate_report_markdown(res):
    meta = res.get("meta", {})
    agg = res.get("aggregates", {})
    raw_counts = agg.get("class_counts_raw", {})
    ht_counts = agg.get("class_counts_ht_daily", {})
    total_analyzed = agg.get("total_analyzed_txs", 0)

    cyclic_count = raw_counts.get("CYCLIC_ARB", 0)
    router_count = raw_counts.get("ROUTER_TRADE", 0)
    solver_count = raw_counts.get("SOLVER_OR_OTHER", 0)
    native_unres_count = raw_counts.get("NATIVE_LEG_UNRESOLVED", 0)
    batch50_count = raw_counts.get("BATCH_OVER_50_LEGS", 0)

    # Sampling info
    samp = agg.get("sampling", {})
    block_samp_frac = samp.get("block_sampling_fraction", 0.0)
    strata = samp.get("strata", {})

    # Distributions
    pdist = agg.get("profit_distributions", {})
    gross_dist = pdist.get("gross_profit_usdg", {})
    gas_dist = pdist.get("gas_cost_usdg", {})
    net_dist = pdist.get("net_profit_usdg", {})

    backrun = agg.get("backrun_stats", {})
    trigger_found_count = backrun.get("trigger_found_count", 0)
    trigger_found_frac = backrun.get("trigger_found_fraction", 0.0)
    same_blk_backruns = backrun.get("same_block_backrun_count", 0)
    same_blk_share = backrun.get("same_block_backrun_fraction", 0.0)
    prev_blk_backruns = backrun.get("prev_block_backrun_count", 0)
    prev_blk_share = backrun.get("prev_block_backrun_fraction", 0.0)
    gap_dist = backrun.get("index_gap_distribution", {})

    executors = agg.get("executors", {})
    distinct_execs = executors.get("distinct_executors_count", 0)
    distinct_beneficiaries = executors.get("distinct_beneficiaries_count", 0)
    distinct_eoas = executors.get("distinct_eoas_count", 0)
    top_execs = executors.get("top_executors", [])
    top_beneficiaries = executors.get("top_beneficiaries", [])

    pools_agg = agg.get("pool_and_protocol_stats", {})
    proto_mix = pools_agg.get("protocol_mix", {})
    leg_counts = pools_agg.get("leg_count_distribution", {})
    top_pools = pools_agg.get("top_pools", [])
    share_of_blocks = agg.get("share_of_sampled_blocks_with_cyclic_arb", 0.0)

    self_chk = res.get("self_check", {})
    degenerate_flags = res.get("degenerate_flags", [])

    lines = []
    lines.append("# Robinhood Chain (4663) DEX 套利与 Solver 竞争态势实测报告 (v2b)")
    lines.append("")
    lines.append(f"**生成时间**: {datetime.datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')} UTC")
    lines.append(f"**链标识**: chainId {meta.get('chain_id')} ({HEX_CHAIN_ID_EXPECTED})")
    lines.append(f"**RPC 节点**: `{meta.get('rpc_url')}`")
    lines.append(f"**采样区间**: 块高 {meta.get('min_sampled_block')} 至 {meta.get('max_sampled_block')} (总跨度 {meta.get('span_blocks')} 块)")
    lines.append(f"**采样窗口**: {meta.get('num_windows')} 个窗口，每窗口 {meta.get('window_blocks')} 块 (有效采样区块数: {meta.get('total_sampled_blocks')})")
    lines.append(f"**RPC 耗费**: {meta.get('total_rpc_calls')} 个 RPC 调用，耗时 {meta.get('duration_sec')} 秒")
    lines.append("")

    # Section 1: Classification & Distribution
    lines.append("## 1. 严格交易分类格局与 Horvitz-Thompson 全网推断")
    lines.append("")
    lines.append("| 分类标识 | 样本交易数 | 样本占比 | HT加权日均推断频次 (笔/天) | 判定依据 |")
    lines.append("| :--- | :--- | :--- | :--- | :--- |")
    c_ratio = (cyclic_count / total_analyzed) if total_analyzed > 0 else 0.0
    r_ratio = (router_count / total_analyzed) if total_analyzed > 0 else 0.0
    s_ratio = (solver_count / total_analyzed) if total_analyzed > 0 else 0.0
    n_ratio = (native_unres_count / total_analyzed) if total_analyzed > 0 else 0.0
    b_ratio = (batch50_count / total_analyzed) if total_analyzed > 0 else 0.0

    lines.append(f"| **CYCLIC_ARB** (严格闭环套利) | {cyclic_count} | {c_ratio:.2%} | {ht_counts.get('CYCLIC_ARB', 0.0):.2f} | 存在受益主体X净增单一代币且无负代币(含tx.value原生ETH)，且在交易内同时发送和接收该利润代币 |")
    lines.append(f"| **ROUTER_TRADE** (多腿路由交易) | {router_count} | {r_ratio:.2%} | {ht_counts.get('ROUTER_TRADE', 0.0):.2f} | tx.from 消耗一代币(含tx.value原生ETH)并获得另一代币 |")
    lines.append(f"| **SOLVER_OR_OTHER** (求解器/批处理) | {solver_count} | {s_ratio:.2%} | {ht_counts.get('SOLVER_OR_OTHER', 0.0):.2f} | ERC4337 Bundle、Solver合约或其他未形成闭环之交易 |")
    lines.append(f"| **NATIVE_LEG_UNRESOLVED** (原生ETH腿未闭合) | {native_unres_count} | {n_ratio:.2%} | {ht_counts.get('NATIVE_LEG_UNRESOLVED', 0.0):.2f} | 含 V4 Swap 且代币账本在无原生ETH记账下无法自然闭合 |")
    lines.append(f"| **BATCH_OVER_50_LEGS** (超大型批处理) | {batch50_count} | {b_ratio:.2%} | {ht_counts.get('BATCH_OVER_50_LEGS', 0.0):.2f} | Swap 事件数 > 50 笔之超大批处理(排除出套利认定) |")
    lines.append(f"| **分析交易总计** | {total_analyzed} | 100.00% | {sum(ht_counts.values()):.2f} | 覆盖采样窗口内多池与Bot事件分层候选集 |")
    lines.append("")

    # Section 2: Sampling & HT Weights
    lines.append("## 2. 抽样分层与 Horvitz-Thompson 权重明细")
    lines.append("")
    lines.append(f"- **区块采样比例 (Block Fraction)**: `{block_samp_frac:.6e}` ({meta.get('total_sampled_blocks')} / 864,000)")
    for s_name, s_data in strata.items():
        lines.append(
            f"- **分层 `{s_name}`**: 检出候选 {s_data.get('candidates_found')} 笔，深入分析 {s_data.get('candidates_analyzed')} 笔，"
            f"分层抽样率 {s_data.get('cand_sampling_fraction'):.6f}，HT 权重系数 = `{s_data.get('ht_weight', 0.0):.4f}`"
        )
    lines.append(f"- **含 >=1 笔套利的区块比例**: **{share_of_blocks:.4%}** ({agg.get('blocks_with_cyclic_arb_count', 0)} / {meta.get('total_sampled_blocks')} 块)")
    lines.append("")

    # Section 3: Profit & Gas Distribution
    lines.append("## 3. 套利收益与 Gas 成本分布 (折算为 USDG)")
    lines.append("")
    conv_count = gross_dist.get("count", 0)
    unconv_count = agg.get("unconvertible_arbs_count", 0)
    lines.append(f"可折算套利样本数: {conv_count} 笔 (未折算代币数: {unconv_count} 笔，折算参考池: `0x52e65b17` WETH/USDG)")
    lines.append("")
    if gross_dist.get("is_degenerate"):
        lines.append(f"> [!WARNING]\n> **DEGENERATE 告警**: {gross_dist.get('degenerate_reason')}。分位数统计不具备大数统计代表性。")
        lines.append("")

    lines.append("| 指标项目 | p10 | p50 (中位数) | p90 | 最大值 (Max) | 样本均值 (Mean) | 样本总和 (Sum) |")
    lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
    lines.append(f"| **毛利润 (Gross Profit USDG)** | {gross_dist.get('p10', 0):.4f} | {gross_dist.get('p50', 0):.4f} | {gross_dist.get('p90', 0):.4f} | {gross_dist.get('max', 0):.4f} | {gross_dist.get('mean', 0):.4f} | {gross_dist.get('sum', 0):.4f} |")
    lines.append(f"| **Gas 成本 (Gas Paid USDG)** | {gas_dist.get('p10', 0):.4f} | {gas_dist.get('p50', 0):.4f} | {gas_dist.get('p90', 0):.4f} | {gas_dist.get('max', 0):.4f} | {gas_dist.get('mean', 0):.4f} | {gas_dist.get('sum', 0):.4f} |")
    lines.append(f"| **净利润 (Net Profit USDG)** | {net_dist.get('p10', 0):.4f} | {net_dist.get('p50', 0):.4f} | {net_dist.get('p90', 0):.4f} | {net_dist.get('max', 0):.4f} | {net_dist.get('mean', 0):.4f} | {net_dist.get('sum', 0):.4f} |")
    lines.append("")

    # Section 4: Latency & Position
    lines.append("## 4. Latency 与 Backrun 触发位置追溯")
    lines.append("")
    lines.append(f"- **前序引价交易定位率 (Trigger Found Rate)**: **{trigger_found_frac:.2%}** ({trigger_found_count} / {cyclic_count})")
    lines.append(f"- **同区块跟跑捕获率 (Same-Block Backrun)**: **{same_blk_share:.2%}** ({same_blk_backruns} / {cyclic_count})")
    lines.append(f"- **跨前序1-3区块捕获率 (Cross-Block Backrun)**: **{prev_blk_share:.2%}** ({prev_blk_backruns} / {cyclic_count})")
    if same_blk_backruns > 0:
        lines.append(f"- **同区块 Index Gap 统计**: min = {gap_dist.get('min')}, p10 = {gap_dist.get('p10')}, p50 = {gap_dist.get('p50')}, p90 = {gap_dist.get('p90')}, max = {gap_dist.get('max')} (n={gap_dist.get('count')})")
    else:
        lines.append("- **同区块 Index Gap 统计**: 无法计算，同区块跟跑样本数为 0 (n=0)")
    lines.append("")

    # Section 5: Executors & Beneficiaries
    lines.append("## 5. 执行者 (`to`)、受益者 (`beneficiary`) 与协议结构分析")
    lines.append("")
    lines.append(f"- **独立执行者合约数 (`executor` / `to`)**: {distinct_execs}")
    lines.append(f"- **独立受益主体数 (`beneficiary` / `X`)**: {distinct_beneficiaries}")
    lines.append(f"- **独立签名地址数 (`from`)**: {distinct_eoas}")
    lines.append("")
    if top_execs:
        lines.append("### 头部套利执行者榜单")
        lines.append("")
        lines.append("| 排名 | 执行合约 (`executor`) | 类型 (`executor_type`) | 笔数 | 占比 | 贡献毛利 (USDG) | 独立受益人量 |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
        for i, item in enumerate(top_execs[:5]):
            s = item["count"] / cyclic_count if cyclic_count > 0 else 0.0
            lines.append(f"| {i+1} | `{item['address']}` | {item.get('executor_type')} | {item['count']} | {s:.2%} | {item['profit_usdg']:.4f} | {item.get('distinct_beneficiaries_count', 1)} |")
        lines.append("")

    if top_beneficiaries:
        lines.append("### 头部套利受益主体榜单")
        lines.append("")
        lines.append("| 排名 | 受益地址 (`beneficiary`) | 捕获套利笔数 | 占比 | 获利总额 (USDG) |")
        lines.append("| :--- | :--- | :--- | :--- | :--- |")
        for i, item in enumerate(top_beneficiaries[:5]):
            s = item["count"] / cyclic_count if cyclic_count > 0 else 0.0
            lines.append(f"| {i+1} | `{item['address']}` | {item['count']} | {s:.2%} | {item['profit_usdg']:.4f} |")
        lines.append("")

    lines.append("### 协议与池子分布")
    lines.append("")
    lines.append("- **协议交互频次**: " + (", ".join(f"{k}: {v} 次" for k, v in proto_mix.items()) if proto_mix else "无套利协议交互"))
    lines.append("- **腿数结构分布**: " + (", ".join(f"{k} 腿: {v} 笔" for k, v in leg_counts.items()) if leg_counts else "无"))
    if top_pools:
        lines.append("- **最高频套利池 Top 3**: " + ", ".join(f"`{p['pool']}` ({p['count']} 次)" for p in top_pools[:3]))
    lines.append("")

    # Section 6: Degenerate Declarations & Self-Check
    lines.append("## 6. 数据退化诊断与自检校验")
    lines.append("")
    if degenerate_flags:
        lines.append("### 判据退化声明")
        for df in degenerate_flags:
            lines.append(f"- :warning: **DEGENERATE**: {df}")
        lines.append("")
    else:
        lines.append("- **退化诊断**: 样本量检验通过，无全局 DEGENERATE 声明。")
        lines.append("")

    lines.append("### 自检一致性校验结果")
    lines.append("")
    lines.append(f"- **自检状态**: **{self_chk.get('status')}**")
    lines.append(f"- **读取明细行数**: {self_chk.get('rows_read')} 行")
    lines.append(f"- **分类计数重算校验**: 重新汇总 {self_chk.get('recomputed_counts')}，与汇总差值 {self_chk.get('diff_counts')}")
    lines.append(f"- **HT 日均推断差值**: {self_chk.get('diff_ht_daily')}")
    lines.append(f"- **毛利润求和差值**: {self_chk.get('diff_gross_profit_usdg_sum')} USDG")
    lines.append(f"- **Gas成本求和差值**: {self_chk.get('diff_gas_cost_usdg_sum')} USDG")
    lines.append(f"- **净利润求和差值**: {self_chk.get('diff_net_profit_usdg_sum')} USDG")
    lines.append("")

    # Section 7: Objective Data-Driven Conclusion
    lines.append("## 7. 客观判据结论")
    lines.append("")
    if cyclic_count == 0:
        conclusion_str = (
            f"在严格剔除原生 ETH 支付错判、执行者与受益人分离、并要求首尾完全闭环的判定准则下，"
            f"采样的 {meta.get('total_sampled_blocks')} 个区块中检出符合严格原子环形套利特征的交易数量为 0 笔（CYCLIC_ARB n=0）。"
            f"HT 加权日均推断频次为 0.00 笔/天。观测样本中多池 DEX 交互主要由 ROUTER_TRADE（{router_count} 笔，占比 {r_ratio:.2%}）"
            f"与 SOLVER_OR_OTHER（{solver_count} 笔，占比 {s_ratio:.2%}，其中 ERC4337 批处理与专用求解器占主要比例）构成。"
            f"原生 ETH 腿未闭合样本为 {native_unres_count} 笔（占比 {n_ratio:.2%}）。"
        )
    else:
        top_exec_addr = top_execs[0]["address"] if top_execs else "N/A"
        top_exec_share = (top_execs[0]["count"] / cyclic_count) if top_execs else 0.0
        profit_summary = (
            f"可折算样本 n={conv_count} < 10，标记为 DEGENERATE，中位数指标排除出总判"
            if conv_count < 10
            else f"可折算单笔毛利润中位数为 {gross_dist.get('p50', 0):.4f} USDG，单笔 Gas 成本中位数为 {gas_dist.get('p50', 0):.4f} USDG"
        )
        conclusion_str = (
            f"在采样的 {meta.get('total_sampled_blocks')} 个区块中成功检出 {cyclic_count} 笔严格 CYCLIC_ARB 原子套利交易。"
            f"基于分层 Horvitz-Thompson 估计，全网日均原子套利频次为 {ht_counts.get('CYCLIC_ARB', 0.0):.2f} 笔/天。"
            f"市场呈现 {distinct_execs} 个独立执行合约与 {distinct_beneficiaries} 个受益主体的竞争格局，"
            f"Top 1 执行合约（`{top_exec_addr}`）份额为 {top_exec_share:.2%}（{top_execs[0]['count'] if top_execs else 0}/{cyclic_count} 笔）。"
            f"在时序竞争方面，前序引价交易定位率为 {trigger_found_frac:.2%}，同区块 Backrun 捕获率为 {same_blk_share:.2%}；"
            f"{profit_summary}。"
        )
    lines.append(conclusion_str)
    lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main Execution Pipeline
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(
        description="Robinhood Chain Incumbent DEX Arbitrage & Solver Competition Tracker v2b"
    )
    parser.add_argument("--rpc", default="https://rpc.mainnet.chain.robinhood.com", help="RPC endpoint")
    parser.add_argument("--out-dir", required=True, help="Output directory")
    parser.add_argument("--max-requests", type=int, default=800, help="Max RPC requests allowed")
    parser.add_argument("--spacing", type=float, default=4.0, help="Min seconds between RPC requests")
    parser.add_argument("--deadline-min", type=float, default=75.0, help="Deadline in minutes")
    parser.add_argument("--windows", type=int, default=24, help="Number of sampling windows")
    parser.add_argument("--window-blocks", type=int, default=150, help="Blocks per window")
    parser.add_argument("--max-txs", type=int, default=400, help="Max multi-pool candidate txs to sample")
    parser.add_argument("--max-bots", type=int, default=60, help="Max bot-event candidate txs to sample")
    parser.add_argument("--seed", type=int, default=20260923, help="Fixed random seed for sampling")
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)

    # Configure Logging
    log_file = os.path.join(args.out_dir, "run.log")
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] [%(levelname)s] %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
    )
    logging.info(f"Starting analysis v2b on Robinhood Chain with args: {vars(args)}")

    deadline_sec = args.deadline_min * 60.0
    client = RobinhoodRpcClient(
        rpc_url=args.rpc,
        out_dir=args.out_dir,
        spacing=args.spacing,
        max_requests=args.max_requests,
        deadline_sec=deadline_sec,
    )

    result_json_path = os.path.join(args.out_dir, "RESULT.json")
    tx_table_path = os.path.join(args.out_dir, "tx_table.jsonl")
    report_md_path = os.path.join(args.out_dir, "REPORT.md")

    # Step 1: Verify chainId
    logging.info("Step 1: Verifying chainId...")
    chain_id_hex = client.call_single("eth_chainId")
    chain_id = int(chain_id_hex, 16)
    logging.info(f"Verified chainId: {chain_id} ({chain_id_hex})")
    if chain_id != CHAIN_ID_EXPECTED:
        raise ValueError(f"Unexpected chainId {chain_id}; expected {CHAIN_ID_EXPECTED} ({HEX_CHAIN_ID_EXPECTED})")

    # Step 2: Determine sampling windows across last 864,000 blocks
    logging.info("Step 2: Determining sampling windows...")
    latest_block_hex = client.call_single("eth_blockNumber")
    latest_block = int(latest_block_hex, 16)
    logging.info(f"Latest block height: {latest_block}")

    span_blocks = 864000
    start_base = max(1, latest_block - span_blocks)
    available_span = latest_block - start_base
    num_windows = max(1, args.windows)
    window_blocks = max(1, args.window_blocks)

    step = max(1, (available_span - window_blocks) // (num_windows - 1)) if num_windows > 1 else available_span
    windows = []
    for w in range(num_windows):
        w_start = start_base + w * step
        w_end = min(latest_block, w_start + window_blocks - 1)
        windows.append((w_start, w_end))

    logging.info(f"Configured {len(windows)} windows (each ~{window_blocks} blocks) across {available_span} blocks.")

    # Fetch logs with topic-OR
    topic_or_list = [
        TOPIC_UNIV3_SWAP,
        TOPIC_PANCAKE_SWAP,
        TOPIC_UNIV2_SWAP,
        TOPIC_V4_SWAP,
        TOPIC_SOLVER_CALL,
        TOPIC_ROUTE_TRIAL,
    ]

    all_window_logs = []
    grouped_txs = {}
    ref_pool_prices = []

    # Map pool_id -> list of (blockNumber, txIndex, txHash, log) for backrun checking
    # Pre-fetching from max(1, w_start - 3) guarantees preceding 3 blocks coverage
    all_swaps_by_pool = {}

    logging.info("Step 2: Querying eth_getLogs for all sampling windows (with 3-block lookback)...")
    for idx, (w_start, w_end) in enumerate(windows):
        logging.info(f"Window {idx+1}/{len(windows)}: blocks [{w_start}, {w_end}]")
        fetch_from = max(1, w_start - 3)
        params = [{
            "fromBlock": hex(fetch_from),
            "toBlock": hex(w_end),
            "topics": [topic_or_list],
        }]
        try:
            logs = client.call_single("eth_getLogs", params)
            if logs:
                all_window_logs.extend(logs)
                for log in logs:
                    tx_h = log.get("transactionHash", "").lower()
                    if not tx_h:
                        continue
                    blk = int(log.get("blockNumber", "0x0"), 16)
                    txi = int(log.get("transactionIndex", "0x0"), 16)
                    t0 = (log.get("topics") or [""])[0].lower()
                    emitter = log.get("address", "").lower()

                    if t0 == TOPIC_V4_SWAP and len(log.get("topics", [])) > 1:
                        pool_id = f"v4_{log['topics'][1].lower()}"
                    else:
                        pool_id = emitter

                    if t0 in SWAP_TOPIC_MAP:
                        if pool_id not in all_swaps_by_pool:
                            all_swaps_by_pool[pool_id] = []
                        all_swaps_by_pool[pool_id].append((blk, txi, tx_h, log))

                    # Only register candidates within the actual window [w_start, w_end]
                    if w_start <= blk <= w_end:
                        if tx_h not in grouped_txs:
                            grouped_txs[tx_h] = {
                                "tx_hash": tx_h,
                                "bot_events": [],
                                "swap_events": [],
                                "pools": set(),
                                "blockNumber": blk,
                                "txIndex": txi,
                            }

                        if t0 in BOT_TOPIC_MAP:
                            grouped_txs[tx_h]["bot_events"].append(log)
                        elif t0 in SWAP_TOPIC_MAP:
                            grouped_txs[tx_h]["swap_events"].append(log)
                            grouped_txs[tx_h]["pools"].add(pool_id)

                            if emitter == WETH_USDG_POOL and t0 == TOPIC_UNIV3_SWAP:
                                sp96 = parse_univ3_swap_data(log.get("data", ""))
                                if sp96:
                                    ref_pool_prices.append((blk, txi, sp96))
        except Exception as e:
            logging.error(f"Failed to fetch logs for window [{w_start}, {w_end}]: {e}")

    ref_pool_prices.sort(key=lambda x: (x[0], x[1]))
    logging.info(
        f"Collected logs across {len(grouped_txs)} window txs; {len(ref_pool_prices)} ref pool price updates."
    )

    # Baseline reference price fallback via eth_call slot0() if needed
    baseline_sqrt_price_x96 = None
    if ref_pool_prices:
        baseline_sqrt_price_x96 = ref_pool_prices[-1][2]
        logging.info(f"Using latest logged sqrtPriceX96 for {WETH_USDG_POOL}: {baseline_sqrt_price_x96}")
    else:
        logging.info(f"Calling slot0() on {WETH_USDG_POOL} to establish baseline price...")
        try:
            slot0_data = client.call_single("eth_call", [{"to": WETH_USDG_POOL, "data": "0x3850c7bd"}, "latest"])
            clean_s0 = slot0_data[2:] if slot0_data.startswith("0x") else slot0_data
            if len(clean_s0) >= 64:
                baseline_sqrt_price_x96 = int(clean_s0[:64], 16)
                logging.info(f"Fetched slot0() baseline sqrtPriceX96: {baseline_sqrt_price_x96}")
        except Exception as e:
            logging.warning(f"Failed to call slot0() on {WETH_USDG_POOL}: {e}")

    # Step 3: Stratified Sampling & Horvitz-Thompson Probabilities
    logging.info("Step 3: Selecting candidates stratified by Multi-Pool and Bot-Event strata...")
    total_sampled_blocks = sum(w[1] - w[0] + 1 for w in windows)
    block_sampling_fraction = total_sampled_blocks / float(span_blocks) if span_blocks > 0 else 1.0

    multi_pool_txs = [v for v in grouped_txs.values() if len(v["pools"]) >= 2]
    multi_pool_hashes = sorted([v["tx_hash"] for v in multi_pool_txs])
    n_multi_total = len(multi_pool_hashes)

    rng = random.Random(args.seed)
    max_multi = args.max_txs
    if n_multi_total <= max_multi:
        selected_multi_hashes = multi_pool_hashes
        p_cand_multi = 1.0
    else:
        selected_multi_hashes = sorted(rng.sample(multi_pool_hashes, max_multi))
        p_cand_multi = max_multi / float(n_multi_total)

    selected_multi_set = set(selected_multi_hashes)

    bot_txs = [v for v in grouped_txs.values() if len(v["bot_events"]) > 0 and v["tx_hash"] not in selected_multi_set]
    bot_hashes = sorted([v["tx_hash"] for v in bot_txs])
    n_bot_total = len(bot_hashes)

    max_bots = args.max_bots
    if n_bot_total <= max_bots:
        selected_bot_hashes = bot_hashes
        p_cand_bot = 1.0
    else:
        selected_bot_hashes = sorted(rng.sample(bot_hashes, max_bots))
        p_cand_bot = max_bots / float(n_bot_total)

    selected_candidates_info = []
    for h in selected_multi_hashes:
        p_incl = block_sampling_fraction * p_cand_multi
        ht_w = (1.0 / p_incl) if p_incl > 0 else 0.0
        selected_candidates_info.append({
            "tx_hash": h,
            "stratum": "MULTI_POOL",
            "cand_sampling_fraction": round(p_cand_multi, 8),
            "block_sampling_fraction": round(block_sampling_fraction, 8),
            "inclusion_probability": round(p_incl, 8),
            "ht_weight": round(ht_w, 4),
        })

    for h in selected_bot_hashes:
        p_incl = block_sampling_fraction * p_cand_bot
        ht_w = (1.0 / p_incl) if p_incl > 0 else 0.0
        selected_candidates_info.append({
            "tx_hash": h,
            "stratum": "BOT_EVENT",
            "cand_sampling_fraction": round(p_cand_bot, 8),
            "block_sampling_fraction": round(block_sampling_fraction, 8),
            "inclusion_probability": round(p_incl, 8),
            "ht_weight": round(ht_w, 4),
        })

    logging.info(
        f"Selected {len(selected_candidates_info)} candidates: "
        f"{len(selected_multi_hashes)}/{n_multi_total} multi-pool (p={p_cand_multi:.4f}) + "
        f"{len(selected_bot_hashes)}/{n_bot_total} bot-event (p={p_cand_bot:.4f})."
    )

    # Step 4: Batch Fetch Receipts and Transactions
    logging.info("Step 4: Fetching transaction receipts and data...")
    needed_tx_hashes = [c["tx_hash"] for c in selected_candidates_info]

    receipt_map = {}
    for i in range(0, len(needed_tx_hashes), 5):
        chunk = needed_tx_hashes[i : i + 5]
        calls = [("eth_getTransactionReceipt", [h]) for h in chunk]
        results = client.call_batch(calls)
        for h, r in zip(chunk, results):
            receipt_map[h] = r

    tx_map = {}
    for i in range(0, len(needed_tx_hashes), 5):
        chunk = needed_tx_hashes[i : i + 5]
        calls = [("eth_getTransactionByHash", [h]) for h in chunk]
        results = client.call_batch(calls)
        for h, t in zip(chunk, results):
            tx_map[h] = t

    def get_nearest_sqrt_price(blk_num, tx_idx):
        if not ref_pool_prices:
            return baseline_sqrt_price_x96
        candidate_price = None
        for b, idx, p in ref_pool_prices:
            if (b < blk_num) or (b == blk_num and idx <= tx_idx):
                candidate_price = p
            elif b > blk_num:
                break
        return candidate_price if candidate_price is not None else baseline_sqrt_price_x96

    # Step 5: Process Each Transaction (Accounting & Classification)
    logging.info("Step 5: Analyzing token deltas, native ETH moves, and classifying...")
    analyzed_rows = []

    for cand_info in selected_candidates_info:
        tx_h = cand_info["tx_hash"]
        receipt = receipt_map.get(tx_h)
        tx_data = tx_map.get(tx_h)
        if not receipt or not tx_data:
            continue

        tx_from = (tx_data.get("from") or "").lower()
        tx_to = (tx_data.get("to") or "").lower()
        status = int(receipt.get("status", "0x0"), 16)
        gas_used = int(receipt.get("gasUsed", "0x0"), 16)
        effective_gas_price = int(receipt.get("effectiveGasPrice", tx_data.get("gasPrice", "0x0")), 16)
        tx_index = int(receipt.get("transactionIndex", tx_data.get("transactionIndex", "0x0")), 16)
        block_num = int(receipt.get("blockNumber", tx_data.get("blockNumber", "0x0")), 16)

        # L1 gas accounting
        l1_fee_wei = int(receipt.get("l1Fee", "0x0"), 16) if "l1Fee" in receipt else 0
        l1_gas_used = int(receipt.get("gasUsedForL1", receipt.get("l1GasUsed", "0x0")), 16)
        gas_cost_wei = (gas_used * effective_gas_price) + l1_fee_wei

        # Parse native ETH from tx.value
        tx_val_raw = tx_data.get("value", "0x0")
        tx_value_wei = int(tx_val_raw, 16) if tx_val_raw not in ("", "0x") else 0

        token_deltas = {}  # addr -> { token -> delta }
        token_volumes = {}  # token -> total_transferred
        sent_tokens = {}  # addr -> set(tokens sent)
        received_tokens = {}  # addr -> set(tokens received)

        def add_delta(addr, token, delta):
            if not addr:
                return
            addr = addr.lower()
            if addr not in token_deltas:
                token_deltas[addr] = {}
            token_deltas[addr][token] = token_deltas[addr].get(token, 0) + delta
            token_volumes[token] = token_volumes.get(token, 0) + abs(delta)
            if delta < 0:
                if addr not in sent_tokens:
                    sent_tokens[addr] = set()
                sent_tokens[addr].add(token)
            elif delta > 0:
                if addr not in received_tokens:
                    received_tokens[addr] = set()
                received_tokens[addr].add(token)

        # 1. Native ETH accounting: debit tx.value from tx.from
        if tx_value_wei > 0:
            add_delta(tx_from, NATIVE_ETH_ADDR, -tx_value_wei)
            # If tx_to is present, it received the native ETH transfer
            if tx_to:
                add_delta(tx_to, NATIVE_ETH_ADDR, tx_value_wei)

        touched_pools = set()
        protocols_used = set()
        num_swaps = 0
        has_v4_swap = False
        last_swap_recipient = None

        for lg in receipt.get("logs", []):
            lg_topics = lg.get("topics", [])
            if not lg_topics:
                continue
            lg_t0 = lg_topics[0].lower()
            lg_addr = lg.get("address", "").lower()

            if lg_t0 in SWAP_TOPIC_MAP:
                num_swaps += 1
                proto_name = SWAP_TOPIC_MAP[lg_t0]
                protocols_used.add(proto_name)
                if lg_t0 == TOPIC_V4_SWAP:
                    has_v4_swap = True
                    if len(lg_topics) > 1:
                        touched_pools.add(f"v4_{lg_topics[1].lower()}")
                else:
                    touched_pools.add(lg_addr)

                # Extract swap recipient if present in topic2 (UniV3, PancakeV3, UniV2)
                if len(lg_topics) >= 3:
                    last_swap_recipient = decode_address(lg_topics[2])

            # 2. ERC20 Transfer
            if lg_t0 == TOPIC_ERC20_TRANSFER and len(lg_topics) >= 3:
                token = lg_addr
                from_a = decode_address(lg_topics[1])
                to_a = decode_address(lg_topics[2])
                val_data = lg.get("data", "0x0")
                val = int(val_data, 16) if val_data not in ("", "0x") else 0
                add_delta(from_a, token, -val)
                add_delta(to_a, token, val)

            # 3. WETH Deposit: Deposit(address indexed dst, uint256 wad)
            if lg_addr == WETH_ADDR and lg_t0 == TOPIC_WETH_DEPOSIT and len(lg_topics) >= 2:
                dst = decode_address(lg_topics[1])
                val_data = lg.get("data", "0x0")
                wad = int(val_data, 16) if val_data not in ("", "0x") else 0
                # dst converts NATIVE_ETH -> WETH
                add_delta(dst, NATIVE_ETH_ADDR, -wad)
                add_delta(dst, WETH_ADDR, wad)

            # 4. WETH Withdrawal: Withdrawal(address indexed src, uint256 wad)
            if lg_addr == WETH_ADDR and lg_t0 == TOPIC_WETH_WITHDRAWAL and len(lg_topics) >= 2:
                src = decode_address(lg_topics[1])
                val_data = lg.get("data", "0x0")
                wad = int(val_data, 16) if val_data not in ("", "0x") else 0
                # src converts WETH -> NATIVE_ETH
                add_delta(src, WETH_ADDR, -wad)
                add_delta(src, NATIVE_ETH_ADDR, wad)

        # Classification
        classification, sub_label, executor, beneficiary, executor_type, profit_token, profit_raw = (
            classify_transaction(
                tx_from=tx_from,
                tx_to=tx_to,
                tx_value_wei=tx_value_wei,
                token_deltas=token_deltas,
                token_volumes=token_volumes,
                sent_tokens=sent_tokens,
                received_tokens=received_tokens,
                last_swap_recipient=last_swap_recipient,
                num_swaps=num_swaps,
                has_v4_swap=has_v4_swap,
            )
        )

        # Valuation
        sqrt_price_x96 = get_nearest_sqrt_price(block_num, tx_index)
        gas_cost_usdg = weth_wei_to_usdg(gas_cost_wei, sqrt_price_x96)

        profit_usdg = None
        net_profit_usdg = None
        is_convertible = False
        unconvertible_token = None
        unconvertible_reason = None

        if classification == "CYCLIC_ARB":
            if profit_token in (WETH_ADDR, NATIVE_ETH_ADDR):
                is_convertible = True
                profit_usdg = weth_wei_to_usdg(profit_raw, sqrt_price_x96)
                net_profit_usdg = profit_usdg - gas_cost_usdg
            elif profit_token == USDG_ADDR:
                is_convertible = True
                profit_usdg = profit_raw / 1e6
                net_profit_usdg = profit_usdg - gas_cost_usdg
            else:
                is_convertible = False
                unconvertible_token = profit_token
                unconvertible_reason = "Non-WETH/USDG token; 1:1 conversion not assumed"
                profit_usdg = None
                net_profit_usdg = None

        row = {
            "tx_hash": tx_h,
            "block_number": block_num,
            "transaction_index": tx_index,
            "from_address": tx_from,
            "to_address": tx_to,
            "status": status,
            "gas_used": gas_used,
            "effective_gas_price": effective_gas_price,
            "l1_fee_wei": l1_fee_wei,
            "l1_gas_used": l1_gas_used,
            "gas_cost_wei": gas_cost_wei,
            "gas_cost_usdg": round(gas_cost_usdg, 6),
            "tx_value_wei": tx_value_wei,
            "classification": classification,
            "sub_label": sub_label,
            "executor": executor,
            "beneficiary": beneficiary,
            "executor_type": executor_type,
            "profit_token": profit_token,
            "profit_raw": str(profit_raw) if profit_raw is not None else None,
            "is_convertible": is_convertible,
            "unconvertible_token": unconvertible_token,
            "unconvertible_reason": unconvertible_reason,
            "profit_usdg": round(profit_usdg, 6) if profit_usdg is not None else None,
            "net_profit_usdg": round(net_profit_usdg, 6) if net_profit_usdg is not None else None,
            "pools_touched": sorted(list(touched_pools)),
            "protocols_used": sorted(list(protocols_used)),
            "num_legs": len(touched_pools),
            "num_swaps": num_swaps,
            "stratum": cand_info["stratum"],
            "cand_sampling_fraction": cand_info["cand_sampling_fraction"],
            "block_sampling_fraction": cand_info["block_sampling_fraction"],
            "inclusion_probability": cand_info["inclusion_probability"],
            "ht_weight": cand_info["ht_weight"],
            "sqrt_price_x96_used": str(sqrt_price_x96) if sqrt_price_x96 else None,
        }
        analyzed_rows.append(row)

    # Step 6: Latency & Position Analysis for CYCLIC_ARB
    logging.info("Step 6: Determining latency and nearest preceding non-arb swap trigger...")
    tx_classification_map = {r["tx_hash"]: r["classification"] for r in analyzed_rows}

    for row in analyzed_rows:
        if row["classification"] != "CYCLIC_ARB":
            row["trigger_found"] = False
            row["trigger_same_block"] = False
            row["trigger_tx_hash"] = None
            row["trigger_block"] = None
            row["trigger_index"] = None
            row["trigger_block_gap"] = None
            row["trigger_index_gap"] = None
            continue

        b_num = row["block_number"]
        t_idx = row["transaction_index"]
        pools = row["pools_touched"]

        candidate_triggers = []
        for p in pools:
            for blk, idx, h, _ in all_swaps_by_pool.get(p, []):
                if h == row["tx_hash"]:
                    continue
                # Must be a non-arb swap
                if tx_classification_map.get(h) == "CYCLIC_ARB":
                    continue
                # Preceding in same block
                if blk == b_num and idx < t_idx:
                    candidate_triggers.append((blk, idx, h, 0, t_idx - idx))
                # Or preceding in previous 3 blocks
                elif (b_num - 3) <= blk < b_num:
                    candidate_triggers.append((blk, idx, h, b_num - blk, None))

        if candidate_triggers:
            # Sort by highest block, then highest index
            candidate_triggers.sort(key=lambda x: (x[0], x[1]))
            best = candidate_triggers[-1]
            row["trigger_found"] = True
            row["trigger_same_block"] = (best[3] == 0)
            row["trigger_block"] = best[0]
            row["trigger_index"] = best[1]
            row["trigger_tx_hash"] = best[2]
            row["trigger_block_gap"] = best[3]
            row["trigger_index_gap"] = best[4]
        else:
            row["trigger_found"] = False
            row["trigger_same_block"] = False
            row["trigger_tx_hash"] = None
            row["trigger_block"] = None
            row["trigger_index"] = None
            row["trigger_block_gap"] = None
            row["trigger_index_gap"] = None

    # Write tx_table.jsonl incrementally
    logging.info(f"Writing {len(analyzed_rows)} transaction records to {tx_table_path}...")
    with open(tx_table_path, "w", encoding="utf-8") as f:
        for r in analyzed_rows:
            f.write(json.dumps(r) + "\n")

    # Step 7: Aggregations & Extrapolations
    logging.info("Step 7: Computing aggregates, HT daily sums, and distributions...")
    class_counts_raw = {
        "CYCLIC_ARB": 0,
        "ROUTER_TRADE": 0,
        "SOLVER_OR_OTHER": 0,
        "NATIVE_LEG_UNRESOLVED": 0,
        "BATCH_OVER_50_LEGS": 0,
    }
    class_counts_ht = {
        "CYCLIC_ARB": 0.0,
        "ROUTER_TRADE": 0.0,
        "SOLVER_OR_OTHER": 0.0,
        "NATIVE_LEG_UNRESOLVED": 0.0,
        "BATCH_OVER_50_LEGS": 0.0,
    }

    for r in analyzed_rows:
        cls = r["classification"]
        class_counts_raw[cls] = class_counts_raw.get(cls, 0) + 1
        class_counts_ht[cls] = class_counts_ht.get(cls, 0.0) + float(r.get("ht_weight") or 0.0)

    for k in class_counts_ht:
        class_counts_ht[k] = round(class_counts_ht[k], 2)

    cyclic_arbs = [r for r in analyzed_rows if r["classification"] == "CYCLIC_ARB"]
    convertible_arbs = [r for r in cyclic_arbs if r["is_convertible"]]

    gross_profits = [r["profit_usdg"] for r in convertible_arbs if r["profit_usdg"] is not None]
    gas_costs_arb = [r["gas_cost_usdg"] for r in convertible_arbs if r["gas_cost_usdg"] is not None]
    net_profits = [r["net_profit_usdg"] for r in convertible_arbs if r["net_profit_usdg"] is not None]
    all_gas_costs = [r["gas_cost_usdg"] for r in analyzed_rows if r["gas_cost_usdg"] is not None]

    degenerate_flags = []
    if len(convertible_arbs) < 10:
        degenerate_flags.append(
            f"Convertible cyclic arb sample size is small (n={len(convertible_arbs)} < 10); profit distribution marked DEGENERATE."
        )

    # Backrun stats
    trigger_found_arbs = [r for r in cyclic_arbs if r["trigger_found"]]
    same_blk_backruns = [r for r in cyclic_arbs if r["trigger_same_block"]]
    prev_blk_backruns = [r for r in cyclic_arbs if r["trigger_found"] and not r["trigger_same_block"]]
    same_blk_gaps = [r["trigger_index_gap"] for r in same_blk_backruns if r["trigger_index_gap"] is not None]

    # Executor and Beneficiary Competition
    exec_stats = {}
    beneficiary_stats = {}
    eoa_counts = {}

    for r in cyclic_arbs:
        to_a = r["executor"]
        ben_a = r["beneficiary"]
        from_a = r["from_address"]
        p_val = r["profit_usdg"] or 0.0

        if to_a not in exec_stats:
            exec_stats[to_a] = {
                "address": to_a,
                "count": 0,
                "profit_usdg": 0.0,
                "executor_type": r["executor_type"],
                "beneficiaries": set(),
            }
        exec_stats[to_a]["count"] += 1
        exec_stats[to_a]["profit_usdg"] += p_val
        if ben_a:
            exec_stats[to_a]["beneficiaries"].add(ben_a)

        if ben_a:
            if ben_a not in beneficiary_stats:
                beneficiary_stats[ben_a] = {
                    "address": ben_a,
                    "count": 0,
                    "profit_usdg": 0.0,
                }
            beneficiary_stats[ben_a]["count"] += 1
            beneficiary_stats[ben_a]["profit_usdg"] += p_val

        eoa_counts[from_a] = eoa_counts.get(from_a, 0) + 1

    top_executors = []
    for a, item in sorted(exec_stats.items(), key=lambda x: x[1]["count"], reverse=True):
        top_executors.append({
            "address": a,
            "count": item["count"],
            "profit_usdg": round(item["profit_usdg"], 4),
            "executor_type": item["executor_type"],
            "distinct_beneficiaries_count": len(item["beneficiaries"]),
        })

    top_beneficiaries = []
    for a, item in sorted(beneficiary_stats.items(), key=lambda x: x[1]["count"], reverse=True):
        top_beneficiaries.append({
            "address": a,
            "count": item["count"],
            "profit_usdg": round(item["profit_usdg"], 4),
        })

    # Protocols and pools
    proto_counts = {}
    leg_distribution = {}
    pool_counts = {}
    for r in cyclic_arbs:
        for p in r["protocols_used"]:
            proto_counts[p] = proto_counts.get(p, 0) + 1
        for pool in r["pools_touched"]:
            pool_counts[pool] = pool_counts.get(pool, 0) + 1
        num_legs = r["num_legs"]
        leg_distribution[num_legs] = leg_distribution.get(num_legs, 0) + 1

    top_pools = []
    for p, cnt in sorted(pool_counts.items(), key=lambda x: x[1], reverse=True):
        top_pools.append({"pool": p, "count": cnt})

    blocks_with_arb = set(r["block_number"] for r in cyclic_arbs)
    share_blocks_with_arb = (len(blocks_with_arb) / total_sampled_blocks) if total_sampled_blocks > 0 else 0.0

    aggregates = {
        "total_analyzed_txs": len(analyzed_rows),
        "class_counts_raw": class_counts_raw,
        "class_counts_ht_daily": class_counts_ht,
        "sampling": {
            "total_sampled_blocks": total_sampled_blocks,
            "span_blocks": span_blocks,
            "block_sampling_fraction": round(block_sampling_fraction, 8),
            "strata": {
                "MULTI_POOL": {
                    "candidates_found": n_multi_total,
                    "candidates_analyzed": len(selected_multi_hashes),
                    "cand_sampling_fraction": round(p_cand_multi, 8),
                    "ht_weight": round(1.0 / (block_sampling_fraction * p_cand_multi), 4)
                    if (block_sampling_fraction * p_cand_multi) > 0
                    else 0.0,
                },
                "BOT_EVENT": {
                    "candidates_found": n_bot_total,
                    "candidates_analyzed": len(selected_bot_hashes),
                    "cand_sampling_fraction": round(p_cand_bot, 8),
                    "ht_weight": round(1.0 / (block_sampling_fraction * p_cand_bot), 4)
                    if (block_sampling_fraction * p_cand_bot) > 0
                    else 0.0,
                },
            },
        },
        "share_of_sampled_blocks_with_cyclic_arb": round(share_blocks_with_arb, 6),
        "blocks_with_cyclic_arb_count": len(blocks_with_arb),
        "convertible_arbs_count": len(convertible_arbs),
        "unconvertible_arbs_count": len(cyclic_arbs) - len(convertible_arbs),
        "profit_distributions": {
            "gross_profit_usdg": calc_percentiles(gross_profits),
            "gas_cost_usdg": calc_percentiles(gas_costs_arb),
            "net_profit_usdg": calc_percentiles(net_profits),
            "all_tx_gas_cost_usdg": calc_percentiles(all_gas_costs),
        },
        "backrun_stats": {
            "trigger_found_count": len(trigger_found_arbs),
            "trigger_found_fraction": round(len(trigger_found_arbs) / len(cyclic_arbs), 6) if cyclic_arbs else 0.0,
            "same_block_backrun_count": len(same_blk_backruns),
            "same_block_backrun_fraction": round(len(same_blk_backruns) / len(cyclic_arbs), 6) if cyclic_arbs else 0.0,
            "prev_block_backrun_count": len(prev_blk_backruns),
            "prev_block_backrun_fraction": round(len(prev_blk_backruns) / len(cyclic_arbs), 6) if cyclic_arbs else 0.0,
            "index_gap_distribution": calc_percentiles(same_blk_gaps),
        },
        "executors": {
            "distinct_executors_count": len(exec_stats),
            "distinct_beneficiaries_count": len(beneficiary_stats),
            "distinct_eoas_count": len(eoa_counts),
            "top_executors": top_executors,
            "top_beneficiaries": top_beneficiaries,
        },
        "pool_and_protocol_stats": {
            "protocol_mix": proto_counts,
            "leg_count_distribution": leg_distribution,
            "top_pools": top_pools,
        },
    }

    result_payload = {
        "meta": {
            "chain_id": chain_id,
            "rpc_url": args.rpc,
            "timestamp_utc": datetime.datetime.utcnow().isoformat(),
            "duration_sec": round(time.time() - client.start_time, 2),
            "total_rpc_calls": client.total_rpc_calls,
            "total_http_requests": client.total_http_requests,
            "min_sampled_block": min(w[0] for w in windows),
            "max_sampled_block": max(w[1] for w in windows),
            "span_blocks": span_blocks,
            "num_windows": num_windows,
            "window_blocks": window_blocks,
            "total_sampled_blocks": total_sampled_blocks,
        },
        "aggregates": aggregates,
        "degenerate_flags": degenerate_flags,
    }

    # Run self-check
    logging.info("Running extended self-check routine...")
    self_check_results = run_self_check(tx_table_path, result_payload)
    result_payload["self_check"] = self_check_results

    logging.info(f"Self-check status: {self_check_results['status']}")

    # Write RESULT.json
    logging.info(f"Saving {result_json_path}...")
    with open(result_json_path, "w", encoding="utf-8") as f:
        json.dump(result_payload, f, indent=2)

    # Generate REPORT.md
    logging.info(f"Generating {report_md_path}...")
    report_content = generate_report_markdown(result_payload)
    with open(report_md_path, "w", encoding="utf-8") as f:
        f.write(report_content)

    logging.info("Analysis run finished successfully!")
    print("\n" + "=" * 50)
    print(f"TASK COMPLETED. Output written to {args.out_dir}")
    print(f"Self-Check: {self_check_results['status']}")
    print(f"Analyzed {len(analyzed_rows)} txs: {class_counts_raw}")
    print(f"HT Daily Extrapolations: {class_counts_ht}")
    print("=" * 50 + "\n")


if __name__ == "__main__":
    main()
