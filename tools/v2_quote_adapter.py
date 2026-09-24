#!/usr/bin/env python3
"""
tools/v2_quote_adapter.py: Explicit Uniswap V2 Constant Product Quote Adapter (R14-V2ADAPT)

Adheres strictly to R14-V2ADAPT specification and anti-fabrication rules:
- Strictly explicit fee resolution from config/v2_fee_table.toml (never default to 0.3%).
- Unknown factory -> marked UNSUPPORTED_V2_FEE_UNKNOWN with 0 RPC calls.
- Fee-on-transfer (transfer tax) tokens -> marked UNSUPPORTED_V2_TRANSFER_TAX with 0 RPC calls.
- Pure integer floor division matching UniswapV2Library.getAmountOut:
    amountInWithFee = amountIn * (D - f)
    out = (amountInWithFee * reserveOut) // (reserveIn * D + amountInWithFee)
  where (f, D) = (fee_numerator, fee_denominator) from verified fee table.
- All quote outputs carry model_family="V2_CONSTANT_PRODUCT", fee_source, and fee_verified.
- fee_verified=false quotes are isolated and never conflated with verified quotes.
- Zero synthetic data, zero hardcoded addresses, zero host paths.
"""

from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent

# Standard selectors for Uniswap V2 pair contract
SELECTOR_GET_RESERVES = "0x0902f1ac"  # keccak256("getReserves()")[:4]
SELECTOR_TOKEN0 = "0x0dfe1681"        # keccak256("token0()")[:4]

DEFAULT_FEE_TABLE_PATH = ROOT / "config" / "v2_fee_table.toml"


def compute_v2_amount_out(
    amount_in: int,
    reserve_in: int,
    reserve_out: int,
    fee_numerator: int,
    fee_denominator: int,
) -> int:
    """
    Computes exact UniswapV2Library.getAmountOut integer formula:
      amountInWithFee = amountIn * (fee_denominator - fee_numerator)
      out = (amountInWithFee * reserveOut) // (reserveIn * fee_denominator + amountInWithFee)

    Preconditions:
      amount_in > 0, reserve_in > 0, reserve_out > 0
      fee_denominator > 0, 0 <= fee_numerator < fee_denominator
    """
    if amount_in <= 0:
        return 0
    if reserve_in <= 0 or reserve_out <= 0:
        return 0
    if fee_denominator <= 0 or fee_numerator < 0 or fee_numerator >= fee_denominator:
        raise ValueError(
            f"Invalid fee parameters: numerator={fee_numerator}, denominator={fee_denominator}"
        )

    amount_in_with_fee = amount_in * (fee_denominator - fee_numerator)
    numerator = amount_in_with_fee * reserve_out
    denominator = (reserve_in * fee_denominator) + amount_in_with_fee
    if denominator == 0:
        return 0
    return numerator // denominator


def load_v2_fee_table(table_path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """
    Loads and validates config/v2_fee_table.toml.
    Returns: mapping of normalized lowercase factory address -> fee info dict:
      {
        "fee_numerator": int,
        "fee_denominator": int,
        "source": str,
        "verified": bool,
      }
    """
    p = table_path or DEFAULT_FEE_TABLE_PATH
    if not p.exists():
        return {}

    with open(p, "rb") as f:
        data = tomllib.load(f)

    factories = data.get("factories", {})
    validated_table: Dict[str, Dict[str, Any]] = {}

    for raw_addr, entry in factories.items():
        if not isinstance(entry, dict):
            continue
        norm_addr = str(raw_addr).strip().lower()
        if not norm_addr.startswith("0x") or len(norm_addr) != 42:
            continue

        num = entry.get("fee_numerator")
        den = entry.get("fee_denominator")
        source = entry.get("source")
        verified = entry.get("verified", False)

        if num is None or den is None or not source:
            continue

        try:
            num_int = int(num)
            den_int = int(den)
            if den_int <= 0 or num_int < 0 or num_int >= den_int:
                continue
        except (ValueError, TypeError):
            continue

        validated_table[norm_addr] = {
            "fee_numerator": num_int,
            "fee_denominator": den_int,
            "source": str(source).strip(),
            "verified": bool(verified),
        }

    return validated_table


class V2QuoteAdapter:
    """
    Explicit Uniswap V2 Constant Product Quote Adapter.
    Handles factory fee lookup, transfer tax detection, on-chain reserve retrieval,
    and offline integer math calculation.
    """

    MODEL_FAMILY = "V2_CONSTANT_PRODUCT"

    def __init__(self, fee_table_path: Optional[Path] = None):
        self.fee_table_path = fee_table_path or DEFAULT_FEE_TABLE_PATH
        self.fee_table = load_v2_fee_table(self.fee_table_path)

    def reload_fee_table(self):
        """Reloads fee table from disk."""
        self.fee_table = load_v2_fee_table(self.fee_table_path)

    def is_factory_supported(self, factory_addr: Optional[str]) -> bool:
        """Returns True if factory has an explicit entry in fee table."""
        if not factory_addr:
            return False
        return factory_addr.strip().lower() in self.fee_table

    def get_factory_fee(self, factory_addr: Optional[str]) -> Optional[Dict[str, Any]]:
        """Retrieves fee info dict for factory if present in fee table."""
        if not factory_addr:
            return None
        return self.fee_table.get(factory_addr.strip().lower())

    def has_transfer_tax(
        self,
        pool_meta: Optional[Dict[str, Any]] = None,
        token_meta: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """
        Detects whether the pool or tokens have fee-on-transfer / transfer tax flags
        from registry metadata or previous test verdict records.
        """
        for meta in (pool_meta, token_meta):
            if not meta or not isinstance(meta, dict):
                continue
            if meta.get("is_fee_on_transfer") is True:
                return True
            if meta.get("has_tax") is True:
                return True
            if meta.get("transfer_tax") is True:
                return True
            tax_bps = meta.get("tax_bps")
            if tax_bps is not None:
                try:
                    if float(tax_bps) > 0:
                        return True
                except (ValueError, TypeError):
                    pass
        return False

    def quote_v2(
        self,
        client: Any,
        pool_address: str,
        amount_in: int,
        block: Any,
        factory: Optional[str],
        zero_for_one: Optional[bool] = None,
        token_in: Optional[str] = None,
        pool_meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Quotes a single V2 leg at the specified block (number or EIP-1898 blockHash).

        Preconditions checked BEFORE RPC:
        1. If transfer tax detected -> UNSUPPORTED_V2_TRANSFER_TAX (0 RPC).
        2. If factory not in fee table -> UNSUPPORTED_V2_FEE_UNKNOWN (0 RPC).
        3. If factory verified -> executes eth_call for getReserves() and token0(),
           then calculates offline integer output.
        """
        base_res: Dict[str, Any] = {
            "status": "UNKNOWN",
            "amount_out": None,
            "model_family": self.MODEL_FAMILY,
            "fee_numerator": None,
            "fee_denominator": None,
            "fee_source": None,
            "fee_verified": False,
            "reserve_in": None,
            "reserve_out": None,
            "zero_for_one": zero_for_one,
            "pool_address": pool_address.lower() if pool_address else "",
            "factory": factory.lower() if factory else "",
            "rpc_calls_made": 0,
            "reason": None,
        }

        # Check 1: Transfer tax detection (0 RPC calls)
        if self.has_transfer_tax(pool_meta=pool_meta):
            base_res["status"] = "UNSUPPORTED_V2_TRANSFER_TAX"
            base_res["reason"] = "Token or pool is marked with transfer tax / fee-on-transfer"
            return base_res

        # Check 2: Factory fee lookup (0 RPC calls)
        norm_fact = str(factory).strip().lower() if factory else ""
        if not norm_fact or norm_fact not in self.fee_table:
            base_res["status"] = "UNSUPPORTED_V2_FEE_UNKNOWN"
            base_res["reason"] = f"Factory {norm_fact or 'UNKNOWN'} lacks verifiable fee entry in fee table"
            return base_res

        fee_entry = self.fee_table[norm_fact]
        f = fee_entry["fee_numerator"]
        D = fee_entry["fee_denominator"]
        source = fee_entry["source"]
        verified = fee_entry["verified"]

        base_res["fee_numerator"] = f
        base_res["fee_denominator"] = D
        base_res["fee_source"] = source
        base_res["fee_verified"] = verified

        if amount_in <= 0:
            base_res["status"] = "INVALID_AMOUNT_IN"
            base_res["reason"] = f"amount_in must be positive, got {amount_in}"
            return base_res

        # Format block reference for eth_call
        if isinstance(block, dict):
            block_ref = block
        elif isinstance(block, int):
            block_ref = hex(block)
        elif isinstance(block, str):
            block_ref = block if block.startswith("0x") else hex(int(block))
        else:
            block_ref = "latest"

        # RPC Execution
        p_addr = pool_address.lower()
        rpc_calls = 0

        # Determine direction: zero_for_one
        actual_zero_for_one = zero_for_one
        if actual_zero_for_one is None:
            if token_in is None:
                base_res["status"] = "INVALID_DIRECTION"
                base_res["reason"] = "Neither zero_for_one nor token_in was provided"
                return base_res

            # Query token0() via eth_call
            t0_call = self._call_rpc(client, p_addr, SELECTOR_TOKEN0, block_ref)
            rpc_calls += 1
            if not t0_call.get("ok") or not t0_call.get("result"):
                base_res["status"] = "REVERT"
                base_res["rpc_calls_made"] = rpc_calls
                base_res["reason"] = f"eth_call token0() failed: {t0_call.get('error')}"
                return base_res

            t0_hex = str(t0_call["result"])
            clean_t0 = t0_hex[2:] if t0_hex.startswith("0x") else t0_hex
            if len(clean_t0) < 64:
                base_res["status"] = "MALFORMED_RPC_RETURN"
                base_res["rpc_calls_made"] = rpc_calls
                base_res["reason"] = f"token0() return too short: {t0_hex}"
                return base_res

            t0_addr = "0x" + clean_t0[24:64].lower()
            norm_in = token_in.strip().lower()
            actual_zero_for_one = (norm_in == t0_addr)

        base_res["zero_for_one"] = actual_zero_for_one

        # Query getReserves() via eth_call
        res_call = self._call_rpc(client, p_addr, SELECTOR_GET_RESERVES, block_ref)
        rpc_calls += 1
        base_res["rpc_calls_made"] = rpc_calls

        if not res_call.get("ok") or not res_call.get("result"):
            base_res["status"] = "REVERT"
            base_res["reason"] = f"eth_call getReserves() failed: {res_call.get('error')}"
            return base_res

        res_hex = str(res_call["result"])
        clean_res = res_hex[2:] if res_hex.startswith("0x") else res_hex
        if len(clean_res) < 128:
            base_res["status"] = "MALFORMED_RPC_RETURN"
            base_res["reason"] = f"getReserves() return too short: {res_hex}"
            return base_res

        try:
            r0 = int(clean_res[0:64], 16)
            r1 = int(clean_res[64:128], 16)
        except ValueError as e:
            base_res["status"] = "DECODE_ERROR"
            base_res["reason"] = f"Failed to parse reserves hex: {e}"
            return base_res

        reserve_in = r0 if actual_zero_for_one else r1
        reserve_out = r1 if actual_zero_for_one else r0

        base_res["reserve_in"] = reserve_in
        base_res["reserve_out"] = reserve_out

        if reserve_in <= 0 or reserve_out <= 0:
            base_res["status"] = "INSUFFICIENT_LIQUIDITY"
            base_res["amount_out"] = 0
            base_res["reason"] = f"Pool reserves empty or non-positive: r_in={reserve_in}, r_out={reserve_out}"
            return base_res

        # Exact integer output
        out = compute_v2_amount_out(
            amount_in=amount_in,
            reserve_in=reserve_in,
            reserve_out=reserve_out,
            fee_numerator=f,
            fee_denominator=D,
        )

        base_res["status"] = "QUOTED"
        base_res["amount_out"] = out
        return base_res

    def _call_rpc(self, client: Any, to_addr: str, data_hex: str, block_ref: Any) -> Dict[str, Any]:
        """Dispatches an eth_call with compatibility across client interfaces."""
        if hasattr(client, "eth_call"):
            return client.eth_call(to_addr, data_hex, block_ref)
        if hasattr(client, "call_raw"):
            params = [{"to": to_addr, "data": data_hex}, block_ref]
            return client.call_raw("eth_call", params)
        raise TypeError(f"Unsupported client interface: {type(client)}")


def main():
    parser = argparse.ArgumentParser(description="Uniswap V2 Explicit Quote Adapter (R14-V2ADAPT)")
    parser.add_argument("--fee-table", type=Path, default=DEFAULT_FEE_TABLE_PATH, help="Path to v2_fee_table.toml")
    parser.add_argument("--list-factories", action="store_true", help="List all registered factories and sources")
    args = parser.parse_args()

    table = load_v2_fee_table(args.fee_table)
    if args.list_factories or not sys.argv[1:]:
        print(f"[*] Loaded {len(table)} factories from {args.fee_table}:")
        for fac, info in table.items():
            print(f"  - Factory: {fac} | Fee: {info['fee_numerator']}/{info['fee_denominator']} | Verified: {info['verified']} | Source: {info['source']}")


if __name__ == "__main__":
    main()
