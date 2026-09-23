#!/usr/bin/env python3
"""
tools/stock_token_registry.py: Stock Token Discovery & Registry Builder
Conforms strictly to COMMON_RULES_CN.md and R13L_stock_token_radar_CN.md:
- Queries name() and symbol() for all tokens in data/pool_registry.json via Multicall3.
- Caches all token metadata in data/token_registry.json (allows resuming).
- Filters for tokens whose name contains 'Robinhood Token'.
- Reads available status functions on each stock token: paused(), tokenPaused(), uiMultiplier().
- Identifies all pools for each stock token, measuring venue, fee tier, paired asset, reserves, and TVL.
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.alchemy_audit_client import AlchemyAuditClient
from tools.multicall3 import (
    MULTICALL3_ADDRESS,
    decode_call3_results,
    encode_call3_batch,
)

POOL_REGISTRY_FILE = ROOT / "data" / "pool_registry.json"
TOKEN_REGISTRY_FILE = ROOT / "data" / "token_registry.json"
STOCK_REGISTRY_FILE = ROOT / "data" / "stock_tokens_detail.json"

SELECTOR_NAME = "0x06fdde03"
SELECTOR_SYMBOL = "0x95d89b41"
SELECTOR_DECIMALS = "0x313ce567"
SELECTOR_PAUSED = "0x5c975abb"
SELECTOR_TOKEN_PAUSED = "0x86c75e74"
SELECTOR_UI_MULTIPLIER = "0xa60bf13d"
SELECTOR_BALANCE_OF = "0x70a08231"
SELECTOR_SLOT0 = "0x3850c7bd"

USDG_ADDR = "0x5fc5360d0400a0fd4f2af552add042d716f1d168".lower()
WETH_ADDR = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()


def decode_erc20_string(data_hex: str) -> Optional[str]:
    """Decodes dynamic string or bytes32 into string."""
    clean = data_hex[2:] if data_hex.startswith("0x") else data_hex
    if not clean or len(clean) < 64:
        return None
    raw_b = bytes.fromhex(clean)
    # Try dynamic ABI string
    try:
        offset = int.from_bytes(raw_b[:32], "big")
        if offset + 32 <= len(raw_b):
            length = int.from_bytes(raw_b[offset : offset + 32], "big")
            if offset + 32 + length <= len(raw_b):
                val = raw_b[offset + 32 : offset + 32 + length].decode("utf-8", errors="replace").strip("\x00")
                if val and any(c.isprintable() for c in val):
                    return val
    except Exception:
        pass

    # Try fixed bytes32 string
    try:
        b32 = raw_b[:32].rstrip(b"\x00")
        if b32:
            val = b32.decode("utf-8", errors="replace").strip()
            if val and all(c.isprintable() for c in val):
                return val
    except Exception:
        pass
    return None


def decode_uint(data_hex: str) -> Optional[int]:
    clean = data_hex[2:] if data_hex.startswith("0x") else data_hex
    if not clean or len(clean) < 64:
        return None
    try:
        return int(clean[:64], 16)
    except Exception:
        return None


def decode_bool(data_hex: str) -> Optional[bool]:
    u = decode_uint(data_hex)
    if u is None:
        return None
    return bool(u != 0)


def scan_all_tokens(client: AlchemyAuditClient) -> Dict[str, Dict[str, Any]]:
    print("=" * 72)
    print("  ATS R13-L: Scanning All Tokens in pool_registry.json")
    print("=" * 72)

    with open(POOL_REGISTRY_FILE, "r", encoding="utf-8") as f:
        p_data = json.load(f)
    pools = p_data.get("pools", {})

    all_tokens = set()
    for p in pools.values():
        t0 = p.get("token0", "").lower()
        t1 = p.get("token1", "").lower()
        if t0:
            all_tokens.add(t0)
        if t1:
            all_tokens.add(t1)

    all_tokens.discard("")
    sorted_tokens = sorted(all_tokens)
    print(f"[*] Found {len(sorted_tokens)} total distinct token addresses in pool registry.")

    # Load existing cache
    token_registry: Dict[str, Dict[str, Any]] = {}
    if TOKEN_REGISTRY_FILE.exists():
        try:
            with open(TOKEN_REGISTRY_FILE, "r", encoding="utf-8") as f:
                token_registry = json.load(f)
            print(f"[*] Loaded {len(token_registry)} cached tokens from {TOKEN_REGISTRY_FILE}.")
        except Exception as e:
            print(f"[!] Could not load cache: {e}")

    # Exclude precompiles and addresses <= 0x100
    valid_tokens = []
    for t in sorted_tokens:
        if not t.startswith("0x") or len(t) != 42:
            continue
        try:
            if int(t, 16) <= 0x100:
                continue
        except ValueError:
            continue
        valid_tokens.append(t)

    tokens_to_fetch = [t for t in valid_tokens if t not in token_registry]
    print(f"[*] {len(tokens_to_fetch)} tokens remaining to query via Multicall3.")

    batch_size = 40  # 40 tokens = 80 calls per multicall batch
    total_batches = (len(tokens_to_fetch) + batch_size - 1) // batch_size if tokens_to_fetch else 0

    for i in range(0, len(tokens_to_fetch), batch_size):
        batch = tokens_to_fetch[i : i + batch_size]
        b_idx = i // batch_size + 1
        calls = []
        for t in batch:
            calls.append((t, True, SELECTOR_NAME))
            calls.append((t, True, SELECTOR_SYMBOL))

        payload = encode_call3_batch(calls)
        res = client.eth_call(MULTICALL3_ADDRESS, payload, "latest")

        if res.get("ok") and res.get("result"):
            results = decode_call3_results(res["result"])
            if len(results) == len(calls):
                for j, t in enumerate(batch):
                    r_name = results[2 * j]
                    r_sym = results[2 * j + 1]
                    name_str = decode_erc20_string(r_name["return_data"]) if r_name["success"] else None
                    sym_str = decode_erc20_string(r_sym["return_data"]) if r_sym["success"] else None
                    token_registry[t] = {
                        "address": t,
                        "name": name_str,
                        "symbol": sym_str,
                    }
            else:
                print(f"[!] Warning: batch {b_idx} result count mismatch: {len(results)} vs {len(calls)}")
                for t in batch:
                    token_registry[t] = {"address": t, "name": None, "symbol": None}
        else:
            print(f"[!] Error in batch {b_idx}: {res.get('error')}. Fallback to individual calls if needed.")
            for t in batch:
                token_registry[t] = {"address": t, "name": None, "symbol": None}

        if b_idx % 10 == 0 or b_idx == total_batches:
            print(f"    Progress: batch {b_idx}/{total_batches} ({len(token_registry)}/{len(valid_tokens)} tokens cached)")
            with open(TOKEN_REGISTRY_FILE, "w", encoding="utf-8") as f:
                json.dump(token_registry, f, indent=2)

    with open(TOKEN_REGISTRY_FILE, "w", encoding="utf-8") as f:
        json.dump(token_registry, f, indent=2)
    print(f"[✓] Token registry saved with {len(token_registry)} total entries.")
    return token_registry


def discover_stock_tokens(
    client: AlchemyAuditClient,
    token_registry: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    print("\n" + "=" * 72)
    print("  ATS R13-L: Identifying Robinhood Stock Tokens & Reading State Functions")
    print("=" * 72)

    with open(POOL_REGISTRY_FILE, "r", encoding="utf-8") as f:
        p_data = json.load(f)
    pools = p_data.get("pools", {})

    stock_tokens: Dict[str, Dict[str, Any]] = {}
    for t_addr, meta in token_registry.items():
        name = meta.get("name") or ""
        if "Robinhood Token" in name:
            stock_tokens[t_addr] = {
                "address": t_addr,
                "name": name,
                "symbol": meta.get("symbol"),
            }

    print(f"[✓] Found {len(stock_tokens)} tokens matching 'Robinhood Token':")
    for t_addr, st in stock_tokens.items():
        print(f"    - {st['symbol']} ({t_addr}): {st['name']}")

    # Now read state functions: decimals, paused, tokenPaused, uiMultiplier
    status_calls = []
    stock_token_list = sorted(stock_tokens.keys())
    for t_addr in stock_token_list:
        status_calls.append((t_addr, True, SELECTOR_DECIMALS))
        status_calls.append((t_addr, True, SELECTOR_PAUSED))
        status_calls.append((t_addr, True, SELECTOR_TOKEN_PAUSED))
        status_calls.append((t_addr, True, SELECTOR_UI_MULTIPLIER))

    payload = encode_call3_batch(status_calls)
    res = client.eth_call(MULTICALL3_ADDRESS, payload, "latest")
    if res.get("ok") and res.get("result"):
        results = decode_call3_results(res["result"])
        for i, t_addr in enumerate(stock_token_list):
            r_dec = results[4 * i]
            r_paused = results[4 * i + 1]
            r_token_paused = results[4 * i + 2]
            r_mult = results[4 * i + 3]

            dec_val = decode_uint(r_dec["return_data"]) if r_dec["success"] else 18
            paused_val = decode_bool(r_paused["return_data"]) if r_paused["success"] else None
            token_paused_val = decode_bool(r_token_paused["return_data"]) if r_token_paused["success"] else None
            mult_val = decode_uint(r_mult["return_data"]) if r_mult["success"] else None

            stock_tokens[t_addr]["decimals"] = dec_val
            stock_tokens[t_addr]["paused"] = paused_val
            stock_tokens[t_addr]["tokenPaused"] = token_paused_val
            stock_tokens[t_addr]["uiMultiplier_raw"] = str(mult_val) if mult_val is not None else None
            stock_tokens[t_addr]["uiMultiplier"] = (mult_val / 1e18) if mult_val is not None else None

    # Now find all pools for each stock token
    print("\n[*] Finding all pools associated with stock tokens...")
    for t_addr, st in stock_tokens.items():
        token_pools = []
        for p_addr, p in pools.items():
            t0 = p.get("token0", "").lower()
            t1 = p.get("token1", "").lower()
            if t_addr in (t0, t1):
                paired_addr = t1 if t0 == t_addr else t0
                paired_sym = token_registry.get(paired_addr, {}).get("symbol") or "UNKNOWN"
                token_pools.append({
                    "pool_address": p_addr.lower(),
                    "venue": p.get("venue", "unknown"),
                    "fee": p.get("fee", 0),
                    "fee_bps": (p.get("fee", 0) / 100.0) if p.get("fee") else 0.0,
                    "token0": t0,
                    "token1": t1,
                    "paired_asset_address": paired_addr,
                    "paired_asset_symbol": paired_sym,
                    "is_v3": p.get("is_v3", True),
                    "swap_events_count": p.get("swap_events_count", 0),
                })
        st["pools"] = token_pools
        st["pool_count"] = len(token_pools)
        print(f"    {st['symbol']} has {len(token_pools)} pools.")

    # Measure TVL for each pool
    # Read reserve0, reserve1 (via balanceOf token0, token1 for pool)
    print("\n[*] Measuring pool reserves & TVL for all stock token pools...")
    pool_balance_calls = []
    pool_index_map = []
    for t_addr, st in stock_tokens.items():
        for p_info in st["pools"]:
            p_addr = p_info["pool_address"]
            t0 = p_info["token0"]
            t1 = p_info["token1"]
            calldata0 = SELECTOR_BALANCE_OF + p_addr[2:].zfill(64)
            calldata1 = SELECTOR_BALANCE_OF + p_addr[2:].zfill(64)
            slot0_call = SELECTOR_SLOT0
            pool_balance_calls.append((t0, True, calldata0))
            pool_balance_calls.append((t1, True, calldata1))
            pool_balance_calls.append((p_addr, True, slot0_call))
            pool_index_map.append(p_info)

    if pool_balance_calls:
        payload_tvl = encode_call3_batch(pool_balance_calls)
        res_tvl = client.eth_call(MULTICALL3_ADDRESS, payload_tvl, "latest")
        if res_tvl.get("ok") and res_tvl.get("result"):
            results_tvl = decode_call3_results(res_tvl["result"])
            for idx, p_info in enumerate(pool_index_map):
                r0 = results_tvl[3 * idx]
                r1 = results_tvl[3 * idx + 1]
                rs0 = results_tvl[3 * idx + 2]

                bal0_raw = decode_uint(r0["return_data"]) if r0["success"] else 0
                bal1_raw = decode_uint(r1["return_data"]) if r1["success"] else 0

                p_info["reserve0_raw"] = str(bal0_raw)
                p_info["reserve1_raw"] = str(bal1_raw)

                # Decode price from slot0 if available
                sqrt_p = None
                if rs0["success"] and len(rs0["return_data"]) >= 66:
                    try:
                        sqrt_p = int(rs0["return_data"][2:66], 16)
                    except Exception:
                        pass
                p_info["slot0_sqrt_price_x96"] = str(sqrt_p) if sqrt_p is not None else None

                # Compute approximate TVL in USDG if paired with USDG
                t0 = p_info["token0"]
                t1 = p_info["token1"]
                tvl_usdg = 0.0
                if USDG_ADDR in (t0, t1):
                    usdg_res = (bal0_raw if t0 == USDG_ADDR else bal1_raw) / 1e6
                    # In CPAMM / Uniswap V3 concentrated liquidity, USDG side represents approx half or more of TVL
                    # Total pool TVL can be estimated as 2 * usdg_res when pool is active
                    tvl_usdg = usdg_res * 2.0
                p_info["estimated_tvl_usdg"] = round(tvl_usdg, 2)

    # Save detailed stock token registry
    with open(STOCK_REGISTRY_FILE, "w", encoding="utf-8") as f:
        json.dump(stock_tokens, f, indent=2)
    print(f"\n[✓] Saved detailed stock token information to {STOCK_REGISTRY_FILE}.")
    return stock_tokens


def main():
    client = AlchemyAuditClient()
    token_reg = scan_all_tokens(client)
    stock_tokens = discover_stock_tokens(client, token_reg)
    print("\n" + "=" * 72)
    print("  ATS R13-L Task 1 Complete")
    print(f"  Total stock tokens found: {len(stock_tokens)}")
    print(f"  CU Consumed: {client.lane_cu_consumed}")
    print("=" * 72)


if __name__ == "__main__":
    main()
