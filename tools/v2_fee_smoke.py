#!/usr/bin/env python3
"""
tools/v2_fee_smoke.py: Read-only On-chain Smoke Test for V2 DEX Router getAmountsOut vs Adapter

Adheres strictly to R14-V2ADAPT specification and anti-fabrication rules:
- Strictly read-only smoke script (written only, not run during this execution phase).
- Iterates over each factory in config/v2_fee_table.toml.
- Picks 1-2 pools per factory from data/pool_registry.json.
- Queries DEX router getAmountsOut(uint256,address[]) via eth_call and compares
  bit-for-bit against V2QuoteAdapter integer calculation.
- Total RPC calls strictly capped by --max-calls (default 40), routed via AlchemyAuditClient.
- Router addresses MUST be dynamically resolved from config/contracts.toml or data/pool_registry.json.
  If not found, strictly skipped and marked ROUTER_UNKNOWN. ZERO hardcoded addresses allowed.
- Dynamic variable-driven conclusion assembly, explicit numerical differences, and degenerate detection.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import tomllib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent

from Crypto.Hash import keccak

from tools.alchemy_audit_client import AlchemyAuditClient
from tools.v2_quote_adapter import V2QuoteAdapter, load_v2_fee_table

SELECTOR_GET_AMOUNTS_OUT = "0xd06ca61f"  # keccak256("getAmountsOut(uint256,address[])")[:4]

DEFAULT_FEE_TABLE = ROOT / "config" / "v2_fee_table.toml"
DEFAULT_REGISTRY = ROOT / "data" / "pool_registry.json"
DEFAULT_CONTRACTS = ROOT / "config" / "contracts.toml"


def calc_selector(sig: str) -> str:
    k = keccak.new(digest_bits=256)
    k.update(sig.encode("utf-8"))
    return "0x" + k.hexdigest()[:8]


def encode_get_amounts_out(amount_in: int, path: List[str]) -> str:
    """Encodes getAmountsOut(uint256 amountIn, address[] path)."""
    selector = calc_selector("getAmountsOut(uint256,address[])")
    head_amt = hex(amount_in)[2:].zfill(64)
    head_offset = hex(64)[2:].zfill(64)  # offset to path array
    len_path = hex(len(path))[2:].zfill(64)
    elems = "".join(p.lower().replace("0x", "").zfill(64) for p in path)
    return selector + head_amt + head_offset + len_path + elems


def decode_get_amounts_out(ret_hex: str) -> Optional[int]:
    """Decodes uint256[] amounts and extracts final amountOut (amounts[1])."""
    clean = ret_hex[2:] if ret_hex.startswith("0x") else ret_hex
    # Need offset (32B) + length (32B) + amounts[0] (32B) + amounts[1] (32B) = 128B = 256 hex chars
    if len(clean) < 256:
        return None
    try:
        return int(clean[192:256], 16)
    except ValueError:
        return None


def resolve_router_for_factory(
    factory_addr: str,
    contracts_doc: Dict[str, Any],
    pool_registry_doc: Dict[str, Any],
) -> Optional[str]:
    """
    Dynamically discovers router address for a given factory.
    Checks:
    1. config/contracts.toml: matches factory in [protocols.*] and reads router / swap_router.
    2. config/contracts.toml: checks [routers] table if present.
    3. data/pool_registry.json: checks pool metadata for router fields under this factory.
    Strictly NO hardcoded fallback addresses.
    """
    target_fac = factory_addr.strip().lower()

    # 1. Search config/contracts.toml protocols
    protocols = contracts_doc.get("protocols", {})
    for _, p_data in protocols.items():
        if not isinstance(p_data, dict):
            continue
        fac = str(p_data.get("factory", "")).strip().lower()
        if fac == target_fac:
            router = (
                p_data.get("router")
                or p_data.get("swap_router")
                or p_data.get("swap_router_02")
                or p_data.get("router_address")
            )
            if router and str(router).startswith("0x"):
                return str(router).strip().lower()

    # 2. Search config/contracts.toml routers table
    routers_section = contracts_doc.get("routers", {})
    if isinstance(routers_section, dict):
        for fac_key, r_addr in routers_section.items():
            if str(fac_key).strip().lower() == target_fac and str(r_addr).startswith("0x"):
                return str(r_addr).strip().lower()

    # 3. Search data/pool_registry.json pools
    pools = pool_registry_doc.get("pools", {})
    if isinstance(pools, dict):
        for _, p_meta in pools.items():
            if not isinstance(p_meta, dict):
                continue
            fac = str(p_meta.get("factory", "")).strip().lower()
            if fac == target_fac:
                router = p_meta.get("router") or p_meta.get("swap_router")
                if router and str(router).startswith("0x"):
                    return str(router).strip().lower()

    return None


def run_v2_fee_smoke_test(
    fee_table_path: Path = DEFAULT_FEE_TABLE,
    registry_path: Path = DEFAULT_REGISTRY,
    contracts_path: Path = DEFAULT_CONTRACTS,
    max_calls: int = 40,
    amount_in: int = 1_000_000,
    block_ref: Any = "latest",
) -> Dict[str, Any]:
    """
    Executes bit-for-bit comparison between DEX router getAmountsOut and V2QuoteAdapter.
    """
    # 1. Load fee table
    fee_table = load_v2_fee_table(fee_table_path)
    total_factories = len(fee_table)

    # Degenerate case: no factories in fee table
    if total_factories == 0:
        return {
            "status": "DEGENERATE",
            "total_factories_in_table": 0,
            "factories_tested": 0,
            "total_pools_compared": 0,
            "calls_made": 0,
            "matches_count": 0,
            "mismatches_count": 0,
            "max_difference": 0,
            "conclusion": "样本退化：config/v2_fee_table.toml 中已配置 factory 数量为 0，依规跳过链上比对并报告 DEGENERATE，0 次 RPC 调用。",
            "results": [],
        }

    # 2. Load configurations
    contracts_doc: Dict[str, Any] = {}
    if contracts_path.exists():
        with open(contracts_path, "rb") as f:
            contracts_doc = tomllib.load(f)

    registry_doc: Dict[str, Any] = {}
    if registry_path.exists():
        with open(registry_path, "r", encoding="utf-8") as f:
            registry_doc = json.load(f)

    # Group pools by factory
    pools_by_factory: Dict[str, List[Dict[str, Any]]] = {}
    for p_addr, meta in registry_doc.get("pools", {}).items():
        if not isinstance(meta, dict):
            continue
        if meta.get("is_v3") or meta.get("is_v4"):
            continue
        fac = str(meta.get("factory", "")).strip().lower()
        if fac:
            pools_by_factory.setdefault(fac, []).append(meta)

    client = AlchemyAuditClient()
    adapter = V2QuoteAdapter(fee_table_path=fee_table_path)

    calls_made = 0
    results: List[Dict[str, Any]] = []
    matches_count = 0
    mismatches_count = 0
    max_diff = 0

    for fac_addr, fee_info in fee_table.items():
        if calls_made >= max_calls:
            print(f"[!] Reached max calls limit ({max_calls}), stopping smoke test.")
            break

        router_addr = resolve_router_for_factory(fac_addr, contracts_doc, registry_doc)
        if not router_addr:
            results.append({
                "factory": fac_addr,
                "status": "ROUTER_UNKNOWN",
                "reason": "Router address not found in contracts.toml or pool_registry.json; skipped without guessing",
                "pools_tested": 0,
            })
            continue

        candidate_pools = pools_by_factory.get(fac_addr, [])[:2]
        if not candidate_pools:
            results.append({
                "factory": fac_addr,
                "router": router_addr,
                "status": "NO_POOLS_FOUND",
                "reason": "No V2 pools associated with this factory in pool_registry.json",
                "pools_tested": 0,
            })
            continue

        for p_meta in candidate_pools:
            if calls_made + 3 > max_calls:
                break

            pool_addr = p_meta.get("pool") or p_meta.get("pool_address", "")
            t0 = str(p_meta.get("token0", "")).lower()
            t1 = str(p_meta.get("token1", "")).lower()
            if not pool_addr or not t0 or not t1:
                continue

            path = [t0, t1]
            calldata = encode_get_amounts_out(amount_in, path)

            # Call router getAmountsOut
            router_call = client.eth_call(router_addr, calldata, block_ref)
            calls_made += 1

            if not router_call.get("ok") or not router_call.get("result"):
                results.append({
                    "factory": fac_addr,
                    "pool": pool_addr,
                    "router": router_addr,
                    "status": "ROUTER_CALL_FAILED",
                    "error": router_call.get("error"),
                })
                continue

            router_out = decode_get_amounts_out(router_call["result"])
            if router_out is None:
                results.append({
                    "factory": fac_addr,
                    "pool": pool_addr,
                    "router": router_addr,
                    "status": "ROUTER_OUTPUT_MALFORMED",
                })
                continue

            # Call adapter
            adapter_res = adapter.quote_v2(
                client=client,
                pool_address=pool_addr,
                amount_in=amount_in,
                block=block_ref,
                factory=fac_addr,
                zero_for_one=True,
                pool_meta=p_meta,
            )
            calls_made += adapter_res.get("rpc_calls_made", 0)

            adapter_out = adapter_res.get("amount_out")
            if adapter_res.get("status") != "QUOTED" or adapter_out is None:
                results.append({
                    "factory": fac_addr,
                    "pool": pool_addr,
                    "router": router_addr,
                    "status": "ADAPTER_QUOTE_FAILED",
                    "adapter_status": adapter_res.get("status"),
                    "reason": adapter_res.get("reason"),
                })
                continue

            diff = abs(router_out - adapter_out)
            is_match = (diff == 0)
            if is_match:
                matches_count += 1
            else:
                mismatches_count += 1
            max_diff = max(max_diff, diff)

            results.append({
                "factory": fac_addr,
                "pool": pool_addr,
                "router": router_addr,
                "amount_in": amount_in,
                "router_amount_out": router_out,
                "adapter_amount_out": adapter_out,
                "difference": diff,
                "is_exact_match": is_match,
                "status": "MATCH" if is_match else "MISMATCH",
            })

    # Assemble dynamic conclusion
    total_compared = matches_count + mismatches_count
    if total_compared == 0:
        verdict = "DEGENERATE"
        conclusion = (
            f"V2 费率冒烟比对退化：在 {total_factories} 个配置 factory 中，完成有效逐位比对的池数量为 0 "
            f"（可能因缺乏 router 配置或候选池），调用消耗 {calls_made}/{max_calls} 次 RPC，显式标 DEGENERATE 排除出总判。"
        )
    elif mismatches_count == 0:
        verdict = "PASS"
        conclusion = (
            f"V2 费率冒烟比对通过：共比对 {total_compared} 组链上 router.getAmountsOut 与适配器离线整数算法，"
            f"完全一致匹配数 {matches_count}/{total_compared}，最大绝对差值为 {max_diff}，"
            f"总消耗 {calls_made}/{max_calls} 次 RPC，未发现任何逐位偏差。"
        )
    else:
        verdict = "FAIL"
        diff_ratio = (mismatches_count / total_compared) * 100.0
        conclusion = (
            f"V2 费率冒烟比对失败：在 {total_compared} 组比对中发现 {mismatches_count} 组不一致（不匹配率 {diff_ratio:.2f}%），"
            f"最大绝对差值为 {max_diff}，结论为负，表明费率表配置与链上 router 执行存在偏差。"
        )

    return {
        "status": verdict,
        "total_factories_in_table": total_factories,
        "total_pools_compared": total_compared,
        "matches_count": matches_count,
        "mismatches_count": mismatches_count,
        "max_difference": max_diff,
        "calls_made": calls_made,
        "max_calls": max_calls,
        "conclusion": conclusion,
        "results": results,
    }


def main():
    parser = argparse.ArgumentParser(description="Read-only On-chain V2 Fee Smoke Test")
    parser.add_argument("--max-calls", type=int, default=40, help="Max RPC calls budget (default: 40)")
    parser.add_argument("--fee-table", type=Path, default=DEFAULT_FEE_TABLE, help="Path to v2_fee_table.toml")
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY, help="Path to pool_registry.json")
    parser.add_argument("--contracts", type=Path, default=DEFAULT_CONTRACTS, help="Path to contracts.toml")
    parser.add_argument("--dry-run", action="store_true", help="Print plan and exit without RPC calls")
    args = parser.parse_args()

    if args.dry_run:
        print("[*] Dry run: verified smoke test configuration.")
        table = load_v2_fee_table(args.fee_table)
        print(f"[*] Registered factories in table: {len(table)}")
        return

    rep = run_v2_fee_smoke_test(
        fee_table_path=args.fee_table,
        registry_path=args.registry,
        contracts_path=args.contracts,
        max_calls=args.max_calls,
    )
    print(f"[*] Smoke Test Status: {rep['status']}")
    print(f"[*] Conclusion: {rep['conclusion']}")


if __name__ == "__main__":
    main()
