#!/usr/bin/env python3
"""
rh_w6_fee_ordering.py - Probe Robinhood Chain fee structure, transaction ordering, and arbitrage costs.
Complies with anti-fabrication rules: conclusions are programmatically generated from observed metrics.
"""

import argparse
import json
import logging
import math
import sys
import time
import urllib.error
import urllib.request
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ALLOWLIST = {
    "eth_chainId",
    "eth_blockNumber",
    "eth_gasPrice",
    "eth_maxPriorityFeePerGas",
    "eth_feeHistory",
    "eth_getBlockByNumber",
    "eth_getTransactionReceipt",
    "eth_call",
    "eth_getCode",
}

SWAP_TOPIC_UNIV3 = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
SWAP_TOPIC_UNIV4 = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
WETH_USDG_POOL = "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"
SLOT0_SELECTOR = "0x3850c7bd"


class RPCClient:
    def __init__(self, rpc_url: str, spacing: float, max_requests: int, out_dir: Path, logger: logging.Logger):
        self.rpc_url = rpc_url
        self.spacing = spacing
        self.max_requests = max_requests
        self.out_dir = out_dir
        self.logger = logger
        self.request_count = 0
        self.consecutive_429 = 0
        self.requests_log_path = out_dir / "requests.jsonl"
        self._last_call_time = 0.0

    def call(self, method: str, params: list) -> Any:
        if method not in ALLOWLIST:
            raise ValueError(f"Method '{method}' is not in the RPC allowlist: {ALLOWLIST}")

        if self.request_count >= self.max_requests:
            raise RuntimeError(f"Maximum requests limit ({self.max_requests}) reached.")

        elapsed_since_last = time.time() - self._last_call_time
        if elapsed_since_last < self.spacing:
            sleep_needed = self.spacing - elapsed_since_last
            time.sleep(sleep_needed)

        req_id = self.request_count + 1
        payload = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params,
        }
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "rh-w6-probe/1.0",
        }

        req = urllib.request.Request(self.rpc_url, data=body, headers=headers, method="POST")
        start_t = time.time()
        status_code = None
        response_data = None
        error_msg = None

        while True:
            try:
                self.request_count += 1
                self._last_call_time = time.time()
                with urllib.request.urlopen(req, timeout=30.0) as resp:
                    status_code = resp.status
                    resp_bytes = resp.read()
                    response_data = json.loads(resp_bytes.decode("utf-8"))
                    self.consecutive_429 = 0
                    break
            except urllib.error.HTTPError as e:
                status_code = e.code
                error_msg = str(e)
                if status_code in (401, 403):
                    self.logger.error(f"HTTP {status_code} received. Aborting probe.")
                    self._log_request(req_id, method, params, status_code, (time.time() - start_t) * 1000, error_msg)
                    raise RuntimeError(f"Fatal HTTP error: {status_code}")
                elif status_code == 429:
                    self.consecutive_429 += 1
                    self.logger.warning(f"HTTP 429 encountered (count {self.consecutive_429}/3).")
                    if self.consecutive_429 >= 3:
                        self.logger.error("Abort: 3 consecutive 429 errors received.")
                        self._log_request(req_id, method, params, status_code, (time.time() - start_t) * 1000, error_msg)
                        raise RuntimeError("Aborted after 3 consecutive HTTP 429 responses.")
                    retry_after_hdr = e.headers.get("Retry-After") if e.headers else None
                    retry_after = 60.0
                    if retry_after_hdr:
                        try:
                            retry_after = float(retry_after_hdr)
                        except ValueError:
                            retry_after = 60.0
                    self.logger.info(f"Sleeping {retry_after}s for Retry-After...")
                    time.sleep(retry_after)
                    continue
                else:
                    self.logger.error(f"HTTP error {status_code}: {e}")
                    self._log_request(req_id, method, params, status_code, (time.time() - start_t) * 1000, error_msg)
                    raise
            except Exception as e:
                error_msg = str(e)
                self.logger.error(f"Request exception for {method}: {e}")
                self._log_request(req_id, method, params, status_code, (time.time() - start_t) * 1000, error_msg)
                raise

        duration_ms = (time.time() - start_t) * 1000
        rpc_error = response_data.get("error") if response_data else None
        self._log_request(req_id, method, params, status_code, duration_ms, str(rpc_error) if rpc_error else None)

        if rpc_error:
            raise RuntimeError(f"RPC returned error: {rpc_error}")
        return response_data.get("result")

    def _log_request(self, req_id: int, method: str, params: list, status: Optional[int], duration_ms: float, error: Optional[str]):
        record = {
            "timestamp": time.time(),
            "id": req_id,
            "method": method,
            "params_summary": [p if isinstance(p, str) else type(p).__name__ for p in params],
            "status_code": status,
            "duration_ms": round(duration_ms, 2),
            "error": error,
        }
        with open(self.requests_log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")


def decode_hex_uint(hex_str: Optional[str]) -> Optional[int]:
    if not hex_str or not isinstance(hex_str, str):
        return None
    cleaned = hex_str.strip()
    if cleaned.startswith("0x") or cleaned.startswith("0X"):
        return int(cleaned, 16)
    return int(cleaned)


def decode_uint256_array(hex_str: Optional[str]) -> List[int]:
    if not hex_str or hex_str == "0x":
        return []
    raw = hex_str[2:] if hex_str.startswith("0x") else hex_str
    if len(raw) % 64 != 0:
        return []
    res = []
    for i in range(0, len(raw), 64):
        chunk = raw[i : i + 64]
        res.append(int(chunk, 16))
    return res


def spearman_correlation(x: List[float], y: List[float]) -> Optional[float]:
    n = len(x)
    if n < 3:
        return None

    def get_ranks(vals: List[float]) -> List[float]:
        sorted_pairs = sorted(enumerate(vals), key=lambda item: item[1])
        ranks = [0.0] * len(vals)
        i = 0
        while i < len(vals):
            j = i
            while j + 1 < len(vals) and sorted_pairs[j + 1][1] == sorted_pairs[i][1]:
                j += 1
            avg_rank = (i + j + 2) / 2.0
            for k in range(i, j + 1):
                ranks[sorted_pairs[k][0]] = avg_rank
            i = j + 1
        return ranks

    rank_x = get_ranks(x)
    rank_y = get_ranks(y)

    mean_x = sum(rank_x) / n
    mean_y = sum(rank_y) / n

    num = sum((rank_x[i] - mean_x) * (rank_y[i] - mean_y) for i in range(n))
    den_x = sum((rank_x[i] - mean_x) ** 2 for i in range(n))
    den_y = sum((rank_y[i] - mean_y) ** 2 for i in range(n))

    if den_x == 0 or den_y == 0:
        return 0.0  # degenerate rank variance (all priority fees identical)

    return num / math.sqrt(den_x * den_y)


def count_priority_inversions(priority_fees: List[int]) -> int:
    inversions = 0
    n = len(priority_fees)
    for i in range(n):
        for j in range(i + 1, n):
            if priority_fees[j] > priority_fees[i]:
                inversions += 1
    return inversions


def save_json(data: Any, path: Path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def append_jsonl(record: Any, path: Path):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def setup_logger(out_dir: Path) -> logging.Logger:
    logger = logging.getLogger("rh_probe")
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("[%(asctime)s] %(levelname)s: %(message)s")
    fh = logging.FileHandler(out_dir / "run.log", encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(sh)
    return logger


def main():
    parser = argparse.ArgumentParser(description="Robinhood Chain Fee & Ordering Probe")
    parser.add_argument("--rpc", default="https://rpc.mainnet.chain.robinhood.com", help="RPC URL")
    parser.add_argument("--out-dir", required=True, help="Output directory path")
    parser.add_argument("--max-requests", type=int, default=250, help="Max RPC requests allowed")
    parser.add_argument("--spacing", type=float, default=5.0, help="Minimum seconds between requests")
    parser.add_argument("--blocks", type=int, default=60, help="Number of blocks to inspect for ordering")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    logger = setup_logger(out_dir)

    result_file = out_dir / "RESULT.json"
    blocks_ordering_file = out_dir / "blocks_ordering.jsonl"
    report_file = out_dir / "REPORT.md"

    client = RPCClient(args.rpc, args.spacing, args.max_requests, out_dir, logger)

    result_data: Dict[str, Any] = {
        "target_chain_id": "0x1237",
        "target_chain_id_dec": 4663,
        "actual_chain_id": None,
        "chain_id_match": False,
        "fee_market": {},
        "arb_os_precompiles": {},
        "timeboost": {},
        "ordering_analysis": {},
        "arbitrage_tx_samples": [],
        "usd_pricing": {},
        "verdicts": {},
    }

    logger.info("=== STEP 1: Verify Chain ID ===")
    chain_id_hex = client.call("eth_chainId", [])
    result_data["actual_chain_id"] = chain_id_hex
    chain_id_dec = decode_hex_uint(chain_id_hex)
    result_data["actual_chain_id_dec"] = chain_id_dec
    if chain_id_hex == "0x1237" or chain_id_dec == 4663:
        result_data["chain_id_match"] = True
        logger.info(f"Chain ID matched: {chain_id_hex} (4663)")
    else:
        result_data["chain_id_match"] = False
        logger.error(f"Chain ID mismatch! Expected 0x1237 (4663), got {chain_id_hex} ({chain_id_dec}). Aborting.")
        save_json(result_data, result_file)
        return

    save_json(result_data, result_file)

    logger.info("=== STEP 2: Current Fee Parameters & History ===")
    gas_price_hex = client.call("eth_gasPrice", [])
    max_priority_hex = client.call("eth_maxPriorityFeePerGas", [])
    fee_hist = client.call("eth_feeHistory", ["0x14", "latest", [10, 50, 90]])

    gas_price_wei = decode_hex_uint(gas_price_hex)
    max_priority_wei = decode_hex_uint(max_priority_hex)

    result_data["fee_market"] = {
        "eth_gasPrice_raw": gas_price_hex,
        "eth_gasPrice_wei": gas_price_wei,
        "eth_gasPrice_gwei": round(gas_price_wei / 1e9, 4) if gas_price_wei is not None else None,
        "eth_maxPriorityFeePerGas_raw": max_priority_hex,
        "eth_maxPriorityFeePerGas_wei": max_priority_wei,
        "eth_maxPriorityFeePerGas_gwei": round(max_priority_wei / 1e9, 4) if max_priority_wei is not None else None,
        "feeHistory": {
            "oldestBlock": fee_hist.get("oldestBlock") if fee_hist else None,
            "baseFeePerGas": [decode_hex_uint(b) for b in fee_hist.get("baseFeePerGas", [])] if fee_hist else [],
            "gasUsedRatio": fee_hist.get("gasUsedRatio") if fee_hist else [],
            "reward": [[decode_hex_uint(r) for r in row] for row in fee_hist.get("reward", [])] if fee_hist and fee_hist.get("reward") else [],
        },
    }
    save_json(result_data, result_file)

    logger.info("=== STEP 3: ArbOS Precompiles ===")
    # ArbGasInfo 0x6C
    arb_gas_info_addr = "0x000000000000000000000000000000000000006c"
    # ArbSys 0x64
    arb_sys_addr = "0x0000000000000000000000000000000000000064"
    # ArbOwnerPublic 0x70
    arb_owner_pub_addr = "0x0000000000000000000000000000000000000070"

    def safe_eth_call(to: str, data: str) -> Tuple[Optional[str], Optional[str]]:
        try:
            res = client.call("eth_call", [{"to": to, "data": data}, "latest"])
            return res, None
        except Exception as e:
            return None, str(e)

    # ArbGasInfo getPricesInWei() 0x41b247a8
    raw_prices, err_prices = safe_eth_call(arb_gas_info_addr, "0x41b247a8")
    decoded_prices = decode_uint256_array(raw_prices)
    # ArbGasInfo getL1BaseFeeEstimate() 0xf5d6ded7
    raw_l1_est, err_l1_est = safe_eth_call(arb_gas_info_addr, "0xf5d6ded7")
    decoded_l1_est = decode_hex_uint(raw_l1_est)
    # ArbGasInfo getMinimumGasPrice() 0xf918379a
    raw_min_gas, err_min_gas = safe_eth_call(arb_gas_info_addr, "0xf918379a")
    decoded_min_gas = decode_hex_uint(raw_min_gas)

    # ArbSys arbOSVersion() 0x051038f2
    raw_os_ver, err_os_ver = safe_eth_call(arb_sys_addr, "0x051038f2")
    decoded_os_ver = decode_hex_uint(raw_os_ver)
    # ArbSys arbBlockNumber() 0xa3b1b31d
    raw_arb_block, err_arb_block = safe_eth_call(arb_sys_addr, "0xa3b1b31d")
    decoded_arb_block = decode_hex_uint(raw_arb_block)

    # ArbOwnerPublic getCode
    owner_pub_code = client.call("eth_getCode", [arb_owner_pub_addr, "latest"])
    raw_net_fee, err_net_fee = safe_eth_call(arb_owner_pub_addr, "0x2d9125e9")

    # Timeboost probe selectors
    # In Arbitrum Nitro ArbOwner / ArbOwnerPublic, known or candidate selectors:
    # 0x9a8e0f1e (getTimeboostConfig), 0x51cbeeb3 (timeboostExpressLane), 0x6e7e4359
    # We probe and record exact evidence, labelling unrecognized ones.
    tb_candidates = {
        "getTimeboostConfig_0x9a8e0f1e": "0x9a8e0f1e",
        "timeboostExpressLane_0x51cbeeb3": "0x51cbeeb3",
    }
    tb_probes = {}
    for name, sel in tb_candidates.items():
        raw_res, err_res = safe_eth_call(arb_owner_pub_addr, sel)
        tb_probes[name] = {"selector": sel, "raw": raw_res, "error": err_res}

    timeboost_evidence = []
    has_active_tb = False
    for k, v in tb_probes.items():
        if v["raw"] and v["raw"] != "0x":
            has_active_tb = True
            timeboost_evidence.append(f"{k} returned {v['raw']}")
        else:
            timeboost_evidence.append(f"{k} failed/reverted: {v['error']}")

    if has_active_tb:
        tb_status = "ACTIVE"
    else:
        tb_status = "NOT_FOUND_BY_THIS_PROBE"

    result_data["arb_os_precompiles"] = {
        "ArbGasInfo": {
            "address": arb_gas_info_addr,
            "getPricesInWei": {
                "selector": "0x41b247a8",
                "raw": raw_prices,
                "error": err_prices,
                "decoded_uint256_array": decoded_prices,
                "labels": ["perL2Tx", "perL1CalldataByte", "perStorageAllocation", "perArbGasBase", "perArbGasCongestion", "perArbGasTotal"] if len(decoded_prices) == 6 else [],
            },
            "getL1BaseFeeEstimate": {
                "selector": "0xf5d6ded7",
                "raw": raw_l1_est,
                "error": err_l1_est,
                "decoded_wei": decoded_l1_est,
            },
            "getMinimumGasPrice": {
                "selector": "0xf918379a",
                "raw": raw_min_gas,
                "error": err_min_gas,
                "decoded_wei": decoded_min_gas,
            },
        },
        "ArbSys": {
            "address": arb_sys_addr,
            "arbOSVersion": {
                "selector": "0x051038f2",
                "raw": raw_os_ver,
                "error": err_os_ver,
                "decoded": decoded_os_ver,
            },
            "arbBlockNumber": {
                "selector": "0xa3b1b31d",
                "raw": raw_arb_block,
                "error": err_arb_block,
                "decoded": decoded_arb_block,
            },
        },
        "ArbOwnerPublic": {
            "address": arb_owner_pub_addr,
            "code": owner_pub_code,
            "has_code": owner_pub_code is not None and owner_pub_code != "0x",
            "getNetworkFeeAccount": {
                "selector": "0x2d9125e9",
                "raw": raw_net_fee,
                "error": err_net_fee,
            },
        },
    }

    result_data["timeboost"] = {
        "TIMEBOOST_STATUS": tb_status,
        "evidence": timeboost_evidence,
        "probes": tb_probes,
    }
    save_json(result_data, result_file)

    logger.info(f"=== STEP 4: Ordering Analysis across {args.blocks} blocks ===")
    latest_block_hex = client.call("eth_blockNumber", [])
    latest_block_num = decode_hex_uint(latest_block_hex)
    logger.info(f"Latest block number: {latest_block_num} ({latest_block_hex})")

    # Reserve requests: we need up to 5 receipts + 1 slot0 call = 6 requests
    # Leave room for them by capping block fetching
    remaining_reqs = client.max_requests - client.request_count - 8
    target_blocks_to_fetch = min(args.blocks, max(remaining_reqs, 5))
    start_block = latest_block_num - target_blocks_to_fetch + 1
    logger.info(f"Fetching {target_blocks_to_fetch} blocks ({start_block} to {latest_block_num})...")

    blocks_data = []
    block_records = []
    candidate_tx_hashes = []

    for b_num in range(start_block, latest_block_num + 1):
        if client.request_count >= client.max_requests - 8:
            logger.warning("Approaching max requests limit; ending block fetching early.")
            break
        b_hex = hex(b_num)
        try:
            b_obj = client.call("eth_getBlockByNumber", [b_hex, True])
        except Exception as e:
            logger.warning(f"Failed to fetch block {b_num}: {e}")
            continue

        if not b_obj:
            continue
        blocks_data.append(b_obj)

        txs = b_obj.get("transactions", [])
        base_fee_hex = b_obj.get("baseFeePerGas")
        base_fee = decode_hex_uint(base_fee_hex) or 0
        gas_used = decode_hex_uint(b_obj.get("gasUsed")) or 0

        # Filter out Arbitrum system/deposit transactions (type 0x64 or from alias)
        user_txs = []
        for t in txs:
            t_type = t.get("type", "0x0")
            t_from = (t.get("from") or "").lower()
            if t_type in ("0x64", "100"):  # Arbitrum deposit tx type
                continue
            if t_from == "0x00000000000000000000000000000000000a4b05":
                continue
            user_txs.append(t)

            # Potential arbitrage tx candidate: contract calls with input length > 10
            t_to = t.get("to")
            t_input = t.get("input", "0x")
            if t_to and len(t_input) > 10:
                candidate_tx_hashes.append(t.get("hash"))

        tx_indices = []
        eff_priorities = []
        raw_gas_prices = []
        tx_types_in_block = []

        for idx, t in enumerate(user_txs):
            t_type = t.get("type", "0x0")
            tx_types_in_block.append(t_type)
            tx_idx = decode_hex_uint(t.get("transactionIndex"))
            if tx_idx is None:
                tx_idx = idx

            gp = decode_hex_uint(t.get("gasPrice")) or 0
            raw_gas_prices.append(gp)

            if t_type == "0x2":  # EIP-1559
                max_fee = decode_hex_uint(t.get("maxFeePerGas")) or 0
                max_prio = decode_hex_uint(t.get("maxPriorityFeePerGas")) or 0
                eff_prio = min(max_prio, max(0, max_fee - base_fee))
            else:
                eff_prio = max(0, gp - base_fee)

            tx_indices.append(float(tx_idx))
            eff_priorities.append(eff_prio)

        n_txs = len(user_txs)
        corr = None
        inversions = 0
        is_degenerate = False

        if n_txs >= 3:
            # Check for degenerate variance
            if len(set(eff_priorities)) == 1:
                is_degenerate = True
                corr = 0.0
            else:
                corr = spearman_correlation(tx_indices, [float(p) for p in eff_priorities])
            inversions = count_priority_inversions(eff_priorities)
        else:
            is_degenerate = True

        b_record = {
            "block_number": b_num,
            "timestamp": decode_hex_uint(b_obj.get("timestamp")),
            "gas_used": gas_used,
            "total_txs": len(txs),
            "user_txs": n_txs,
            "base_fee_wei": base_fee,
            "spearman_corr": round(corr, 4) if corr is not None else None,
            "inversions": inversions,
            "is_degenerate": is_degenerate,
            "effective_priorities_wei": eff_priorities,
            "tx_types": list(set(tx_types_in_block)),
        }
        block_records.append(b_record)
        append_jsonl(b_record, blocks_ordering_file)

    # Aggregating ordering analysis
    valid_blocks = [b for b in block_records if not b["is_degenerate"] and b["user_txs"] >= 3]
    all_corrs = [b["spearman_corr"] for b in valid_blocks if b["spearman_corr"] is not None]
    all_inversions = [b["inversions"] for b in valid_blocks]

    all_user_tx_counts = [b["user_txs"] for b in block_records]
    all_gas_used = [b["gas_used"] for b in block_records]

    def percentile(vals: List[float], p: float) -> Optional[float]:
        if not vals:
            return None
        sorted_v = sorted(vals)
        k = (len(sorted_v) - 1) * p
        f = math.floor(k)
        c = math.ceil(k)
        if f == c:
            return float(sorted_v[int(k)])
        return float(sorted_v[f] * (c - k) + sorted_v[c] * (k - f))

    all_priorities = [p for b in block_records for p in b["effective_priorities_wei"]]
    zero_prio_count = sum(1 for p in all_priorities if p == 0)
    nonzero_prio_count = len(all_priorities) - zero_prio_count

    all_types = sorted(list(set(t for b in block_records for t in b["tx_types"])))

    blocks_with_corr_lt_neg05 = sum(1 for c in all_corrs if c < -0.5)
    blocks_with_abs_corr_lt_02 = sum(1 for c in all_corrs if abs(c) < 0.2)
    n_valid = len(all_corrs)

    median_corr = percentile(all_corrs, 0.5) if all_corrs else None

    # Determine ordering mode strictly via programmatic thresholds
    # FCFS expected: correlation uncorrelated (|corr| < 0.2 dominant) or degenerate priority variance (all prio fees identical)
    # Priority ordered expected: high negative correlation (txIndex 0 has highest priority fee)
    ordering_verdict = "INSUFFICIENT_DATA"
    if n_valid == 0 and len(block_records) > 0:
        if zero_prio_count == len(all_priorities) or len(set(all_priorities)) <= 1:
            ordering_verdict = "FCFS_UNIFORM_PRIORITY_FEES (zero priority variance detected)"
        else:
            ordering_verdict = "DEGENERATE_BLOCKS_TOO_FEW_TXS"
    elif n_valid > 0:
        p_priority = blocks_with_corr_lt_neg05 / n_valid
        p_fcfs = blocks_with_abs_corr_lt_02 / n_valid
        if p_priority > 0.6:
            ordering_verdict = f"PRIORITY_FEE_SENSITIVE (fraction corr < -0.5: {p_priority:.2%})"
        elif p_fcfs > 0.6 or (median_corr is not None and abs(median_corr) < 0.2):
            ordering_verdict = f"FCFS_OR_UNORDERED (fraction |corr| < 0.2: {p_fcfs:.2%}, median corr: {median_corr})"
        else:
            ordering_verdict = f"MIXED_OR_INCONCLUSIVE (median corr: {median_corr})"

    result_data["ordering_analysis"] = {
        "blocks_fetched": len(block_records),
        "valid_blocks_analysed": n_valid,
        "degenerate_blocks_count": len(block_records) - n_valid,
        "median_spearman_corr": median_corr,
        "fraction_corr_lt_neg05": round(blocks_with_corr_lt_neg05 / n_valid, 4) if n_valid > 0 else 0.0,
        "fraction_abs_corr_lt_02": round(blocks_with_abs_corr_lt_02 / n_valid, 4) if n_valid > 0 else 0.0,
        "total_user_txs_observed": len(all_priorities),
        "priority_fee_distribution": {
            "zero_share": round(zero_prio_count / len(all_priorities), 4) if all_priorities else 0.0,
            "nonzero_share": round(nonzero_prio_count / len(all_priorities), 4) if all_priorities else 0.0,
            "zero_count": zero_prio_count,
            "nonzero_count": nonzero_prio_count,
        },
        "distinct_tx_types": all_types,
        "txs_per_block": {
            "p50": percentile(all_user_tx_counts, 0.50),
            "p95": percentile(all_user_tx_counts, 0.95),
        },
        "gas_used_per_block": {
            "p50": percentile(all_gas_used, 0.50),
            "p95": percentile(all_gas_used, 0.95),
        },
        "ORDERING_VERDICT": ordering_verdict,
    }
    save_json(result_data, result_file)

    logger.info("=== STEP 5: Arbitrage Cost Estimate ===")
    # WETH/USDG pool slot0 to get ETH/USD price
    # token0=WETH (18 dec), token1=USDG (6 dec)
    # price = (sqrtPriceX96^2 / 2^192) * 10^(18-6)
    pool_slot0_raw, pool_slot0_err = safe_eth_call(WETH_USDG_POOL, SLOT0_SELECTOR)
    eth_usd_price = None
    sqrt_price_x96 = None

    if pool_slot0_raw and pool_slot0_raw != "0x":
        slot0_clean = pool_slot0_raw[2:] if pool_slot0_raw.startswith("0x") else pool_slot0_raw
        if len(slot0_clean) >= 64:
            sqrt_price_x96 = int(slot0_clean[0:64], 16)
            # Price = (sqrtPriceX96^2 * 10^12) / (2^192)
            frac_price = Fraction(sqrt_price_x96**2 * 10**12, 2**192)
            eth_usd_price = float(frac_price)
            logger.info(f"WETH/USDG slot0 sqrtPriceX96: {sqrt_price_x96}, computed ETH/USD: ${eth_usd_price:.2f}")
    else:
        logger.warning(f"Could not read slot0 from WETH/USDG pool: {pool_slot0_err}")

    result_data["usd_pricing"] = {
        "weth_usdg_pool": WETH_USDG_POOL,
        "slot0_raw": pool_slot0_raw,
        "slot0_error": pool_slot0_err,
        "sqrtPriceX96": sqrt_price_x96,
        "eth_usd_price": eth_usd_price,
    }
    save_json(result_data, result_file)

    # Search for arbitrage txs (>= 2 swap events in receipt logs)
    target_samples = 5
    collected_samples = []

    # Dedup candidates preserving order
    seen_hashes = set()
    ordered_candidate_hashes = []
    for h in candidate_tx_hashes:
        if h not in seen_hashes:
            seen_hashes.add(h)
            ordered_candidate_hashes.append(h)

    logger.info(f"Inspecting up to {len(ordered_candidate_hashes)} candidate txs for >=2 swap events...")
    for th in ordered_candidate_hashes:
        if len(collected_samples) >= target_samples:
            break
        if client.request_count >= client.max_requests:
            logger.warning("Reached max requests while collecting swap receipts.")
            break
        try:
            rcpt = client.call("eth_getTransactionReceipt", [th])
        except Exception as e:
            logger.warning(f"Failed to fetch receipt for {th}: {e}")
            continue

        if not rcpt:
            continue

        logs = rcpt.get("logs", [])
        swap_logs = []
        for log_entry in logs:
            topics = log_entry.get("topics", [])
            if topics and topics[0].lower() in (SWAP_TOPIC_UNIV3.lower(), SWAP_TOPIC_UNIV4.lower()):
                swap_logs.append({
                    "address": log_entry.get("address"),
                    "topic0": topics[0],
                })

        if len(swap_logs) >= 2:
            gas_used_val = decode_hex_uint(rcpt.get("gasUsed")) or 0
            gas_used_l1 = decode_hex_uint(rcpt.get("gasUsedForL1"))
            eff_gas_price = decode_hex_uint(rcpt.get("effectiveGasPrice")) or 0
            total_fee_wei = gas_used_val * eff_gas_price

            fee_usd = None
            if eth_usd_price is not None:
                fee_usd = (total_fee_wei / 1e18) * eth_usd_price

            sample = {
                "transactionHash": th,
                "blockNumber": decode_hex_uint(rcpt.get("blockNumber")),
                "swap_events_count": len(swap_logs),
                "gasUsed": gas_used_val,
                "gasUsedForL1": gas_used_l1,
                "effectiveGasPrice": eff_gas_price,
                "totalFeeWei": total_fee_wei,
                "totalFeeETH": total_fee_wei / 1e18,
                "totalFeeUSD": round(fee_usd, 6) if fee_usd is not None else None,
            }
            collected_samples.append(sample)
            logger.info(f"Found swap tx {th} (swaps: {len(swap_logs)}, gasUsed: {gas_used_val}, feeUSD: ${fee_usd})")

    result_data["arbitrage_tx_samples"] = collected_samples
    save_json(result_data, result_file)

    # Generate Verdicts strictly from collected metrics
    avg_arb_usd = None
    median_arb_gas = None
    if collected_samples:
        usd_vals = [s["totalFeeUSD"] for s in collected_samples if s["totalFeeUSD"] is not None]
        if usd_vals:
            avg_arb_usd = sum(usd_vals) / len(usd_vals)
        gas_vals = [float(s["gasUsed"]) for s in collected_samples]
        median_arb_gas = percentile(gas_vals, 0.5)

    result_data["verdicts"] = {
        "CHAIN_ID_CHECK": "PASSED" if result_data["chain_id_match"] else "FAILED",
        "TIMEBOOST_STATUS": tb_status,
        "ORDERING_STATUS": ordering_verdict,
        "ARBITRAGE_SAMPLE_COUNT": len(collected_samples),
        "ARBITRAGE_SAMPLE_STATUS": "OK" if len(collected_samples) >= 5 else f"DEGENERATE_INSUFFICIENT_SAMPLES (found {len(collected_samples)}/5)",
        "ESTIMATED_ARB_COST_USD_MEAN": round(avg_arb_usd, 6) if avg_arb_usd is not None else None,
        "ESTIMATED_ARB_GAS_USED_MEDIAN": median_arb_gas,
    }
    save_json(result_data, result_file)

    logger.info("=== STEP 6: Generating REPORT.md ===")
    generate_report(result_data, report_file)
    logger.info(f"Probe completed successfully. Output saved to {out_dir}.")


def generate_report(data: Dict[str, Any], path: Path):
    fm = data.get("fee_market", {})
    arb_os = data.get("arb_os_precompiles", {})
    gas_info = arb_os.get("ArbGasInfo", {})
    arb_sys = arb_os.get("ArbSys", {})
    arb_owner = arb_os.get("ArbOwnerPublic", {})
    tb = data.get("timeboost", {})
    order = data.get("ordering_analysis", {})
    prio_dist = order.get("priority_fee_distribution", {})
    txs_stat = order.get("txs_per_block", {})
    gas_stat = order.get("gas_used_per_block", {})
    samples = data.get("arbitrage_tx_samples", [])
    pricing = data.get("usd_pricing", {})
    verdicts = data.get("verdicts", {})

    lines = []
    lines.append("# Robinhood Chain (ChainID 4663) 费用与排序探测报告\n")

    # 1. 链基本信息与判定
    lines.append("## 1. 链基础与状态判据")
    lines.append(f"- 目标 Chain ID: {data.get('target_chain_id')} ({data.get('target_chain_id_dec')})")
    lines.append(f"- 实际 Chain ID: {data.get('actual_chain_id')} ({data.get('actual_chain_id_dec')})")
    lines.append(f"- Chain ID 匹配结果: {verdicts.get('CHAIN_ID_CHECK')}")
    lines.append(f"- ArbOS 版本号 (arbOSVersion): {arb_sys.get('arbOSVersion', {}).get('decoded')} (原始值: {arb_sys.get('arbOSVersion', {}).get('raw')})")
    lines.append(f"- ArbOS 区块高度 (arbBlockNumber): {arb_sys.get('arbBlockNumber', {}).get('decoded')}")
    lines.append(f"- ArbOwnerPublic 合约存在代码 (eth_getCode): {'是' if arb_owner.get('has_code') else '否'}\n")

    # 2. 费用市场结构
    lines.append("## 2. 费用市场与 ArbGasInfo 状态")
    lines.append(f"- eth_gasPrice: {fm.get('eth_gasPrice_wei')} Wei ({fm.get('eth_gasPrice_gwei')} Gwei)")
    lines.append(f"- eth_maxPriorityFeePerGas: {fm.get('eth_maxPriorityFeePerGas_wei')} Wei ({fm.get('eth_maxPriorityFeePerGas_gwei')} Gwei)")
    lines.append(f"- getMinimumGasPrice: {gas_info.get('getMinimumGasPrice', {}).get('decoded_wei')} Wei")
    lines.append(f"- getL1BaseFeeEstimate: {gas_info.get('getL1BaseFeeEstimate', {}).get('decoded_wei')} Wei")
    prices_dec = gas_info.get("getPricesInWei", {}).get("decoded_uint256_array", [])
    labels = gas_info.get("getPricesInWei", {}).get("labels", [])
    if prices_dec and len(prices_dec) == len(labels):
        lines.append("- getPricesInWei 分项解码:")
        for lab, val in zip(labels, prices_dec):
            lines.append(f"  - {lab}: {val} Wei")
    else:
        err_msg = gas_info.get("getPricesInWei", {}).get("error")
        lines.append(f"- getPricesInWei 解码状态: 无法解析，原因: {err_msg if err_msg else '返回长度不符'}\n")

    # 3. Timeboost 状态
    lines.append("## 3. Timeboost / Express Lane 探测")
    lines.append(f"- TIMEBOOST_STATUS: {tb.get('TIMEBOOST_STATUS')}")
    lines.append("- 探测证据记录:")
    for ev in tb.get("evidence", []):
        lines.append(f"  - {ev}")
    lines.append("")

    # 4. 区块内排序机制分析
    lines.append("## 4. 交易排序机制分析")
    lines.append(f"- 采集区块总数: {order.get('blocks_fetched', 0)}")
    lines.append(f"- 有效分析区块数 (非系统交易 >= 3 且费率存在方差): {order.get('valid_blocks_analysed', 0)}")
    lines.append(f"- 退化区块数 (DEGENERATE，样本过少或方差为 0): {order.get('degenerate_blocks_count', 0)}")
    lines.append(f"- 排序判据裁决: {order.get('ORDERING_VERDICT')}")
    lines.append(f"- Spearman 秩相关系数中位数: {order.get('median_spearman_corr') if order.get('median_spearman_corr') is not None else '无法计算，原因: 有效样本为 0'}")
    lines.append(f"- 相关系数 < -0.5 比例 (强优先费敏感): {order.get('fraction_corr_lt_neg05', 0.0):.2%}")
    lines.append(f"- |相关系数| < 0.2 比例 (先到先得 FCFS / 无序): {order.get('fraction_abs_corr_lt_02', 0.0):.2%}")
    lines.append(f"- 优先费为 0 交易占比: {prio_dist.get('zero_share', 0.0):.2%} (计 {prio_dist.get('zero_count', 0)} / {order.get('total_user_txs_observed', 0)})")
    lines.append(f"- 优先费非 0 交易占比: {prio_dist.get('nonzero_share', 0.0):.2%} (计 {prio_dist.get('nonzero_count', 0)} / {order.get('total_user_txs_observed', 0)})")
    lines.append(f"- 观察到的交易类型 (Transaction Types): {order.get('distinct_tx_types', [])}")
    lines.append(f"- 单块用户交易量 (Txs per block): p50 = {txs_stat.get('p50')}, p95 = {txs_stat.get('p95')}")
    lines.append(f"- 单块消耗 Gas (Gas used per block): p50 = {gas_stat.get('p50')}, p95 = {gas_stat.get('p95')}\n")

    # 5. 套利成本测算
    lines.append("## 5. 典型套利交易成本测算")
    lines.append(f"- WETH/USDG 池 ({pricing.get('weth_usdg_pool')}):")
    if pricing.get("eth_usd_price") is not None:
        lines.append(f"  - sqrtPriceX96: {pricing.get('sqrtPriceX96')}")
        lines.append(f"  - 折算 ETH 价格: ${pricing.get('eth_usd_price'):.2f} USD")
    else:
        lines.append(f"  - 无法折算 ETH 价格，原因: {pricing.get('slot0_error') if pricing.get('slot0_error') else '未获得数据'}")

    lines.append(f"- 样本状态: {verdicts.get('ARBITRAGE_SAMPLE_STATUS')}")
    lines.append(f"- 提取 >=2 Swap 交易样本数: {len(samples)}")
    if samples:
        lines.append("| 交易哈希 | 区块高度 | Swap 数量 | Gas Used | L1 Gas | EffectiveGasPrice (Gwei) | 总费用 (ETH) | 折合 USD |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for s in samples:
            l1_g = s.get("gasUsedForL1") if s.get("gasUsedForL1") is not None else "N/A"
            egp_gwei = s.get("effectiveGasPrice", 0) / 1e9
            usd_str = f"${s.get('totalFeeUSD'):.4f}" if s.get("totalFeeUSD") is not None else "无法折算"
            lines.append(f"| {s.get('transactionHash')[:14]}... | {s.get('blockNumber')} | {s.get('swap_events_count')} | {s.get('gasUsed')} | {l1_g} | {egp_gwei:.4f} | {s.get('totalFeeETH'):.6f} | {usd_str} |")
        lines.append(f"\n- 样本 GasUsed 中位数: {verdicts.get('ESTIMATED_ARB_GAS_USED_MEDIAN')}")
        lines.append(f"- 样本折合 USD 均值: ${verdicts.get('ESTIMATED_ARB_COST_USD_MEAN'):.4f}" if verdicts.get("ESTIMATED_ARB_COST_USD_MEAN") is not None else "- 样本折合 USD 均值: 无法折算")
    else:
        lines.append("- 在检索的区块范围内未检索到包含 >=2 Swap 事件的交易样本。")

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
