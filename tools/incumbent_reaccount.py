#!/usr/bin/env python3
"""
tools/incumbent_reaccount.py

R14-INCMKT Round 2: Corrected Incumbent Realized Accounting Engine.
Addresses the systematic omission of Uniswap V4 PoolManager native ETH settlements:
1. Reconstructs ERC20 net token transfers for the profit addresses (contract + sender union).
2. Slices out internal WETH wrap/unwrap transfers (Transfer to/from zero address) as 1:1 internal conversions.
3. Reconstructs native ETH from Uniswap V4 PoolManager Swap events where PoolKey currency0 == address(0).
   Decodes signed amount0 and attributes it to profit addresses' native ETH balance delta.
   Flags ETH_LEG_UNRESOLVED if poolId cannot be resolved from pool_registry.json.
4. Accounts for outgoing transaction value (tx_value_wei).
5. Merges WETH and native ETH into a unified ETH asset priced by eth_price_usd.
6. Flags RECEIPT_MISSING for samples lacking RPC receipts in data/rpc_raw.
"""

from __future__ import annotations

from collections import defaultdict
import glob
import json
from pathlib import Path
import tomllib
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent

# Protocol constants loaded dynamically from config
CONTRACTS_CONFIG_FILE = ROOT / "config" / "contracts.toml"
POOL_REGISTRY_FILE = ROOT / "data" / "pool_registry.json"
RPC_RAW_DIR = ROOT / "data" / "rpc_raw"

# Standard EVM null address and event topic hashes
ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
ERC20_TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
UNIV4_SWAP_TOPIC = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"


def load_contracts_config(config_path: Optional[Path] = None) -> Dict[str, str]:
    """Loads canonical contract addresses from config/contracts.toml."""
    path = config_path or CONTRACTS_CONFIG_FILE
    if not path.exists():
        raise FileNotFoundError(f"Configuration file not found: {path}")

    with open(path, "rb") as f:
        cfg = tomllib.load(f)

    weth = cfg.get("tokens", {}).get("weth", {}).get("address", "").lower()
    usdg = cfg.get("tokens", {}).get("usdg", {}).get("address", "").lower()
    usdc = cfg.get("tokens", {}).get("usdc", {}).get("address", "").lower()
    univ4_pm = cfg.get("protocols", {}).get("uniswap_v4", {}).get("pool_manager", "").lower()

    if not weth or not usdg or not univ4_pm:
        raise ValueError(f"Incomplete contracts configuration in {path}")

    return {
        "weth_address": weth,
        "usdg_address": usdg,
        "usdc_address": usdc,
        "univ4_pool_manager": univ4_pm,
    }


def build_receipt_cache(rpc_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """
    Indexes all cached receipts from data/rpc_raw/ by lowercase transactionHash.
    Returns: dict mapping lowercase tx_hash -> receipt dict.
    """
    dir_path = rpc_dir or RPC_RAW_DIR
    cache: Dict[str, Dict[str, Any]] = {}
    if not dir_path.exists():
        return cache

    for p in glob.glob(str(dir_path / "*.json")):
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            res = data.get("result")
            if isinstance(res, dict) and "transactionHash" in res:
                th = res["transactionHash"].lower()
                cache[th] = res
        except Exception:
            continue

    return cache


def decode_v4_swap_amount0(data_hex: str) -> Optional[int]:
    """
    Decodes signed amount0 (int128 in first 32 bytes) from Uniswap V4 PoolManager Swap log data.
    """
    clean_hex = data_hex[2:] if data_hex.startswith("0x") else data_hex
    if len(clean_hex) < 64:
        return None
    try:
        raw_bytes = bytes.fromhex(clean_hex[:64])
        return int.from_bytes(raw_bytes, "big", signed=True)
    except Exception:
        return None


def reaccount_single_transaction(
    tx_meta: Dict[str, Any],
    receipt: Optional[Dict[str, Any]],
    pool_registry: Dict[str, Any],
    contracts_cfg: Dict[str, str],
) -> Dict[str, Any]:
    """
    Reconstructs exact token and native ETH accounting for a single transaction.
    Definitions:
    - Profit Addresses: Union of execution contract (receipt.to / tx_meta.contract_address)
      and transaction sender (receipt.from / tx_meta.sender_address).
    - ERC20 Transfers: Parsed for all topics matching Transfer(address,address,uint256).
      Transfers of WETH to/from address(0) represent internal wrap/unwrap operations and
      are omitted from ERC20 deltas to avoid double-counting with native ETH.
    - Native ETH: Uniswap V4 PoolManager Swap events are inspected. If PoolKey currency0 == address(0),
      the signed amount0 is credited to native ETH delta (amount0 > 0 = ETH received, amount0 < 0 = ETH paid).
      If poolId cannot be resolved in pool_registry, flagged as ETH_LEG_UNRESOLVED.
    - Outgoing Value: tx_value_wei emitted by sender is deducted from native ETH delta.
    - Merged ETH: WETH delta and native ETH delta are combined into a single ETH balance.
    """
    entry = dict(tx_meta)

    # 1. Receipt presence check
    if receipt is None:
        entry["reaccount_status"] = "RECEIPT_MISSING"
        entry["is_cyclic"] = False
        entry["is_priced"] = False
        entry["net_profit_usdg"] = None
        entry["gross_profit_usdg"] = None
        entry["reaccount_notes"] = "Receipt missing from RPC raw cache"
        return entry

    # 2. Extract addresses and configuration
    c_addr = (receipt.get("to") or tx_meta.get("contract_address") or "").lower()
    s_addr = (receipt.get("from") or tx_meta.get("sender_address") or "").lower()
    profit_addrs: Set[str] = {c_addr, s_addr}

    weth_addr = contracts_cfg["weth_address"]
    usdg_addr = contracts_cfg["usdg_address"]
    univ4_pm = contracts_cfg["univ4_pool_manager"]

    logs = receipt.get("logs", [])

    # 3. Check Uniswap V4 pools and flag unresolved legs
    has_unresolved_v4_pool = False
    v4_native_eth_swaps: List[Dict[str, Any]] = []

    for log in logs:
        em = (log.get("address") or "").lower()
        topics = [t.lower() for t in log.get("topics", [])]
        if em == univ4_pm and topics and topics[0] == UNIV4_SWAP_TOPIC and len(topics) > 1:
            pid = topics[1]
            pinfo = pool_registry.get(pid)
            if not pinfo or pinfo.get("status") != "RESOLVED" or "token0" not in pinfo:
                has_unresolved_v4_pool = True
            elif pinfo.get("token0") == ZERO_ADDRESS:
                v4_native_eth_swaps.append(log)

    if has_unresolved_v4_pool:
        entry["reaccount_status"] = "ETH_LEG_UNRESOLVED"
        entry["is_cyclic"] = False
        entry["is_priced"] = False
        entry["net_profit_usdg"] = None
        entry["gross_profit_usdg"] = None
        entry["reaccount_notes"] = "Transaction contains Uniswap V4 Swap on unresolved pool; currency0 cannot be verified"
        return entry

    # 4. Reconstruct ERC-20 token deltas and volumes
    deltas: Dict[str, int] = defaultdict(int)
    volume: Dict[str, int] = defaultdict(int)

    for log in logs:
        em = (log.get("address") or "").lower()
        topics = [t.lower() for t in log.get("topics", [])]
        if topics and topics[0] == ERC20_TRANSFER_TOPIC and len(topics) >= 3:
            raw_d = log.get("data", "0x0")
            try:
                val = int(raw_d, 16) if raw_d not in ("0x", "") else 0
            except Exception:
                val = 0

            from_acc = "0x" + topics[1][-40:].lower()
            to_acc = "0x" + topics[2][-40:].lower()

            # Internal WETH wrap/unwrap (Transfer to/from zero address) is 1:1 internal conversion
            if em == weth_addr and (from_acc == ZERO_ADDRESS or to_acc == ZERO_ADDRESS):
                continue

            if to_acc in profit_addrs:
                deltas[em] += val
                volume[em] += val
            if from_acc in profit_addrs:
                deltas[em] -= val
                volume[em] += val

    # 5. Reconstruct Native ETH delta from V4 Swap amount0 and tx_value
    native_eth_delta_wei = 0
    native_eth_volume_wei = 0

    for log in v4_native_eth_swaps:
        data_str = log.get("data", "")
        amt0 = decode_v4_swap_amount0(data_str)
        if amt0 is not None:
            native_eth_delta_wei += amt0
            native_eth_volume_wei += abs(amt0)

    tx_value_wei = int(tx_meta.get("asset_breakdown", {}).get("tx_value_wei", 0))
    native_eth_delta_wei -= tx_value_wei
    native_eth_volume_wei += tx_value_wei

    # 6. Merge WETH and Native ETH into unified ETH asset
    weth_delta_wei = deltas.pop(weth_addr, 0)
    weth_vol_wei = volume.pop(weth_addr, 0)

    combined_eth_delta_wei = weth_delta_wei + native_eth_delta_wei
    combined_eth_volume_wei = weth_vol_wei + native_eth_volume_wei

    if combined_eth_delta_wei != 0 or combined_eth_volume_wei != 0:
        deltas[weth_addr] = combined_eth_delta_wei
        volume[weth_addr] = combined_eth_volume_wei

    # 7. Gas fee calculation
    gas_used = int(receipt.get("gasUsed", "0x0"), 16)
    eff_price = int(receipt.get("effectiveGasPrice", "0x0"), 16)
    eth_price = float(tx_meta.get("eth_price_usd", 2700.0))
    gas_cost_usdg = (gas_used * eff_price / 1e18) * eth_price

    status_code = receipt.get("status")
    is_success = (status_code == "0x1" or status_code == 1)

    # 8. Filter significant tokens (dust filter: relative dust <= 1e-6 and absolute units <= 10)
    significant_tokens: List[Tuple[str, int, int]] = []
    for tok, d in deltas.items():
        v = volume[tok]
        if v > 0 and (abs(d) / v > 1e-6) and abs(d) > 10:
            significant_tokens.append((tok, d, v))
        elif v == 0 and abs(d) > 10:
            significant_tokens.append((tok, d, v))

    # 9. Cyclic Arbitrage Classification & Pricing
    entry["reaccount_status"] = "REACCOUNTED"
    entry["gas_used"] = gas_used
    entry["effective_gas_price_wei"] = eff_price
    entry["gas_cost_usdg"] = round(gas_cost_usdg, 6)
    entry["token_deltas_raw"] = {k: v for k, v in deltas.items() if v != 0}
    entry["native_eth_delta_wei"] = native_eth_delta_wei
    entry["combined_eth_delta_wei"] = combined_eth_delta_wei
    entry["significant_tokens_count"] = len(significant_tokens)

    if not is_success:
        entry["classification"] = "TX_REVERTED"
        entry["is_cyclic"] = False
        entry["is_priced"] = False
        entry["profit_token"] = None
        entry["gross_profit_usdg"] = None
        entry["net_profit_usdg"] = -round(gas_cost_usdg, 6)
    elif len(significant_tokens) == 0:
        entry["classification"] = "CYCLIC_ZERO_DELTA"
        entry["is_cyclic"] = True
        entry["is_priced"] = True
        entry["profit_token"] = None
        entry["gross_profit_usdg"] = 0.0
        entry["net_profit_usdg"] = -round(gas_cost_usdg, 6)
    elif len(significant_tokens) == 1:
        entry["is_cyclic"] = True
        tok, d, v = significant_tokens[0]
        if tok == usdg_addr:
            entry["classification"] = "CYCLIC_ARBITRAGE"
            entry["is_priced"] = True
            entry["profit_token"] = "USDG"
            gross = d / 1e6
            entry["gross_profit_usdg"] = round(gross, 6)
            entry["net_profit_usdg"] = round(gross - gas_cost_usdg, 6)
        elif tok == weth_addr:
            entry["classification"] = "CYCLIC_ARBITRAGE"
            entry["is_priced"] = True
            entry["profit_token"] = "ETH"
            gross = (d / 1e18) * eth_price
            entry["gross_profit_usdg"] = round(gross, 6)
            entry["net_profit_usdg"] = round(gross - gas_cost_usdg, 6)
        else:
            entry["classification"] = "UNPRICED"
            entry["is_priced"] = False
            entry["profit_token"] = tok
            entry["gross_profit_usdg"] = 0.0
            entry["net_profit_usdg"] = None
    else:
        entry["classification"] = "NOT_CYCLIC"
        entry["is_cyclic"] = False
        entry["is_priced"] = False
        entry["profit_token"] = None
        entry["gross_profit_usdg"] = None
        entry["net_profit_usdg"] = None

    return entry


def reaccount_all_samples(
    samples: List[Dict[str, Any]],
    receipt_cache: Optional[Dict[str, Dict[str, Any]]] = None,
    pool_registry_path: Optional[Path] = None,
    contracts_config_path: Optional[Path] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Executes full re-accounting across all sampled transactions.
    Returns:
    - reaccounted_samples: List of re-accounted transaction entries.
    - summary: Statistics on counts and status breakdowns.
    """
    contracts_cfg = load_contracts_config(contracts_config_path)
    cache = receipt_cache if receipt_cache is not None else build_receipt_cache()

    preg_path = pool_registry_path or POOL_REGISTRY_FILE
    with open(preg_path, "r", encoding="utf-8") as f:
        preg = json.load(f)
    pool_registry = preg.get("pools", {})

    reaccounted: List[Dict[str, Any]] = []
    status_counts: Dict[str, int] = defaultdict(int)
    class_counts: Dict[str, int] = defaultdict(int)

    for tx in samples:
        th = tx.get("tx_hash", "").lower()
        rcpt = cache.get(th)
        entry = reaccount_single_transaction(tx, rcpt, pool_registry, contracts_cfg)
        reaccounted.append(entry)

        status_counts[entry.get("reaccount_status", "UNKNOWN")] += 1
        class_counts[entry.get("classification", "UNKNOWN")] += 1

    summary = {
        "total_samples": len(samples),
        "receipts_cached_count": len(cache),
        "status_breakdown": dict(status_counts),
        "classification_breakdown": dict(class_counts),
        "receipt_missing_count": status_counts.get("RECEIPT_MISSING", 0),
        "eth_leg_unresolved_count": status_counts.get("ETH_LEG_UNRESOLVED", 0),
        "successfully_reaccounted_count": status_counts.get("REACCOUNTED", 0),
    }

    return reaccounted, summary
