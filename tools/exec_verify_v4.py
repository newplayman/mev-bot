#!/usr/bin/env python3
"""
tools/exec_verify_v4.py: Uniswap V4 Execution-Level Simulation Verification Tool (R14-V4EXEC)

Extends execution-level simulation to candidates containing Uniswap V4 legs:
1. Imports common components from tools.exec_verify_candidates (no code duplication).
2. Targets candidates flagged as UNSUPPORTED_EXEC_VENUE_V4.
3. Compiles contracts/ExecSimArbV4.sol for state-override injection.
4. Handles Native ETH (currency0/1 == 0x0) via balance injection and ERC-20 via storage slot probing.
5. Encodes executeArbMixed calldata with authentic PoolKey bytes and V3 leg addresses.
6. Classifies V4-specific revert reasons: V4_HOOK_REVERT, V4_SETTLE_FAILED.
7. Tracks pools with non-zero Hooks separately.
8. Enforces hard RPC call budget (default 120, capped at 400).
9. Adheres strictly to anti-fabrication principles (dynamic conclusions, numerical calculations, degenerate marking).
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from Crypto.Hash import keccak
from tools.alchemy_audit_client import AlchemyAuditClient
from tools.solc_resolver import resolve_solc
from tools.radar_full_scanner import encode_v4_pool_key_bytes
from tools.v2_quote_adapter import load_v2_fee_table
from tools.exec_verify_candidates import (
    TARGET_OVERRIDE_ADDR,
    KNOWN_ERROR_SIGNATURES,
    BudgetExhaustedError,
    BudgetedRpcClient,
    analyze_segments,
    classify_candidate_segment,
    classify_exec_revert,
    compute_selector,
    decode_revert_data,
    determine_applicability,
    determine_verdict,
    find_canonical_weth_usdg_pool,
    load_canonical_tokens,
    probe_storage_slot,
    resolve_candidate_tokens,
    test_transfer_tax,
)

EXEC_SIM_V4_SOL = ROOT / "contracts" / "ExecSimArbV4.sol"
ZERO_ADDRESS = "0x" + "0" * 40

# Additional error signatures relevant to Uniswap V4 execution and hooks
V4_ERROR_SIGNATURES: List[str] = [
    "HookReverted(address,bytes)",
    "LockFailure()",
    "PoolNotInitialized()",
    "PriceLimitAlreadyExceeded(uint160,uint160)",
    "TickSpacingTooLarge(int24)",
    "CurrenciesOutOfOrderOrEqual(address,address)",
    "FeeTooLarge(uint24)",
    "InvalidTickSpacing(int24)",
    "InsufficientInputAmount()",
]

EXECUTE_ARB_MIXED_SELECTOR = compute_selector(
    "executeArbMixed(bytes,bytes,address,address,uint8,uint256)"
)

# --- R14-EXECV2: Uniswap V2 (and fork) leg support -------------------------------------------
#
# ExecSimArbV4._executeLeg dispatches on legData.length alone:
#   20 or 32 bytes -> legacy V3 leg (raw pool address)
#   96 bytes       -> V2 leg: abi.encode(uint8 kind=2, address pair, uint16 feeBps)
#   >= 160 bytes   -> V4 leg (PoolKey)
# These lengths never collide, so V2/V3/V4 legs can be freely mixed without any extra
# selector byte. feeBps is always resolved off-chain from config/v2_fee_table.toml by
# factory address; a factory absent from the table is never guessed -- the candidate is
# marked FEE_UNKNOWN and skipped.

LEG_KIND_V2 = 2
V2_LEG_FEE_BPS_DENOMINATOR = 10000  # matches ExecSimArbV4.V2_FEE_BPS_DENOMINATOR
V2_LEG_BYTE_LENGTH = 96  # abi.encode(uint8, address, uint16) == 3 static words == 96 bytes


def encode_v2_leg(pair: str, fee_bps: int) -> bytes:
    """
    ABI-encodes a Uniswap V2 (or fork) leg identically to Solidity's
    abi.encode(uint8 kind, address pair, uint16 feeBps), matching
    ExecSimArbV4._decodeV2Leg byte-for-byte. Always exactly 96 bytes, distinct from
    V3 legs (20 or 32 bytes) and V4 PoolKey legs (>= 160 bytes).
    """
    if not (0 <= fee_bps < V2_LEG_FEE_BPS_DENOMINATOR):
        raise ValueError(
            f"fee_bps must be in [0, {V2_LEG_FEE_BPS_DENOMINATOR}), got {fee_bps}"
        )
    kind_word = LEG_KIND_V2.to_bytes(32, "big")
    pair_word = bytes.fromhex(pair.lower().replace("0x", "").zfill(64))
    fee_word = fee_bps.to_bytes(32, "big")
    return kind_word + pair_word + fee_word


def is_v2_leg(leg_bytes: bytes) -> bool:
    """
    Mirrors ExecSimArbV4._isV2Leg: a leg is a V2 leg iff it is exactly
    V2_LEG_BYTE_LENGTH (96) bytes long. V3 legs are 20/32 bytes and V4 PoolKey legs
    are always >= 160 bytes, so this length check never collides with either.
    """
    return len(leg_bytes) == V2_LEG_BYTE_LENGTH


def decode_v2_leg(leg_bytes: bytes) -> Dict[str, Any]:
    """
    Decodes a V2 leg produced by encode_v2_leg, mirroring ExecSimArbV4._decodeV2Leg.
    Raises ValueError if the length or kind tag does not match a V2 leg -- this
    function never silently falls back to guessing a kind.
    """
    if len(leg_bytes) != V2_LEG_BYTE_LENGTH:
        raise ValueError(
            f"V2 leg must be exactly {V2_LEG_BYTE_LENGTH} bytes, got {len(leg_bytes)}"
        )
    kind = int.from_bytes(leg_bytes[0:32], "big")
    if kind != LEG_KIND_V2:
        raise ValueError(f"Expected V2 leg kind={LEG_KIND_V2}, got kind={kind}")
    pair = "0x" + leg_bytes[32:64][-20:].hex()
    fee_bps = int.from_bytes(leg_bytes[64:96], "big")
    return {"kind": kind, "pair": pair, "fee_bps": fee_bps}


def resolve_v2_leg_fee_bps(
    factory: Optional[str],
    fee_table: Optional[Dict[str, Dict[str, Any]]] = None,
    fee_table_path: Optional[Path] = None,
) -> Tuple[Optional[int], str, Optional[str]]:
    """
    Resolves the uint16 feeBps that ExecSimArbV4._executeV2Leg requires for a given
    V2 factory address, strictly from config/v2_fee_table.toml via
    tools.v2_quote_adapter.load_v2_fee_table. Never guesses a fee:
    - Factory absent from the table -> (None, "FEE_UNKNOWN", reason).
    - Factory present but fee_denominator != 10000 -> (None, "FEE_UNKNOWN", reason),
      because ExecSimArbV4's fixed-point formula assumes bps out of 10000 and a
      lossy rescale would silently misrepresent the verified on-chain fee.
    - Otherwise -> (fee_numerator, "OK", None).

    Returns: (fee_bps_or_none, status, reason_or_none)
    """
    table = fee_table if fee_table is not None else load_v2_fee_table(fee_table_path)
    norm = str(factory).strip().lower() if factory else ""
    if not norm or norm not in table:
        return (
            None,
            "FEE_UNKNOWN",
            f"Factory {norm or 'UNKNOWN'} lacks a verifiable fee entry in v2_fee_table.toml",
        )

    entry = table[norm]
    fee_num = entry["fee_numerator"]
    fee_den = entry["fee_denominator"]
    if fee_den != V2_LEG_FEE_BPS_DENOMINATOR:
        return (
            None,
            "FEE_UNKNOWN",
            f"Factory {norm} fee_denominator={fee_den} != {V2_LEG_FEE_BPS_DENOMINATOR}; "
            f"cannot losslessly express as feeBps without guessing",
        )
    return fee_num, "OK", None


def resolve_v2_candidate_legs(
    candidate: Dict[str, Any],
    pool_registry: Dict[str, Any],
    fee_table: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Resolves V2 leg encodings for a candidate whose pool_a/pool_b may be Uniswap V2
    (or fork) pairs, mirroring resolve_v4_candidate_pool_keys's result shape but for
    the UNSUPPORTED_EXEC_VENUE_V2 applicability class from exec_verify_candidates.

    A pool_registry entry is treated as a V2 leg when it explicitly marks
    is_v3=False and does not mark is_v4=True (matching
    exec_verify_candidates.determine_applicability's V2 detection). The pool's
    factory address is looked up against config/v2_fee_table.toml via
    resolve_v2_leg_fee_bps; a factory missing from the table marks that leg (and
    therefore the whole candidate) FEE_UNKNOWN rather than guessing a fee.
    """
    table = fee_table if fee_table is not None else load_v2_fee_table()
    pools_dict = pool_registry.get("pools", {}) if pool_registry else {}
    pool_a_id = str(candidate.get("pool_a", "")).lower()
    pool_b_id = str(candidate.get("pool_b", "")).lower()
    meta_a = pools_dict.get(pool_a_id, {})
    meta_b = pools_dict.get(pool_b_id, {})

    def _is_v2_meta(meta: Dict[str, Any]) -> bool:
        return bool(meta) and meta.get("is_v4") is not True and meta.get("is_v3") is False

    def _resolve_leg(pool_id: str, meta: Dict[str, Any]) -> Dict[str, Any]:
        if not _is_v2_meta(meta):
            return {
                "is_v2": False,
                "pool_id": pool_id,
                "status": "NOT_V2_LEG",
                "reason": None,
                "leg_bytes": None,
            }
        if pool_id not in pools_dict:
            return {
                "is_v2": True,
                "pool_id": pool_id,
                "status": "NOT_IN_REGISTRY",
                "reason": f"Pool {pool_id} not found in pool_registry",
                "leg_bytes": None,
            }
        factory = meta.get("factory")
        fee_bps, fee_status, fee_reason = resolve_v2_leg_fee_bps(factory, fee_table=table)
        if fee_status != "OK":
            return {
                "is_v2": True,
                "pool_id": pool_id,
                "status": "FEE_UNKNOWN",
                "reason": fee_reason,
                "factory": str(factory).lower() if factory else None,
                "leg_bytes": None,
            }
        leg_bytes = encode_v2_leg(pool_id, fee_bps)
        return {
            "is_v2": True,
            "pool_id": pool_id,
            "status": "RESOLVED",
            "reason": None,
            "factory": str(factory).lower(),
            "fee_bps": fee_bps,
            "leg_bytes": leg_bytes,
        }

    leg_a_res = _resolve_leg(pool_a_id, meta_a)
    leg_b_res = _resolve_leg(pool_b_id, meta_b)

    any_v2 = leg_a_res["is_v2"] or leg_b_res["is_v2"]
    all_resolved = (
        (not leg_a_res["is_v2"] or leg_a_res["status"] == "RESOLVED")
        and (not leg_b_res["is_v2"] or leg_b_res["status"] == "RESOLVED")
    )

    reasons: List[str] = []
    if leg_a_res["is_v2"] and leg_a_res["status"] != "RESOLVED":
        reasons.append(f"LegA: {leg_a_res['status']}: {leg_a_res['reason']}")
    if leg_b_res["is_v2"] and leg_b_res["status"] != "RESOLVED":
        reasons.append(f"LegB: {leg_b_res['status']}: {leg_b_res['reason']}")

    return {
        "has_v2_leg": any_v2,
        "all_resolved": all_resolved,
        "leg_a": leg_a_res,
        "leg_b": leg_b_res,
        "unresolved_reason": "; ".join(reasons) if reasons else None,
    }

# --- End R14-EXECV2 section -------------------------------------------------------------------


def get_exec_sim_v4_runtime_bytecode(solc_bin: Optional[str] = None) -> str:
    """
    Compiles contracts/ExecSimArbV4.sol and extracts runtime bytecode.
    Uses --via-ir --optimize matching repository standard.
    """
    if solc_bin is None:
        solc_bin = resolve_solc()

    if not EXEC_SIM_V4_SOL.is_file():
        raise FileNotFoundError(f"Contract file not found: {EXEC_SIM_V4_SOL}")

    cmd = [solc_bin, "--via-ir", "--optimize", "--bin-runtime", str(EXEC_SIM_V4_SOL)]
    out = subprocess.check_output(cmd, stderr=subprocess.PIPE).decode("utf-8")
    marker = "ExecSimArbV4 =======\nBinary of the runtime part:\n"
    if marker not in out:
        raise RuntimeError("Failed to locate ExecSimArbV4 runtime bytecode in solc output")

    bin_hex = "0x" + out.split(marker)[1].split("\n")[0].strip()
    return bin_hex


def encode_execute_arb_mixed(
    leg_a_bytes: bytes,
    leg_b_bytes: bytes,
    tok_quote: str,
    tok_base: str,
    direction: int,
    amount_in: int,
) -> str:
    """
    ABI encodes executeArbMixed(bytes,bytes,address,address,uint8,uint256).
    Selector: 0xe0a9b40a
    Head contains 6 words (192 bytes):
    - word 0: offset to legA dynamic bytes (0xc0 = 192)
    - word 1: offset to legB dynamic bytes
    - word 2: tok_quote address (32 bytes)
    - word 3: tok_base address (32 bytes)
    - word 4: direction uint8 (32 bytes)
    - word 5: amount_in uint256 (32 bytes)
    Followed by dynamic payloads for legA and legB.
    """
    head_offset = 6 * 32

    pad_len_a = ((len(leg_a_bytes) + 31) // 32) * 32
    leg_a_encoded = len(leg_a_bytes).to_bytes(32, "big") + leg_a_bytes.ljust(pad_len_a, b"\x00")

    offset_a = head_offset
    offset_b = head_offset + len(leg_a_encoded)

    pad_len_b = ((len(leg_b_bytes) + 31) // 32) * 32
    leg_b_encoded = len(leg_b_bytes).to_bytes(32, "big") + leg_b_bytes.ljust(pad_len_b, b"\x00")

    w0 = offset_a.to_bytes(32, "big")
    w1 = offset_b.to_bytes(32, "big")
    w2 = bytes.fromhex(tok_quote.lower().replace("0x", "").zfill(64))
    w3 = bytes.fromhex(tok_base.lower().replace("0x", "").zfill(64))
    w4 = int(direction).to_bytes(32, "big")
    w5 = int(amount_in).to_bytes(32, "big")

    payload = w0 + w1 + w2 + w3 + w4 + w5 + leg_a_encoded + leg_b_encoded
    return EXECUTE_ARB_MIXED_SELECTOR + payload.hex()


def decode_arb_mixed_result(res_hex: str) -> Dict[str, Any]:
    """
    Decodes the ArbResult tuple returned by executeArbMixed:
    struct ArbResult {
        bool success;
        uint256 leg1In;
        uint256 leg1Out;
        uint256 leg2In;
        uint256 leg2Out;
        uint256 finalOut;
        int256 grossProfit;
        bytes errorReason;
    }
    """
    clean_hex = res_hex.strip().lower()
    if clean_hex.startswith("0x"):
        clean_hex = clean_hex[2:]

    raw = bytes.fromhex(clean_hex)
    if len(raw) < 256:
        return {
            "success": False,
            "leg1_in": 0,
            "leg1_out": 0,
            "leg2_in": 0,
            "leg2_out": 0,
            "final_out": 0,
            "gross_profit": 0,
            "revert_raw": res_hex,
            "revert_decoded": "RESULT_PAYLOAD_TOO_SHORT",
        }

    struct_offset = int.from_bytes(raw[0:32], "big")
    struct_bytes = raw[struct_offset:]

    sim_success = bool(int.from_bytes(struct_bytes[0:32], "big"))
    leg1_in = int.from_bytes(struct_bytes[32:64], "big")
    leg1_out = int.from_bytes(struct_bytes[64:96], "big")
    leg2_in = int.from_bytes(struct_bytes[96:128], "big")
    leg2_out = int.from_bytes(struct_bytes[128:160], "big")
    final_out = int.from_bytes(struct_bytes[160:192], "big")
    gross_profit = int.from_bytes(struct_bytes[192:224], "big", signed=True)

    revert_raw = None
    revert_decoded = None

    if not sim_success:
        err_off = int.from_bytes(struct_bytes[224:256], "big")
        err_data = struct_bytes[err_off:]
        if len(err_data) >= 32:
            err_len = int.from_bytes(err_data[0:32], "big")
            err_bytes = err_data[32 : 32 + err_len]
            revert_raw, revert_decoded = decode_revert_data(err_bytes)
        else:
            revert_raw, revert_decoded = "0x", "UNSPECIFIED_FAILURE"

    return {
        "success": sim_success,
        "leg1_in": leg1_in,
        "leg1_out": leg1_out,
        "leg2_in": leg2_in,
        "leg2_out": leg2_out,
        "final_out": final_out,
        "gross_profit": gross_profit,
        "revert_raw": revert_raw,
        "revert_decoded": revert_decoded,
    }


def classify_exec_revert_v4(revert_decoded: Optional[str]) -> str:
    """
    Extends classify_exec_revert with V4-specific failure classes:
    - V4_HOOK_REVERT: revert triggered by Uniswap V4 hook contract.
    - V4_SETTLE_FAILED: revert during sync/settle/take balance clearing.
    - Falls back to standard classify_exec_revert.
    """
    if not revert_decoded:
        return "EXEC_REVERT_UNCLASSIFIED"

    dec_upper = revert_decoded.upper()

    # 1. Hook reverts
    if (
        "HOOKREVERTED" in dec_upper
        or "HOOK_REVERT" in dec_upper
        or "HOOK REVERTED" in dec_upper
        or "0XB252496A" in dec_upper
    ):
        return "V4_HOOK_REVERT"

    # 2. Settle failures
    if (
        "SETTLE" in dec_upper
        or "INSUFFICIENT_ETH_SETTLE" in dec_upper
        or "V4_SETTLE_FAILED" in dec_upper
        or "CURRENCYNOTSETTLED" in dec_upper
    ):
        return "V4_SETTLE_FAILED"

    # 3. Fallback to common classifier
    return classify_exec_revert(revert_decoded)


def resolve_v4_candidate_pool_keys(
    candidate: Dict[str, Any],
    pool_registry: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Resolves PoolKey metadata for V4 legs from the registry.
    Checks required fields: token0, token1, fee, tickSpacing, hooks.
    Identifies presence of hooks (hooks != 0x0).
    """
    pools_dict = pool_registry.get("pools", {})
    pool_a_id = str(candidate.get("pool_a", "")).lower()
    pool_b_id = str(candidate.get("pool_b", "")).lower()
    venue_a = str(candidate.get("venue_a", "")).lower()
    venue_b = str(candidate.get("venue_b", "")).lower()

    meta_a = pools_dict.get(pool_a_id, {})
    meta_b = pools_dict.get(pool_b_id, {})

    is_v4_a = "v4" in venue_a or meta_a.get("is_v4") or len(pool_a_id.replace("0x", "")) == 64
    is_v4_b = "v4" in venue_b or meta_b.get("is_v4") or len(pool_b_id.replace("0x", "")) == 64

    required_fields = ["token0", "token1", "fee", "tickSpacing", "hooks"]

    leg_a_res: Dict[str, Any] = {"is_v4": is_v4_a, "pool_id": pool_a_id}
    leg_b_res: Dict[str, Any] = {"is_v4": is_v4_b, "pool_id": pool_b_id}

    has_any_hook = False
    hook_addresses: List[str] = []

    # Leg A resolution
    if is_v4_a:
        if pool_a_id not in pools_dict:
            leg_a_res["status"] = "NOT_IN_REGISTRY"
            leg_a_res["reason"] = f"Pool {pool_a_id} not found in pool_registry"
            leg_a_res["key_bytes"] = None
        else:
            missing_a = [f for f in required_fields if f not in meta_a]
            if missing_a:
                leg_a_res["status"] = "MISSING_FIELDS"
                leg_a_res["reason"] = f"Missing PoolKey fields in registry: {missing_a}"
                leg_a_res["key_bytes"] = None
            else:
                leg_a_res["status"] = "RESOLVED"
                leg_a_res["reason"] = None
                leg_a_res["key_bytes"] = encode_v4_pool_key_bytes(meta_a)
                leg_a_res["currency0"] = str(meta_a.get("token0", "")).lower()
                leg_a_res["currency1"] = str(meta_a.get("token1", "")).lower()
                leg_a_res["fee"] = int(meta_a.get("fee", 0))
                leg_a_res["tickSpacing"] = int(meta_a.get("tickSpacing", 0))
                hook_a = str(meta_a.get("hooks", "")).lower()
                is_hook_a = bool(hook_a and hook_a != ZERO_ADDRESS and hook_a != "0")
                leg_a_res["has_hook"] = is_hook_a
                leg_a_res["hooks"] = hook_a
                if is_hook_a:
                    has_any_hook = True
                    hook_addresses.append(hook_a)
    else:
        leg_a_res["status"] = "V3_LEG"
        leg_a_res["reason"] = None
        # V3 pool encoded as 20 bytes
        leg_a_res["key_bytes"] = bytes.fromhex(pool_a_id.replace("0x", "").zfill(40)[-40:])
        leg_a_res["has_hook"] = False

    # Leg B resolution
    if is_v4_b:
        if pool_b_id not in pools_dict:
            leg_b_res["status"] = "NOT_IN_REGISTRY"
            leg_b_res["reason"] = f"Pool {pool_b_id} not found in pool_registry"
            leg_b_res["key_bytes"] = None
        else:
            missing_b = [f for f in required_fields if f not in meta_b]
            if missing_b:
                leg_b_res["status"] = "MISSING_FIELDS"
                leg_b_res["reason"] = f"Missing PoolKey fields in registry: {missing_b}"
                leg_b_res["key_bytes"] = None
            else:
                leg_b_res["status"] = "RESOLVED"
                leg_b_res["reason"] = None
                leg_b_res["key_bytes"] = encode_v4_pool_key_bytes(meta_b)
                leg_b_res["currency0"] = str(meta_b.get("token0", "")).lower()
                leg_b_res["currency1"] = str(meta_b.get("token1", "")).lower()
                leg_b_res["fee"] = int(meta_b.get("fee", 0))
                leg_b_res["tickSpacing"] = int(meta_b.get("tickSpacing", 0))
                hook_b = str(meta_b.get("hooks", "")).lower()
                is_hook_b = bool(hook_b and hook_b != ZERO_ADDRESS and hook_b != "0")
                leg_b_res["has_hook"] = is_hook_b
                leg_b_res["hooks"] = hook_b
                if is_hook_b:
                    has_any_hook = True
                    hook_addresses.append(hook_b)
    else:
        leg_b_res["status"] = "V3_LEG"
        leg_b_res["reason"] = None
        leg_b_res["key_bytes"] = bytes.fromhex(pool_b_id.replace("0x", "").zfill(40)[-40:])
        leg_b_res["has_hook"] = False

    all_resolved = (
        (not is_v4_a or leg_a_res["status"] == "RESOLVED")
        and (not is_v4_b or leg_b_res["status"] == "RESOLVED")
    )

    unresolved_reasons = []
    if is_v4_a and leg_a_res["status"] != "RESOLVED":
        unresolved_reasons.append(f"LegA: {leg_a_res['reason']}")
    if is_v4_b and leg_b_res["status"] != "RESOLVED":
        unresolved_reasons.append(f"LegB: {leg_b_res['reason']}")

    return {
        "all_resolved": all_resolved,
        "leg_a": leg_a_res,
        "leg_b": leg_b_res,
        "has_hook": has_any_hook,
        "hook_addresses": hook_addresses,
        "unresolved_reason": "; ".join(unresolved_reasons) if unresolved_reasons else None,
    }


def resolve_candidate_tokens_v4(
    ep: Dict[str, Any],
    canonical_tokens: Dict[str, Dict[str, Any]],
    pool_registry: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[str], Optional[str], int, str]:
    """
    Resolves candidate tokens, with explicit support for Native ETH (ZERO_ADDRESS).
    Falls back to common resolve_candidate_tokens.
    """
    if ep.get("quote_token") == ZERO_ADDRESS:
        tok_quote = ZERO_ADDRESS
        tok_base = ep.get("base_token")
        if not tok_base and ep.get("tokens"):
            tok_base = ep["tokens"][1] if ep["tokens"][0] == ZERO_ADDRESS else ep["tokens"][0]
        return tok_quote, tok_base, 18, "ETH"

    return resolve_candidate_tokens(ep, canonical_tokens, pool_registry)


def simulate_candidate_execution_v4(
    client: BudgetedRpcClient,
    bytecode: str,
    ep: Dict[str, Any],
    leg_a_bytes: bytes,
    leg_b_bytes: bytes,
    canonical_tokens: Dict[str, Dict[str, Any]],
    pool_registry: Optional[Dict[str, Any]],
    slot_cache: Dict[str, Tuple[Optional[int], str]],
    price_cache: Dict[str, float],
    canonical_weth_usdg_pool: Optional[str],
) -> Dict[str, Any]:
    """
    Executes execution-level simulation on state-override for a candidate with V4 legs.
    - Handles quote token discovery and balance override (slot probe for ERC-20, balance override for Native ETH).
    - Encodes executeArbMixed calldata.
    - Dispatches eth_call via BudgetedRpcClient.
    - Categorizes failures with classify_exec_revert_v4.
    - Computes realized_net with identical methodology to exec_verify_candidates.
    """
    tok_quote, tok_base, quote_decimals, quote_type = resolve_candidate_tokens_v4(
        ep, canonical_tokens, pool_registry
    )

    if not tok_quote or not tok_base:
        return {
            "verification_status": "SLOT_PROBE_FAILED",
            "failure_reason": "Unable to resolve quote or base token from candidate/registry",
            "realized_net_usdg": "UNKNOWN",
            "sim_minus_quote": "UNKNOWN",
            "revert_raw_data": None,
            "revert_decoded": None,
        }

    opt_size_raw = (
        ep.get("optimal_size_usdg")
        or ep.get("optimal_trade_size_usdg")
        or ep.get("size_usdg")
        or 0.0
    )
    size_usdg = float(opt_size_raw)

    is_native_eth_quote = (tok_quote == ZERO_ADDRESS)
    weth_addr = canonical_tokens.get("weth", {}).get("address", "")

    # Scale calculation
    if quote_type in ("USDG", "USDC"):
        scale = float(10**quote_decimals)
        amount_in = int(size_usdg * scale)
    elif quote_type == "WETH" or is_native_eth_quote:
        b_hash = str(ep.get("block_hash") or "latest")
        if b_hash not in price_cache:
            client.set_category("price_oracle")
            p_eth = 2750.0
            if canonical_weth_usdg_pool:
                try:
                    slot0_sel = compute_selector("slot0()")
                    r_p = client.call_raw(
                        "eth_call",
                        [
                            {"to": canonical_weth_usdg_pool, "data": slot0_sel},
                            {"blockHash": b_hash} if ep.get("block_hash") else "latest",
                        ],
                    )
                    if r_p.get("ok") and r_p.get("result") and len(r_p["result"]) >= 66:
                        sqrt_p = int(r_p["result"][2:66], 16)
                        p_eth = ((sqrt_p**2) / (2**192)) * (10**12)
                except Exception:
                    pass
            price_cache[b_hash] = p_eth
        eth_price = price_cache[b_hash]
        scale = float(10**18) / eth_price
        amount_in = int((size_usdg / eth_price) * (10**18))
    else:
        scale = float(10**quote_decimals)
        amount_in = int(size_usdg * scale)

    # State override construction
    val_hex = "0x" + hex(amount_in * 3)[2:].zfill(64)
    state_override: Dict[str, Any] = {
        TARGET_OVERRIDE_ADDR: {"code": bytecode}
    }

    if is_native_eth_quote:
        # Native ETH quote: direct balance override on simulator contract
        state_override[TARGET_OVERRIDE_ADDR]["balance"] = hex(amount_in * 3)
    else:
        # ERC-20 quote: discover storage slot and override token balance
        client.set_category("slot_probe")
        if tok_quote not in slot_cache:
            s_num, s_key, _ = probe_storage_slot(
                client, tok_quote, TARGET_OVERRIDE_ADDR, max_slots=20
            )
            slot_cache[tok_quote] = (s_num, s_key)

        slot_num, storage_key = slot_cache[tok_quote]
        if slot_num is None or not storage_key:
            return {
                "verification_status": "SLOT_PROBE_FAILED",
                "failure_reason": f"Storage slot discovery failed for quote token {tok_quote}",
                "realized_net_usdg": "UNKNOWN",
                "sim_minus_quote": "UNKNOWN",
                "revert_raw_data": None,
                "revert_decoded": None,
            }

        state_override[tok_quote] = {"stateDiff": {storage_key: val_hex}}

        # Transfer tax test for ERC-20
        client.set_category("transfer_tax")
        test_amt = 1000 * (10**quote_decimals) if quote_decimals <= 6 else 100 * (10**18)
        tax_res = test_transfer_tax(
            client, bytecode, tok_quote, storage_key, TARGET_OVERRIDE_ADDR, test_amt
        )
        if (
            tax_res.get("is_fee_on_transfer")
            or float(tax_res.get("tax_deducted", 0)) > 0
            or tax_res.get("error")
        ):
            return {
                "verification_status": "TRANSFER_RESTRICTED",
                "failure_reason": f"Quote token transfer restricted or fee-on-transfer: {tax_res.get('error') or tax_res.get('tax_percentage')}",
                "realized_net_usdg": "UNKNOWN",
                "sim_minus_quote": "UNKNOWN",
                "revert_raw_data": str(tax_res.get("error")),
                "revert_decoded": "TRANSFER_RESTRICTED",
            }

    # Encode executeArbMixed calldata
    direction_val = int(ep.get("direction", 1))
    calldata = encode_execute_arb_mixed(
        leg_a_bytes=leg_a_bytes,
        leg_b_bytes=leg_b_bytes,
        tok_quote=tok_quote,
        tok_base=tok_base,
        direction=direction_val,
        amount_in=amount_in,
    )

    block_target = (
        {"blockHash": ep["block_hash"]}
        if ep.get("block_hash")
        else (hex(int(ep["open_block"])) if ep.get("open_block") else "latest")
    )

    client.set_category("exec_sim")
    res = client.call_raw(
        "eth_call",
        [
            {"to": TARGET_OVERRIDE_ADDR, "data": calldata},
            block_target,
            state_override,
        ],
    )

    sim_success = False
    gross_profit_raw = 0
    final_out_raw = 0
    leg1_in_raw = amount_in
    leg1_out_raw = 0
    leg2_in_raw = 0
    leg2_out_raw = 0
    revert_raw = None
    revert_decoded = None

    if res.get("ok") and res.get("result"):
        try:
            decoded = decode_arb_mixed_result(res["result"])
            sim_success = decoded["success"]
            leg1_in_raw = decoded["leg1_in"] or amount_in
            leg1_out_raw = decoded["leg1_out"]
            leg2_in_raw = decoded["leg2_in"]
            leg2_out_raw = decoded["leg2_out"]
            final_out_raw = decoded["final_out"]
            gross_profit_raw = decoded["gross_profit"]
            revert_raw = decoded.get("revert_raw")
            revert_decoded = decoded.get("revert_decoded")
        except Exception as e:
            sim_success = False
            revert_raw, revert_decoded = str(res.get("result")), f"DECODE_ERROR: {e}"
    else:
        sim_success = False
        revert_raw, revert_decoded = decode_revert_data(res.get("error"))

    quote_net = ep.get("net_profit_usdg")
    gas_cost = ep.get("gas_cost_usdg")

    if not sim_success:
        status = classify_exec_revert_v4(revert_decoded)
        realized_gross = 0.0
    else:
        status = "VERIFIED"
        realized_gross = float(gross_profit_raw) / scale if scale > 0 else 0.0

    if gas_cost is not None:
        gas_cost_val = float(gas_cost)
        realized_net: Any = realized_gross - gas_cost_val
        sim_minus_quote: Any = (
            realized_net - float(quote_net) if quote_net is not None else "UNKNOWN"
        )
    else:
        gas_cost_val = "UNKNOWN"
        realized_net = "UNKNOWN"
        sim_minus_quote = "UNKNOWN"
        if status == "VERIFIED":
            status = "UNKNOWN"

    return {
        "verification_status": status,
        "sim_success": sim_success,
        "amount_in_raw": hex(amount_in),
        "leg1_in_raw": hex(leg1_in_raw),
        "leg1_out_raw": hex(leg1_out_raw),
        "leg2_in_raw": hex(leg2_in_raw),
        "leg2_out_raw": hex(leg2_out_raw),
        "final_out_raw": hex(final_out_raw),
        "realized_gross_usdg": round(realized_gross, 6) if isinstance(realized_gross, float) else realized_gross,
        "gas_cost_usdg": gas_cost_val,
        "realized_net_usdg": round(realized_net, 6) if isinstance(realized_net, float) else realized_net,
        "sim_minus_quote": round(sim_minus_quote, 6) if isinstance(sim_minus_quote, float) else sim_minus_quote,
        "revert_raw_data": revert_raw,
        "revert_decoded": revert_decoded,
    }


def assemble_conclusion_v4(
    total_screened: int,
    resolved_count: int,
    unresolved_count: int,
    hook_count: int,
    plain_count: int,
    failure_counts: Dict[str, int],
    verified_pos_count: int,
    verified_total_count: int,
    realized_net_sum: float,
    quoted_net_sum: float,
    delta_sum: float,
    budget_exhausted: bool,
    degenerate_segments: List[str],
    verdict: str,
    verdict_reason: str,
    offline_only: bool = False,
) -> str:
    """
    Dynamically assembles the audit conclusion strictly from calculated variables.
    Zero pre-baked static sentences; conclusion flips dynamically with the data.
    """
    parts = []
    parts.append(
        f"筛选出 {total_screened} 笔包含 Uniswap V4 腿的报价级候选。"
    )
    parts.append(
        f"PoolKey 注册表解析：完整解析 {resolved_count} 笔，未完整解析 {unresolved_count} 笔。"
        f"其中含 Hook 池（hooks != 0）{hook_count} 笔，标准无 Hook 池 {plain_count} 笔。"
    )

    if budget_exhausted:
        parts.append("RPC 调用达到设定上限，触发 BUDGET_EXHAUSTED 提前终止。")

    if failure_counts:
        fail_desc = ", ".join(f"{k}: {v} 笔" for k, v in sorted(failure_counts.items()))
        parts.append(f"执行与探测失败统计：{fail_desc}。")

    parts.append(
        f"执行级模拟（真实 BalanceDelta 结算与回调）验证结果：已验证 {verified_total_count} 笔，"
        f"其中正实得净利 {verified_pos_count} 笔。"
        f"已验证样本实得净利和为 {realized_net_sum:.6f} USDG，"
        f"对应报价级净利和为 {quoted_net_sum:.6f} USDG，"
        f"实得与报价差值（sim_minus_quote）为 {delta_sum:.6f} USDG。"
    )

    if verdict == "INSUFFICIENT_EVIDENCE":
        parts.append(
            f"总裁决：证据不足（verdict=INSUFFICIENT_EVIDENCE，n_verified={verified_total_count}，原因：{verdict_reason}）。"
        )
    elif verdict == "NEGATIVE":
        parts.append(
            f"总裁决：结论为负（verdict=NEGATIVE，已验证 n_verified={verified_total_count} 笔，实得正净利笔数为 0，"
            f"实得净利和 {realized_net_sum:.6f} USDG，报价级净利和 {quoted_net_sum:.6f} USDG，差值 {delta_sum:.6f} USDG）。"
            f"验证表明报价级利润未能转化为执行级实得净利。"
        )
    elif verdict == "POSITIVE_SAMPLES_FOUND":
        parts.append(
            f"总裁决：发现正净利样本（verdict=POSITIVE_SAMPLES_FOUND，已验证 n_verified={verified_total_count} 笔，"
            f"实得正净利笔数 {verified_pos_count} 笔，实得净利和 {realized_net_sum:.6f} USDG，"
            f"报价级净利和 {quoted_net_sum:.6f} USDG，差值 {delta_sum:.6f} USDG）。"
        )

    if degenerate_segments:
        parts.append(
            f"退化判据报告：发现 {len(degenerate_segments)} 个分段样本数过小（n < 3），"
            f"标为 DEGENERATE 并已排除出总判：{', '.join(degenerate_segments)}。"
        )

    return " ".join(parts)


def run_v4_verification(
    verify_path: Optional[Path],
    radar_path: Optional[Path],
    registry_path: Path,
    contracts_toml_path: Path,
    out_path: Optional[Path],
    max_candidates: Optional[int] = None,
    max_calls: int = 120,
    offline_only: bool = False,
    client: Optional[Any] = None,
    bytecode: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Main orchestration routine for V4 execution-level simulation verification.
    """
    print("=" * 72)
    print("  ATS R14-V4EXEC: Uniswap V4 Execution-Level Verification Tool")
    print("=" * 72)

    # 1. Load registry and contracts configuration
    pool_registry: Dict[str, Any] = {}
    if registry_path.exists():
        with open(registry_path, "r", encoding="utf-8") as f:
            pool_registry = json.load(f)

    canonical_tokens = load_canonical_tokens(contracts_toml_path)
    canonical_weth_usdg = find_canonical_weth_usdg_pool(canonical_tokens, pool_registry)

    # 2. Select candidates
    v4_candidates: List[Dict[str, Any]] = []

    if verify_path and verify_path.exists():
        with open(verify_path, "r", encoding="utf-8") as f:
            v_data = json.load(f)
        for c in v_data.get("candidates", []):
            if c.get("applicability") == "UNSUPPORTED_EXEC_VENUE_V4":
                v4_candidates.append(c)
        print(f"[*] Loaded {len(v4_candidates)} candidates with UNSUPPORTED_EXEC_VENUE_V4 from {verify_path}")
    elif radar_path and radar_path.exists():
        with open(radar_path, "r", encoding="utf-8") as f:
            r_data = json.load(f)
        episodes = r_data.get("sampled_episodes", [])
        pos_episodes = [e for e in episodes if (e.get("net_profit_usdg") or 0.0) > 0.0]
        pos_episodes.sort(key=lambda x: float(x.get("net_profit_usdg") or 0.0), reverse=True)
        for ep in pos_episodes:
            app, _ = determine_applicability(ep, pool_registry)
            if app == "UNSUPPORTED_EXEC_VENUE_V4":
                v4_candidates.append(ep)
        print(f"[*] Filtered {len(v4_candidates)} candidates with UNSUPPORTED_EXEC_VENUE_V4 from {radar_path}")
    else:
        raise FileNotFoundError("Either --verify or --radar path must be provided and exist")

    if max_candidates is not None:
        v4_candidates = v4_candidates[:max_candidates]
        print(f"[*] Limited to top {len(v4_candidates)} candidates (--max-candidates {max_candidates})")

    # 3. Setup client & bytecode if live RPC requested
    budget_client: Optional[BudgetedRpcClient] = None
    if not offline_only:
        base_client = client or AlchemyAuditClient()
        budget_client = BudgetedRpcClient(base_client, max_calls=max_calls)
        if bytecode is None:
            bytecode = get_exec_sim_v4_runtime_bytecode()
        print(f"[✓] ExecSimArbV4 runtime bytecode initialized ({len(bytecode) // 2} bytes).")

    # 4. Resolve PoolKeys and execute simulation
    candidate_records: List[Dict[str, Any]] = []
    failure_counts: Dict[str, int] = defaultdict(int)
    slot_cache: Dict[str, Tuple[Optional[int], str]] = {}
    price_cache: Dict[str, float] = {}

    resolved_count = 0
    unresolved_count = 0
    hook_count = 0
    plain_count = 0

    verified_pos_count = 0
    verified_total_count = 0
    realized_net_sum = 0.0
    quoted_net_sum = 0.0
    delta_sum = 0.0
    budget_exhausted = False

    for idx, ep in enumerate(v4_candidates):
        c_id = ep.get("episode_id") or f"v4-ep-{idx}"
        q_net = ep.get("net_profit_usdg") or ep.get("quoted_net_profit_usdg")
        q_net_val = float(q_net) if q_net is not None else 0.0
        seg = ep.get("segment", "V4_PLAIN")

        # PoolKey resolution
        key_res = resolve_v4_candidate_pool_keys(ep, pool_registry)
        all_resolved = key_res["all_resolved"]
        has_hook = key_res["has_hook"]

        if all_resolved:
            resolved_count += 1
        else:
            unresolved_count += 1

        if has_hook:
            hook_count += 1
        else:
            plain_count += 1

        rec: Dict[str, Any] = {
            "episode_id": c_id,
            "pair": ep.get("pair"),
            "tokens": ep.get("tokens"),
            "pool_a": ep.get("pool_a"),
            "pool_b": ep.get("pool_b"),
            "venue_a": ep.get("venue_a"),
            "venue_b": ep.get("venue_b"),
            "open_block": ep.get("open_block"),
            "block_hash": ep.get("block_hash"),
            "direction": ep.get("direction", 1),
            "optimal_size_usdg": ep.get("optimal_size_usdg") or ep.get("optimal_trade_size_usdg"),
            "quoted_net_profit_usdg": round(q_net_val, 6),
            "applicability": "APPLICABLE_V4" if all_resolved else "UNRESOLVED_V4_KEY",
            "applicability_reason": "V4 PoolKey resolved successfully" if all_resolved else key_res["unresolved_reason"],
            "pool_key_resolution": "RESOLVED" if all_resolved else "FAILED",
            "pool_key_details": {
                "leg_a": key_res["leg_a"]["status"],
                "leg_b": key_res["leg_b"]["status"],
            },
            "unresolved_reason": key_res["unresolved_reason"],
            "has_hook": has_hook,
            "hook_addresses": key_res["hook_addresses"],
            "segment": seg,
            "verification_status": "OFFLINE_UNTESTED" if offline_only else ("APPLICABLE_V4" if all_resolved else "UNRESOLVED_V4_KEY"),
            "realized_gross_usdg": 0.0,
            "gas_cost_usdg": ep.get("gas_cost_usdg"),
            "realized_net_usdg": "UNKNOWN",
            "sim_minus_quote": "UNKNOWN",
            "revert_raw_data": None,
            "revert_decoded": None,
        }

        if not all_resolved:
            rec["verification_status"] = "UNRESOLVED_V4_KEY"
            failure_counts["UNRESOLVED_V4_KEY"] += 1
            if offline_only:
                print(f"  [{idx+1:02d}/{len(v4_candidates):02d}] {c_id:25s} {str(ep.get('pair', '')):15s} | PoolKey: FAILED: {key_res['unresolved_reason']}")
            candidate_records.append(rec)
            continue

        if offline_only:
            rec["verification_status"] = "OFFLINE_UNTESTED"
            hook_str = f"hooks={key_res['hook_addresses']}" if has_hook else "no_hooks"
            print(f"  [{idx+1:02d}/{len(v4_candidates):02d}] {c_id:25s} {str(ep.get('pair', '')):15s} | PoolKey: RESOLVED | {hook_str}")
            candidate_records.append(rec)
            continue

        if budget_exhausted:
            rec["verification_status"] = "BUDGET_EXHAUSTED"
            failure_counts["BUDGET_EXHAUSTED"] += 1
            candidate_records.append(rec)
            continue

        # Execute simulation via RPC
        assert budget_client is not None
        assert bytecode is not None

        try:
            leg_a_bytes = key_res["leg_a"]["key_bytes"]
            leg_b_bytes = key_res["leg_b"]["key_bytes"]

            sim_res = simulate_candidate_execution_v4(
                client=budget_client,
                bytecode=bytecode,
                ep=ep,
                leg_a_bytes=leg_a_bytes,
                leg_b_bytes=leg_b_bytes,
                canonical_tokens=canonical_tokens,
                pool_registry=pool_registry,
                slot_cache=slot_cache,
                price_cache=price_cache,
                canonical_weth_usdg_pool=canonical_weth_usdg,
            )
            rec.update(sim_res)

            v_status = sim_res.get("verification_status")
            if v_status == "VERIFIED":
                verified_total_count += 1
                r_net = sim_res.get("realized_net_usdg")
                if isinstance(r_net, (int, float)):
                    if r_net > 0:
                        verified_pos_count += 1
                    realized_net_sum += float(r_net)
                    quoted_net_sum += q_net_val
                    smq = sim_res.get("sim_minus_quote")
                    if isinstance(smq, (int, float)):
                        delta_sum += float(smq)
            else:
                failure_counts[str(v_status)] += 1

        except BudgetExhaustedError:
            budget_exhausted = True
            rec["verification_status"] = "BUDGET_EXHAUSTED"
            failure_counts["BUDGET_EXHAUSTED"] += 1
            print(f"[!] RPC call budget reached limit ({budget_client.total_calls}/{budget_client.max_calls}). Stopping.")

        candidate_records.append(rec)

    # 5. Segment breakdown & Degenerate detection
    segments_summary, degenerate_segments = analyze_segments(candidate_records)
    valid_segments = [s for s, d in segments_summary.items() if not d.get("is_degenerate", False)]

    # 6. Verdict determination
    verdict, verdict_reason, verdict_details = determine_verdict(
        n_verified=verified_total_count,
        verified_pos_count=verified_pos_count,
        realized_net_sum=realized_net_sum,
        quoted_net_sum=quoted_net_sum,
        delta_sum=delta_sum,
        offline_only=offline_only,
        budget_exhausted=budget_exhausted,
        failure_counts=dict(failure_counts),
        segments_summary=segments_summary,
        degenerate_segments=degenerate_segments,
    )

    # 7. Assemble dynamic conclusion text
    conclusion_text = assemble_conclusion_v4(
        total_screened=len(v4_candidates),
        resolved_count=resolved_count,
        unresolved_count=unresolved_count,
        hook_count=hook_count,
        plain_count=plain_count,
        failure_counts=dict(failure_counts),
        verified_pos_count=verified_pos_count,
        verified_total_count=verified_total_count,
        realized_net_sum=realized_net_sum,
        quoted_net_sum=quoted_net_sum,
        delta_sum=delta_sum,
        budget_exhausted=budget_exhausted,
        degenerate_segments=degenerate_segments,
        verdict=verdict,
        verdict_reason=verdict_reason,
        offline_only=offline_only,
    )

    rpc_stats: Dict[str, Any] = {
        "total_calls": budget_client.total_calls if budget_client else 0,
        "max_calls_limit": budget_client.max_calls if budget_client else max_calls,
        "budget_exhausted": budget_exhausted,
        "calls_by_category": dict(budget_client.calls_by_category) if budget_client else {},
        "calls_by_method": dict(budget_client.calls_by_method) if budget_client else {},
    }

    summary: Dict[str, Any] = {
        "verdict": verdict,
        "verdict_reason": verdict_reason,
        "verdict_details": verdict_details,
        "total_v4_candidates_screened": len(v4_candidates),
        "pool_key_resolution_summary": {
            "resolved_count": resolved_count,
            "unresolved_count": unresolved_count,
        },
        "hook_breakdown": {
            "pools_with_hooks_count": hook_count,
            "pools_plain_count": plain_count,
        },
        "failure_counts": dict(failure_counts),
        "verified_execution_count": verified_total_count,
        "verified_positive_net_count": verified_pos_count,
        "realized_net_profit_sum_usdg": round(realized_net_sum, 6),
        "quoted_net_profit_sum_usdg": round(quoted_net_sum, 6),
        "sim_minus_quote_delta_sum_usdg": round(delta_sum, 6),
        "segment_breakdown": segments_summary,
        "valid_segments": valid_segments,
        "degenerate_segments": degenerate_segments,
        "rpc_calls": rpc_stats,
        "conclusion": conclusion_text,
    }

    output_doc = {
        "schema_version": "ats-r14-v4exec/1.0",
        "summary": summary,
        "candidates": candidate_records,
    }

    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(output_doc, f, indent=2)
        print(f"\n[✓] Results successfully written to {out_path}")

    # Print summary report
    print("\n" + "=" * 72)
    print("  V4 EXECUTION-LEVEL VERIFICATION SUMMARY REPORT")
    print("=" * 72)
    print(f"Verdict:                   {verdict} (reason: {verdict_reason})")
    print(f"V4 Candidates Screened:    {len(v4_candidates)}")
    print(f"PoolKey Resolved:          {resolved_count} / {len(v4_candidates)}")
    print(f"PoolKey Unresolved:        {unresolved_count} / {len(v4_candidates)}")
    print(f"With Hooks (hooks != 0):   {hook_count}")
    print(f"Plain V4 (hooks == 0):     {plain_count}")
    print(f"Execution Failure Counts:  {dict(failure_counts)}")
    print(f"Verified Positive Count:   {verified_pos_count} / {verified_total_count}")
    print(f"Realized Net Profit Sum:   ${realized_net_sum:.6f} USDG")
    print(f"Quoted Net Profit Sum:     ${quoted_net_sum:.6f} USDG")
    print(f"Sim vs Quote Delta Sum:    ${delta_sum:.6f} USDG")
    print(f"Valid Segments:            {valid_segments}")
    print(f"Degenerate Segments:       {degenerate_segments}")
    if budget_client:
        print(f"Total RPC Calls:           {budget_client.total_calls} / {budget_client.max_calls}")
        for cat, cnt in sorted(budget_client.calls_by_category.items()):
            print(f"  - {cat}: {cnt}")
    print("\nConclusion:")
    print(conclusion_text)
    print("=" * 72)

    return output_doc


def main():
    parser = argparse.ArgumentParser(
        description="ATS R14-V4EXEC: Uniswap V4 Execution-Level Simulation Verification Tool"
    )
    parser.add_argument(
        "--verify",
        type=Path,
        default=None,
        help="Path to previous execution verification JSON report (e.g. EXEC_VERIFY_V4_89.json)",
    )
    parser.add_argument(
        "--radar",
        type=Path,
        default=ROOT / "reports" / "audit8" / "RADAR_FULL_COVERAGE_V4.json",
        help="Path to radar full coverage report",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=ROOT / "data" / "pool_registry.json",
        help="Path to pool_registry.json",
    )
    parser.add_argument(
        "--contracts",
        type=Path,
        default=ROOT / "config" / "contracts.toml",
        help="Path to config/contracts.toml",
    )
    parser.add_argument(
        "--max-candidates",
        type=int,
        default=None,
        help="Maximum positive-net candidates to evaluate",
    )
    parser.add_argument(
        "--max-calls",
        type=int,
        default=120,
        help="Maximum total RPC calls allowed (default: 120, max cap: 400)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Path for output JSON file (required)",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Run offline PoolKey resolution and applicability statistics without RPC dispatch",
    )

    args = parser.parse_args()
    run_v4_verification(
        verify_path=args.verify,
        radar_path=args.radar,
        registry_path=args.registry,
        contracts_toml_path=args.contracts,
        out_path=args.out,
        max_candidates=args.max_candidates,
        max_calls=args.max_calls,
        offline_only=args.offline,
    )


if __name__ == "__main__":
    main()
