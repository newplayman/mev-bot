#!/usr/bin/env python3
"""
Robinhood Chain (chainId 4663 / 0x1237) Incumbent DEX Arbitrage & Solver Competition Tracker

Measures:
- Incumbent atomic cyclic DEX arbitrage vs router trades vs solver calls
- Gross / net profit per tx (converted to USDG via WETH/USDG UniV3 pool sqrtPriceX96)
- Gas paid (execution gas + L1 fee)
- Same-block / prev-block backrun detection and index gap
- Daily extrapolation with explicit sampling fractions
- Self-checking integrity between tx_table.jsonl and RESULT.json

Standard library only. Read-only RPC calls only.
"""

import os
import sys
import time
import json
import math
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

# ERC20 Transfer topic0
TOPIC_ERC20_TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

# Key tokens and reference pool
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()  # 18 dec
USDG_ADDR = "0x5fc5360d0400a0fd4f2af552add042d716f1d168".lower()  # 6 dec
WETH_USDG_POOL = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca".lower()  # UniV3 pool (token0=WETH, token1=USDG)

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
        """
        Executes a batch of RPC calls (max 5 per batch).
        call_tuples: list of (method, params)
        Returns: list of results in same order.
        """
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
                headers={"Content-Type": "application/json", "User-Agent": "RobinhoodArbTracker/1.0"},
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

                    # Map results back by ID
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
    """
    UniV3 Swap:
    amount0 (int256, 32 bytes)
    amount1 (int256, 32 bytes)
    sqrtPriceX96 (uint160, 32 bytes)
    liquidity (uint128, 32 bytes)
    tick (int24, 32 bytes)
    """
    clean = data_hex[2:] if data_hex.startswith("0x") else data_hex
    if len(clean) < 192:  # at least 3 fields of 64 chars
        return None
    sqrt_price_hex = clean[128:192]
    try:
        return int(sqrt_price_hex, 16)
    except Exception:
        return None


def weth_wei_to_usdg(wei_amount, sqrt_price_x96):
    """
    token0 = WETH (18 dec), token1 = USDG (6 dec)
    raw_price = (sqrtPriceX96 / 2^96)^2 = sqrtPriceX96^2 / 2^192 (USDG_raw / WETH_raw)
    raw_usdg = (wei_amount * sqrt_price_x96^2) >> 192
    usdg_units = raw_usdg / 10^6
    """
    if not sqrt_price_x96 or wei_amount is None:
        return 0.0
    raw_usdg = (int(wei_amount) * (int(sqrt_price_x96) ** 2)) >> 192
    return raw_usdg / 1e6


def calc_percentiles(values):
    if not values:
        return {"p10": 0.0, "p50": 0.0, "p90": 0.0, "min": 0.0, "max": 0.0, "mean": 0.0, "sum": 0.0, "count": 0}
    vals = sorted(values)
    n = len(vals)

    def get_pct(p):
        idx = int(round(p * (n - 1)))
        idx = max(0, min(n - 1, idx))
        return vals[idx]

    return {
        "p10": round(get_pct(0.10), 6),
        "p50": round(get_pct(0.50), 6),
        "p90": round(get_pct(0.90), 6),
        "min": round(vals[0], 6),
        "max": round(vals[-1], 6),
        "mean": round(sum(vals) / n, 6),
        "sum": round(sum(vals), 6),
        "count": n,
    }


# ---------------------------------------------------------------------------
# Classification Core
# ---------------------------------------------------------------------------
def classify_tx_deltas(tx_from, tx_to, token_deltas, token_volumes):
    """
    Classify:
    - CYCLIC_ARB if tx.from or tx.to has net positive in exactly one token
      and no net negative in any token beyond dust (<=1e-6 relative to total transfer volume).
    - ROUTER_TRADE if tx.from net-negative one token & net-positive another.
    - SOLVER_OR_OTHER otherwise.
    """
    tx_from = (tx_from or "").lower()
    tx_to = (tx_to or "").lower()

    # 1. Test CYCLIC_ARB on tx_to and tx_from
    for candidate_addr in [tx_to, tx_from]:
        if not candidate_addr or candidate_addr not in token_deltas:
            continue
        deltas = token_deltas[candidate_addr]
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
            return "CYCLIC_ARB", candidate_addr, profit_token, profit_raw

    # 2. Test ROUTER_TRADE on tx_from
    if tx_from and tx_from in token_deltas:
        deltas_from = token_deltas[tx_from]
        pos_from = []
        neg_from = []
        for t, d in deltas_from.items():
            vol = token_volumes.get(t, 0)
            dust_threshold = max(10, int(vol * 1e-6))
            if d > dust_threshold:
                pos_from.append((t, d))
            elif d < -dust_threshold:
                neg_from.append((t, d))

        if len(neg_from) >= 1 and len(pos_from) >= 1:
            return "ROUTER_TRADE", tx_from, None, 0

    return "SOLVER_OR_OTHER", None, None, 0


# ---------------------------------------------------------------------------
# Self Check Routine
# ---------------------------------------------------------------------------
def run_self_check(tx_table_path, result_data):
    """
    Re-reads tx_table.jsonl, recomputes class counts and profit sums,
    compares with RESULT.json values, and returns self_check dictionary.
    """
    counts = {"CYCLIC_ARB": 0, "ROUTER_TRADE": 0, "SOLVER_OR_OTHER": 0}
    gross_profit_sum = 0.0
    gas_cost_sum = 0.0
    net_profit_sum = 0.0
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
                if cls in counts:
                    counts[cls] += 1
                if cls == "CYCLIC_ARB" and row.get("is_convertible"):
                    gross_profit_sum += float(row.get("profit_usdg") or 0.0)
                    gas_cost_sum += float(row.get("gas_cost_usdg") or 0.0)
                    net_profit_sum += float(row.get("net_profit_usdg") or 0.0)

    expected_counts = result_data.get("aggregates", {}).get("class_counts", {})
    expected_profit_dist = result_data.get("aggregates", {}).get("profit_distributions", {})
    exp_gross_sum = float(expected_profit_dist.get("gross_profit_usdg", {}).get("sum", 0.0))
    exp_gas_sum = float(expected_profit_dist.get("gas_cost_usdg", {}).get("sum", 0.0))
    exp_net_sum = float(expected_profit_dist.get("net_profit_usdg", {}).get("sum", 0.0))

    diff_counts = {k: abs(counts[k] - expected_counts.get(k, 0)) for k in counts}
    diff_gross = abs(gross_profit_sum - exp_gross_sum)
    diff_gas = abs(gas_cost_sum - exp_gas_sum)
    diff_net = abs(net_profit_sum - exp_net_sum)

    passed = (
        all(v == 0 for v in diff_counts.values())
        and diff_gross < 1e-4
        and diff_gas < 1e-4
        and diff_net < 1e-4
    )

    return {
        "status": "PASS" if passed else "FAIL",
        "rows_read": rows_read,
        "recomputed_counts": counts,
        "expected_counts": expected_counts,
        "diff_counts": diff_counts,
        "recomputed_gross_profit_usdg_sum": round(gross_profit_sum, 6),
        "expected_gross_profit_usdg_sum": round(exp_gross_sum, 6),
        "diff_gross_profit_usdg_sum": round(diff_gross, 6),
        "recomputed_gas_cost_usdg_sum": round(gas_cost_sum, 6),
        "expected_gas_cost_usdg_sum": round(exp_gas_sum, 6),
        "diff_gas_cost_usdg_sum": round(diff_gas, 6),
        "recomputed_net_profit_usdg_sum": round(net_profit_sum, 6),
        "expected_net_profit_usdg_sum": round(exp_net_sum, 6),
        "diff_net_profit_usdg_sum": round(diff_net, 6),
    }


# ---------------------------------------------------------------------------
# Report Generator (Chinese, Assembled Strictly from Result Variables)
# ---------------------------------------------------------------------------
def generate_report_markdown(res):
    meta = res.get("meta", {})
    agg = res.get("aggregates", {})
    counts = agg.get("class_counts", {})
    total_analyzed = agg.get("total_analyzed_txs", 0)
    cyclic_count = counts.get("CYCLIC_ARB", 0)
    router_count = counts.get("ROUTER_TRADE", 0)
    solver_count = counts.get("SOLVER_OR_OTHER", 0)

    # Sampling fraction
    samp = agg.get("sampling", {})
    block_samp_frac = samp.get("block_sampling_fraction", 0.0)
    cand_samp_frac = samp.get("cand_sampling_fraction", 0.0)
    overall_samp_frac = samp.get("overall_sampling_fraction", 0.0)
    daily_extrapolated = agg.get("extrapolated_daily_cyclic_arbs", 0.0)

    # Distributions
    pdist = agg.get("profit_distributions", {})
    gross_dist = pdist.get("gross_profit_usdg", {})
    gas_dist = pdist.get("gas_cost_usdg", {})
    net_dist = pdist.get("net_profit_usdg", {})

    backrun = agg.get("backrun_stats", {})
    same_blk_backruns = backrun.get("same_block_backrun_count", 0)
    same_blk_share = backrun.get("same_block_backrun_fraction", 0.0)
    prev_blk_backruns = backrun.get("prev_block_backrun_count", 0)
    prev_blk_share = backrun.get("prev_block_backrun_fraction", 0.0)
    gap_dist = backrun.get("index_gap_distribution", {})

    executors = agg.get("executors", {})
    distinct_execs = executors.get("distinct_executors_count", 0)
    distinct_eoas = executors.get("distinct_eoas_count", 0)
    top_execs = executors.get("top_executors_by_count", [])

    pools_agg = agg.get("pool_and_protocol_stats", {})
    proto_mix = pools_agg.get("protocol_mix", {})
    leg_counts = pools_agg.get("leg_count_distribution", {})
    top_pools = pools_agg.get("top_pools", [])
    share_of_blocks = agg.get("share_of_sampled_blocks_with_cyclic_arb", 0.0)

    self_chk = res.get("self_check", {})
    degenerate_flags = res.get("degenerate_flags", [])

    lines = []
    lines.append("# Robinhood Chain (4663) DEX 套利与 Solver 竞争态势实测报告")
    lines.append("")
    lines.append(f"**生成时间**: {datetime.datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')} UTC")
    lines.append(f"**链标识**: chainId {meta.get('chain_id')} ({HEX_CHAIN_ID_EXPECTED})")
    lines.append(f"**RPC 节点**: `{meta.get('rpc_url')}`")
    lines.append(f"**采样区间**: 块高 {meta.get('min_sampled_block')} 至 {meta.get('max_sampled_block')} (总跨度 {meta.get('span_blocks')} 块)")
    lines.append(f"**采样窗口**: {meta.get('num_windows')} 个窗口，每窗口 {meta.get('window_blocks')} 块 (有效采样区块数: {meta.get('total_sampled_blocks')})")
    lines.append(f"**RPC 耗费**: {meta.get('total_rpc_calls')} 个 RPC 请求，耗时 {meta.get('duration_sec')} 秒")
    lines.append("")

    # Section 1: Classification & Distribution
    lines.append("## 1. 交易分类与竞争总体格局")
    lines.append("")
    lines.append("| 分类类别 | 样本交易数 | 样本占比 | 判定依据 |")
    lines.append("| :--- | :--- | :--- | :--- |")
    c_ratio = (cyclic_count / total_analyzed) if total_analyzed > 0 else 0.0
    r_ratio = (router_count / total_analyzed) if total_analyzed > 0 else 0.0
    s_ratio = (solver_count / total_analyzed) if total_analyzed > 0 else 0.0
    lines.append(f"| **CYCLIC_ARB** (原子环形套利) | {cyclic_count} | {c_ratio:.2%} | tx.from 或 tx.to 净增单一代币且无超微量负代币差额 |")
    lines.append(f"| **ROUTER_TRADE** (多腿路由交易) | {router_count} | {r_ratio:.2%} | tx.from 消耗一代币并获得另一代币 |")
    lines.append(f"| **SOLVER_OR_OTHER** (求解器/其他) | {solver_count} | {s_ratio:.2%} | 未满足上述单一净增特征（含多向转账/退回/特定批处理） |")
    lines.append(f"| **分析交易总计** | {total_analyzed} | 100.00% | 覆盖候选池内高优多池/Bot事件交易 |")
    lines.append("")

    # Section 2: Daily Extrapolation
    lines.append("## 2. 全网日均套利频次推断与抽样比例")
    lines.append("")
    lines.append("基于链出块速率（~10 blocks/s，对应日基准 864,000 区块）与候选池分层采样比例进行推断：")
    lines.append("")
    lines.append(f"- **区块覆盖比例 (Block Sampling Fraction)**: `{block_samp_frac:.6e}` ({meta.get('total_sampled_blocks')} / 864,000)")
    lines.append(f"- **候选交易抽样比例 (Candidate Sampling Fraction)**: `{cand_samp_frac:.6e}` ({total_analyzed} / {samp.get('total_candidates_found', 0)})")
    lines.append(f"- **综合抽样比例 (Overall Sampling Fraction)**: `{overall_samp_frac:.6e}`")
    lines.append(f"- **全网日均 CYCLIC_ARB 估计频次**: **{daily_extrapolated:.2f}** 笔/天")
    lines.append(f"- **含 >=1 笔套利的区块比例**: **{share_of_blocks:.4%}** ({agg.get('blocks_with_cyclic_arb_count', 0)} / {meta.get('total_sampled_blocks')} 块)")
    lines.append("")

    # Section 3: Profit & Gas Distribution
    lines.append("## 3. 套利收益与 Gas 成本分布 (折算为 USDG)")
    lines.append("")
    conv_count = gross_dist.get("count", 0)
    unconv_count = agg.get("unconvertible_arbs_count", 0)
    lines.append(f"可折算套利样本数: {conv_count} 笔 (未折算代币数: {unconv_count} 笔，折算参考池: `0x52e65b17` WETH/USDG)")
    lines.append("")
    lines.append("| 指标项目 | p10 | p50 (中位数) | p90 | 最大值 (Max) | 样本均值 (Mean) | 样本总和 (Sum) |")
    lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
    lines.append(f"| **毛利润 (Gross Profit USDG)** | {gross_dist.get('p10', 0):.4f} | {gross_dist.get('p50', 0):.4f} | {gross_dist.get('p90', 0):.4f} | {gross_dist.get('max', 0):.4f} | {gross_dist.get('mean', 0):.4f} | {gross_dist.get('sum', 0):.4f} |")
    lines.append(f"| **Gas 成本 (Gas Paid USDG)** | {gas_dist.get('p10', 0):.4f} | {gas_dist.get('p50', 0):.4f} | {gas_dist.get('p90', 0):.4f} | {gas_dist.get('max', 0):.4f} | {gas_dist.get('mean', 0):.4f} | {gas_dist.get('sum', 0):.4f} |")
    lines.append(f"| **净利润 (Net Profit USDG)** | {net_dist.get('p10', 0):.4f} | {net_dist.get('p50', 0):.4f} | {net_dist.get('p90', 0):.4f} | {net_dist.get('max', 0):.4f} | {net_dist.get('mean', 0):.4f} | {net_dist.get('sum', 0):.4f} |")
    lines.append("")

    # Section 4: Backrun Mechanism
    lines.append("## 4. Backrun (对前序引价交易的跟跑) 捕获特征")
    lines.append("")
    lines.append(f"- **同区块 Backrun 捕获率**: **{same_blk_share:.2%}** ({same_blk_backruns} / {cyclic_count})")
    lines.append(f"- **跨前一区块 Backrun 捕获率**: **{prev_blk_share:.2%}** ({prev_blk_backruns} / {cyclic_count})")
    if same_blk_backruns > 0:
        lines.append(f"- **同区块跟跑 Index Gap 统计**: min = {gap_dist.get('min')}, p10 = {gap_dist.get('p10')}, p50 (中位数) = {gap_dist.get('p50')}, p90 = {gap_dist.get('p90')}, max = {gap_dist.get('max')}")
    else:
        lines.append("- **同区块跟跑 Index Gap 统计**: 无同区块跟跑样本 (n=0)")
    lines.append("")

    # Section 5: Executors & Protocols
    lines.append("## 5. 竞争对手与协议结构分析")
    lines.append("")
    lines.append(f"- **独立执行合约数 (Distinct `to`)**: {distinct_execs}")
    lines.append(f"- **独立签名地址数 (Distinct `from`)**: {distinct_eoas}")
    lines.append("")
    if top_execs:
        lines.append("### 头部套利执行合约榜单")
        lines.append("")
        lines.append("| 排名 | 合约地址 (`to`) | 捕获套利笔数 | 占比 | 贡献毛利 (USDG) |")
        lines.append("| :--- | :--- | :--- | :--- | :--- |")
        for i, item in enumerate(top_execs[:5]):
            s = item["count"] / cyclic_count if cyclic_count > 0 else 0.0
            lines.append(f"| {i+1} | `{item['address']}` | {item['count']} | {s:.2%} | {item['profit_usdg']:.4f} |")
        lines.append("")

    lines.append("### 协议与腿数分布")
    lines.append("")
    lines.append("- **各协议在套利中出现次数**: " + ", ".join(f"{k}: {v} 次" for k, v in proto_mix.items()))
    lines.append("- **腿数结构分布**: " + ", ".join(f"{k} 腿: {v} 笔" for k, v in leg_counts.items()))
    if top_pools:
        lines.append("- **最高频套利池 Top 3**: " + ", ".join(f"`{p['pool']}` ({p['count']} 次)" for p in top_pools[:3]))
    lines.append("")

    # Section 6: Degenerate Conditions & Integrity Self-Check
    lines.append("## 6. 数据退化诊断与自检校验")
    lines.append("")
    if degenerate_flags:
        lines.append("### 判据退化声明")
        for df in degenerate_flags:
            lines.append(f"- :warning: **DEGENERATE**: {df}")
        lines.append("")
    else:
        lines.append("- **退化诊断**: 样本量充足，无 DEGENERATE 标记。")
        lines.append("")

    lines.append("### 自检一致性校验结果")
    lines.append("")
    lines.append(f"- **自检状态**: **{self_chk.get('status')}**")
    lines.append(f"- **读取明细行数**: {self_chk.get('rows_read')} 行")
    lines.append(f"- **分类计数重算校验**: 重新汇总 {self_chk.get('recomputed_counts')}，与汇总差值 {self_chk.get('diff_counts')}")
    lines.append(f"- **毛利润求和差值**: {self_chk.get('diff_gross_profit_usdg_sum')} USDG")
    lines.append(f"- **Gas成本求和差值**: {self_chk.get('diff_gas_cost_usdg_sum')} USDG")
    lines.append(f"- **净利润求和差值**: {self_chk.get('diff_net_profit_usdg_sum')} USDG")
    lines.append("")

    # Section 7: Objective Data-Driven Conclusion
    lines.append("## 7. 客观判据结论")
    lines.append("")
    if cyclic_count == 0:
        conclusion_str = (
            f"在采样的 {meta.get('total_sampled_blocks')} 个区块中未检出符合严格原子环形套利特征的交易（CYCLIC_ARB n=0）。"
            f"判据显示：在当前采样密度（覆盖率 {overall_samp_frac:.6%}）下，原子套利事件处于低频区间（日均估算 < 1 笔或低于分辨率阈值），"
            f"观测样本中 DEX 交互主要由 ROUTER_TRADE（{router_count} 笔，占比 {r_ratio:.2%}）及 SOLVER_OR_OTHER（{solver_count} 笔，占比 {s_ratio:.2%}）构成。"
        )
    else:
        top_share = (top_execs[0]["count"] / cyclic_count) if top_execs else 0.0
        conclusion_str = (
            f"在采样的 {meta.get('total_sampled_blocks')} 个区块中成功检出 {cyclic_count} 笔 CYCLIC_ARB 原子套利交易。"
            f"全网日均估算套利频次为 {daily_extrapolated:.2f} 笔/天。"
            f"竞争格局呈现 {distinct_execs} 个执行合约对抗，Top 1 执行者份额为 {top_share:.2%}（{top_execs[0]['count'] if top_execs else 0}/{cyclic_count} 笔）。"
            f"在时序竞争方面，同区块 Backrun 捕获率为 {same_blk_share:.2%}，index gap 中位数为 {gap_dist.get('p50')}；"
            f"可折算单笔毛利润中位数为 {gross_dist.get('p50', 0):.4f} USDG，单笔 Gas 成本中位数为 {gas_dist.get('p50', 0):.4f} USDG。"
        )
    lines.append(conclusion_str)
    lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main Execution Pipeline
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(
        description="Robinhood Chain Incumbent DEX Arbitrage & Solver Competition Tracker"
    )
    parser.add_argument("--rpc", default="https://rpc.mainnet.chain.robinhood.com", help="RPC endpoint")
    parser.add_argument("--out-dir", required=True, help="Output directory")
    parser.add_argument("--max-requests", type=int, default=800, help="Max RPC requests allowed")
    parser.add_argument("--spacing", type=float, default=4.0, help="Min seconds between RPC requests")
    parser.add_argument("--deadline-min", type=float, default=75.0, help="Deadline in minutes")
    parser.add_argument("--windows", type=int, default=16, help="Number of sampling windows")
    parser.add_argument("--window-blocks", type=int, default=150, help="Blocks per window")
    parser.add_argument("--max-txs", type=int, default=200, help="Max candidate transactions to deeply analyze")
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)

    # Configure Logging
    log_file = os.path.join(args.out_dir, "run.log")
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] [%(levelname)s] %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
    )
    logging.info(f"Starting analysis on Robinhood Chain with args: {vars(args)}")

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
    # tx_hash -> { "bot_events": [], "swap_events": [], "pools": set(), "blockNumber": int, "txIndex": int }
    grouped_txs = {}
    # Track pool 0x52e65b17 price events: list of (blockNumber, txIndex, sqrtPriceX96)
    ref_pool_prices = []

    logging.info("Step 2: Querying eth_getLogs for all sampling windows...")
    for idx, (w_start, w_end) in enumerate(windows):
        logging.info(f"Window {idx+1}/{len(windows)}: blocks [{w_start}, {w_end}]")
        params = [{
            "fromBlock": hex(w_start),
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
                    if tx_h not in grouped_txs:
                        grouped_txs[tx_h] = {
                            "tx_hash": tx_h,
                            "bot_events": [],
                            "swap_events": [],
                            "pools": set(),
                            "blockNumber": int(log.get("blockNumber", "0x0"), 16),
                            "txIndex": int(log.get("transactionIndex", "0x0"), 16),
                        }

                    t0 = (log.get("topics") or [""])[0].lower()
                    emitter = log.get("address", "").lower()

                    if t0 in BOT_TOPIC_MAP:
                        grouped_txs[tx_h]["bot_events"].append(log)
                    elif t0 in SWAP_TOPIC_MAP:
                        grouped_txs[tx_h]["swap_events"].append(log)
                        # Determine pool identifier
                        if t0 == TOPIC_V4_SWAP and len(log.get("topics", [])) > 1:
                            pool_id = f"v4_{log['topics'][1].lower()}"
                        else:
                            pool_id = emitter
                        grouped_txs[tx_h]["pools"].add(pool_id)

                        # Check reference WETH/USDG pool
                        if emitter == WETH_USDG_POOL and t0 == TOPIC_UNIV3_SWAP:
                            sp96 = parse_univ3_swap_data(log.get("data", ""))
                            if sp96:
                                blk = int(log.get("blockNumber", "0x0"), 16)
                                txi = int(log.get("transactionIndex", "0x0"), 16)
                                ref_pool_prices.append((blk, txi, sp96))
        except Exception as e:
            logging.error(f"Failed to fetch logs for window [{w_start}, {w_end}]: {e}")

    ref_pool_prices.sort(key=lambda x: (x[0], x[1]))
    logging.info(
        f"Collected {len(all_window_logs)} logs across {len(grouped_txs)} unique txs; {len(ref_pool_prices)} ref pool price updates."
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

    # Step 3: Candidate Selection Stratification
    logging.info("Step 3: Selecting candidates stratified...")
    bot_txs = [v for v in grouped_txs.values() if len(v["bot_events"]) > 0]
    multi_pool_txs = [v for v in grouped_txs.values() if len(v["bot_events"]) == 0 and len(v["pools"]) >= 2]
    multi_pool_txs.sort(key=lambda x: len(x["pools"]), reverse=True)

    max_txs = args.max_txs
    half_cap = max_txs // 2

    selected_bot = bot_txs[:half_cap]
    remaining_quota = max_txs - len(selected_bot)
    selected_multi = multi_pool_txs[:remaining_quota]

    selected_candidates = selected_bot + selected_multi
    # If still room, backfill with remaining bot txs or multi-pool txs
    if len(selected_candidates) < max_txs:
        extra_bots = bot_txs[half_cap : half_cap + (max_txs - len(selected_candidates))]
        selected_candidates.extend(extra_bots)

    logging.info(
        f"Selected {len(selected_candidates)} candidates: {len(selected_bot)} bot txs + {len(selected_multi)} multi-pool txs."
    )

    total_candidates_found = len(bot_txs) + len(multi_pool_txs)

    # Step 4: Per-TX Fetching (Receipts, TX details, Block headers cached)
    logging.info("Step 4: Fetching transaction receipts and data...")
    block_cache = {}  # block_num -> block_data
    analyzed_rows = []

    batch_receipt_tuples = []
    batch_tx_tuples = []
    needed_tx_hashes = [c["tx_hash"] for c in selected_candidates]

    # Batch receipts in chunks of 5
    receipt_map = {}
    for i in range(0, len(needed_tx_hashes), 5):
        chunk = needed_tx_hashes[i : i + 5]
        calls = [("eth_getTransactionReceipt", [h]) for h in chunk]
        results = client.call_batch(calls)
        for h, r in zip(chunk, results):
            receipt_map[h] = r

    # Batch txs in chunks of 5
    tx_map = {}
    for i in range(0, len(needed_tx_hashes), 5):
        chunk = needed_tx_hashes[i : i + 5]
        calls = [("eth_getTransactionByHash", [h]) for h in chunk]
        results = client.call_batch(calls)
        for h, t in zip(chunk, results):
            tx_map[h] = t

    # Gather required blocks and batch fetch them
    needed_blocks = set()
    for h in needed_tx_hashes:
        t = tx_map.get(h)
        if t and t.get("blockNumber"):
            needed_blocks.add(int(t["blockNumber"], 16))
        elif receipt_map.get(h) and receipt_map[h].get("blockNumber"):
            needed_blocks.add(int(receipt_map[h]["blockNumber"], 16))

    needed_blocks_list = list(needed_blocks)
    for i in range(0, len(needed_blocks_list), 5):
        chunk = needed_blocks_list[i : i + 5]
        calls = [("eth_getBlockByNumber", [hex(b), False]) for b in chunk]
        results = client.call_batch(calls)
        for b, blk in zip(chunk, results):
            block_cache[b] = blk

    logging.info(f"Fetched data for {len(needed_tx_hashes)} txs and {len(block_cache)} blocks.")

    # Helper to find nearest sqrtPriceX96
    def get_nearest_sqrt_price(blk_num, tx_idx):
        if not ref_pool_prices:
            return baseline_sqrt_price_x96
        # Find latest price <= this block & index
        candidate_price = None
        for b, idx, p in ref_pool_prices:
            if (b < blk_num) or (b == blk_num and idx <= tx_idx):
                candidate_price = p
            elif b > blk_num:
                break
        return candidate_price if candidate_price is not None else baseline_sqrt_price_x96

    # Step 5 & 6 & 7: Process each transaction
    logging.info("Step 5-7: Analyzing deltas, classifying, computing profits and backruns...")

    # Index window swap logs by (blockNumber, pool_id) -> list of (txHash, txIndex, log)
    # for fast backrun checking
    pool_block_swaps = {}
    for log in all_window_logs:
        t0 = (log.get("topics") or [""])[0].lower()
        if t0 in SWAP_TOPIC_MAP:
            blk = int(log.get("blockNumber", "0x0"), 16)
            txi = int(log.get("transactionIndex", "0x0"), 16)
            emitter = log.get("address", "").lower()
            if t0 == TOPIC_V4_SWAP and len(log.get("topics", [])) > 1:
                pid = f"v4_{log['topics'][1].lower()}"
            else:
                pid = emitter
            key = (blk, pid)
            if key not in pool_block_swaps:
                pool_block_swaps[key] = []
            pool_block_swaps[key].append((log.get("transactionHash", "").lower(), txi, log))

    for candidate in selected_candidates:
        tx_h = candidate["tx_hash"]
        receipt = receipt_map.get(tx_h)
        tx_data = tx_map.get(tx_h)
        if not receipt or not tx_data:
            continue

        tx_from = tx_data.get("from", "").lower()
        tx_to = (tx_data.get("to") or "").lower()
        status = int(receipt.get("status", "0x0"), 16)
        gas_used = int(receipt.get("gasUsed", "0x0"), 16)
        effective_gas_price = int(receipt.get("effectiveGasPrice", tx_data.get("gasPrice", "0x0")), 16)
        tx_index = int(receipt.get("transactionIndex", tx_data.get("transactionIndex", "0x0")), 16)
        block_num = int(receipt.get("blockNumber", tx_data.get("blockNumber", "0x0")), 16)

        # L1 gas if present (OP stack or Arbitrum Orbit style fields)
        l1_fee = int(receipt.get("l1Fee", "0x0"), 16) if "l1Fee" in receipt else 0
        l1_gas_used = int(receipt.get("gasUsedForL1", receipt.get("l1GasUsed", "0x0")), 16)

        gas_cost_wei = (gas_used * effective_gas_price) + l1_fee

        # Parse ERC20 Transfers from receipt logs
        token_deltas = {}  # addr -> { token -> delta }
        token_volumes = {}  # token -> total_transferred
        touched_pools = set()
        protocols_used = set()

        for lg in receipt.get("logs", []):
            lg_topics = lg.get("topics", [])
            if not lg_topics:
                continue
            lg_t0 = lg_topics[0].lower()
            lg_addr = lg.get("address", "").lower()

            if lg_t0 in SWAP_TOPIC_MAP:
                protocols_used.add(SWAP_TOPIC_MAP[lg_t0])
                if lg_t0 == TOPIC_V4_SWAP and len(lg_topics) > 1:
                    touched_pools.add(f"v4_{lg_topics[1].lower()}")
                else:
                    touched_pools.add(lg_addr)

            if lg_t0 == TOPIC_ERC20_TRANSFER and len(lg_topics) >= 3:
                token = lg_addr
                from_a = decode_address(lg_topics[1])
                to_a = decode_address(lg_topics[2])
                val_data = lg.get("data", "0x0")
                val = int(val_data, 16) if val_data not in ("", "0x") else 0

                token_volumes[token] = token_volumes.get(token, 0) + val

                if from_a not in token_deltas:
                    token_deltas[from_a] = {}
                token_deltas[from_a][token] = token_deltas[from_a].get(token, 0) - val

                if to_a not in token_deltas:
                    token_deltas[to_a] = {}
                token_deltas[to_a][token] = token_deltas[to_a].get(token, 0) + val

        # Classification
        classification, winner_addr, profit_token, profit_raw = classify_tx_deltas(
            tx_from, tx_to, token_deltas, token_volumes
        )

        # Reference price for conversion
        sqrt_price_x96 = get_nearest_sqrt_price(block_num, tx_index)
        gas_cost_usdg = weth_wei_to_usdg(gas_cost_wei, sqrt_price_x96)

        profit_usdg = 0.0
        net_profit_usdg = 0.0
        is_convertible = False
        unconvertible_token = None

        if classification == "CYCLIC_ARB":
            if profit_token == WETH_ADDR:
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
                profit_usdg = None
                net_profit_usdg = None

        # Backrun check for CYCLIC_ARB
        is_backrun_same_block = False
        is_backrun_prev_block = False
        backrun_index_gap = None
        preceding_tx_hash = None

        if classification == "CYCLIC_ARB" and touched_pools:
            # Same block check
            closest_prec_index = -1
            for p in touched_pools:
                key_same = (block_num, p)
                for prec_h, prec_idx, _ in pool_block_swaps.get(key_same, []):
                    if prec_h != tx_h and prec_idx < tx_index:
                        if prec_idx > closest_prec_index:
                            closest_prec_index = prec_idx
                            preceding_tx_hash = prec_h
            if closest_prec_index != -1:
                is_backrun_same_block = True
                backrun_index_gap = tx_index - closest_prec_index

            # Previous block check
            for p in touched_pools:
                key_prev = (block_num - 1, p)
                if key_prev in pool_block_swaps and len(pool_block_swaps[key_prev]) > 0:
                    is_backrun_prev_block = True
                    break

        row = {
            "tx_hash": tx_h,
            "block_number": block_num,
            "transaction_index": tx_index,
            "from_address": tx_from,
            "to_address": tx_to,
            "status": status,
            "gas_used": gas_used,
            "effective_gas_price": effective_gas_price,
            "l1_fee_wei": l1_fee,
            "gas_cost_wei": gas_cost_wei,
            "gas_cost_usdg": round(gas_cost_usdg, 6),
            "classification": classification,
            "winner_address": winner_addr,
            "profit_token": profit_token,
            "profit_raw": str(profit_raw) if profit_raw is not None else None,
            "is_convertible": is_convertible,
            "unconvertible_token": unconvertible_token,
            "profit_usdg": round(profit_usdg, 6) if profit_usdg is not None else None,
            "net_profit_usdg": round(net_profit_usdg, 6) if net_profit_usdg is not None else None,
            "is_backrun_same_block": is_backrun_same_block,
            "is_backrun_prev_block": is_backrun_prev_block,
            "backrun_index_gap": backrun_index_gap,
            "preceding_tx_hash": preceding_tx_hash,
            "pools_touched": list(touched_pools),
            "protocols_used": list(protocols_used),
            "num_legs": len(touched_pools),
            "sqrt_price_x96_used": str(sqrt_price_x96) if sqrt_price_x96 else None,
        }
        analyzed_rows.append(row)

    # Write tx_table.jsonl incrementally
    logging.info(f"Writing {len(analyzed_rows)} transaction records to {tx_table_path}...")
    with open(tx_table_path, "w", encoding="utf-8") as f:
        for r in analyzed_rows:
            f.write(json.dumps(r) + "\n")

    # Step 8: Aggregations & Extrapolations
    logging.info("Step 8: Computing aggregates and extrapolations...")
    counts_by_class = {"CYCLIC_ARB": 0, "ROUTER_TRADE": 0, "SOLVER_OR_OTHER": 0}
    for r in analyzed_rows:
        c = r["classification"]
        counts_by_class[c] = counts_by_class.get(c, 0) + 1

    total_sampled_blocks = sum(w[1] - w[0] + 1 for w in windows)
    block_sampling_fraction = total_sampled_blocks / 864000.0 if span_blocks > 0 else 1.0
    cand_sampling_fraction = (
        (len(analyzed_rows) / total_candidates_found) if total_candidates_found > 0 else 1.0
    )
    overall_sampling_fraction = block_sampling_fraction * cand_sampling_fraction

    cyclic_arbs = [r for r in analyzed_rows if r["classification"] == "CYCLIC_ARB"]
    convertible_arbs = [r for r in cyclic_arbs if r["is_convertible"]]

    gross_profits = [r["profit_usdg"] for r in convertible_arbs if r["profit_usdg"] is not None]
    gas_costs_arb = [r["gas_cost_usdg"] for r in convertible_arbs if r["gas_cost_usdg"] is not None]
    net_profits = [r["net_profit_usdg"] for r in convertible_arbs if r["net_profit_usdg"] is not None]
    all_gas_costs = [r["gas_cost_usdg"] for r in analyzed_rows if r["gas_cost_usdg"] is not None]

    degenerate_flags = []
    if len(convertible_arbs) < 5:
        degenerate_flags.append(
            f"Convertible cyclic arb sample size is small (n={len(convertible_arbs)} < 5); distribution statistics are marked DEGENERATE."
        )
    if overall_sampling_fraction <= 0.0:
        degenerate_flags.append("Overall sampling fraction is zero or undefined; extrapolation is marked DEGENERATE.")

    extrapolated_daily_cyclic_arbs = (
        round(len(cyclic_arbs) / overall_sampling_fraction, 2) if overall_sampling_fraction > 0 else 0.0
    )

    # Backrun stats
    same_blk_backruns = [r for r in cyclic_arbs if r["is_backrun_same_block"]]
    prev_blk_backruns = [r for r in cyclic_arbs if r["is_backrun_prev_block"]]
    same_blk_gaps = [r["backrun_index_gap"] for r in same_blk_backruns if r["backrun_index_gap"] is not None]

    # Executor competition
    exec_counts = {}
    exec_profits = {}
    eoa_counts = {}
    for r in cyclic_arbs:
        to_a = r["to_address"]
        from_a = r["from_address"]
        exec_counts[to_a] = exec_counts.get(to_a, 0) + 1
        p_val = r["profit_usdg"] or 0.0
        exec_profits[to_a] = exec_profits.get(to_a, 0.0) + p_val
        eoa_counts[from_a] = eoa_counts.get(from_a, 0) + 1

    top_executors = []
    for a, cnt in sorted(exec_counts.items(), key=lambda x: x[1], reverse=True):
        top_executors.append({
            "address": a,
            "count": cnt,
            "profit_usdg": round(exec_profits.get(a, 0.0), 4),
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

    # Blocks with >= 1 cyclic arb
    blocks_with_arb = set(r["block_number"] for r in cyclic_arbs)
    share_blocks_with_arb = (len(blocks_with_arb) / total_sampled_blocks) if total_sampled_blocks > 0 else 0.0

    aggregates = {
        "total_analyzed_txs": len(analyzed_rows),
        "class_counts": counts_by_class,
        "sampling": {
            "total_sampled_blocks": total_sampled_blocks,
            "span_blocks": span_blocks,
            "block_sampling_fraction": round(block_sampling_fraction, 8),
            "total_candidates_found": total_candidates_found,
            "analyzed_candidates": len(analyzed_rows),
            "cand_sampling_fraction": round(cand_sampling_fraction, 8),
            "overall_sampling_fraction": round(overall_sampling_fraction, 8),
        },
        "extrapolated_daily_cyclic_arbs": extrapolated_daily_cyclic_arbs,
        "share_of_sampled_blocks_with_cyclic_arb": round(share_blocks_with_arb, 6),
        "blocks_with_cyclic_arb_count": len(blocks_with_arb),
        "unconvertible_arbs_count": len(cyclic_arbs) - len(convertible_arbs),
        "profit_distributions": {
            "gross_profit_usdg": calc_percentiles(gross_profits),
            "gas_cost_usdg": calc_percentiles(gas_costs_arb),
            "net_profit_usdg": calc_percentiles(net_profits),
            "all_tx_gas_cost_usdg": calc_percentiles(all_gas_costs),
        },
        "backrun_stats": {
            "same_block_backrun_count": len(same_blk_backruns),
            "same_block_backrun_fraction": round(len(same_blk_backruns) / len(cyclic_arbs), 6) if cyclic_arbs else 0.0,
            "prev_block_backrun_count": len(prev_blk_backruns),
            "prev_block_backrun_fraction": round(len(prev_blk_backruns) / len(cyclic_arbs), 6) if cyclic_arbs else 0.0,
            "index_gap_distribution": calc_percentiles(same_blk_gaps),
        },
        "executors": {
            "distinct_executors_count": len(exec_counts),
            "distinct_eoas_count": len(eoa_counts),
            "top_executors_by_count": top_executors,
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
    logging.info("Running self-check routine...")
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

    logging.info("Run finished successfully!")
    print("\n" + "=" * 50)
    print(f"TASK COMPLETED. Output written to {args.out_dir}")
    print(f"Self-Check: {self_check_results['status']}")
    print(f"Analyzed {len(analyzed_rows)} txs: {counts_by_class}")
    print("=" * 50 + "\n")


if __name__ == "__main__":
    main()
